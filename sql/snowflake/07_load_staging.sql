-- landing -> staging, incremental. same rules as src/skypoints/staging.py (which is what the tests cover).
-- run by TASK_LOAD_STAGING (10_orchestration.sql) whenever the landing stream has data.

USE DATABASE SKYPOINTS;

-- only new landing rows: append-only stream, so reprocessing is never a full-table scan
CREATE STREAM IF NOT EXISTS LANDING.MEMBER_PROFILE_RAW_STREAM
    ON TABLE LANDING.MEMBER_PROFILE_RAW APPEND_ONLY = TRUE;

CREATE TRANSIENT TABLE IF NOT EXISTS STAGING.MEMBER_WORK LIKE LANDING.MEMBER_PROFILE_RAW;

SET AS_OF_DATE = CURRENT_DATE();  -- pinned per run; backfills set it explicitly

-- drain the stream once (DML advances the offset); every step below reads the work table
TRUNCATE TABLE STAGING.MEMBER_WORK;
INSERT INTO STAGING.MEMBER_WORK
SELECT * EXCLUDE (METADATA$ACTION, METADATA$ISUPDATE, METADATA$ROW_ID)
FROM LANDING.MEMBER_PROFILE_RAW_STREAM
WHERE record_type = 'D';

-- type, derive, decide. one pass, no row-by-row logic.
CREATE OR REPLACE TEMPORARY TABLE STAGING.MEMBER_EVALUATED AS
WITH typed AS (
    SELECT
        w.*,
        a.country_code,
        tr.tier_code AS known_tier,
        -- each source sends dates differently
        CASE w.source_system
            WHEN 'FLATFILE' THEN TRY_TO_DATE(w.enrollment_date, 'YYYYMMDD')
            WHEN 'USA_XLSX' THEN TRY_TO_DATE(LPAD(w.enrollment_date, 8, '0'), 'MMDDYYYY')
            ELSE TRY_TO_DATE(w.enrollment_date, 'YYYY-MM-DD')
        END AS enrollment_dt,
        CASE w.source_system
            WHEN 'FLATFILE' THEN TRY_TO_DATE(w.last_flight_date, 'YYYYMMDD')
            WHEN 'USA_XLSX' THEN TRY_TO_DATE(LPAD(w.last_flight_date, 8, '0'), 'MMDDYYYY')
            ELSE TRY_TO_DATE(w.last_flight_date, 'YYYY-MM-DD')
        END AS last_flight_dt,
        CASE w.source_system
            WHEN 'FLATFILE' THEN TRY_TO_DATE(LPAD(w.dob, 8, '0'), 'MMDDYYYY')
            ELSE TRY_TO_DATE(w.dob, 'YYYY-MM-DD')
        END AS dob_parsed
    FROM STAGING.MEMBER_WORK w
    LEFT JOIN REF.COUNTRY_ALIAS a ON a.alias = UPPER(TRIM(w.country))
    LEFT JOIN REF.TIER tr ON tr.tier_code = w.tier_code
),
derived AS (
    SELECT
        t.*,
        IFF(t.dob_parsed > $AS_OF_DATE, NULL, t.dob_parsed) AS dob_dt,
        DATEDIFF('day', COALESCE(t.last_flight_dt, t.enrollment_dt), $AS_OF_DATE) AS days_since
    FROM typed t
)
SELECT
    d.*,
    -- age in whole years; MMDD comparison handles birthdays and leap-day births
    DATEDIFF('year', d.dob_dt, $AS_OF_DATE)
        - IFF(TO_CHAR($AS_OF_DATE, 'MMDD') < TO_CHAR(d.dob_dt, 'MMDD'), 1, 0) AS age,
    d.days_since > 90 AS is_stale_member,
    ARRAY_CONSTRUCT_COMPACT(
        IFF(d.member_name IS NULL,     'mandatory_field_missing: member_name', NULL),
        IFF(d.member_id IS NULL,       'mandatory_field_missing: member_id', NULL),
        IFF(d.enrollment_date IS NULL, 'mandatory_field_missing: enrollment_date', NULL),
        IFF(d.enrollment_date IS NOT NULL AND d.enrollment_dt IS NULL,
            'invalid_date: enrollment_date ' || d.enrollment_date, NULL),
        IFF(d.country IS NULL, 'country_missing', NULL),
        IFF(d.country IS NOT NULL AND d.country_code IS NULL, 'unknown_country: ' || d.country, NULL),
        IFF(LENGTH(d.member_id) > 18,    'field_too_long: member_id', NULL),
        IFF(LENGTH(d.member_name) > 255, 'field_too_long: member_name', NULL),
        IFF(LENGTH(d.tier_code) > 5,     'field_too_long: tier_code', NULL),
        IFF(LENGTH(d.state) > 5,         'field_too_long: state', NULL),
        IFF(LENGTH(d.agent_name) > 255,  'field_too_long: agent_name', NULL)
    ) AS errors,
    ARRAY_CONSTRUCT_COMPACT(
        IFF(d.dob IS NOT NULL AND d.dob_parsed IS NULL, 'invalid_date: dob', NULL),
        IFF(d.last_flight_date IS NOT NULL AND d.last_flight_dt IS NULL,
            'invalid_date: last_flight_date', NULL),
        IFF(d.dob_parsed > $AS_OF_DATE, 'dob_in_future', NULL),
        IFF(d.dob_dt > d.enrollment_dt, 'dob_after_enrollment', NULL),
        IFF(DATEDIFF('year', d.dob_dt, $AS_OF_DATE) > 120, 'implausible_age', NULL),
        IFF(d.last_flight_dt < d.enrollment_dt, 'flight_before_enrollment', NULL),
        IFF(d.last_flight_dt > $AS_OF_DATE, 'flight_date_in_future', NULL),
        IFF(d.tier_code IS NOT NULL AND d.known_tier IS NULL, 'unknown_tier', NULL),
        IFF(d.is_active NOT IN ('A', 'I'), 'invalid_active_flag', NULL),
        IFF(d.member_type NOT IN ('I', 'C'), 'invalid_member_type', NULL)
    ) AS warnings
