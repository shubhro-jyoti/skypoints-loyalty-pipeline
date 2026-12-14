-- redemption feed: VARIANT -> one typed row per transaction -> current state -> joined to members.
-- python twin: src/skypoints/redemptions.py + Warehouse.apply_redemptions

USE DATABASE SKYPOINTS;

CREATE STREAM IF NOT EXISTS LANDING.REDEMPTION_RAW_STREAM
    ON TABLE LANDING.REDEMPTION_RAW APPEND_ONLY = TRUE;

CREATE TRANSIENT TABLE IF NOT EXISTS STAGING.REDEMPTION_WORK LIKE LANDING.REDEMPTION_RAW;

TRUNCATE TABLE STAGING.REDEMPTION_WORK;
INSERT INTO STAGING.REDEMPTION_WORK
SELECT * EXCLUDE (METADATA$ACTION, METADATA$ISUPDATE, METADATA$ROW_ID)
FROM LANDING.REDEMPTION_RAW_STREAM;

-- flatten. OUTER => TRUE keeps documents with an empty/missing array visible for checks.
CREATE OR REPLACE TEMPORARY TABLE STAGING.REDEMPTION_EVALUATED AS
SELECT
    w.source_file,
    w.batch_id,
    w.payload:member_id::VARCHAR                              AS member_id,
    TRY_TO_DATE(w.payload:feed_date::VARCHAR, 'YYYYMMDD')     AS feed_date,
    r.value:txn_id::VARCHAR                                   AS txn_id,
    TRY_TO_DATE(r.value:txn_date::VARCHAR, 'YYYYMMDD')        AS txn_date,
    r.value:partner::VARCHAR                                  AS partner,
    TRY_TO_NUMBER(r.value:miles_redeemed::VARCHAR)            AS miles_redeemed,
    UPPER(r.value:status::VARCHAR)                            AS status,
    r.value                                                   AS raw_txn,
    ARRAY_CONSTRUCT_COMPACT(
        IFF(w.payload:member_id IS NULL,                       'mandatory_field_missing: member_id', NULL),
        IFF(TRY_TO_DATE(w.payload:feed_date::VARCHAR, 'YYYYMMDD') IS NULL,
                                                               'invalid_date: feed_date', NULL),
        IFF(IS_ARRAY(w.payload:redemptions) = FALSE,           'invalid_structure: redemptions', NULL),
        IFF(r.value:txn_id IS NULL,                            'mandatory_field_missing: txn_id', NULL),
        IFF(r.value:partner IS NULL,                           'mandatory_field_missing: partner', NULL),
        IFF(r.value:status IS NULL,                            'mandatory_field_missing: status', NULL),
        IFF(TRY_TO_DATE(r.value:txn_date::VARCHAR, 'YYYYMMDD') IS NULL,
                                                               'invalid_date: txn_date', NULL),
        IFF(COALESCE(TRY_TO_NUMBER(r.value:miles_redeemed::VARCHAR), 0) <= 0,
                                                               'invalid_miles', NULL)
    ) AS errors,
    ARRAY_CONSTRUCT_COMPACT(
        IFF(UPPER(r.value:status::VARCHAR) NOT IN ('PENDING', 'COMPLETED', 'CANCELLED', 'REVERSED'),
            'unknown_status', NULL),
        IFF(p.partner_name IS NULL, 'unknown_partner', NULL),
        IFF(TRY_TO_DATE(r.value:txn_date::VARCHAR, 'YYYYMMDD')
            > TRY_TO_DATE(w.payload:feed_date::VARCHAR, 'YYYYMMDD'), 'txn_after_feed_date', NULL)
    ) AS warnings
FROM STAGING.REDEMPTION_WORK w,
     LATERAL FLATTEN(input => w.payload:redemptions, OUTER => TRUE) r
LEFT JOIN REF.PARTNER p ON p.partner_name = r.value:partner::VARCHAR
WHERE r.value IS NOT NULL OR IS_ARRAY(w.payload:redemptions) = FALSE;

INSERT ALL
    WHEN ARRAY_SIZE(errors) = 0 THEN
        INTO STAGING.REDEMPTION_TXN (txn_id, member_id, feed_date, txn_date, partner,
                                     miles_redeemed, status, source_file, batch_id)
        VALUES (txn_id, member_id, feed_date, txn_date, partner, miles_redeemed, status,
                source_file, batch_id)
    ELSE
        INTO AUDIT.REJECTED_RECORD (feed, source_file, record_key, rule_name, reason,
                                    raw_record, batch_id)
        VALUES ('REDEMPTION', source_file, COALESCE(txn_id, member_id),
                SPLIT_PART(errors[0]::VARCHAR, ':', 1), ARRAY_TO_STRING(errors, '; '),
                raw_txn, batch_id)
SELECT * FROM STAGING.REDEMPTION_EVALUATED;

-- current state per txn_id: later feed wins (PENDING -> COMPLETED), older feeds can't regress
MERGE INTO CORE.REDEMPTION_CURRENT t
USING (
    SELECT *
    FROM STAGING.REDEMPTION_TXN
    WHERE batch_id IN (SELECT DISTINCT batch_id FROM STAGING.REDEMPTION_WORK)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY txn_id
                               ORDER BY feed_date DESC, (status = 'PENDING') ASC) = 1
) s
    ON t.txn_id = s.txn_id
WHEN MATCHED AND (s.feed_date > t.feed_date
                  OR (s.feed_date = t.feed_date AND t.status = 'PENDING')) THEN UPDATE SET
    member_id = s.member_id, feed_date = s.feed_date, txn_date = s.txn_date,
    partner = s.partner, miles_redeemed = s.miles_redeemed, status = s.status,
    source_file = s.source_file, batch_id = s.batch_id, staged_at = CURRENT_TIMESTAMP()
WHEN NOT MATCHED THEN INSERT (txn_id, member_id, feed_date, txn_date, partner, miles_redeemed,
                              status, source_file, batch_id)
VALUES (s.txn_id, s.member_id, s.feed_date, s.txn_date, s.partner, s.miles_redeemed,
        s.status, s.source_file, s.batch_id);

-- join back to the member profile
--
-- join key: member_id (the redemption feed carries the global id the flat file uses).
-- join to CORE.MEMBER_CURRENT, not to a UNION of the country tables: one table, one row per
-- member, already "latest wins" resolved, and clustered for this lookup.
-- LEFT JOIN: the two feeds arrive independently, so a redemption can precede its member.
-- it stays visible as an orphan and matches automatically once the member lands.
-- point-in-time questions ("what tier was the member when they redeemed?") would need an
-- SCD2 member history joined on txn_date BETWEEN valid_from AND valid_to; noted as a next step.
CREATE OR REPLACE SECURE VIEW CORE.V_MEMBER_REDEMPTION AS
SELECT
    r.txn_id, r.member_id, r.txn_date, r.feed_date, r.partner, r.miles_redeemed, r.status,
    m.member_name, m.country_code, m.tier_code, m.is_stale_member,
    m.member_id IS NULL AS is_orphan
FROM CORE.REDEMPTION_CURRENT r
LEFT JOIN CORE.MEMBER_CURRENT m ON m.member_id = r.member_id;