FROM derived d;

-- route: clean rows to staging, bad rows to the reject table, in one statement
INSERT ALL
    WHEN ARRAY_SIZE(errors) = 0 THEN
        INTO STAGING.MEMBER_PROFILE (
            member_id, member_name, enrollment_date, last_flight_date, tier_code, agent_name,
            state, country_code, post_code, dob, is_active, member_type, age,
            days_since_last_flight, is_stale_member, as_of_date,
            source_system, source_file, source_row_number, file_date, batch_id)
        VALUES (
            member_id, member_name, enrollment_dt, last_flight_dt, tier_code, agent_name,
            state, country_code, post_code, dob_dt, is_active, member_type, age,
            days_since, is_stale_member, as_of_date,
            source_system, source_file, source_row_number, file_date, batch_id)
    ELSE
        INTO AUDIT.REJECTED_RECORD (
            feed, source_system, source_file, source_row_number, record_key,
            rule_name, reason, raw_record, batch_id)
        VALUES (
            'MEMBER', source_system, source_file, source_row_number, member_id,
            SPLIT_PART(errors[0]::VARCHAR, ':', 1), ARRAY_TO_STRING(errors, '; '), raw_record,
            batch_id)
SELECT e.*, $AS_OF_DATE AS as_of_date, OBJECT_CONSTRUCT(e.*) AS raw_record
FROM STAGING.MEMBER_EVALUATED e;

-- warnings are reported per rule, per batch (rows still loaded)
INSERT INTO AUDIT.DQ_RESULT (batch_id, check_name, severity, table_name, failed_count,
                             checked_count, passed, detail)
SELECT
    e.batch_id,
    SPLIT_PART(w.value::VARCHAR, ':', 1),
    'WARN',
    'STAGING.MEMBER_PROFILE',
    COUNT(*),
    MAX(t.total),
    FALSE,
    'sample keys: ' || ARRAY_TO_STRING(ARRAY_SLICE(ARRAY_AGG(e.member_id), 0, 10), ', ')
FROM STAGING.MEMBER_EVALUATED e,
     LATERAL FLATTEN(input => e.warnings) w,
     (SELECT batch_id, COUNT(*) AS total FROM STAGING.MEMBER_EVALUATED GROUP BY 1) t
WHERE t.batch_id = e.batch_id
GROUP BY 1, 2;
