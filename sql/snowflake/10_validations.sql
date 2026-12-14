-- dataset-level dq checks, written to AUDIT.DQ_RESULT per batch. python twin: src/skypoints/validation.py
-- ERROR = invariant (batch fails, downstream must not consume). WARN = reported to data owners.
-- row-level rules (mandatory fields, date validity, lengths, country) run in 07_load_staging.sql.

USE DATABASE SKYPOINTS;

-- every country table in one place. regenerate when a country is onboarded (SP_ENSURE_COUNTRY_TABLES).
CREATE OR REPLACE VIEW TARGET.V_ALL_MEMBERS AS
          SELECT 'TABLE_USA'         AS table_name, 'USA' AS expected_country, * FROM TARGET.TABLE_USA
UNION ALL SELECT 'TABLE_INDIA',       'IND', * FROM TARGET.TABLE_INDIA
UNION ALL SELECT 'TABLE_AUSTRALIA',   'AUS', * FROM TARGET.TABLE_AUSTRALIA
UNION ALL SELECT 'TABLE_PHILIPPINES', 'PHL', * FROM TARGET.TABLE_PHILIPPINES
UNION ALL SELECT 'TABLE_CANADA',      'CAN', * FROM TARGET.TABLE_CANADA;

SET BATCH_ID = '<batch id>';

INSERT INTO AUDIT.DQ_RESULT (batch_id, check_name, severity, table_name, failed_count,
                             checked_count, passed, detail)
-- each check yields (check_name, severity, table_name, failed_count, checked_count, detail),
-- named once on the first branch;
-- passed is derived here once, so it can never disagree with failed_count
SELECT $BATCH_ID, check_name, severity, table_name, failed_count,
       COALESCE(checked_count, failed_count), failed_count = 0, detail
FROM (

-- landing -> staging ---------------------------------------------------------------------------

-- every landed row is either staged or rejected
SELECT 'landing_reconciles'                                     AS check_name,
       'ERROR'                                                  AS severity,
       'STAGING.MEMBER_PROFILE'                                 AS table_name,
       COUNT_IF(s.member_id IS NULL AND r.rule_name IS NULL)    AS failed_count,
       COUNT(*)                                                 AS checked_count,
       NULL                                                     AS detail
FROM LANDING.MEMBER_PROFILE_RAW l
LEFT JOIN STAGING.MEMBER_PROFILE s
       ON s.batch_id = l.batch_id AND s.source_file = l.source_file
      AND s.source_row_number = l.source_row_number
LEFT JOIN AUDIT.REJECTED_RECORD r
       ON r.batch_id = l.batch_id AND r.source_file = l.source_file
      AND r.source_row_number = l.source_row_number
WHERE l.batch_id = $BATCH_ID AND l.record_type = 'D'

UNION ALL
-- a value present in landing must not become null in staging (the PDF's staging lost Agent_Name)
SELECT 'column_dropped_in_staging', 'ERROR', 'STAGING.MEMBER_PROFILE',
       COUNT_IF((l.member_name IS NOT NULL AND s.member_name IS NULL)
             OR (l.tier_code   IS NOT NULL AND s.tier_code   IS NULL)
             OR (l.agent_name  IS NOT NULL AND s.agent_name  IS NULL)
             OR (l.state       IS NOT NULL AND s.state       IS NULL)
             OR (l.post_code   IS NOT NULL AND s.post_code   IS NULL)
             OR (l.is_active   IS NOT NULL AND s.is_active   IS NULL)
             OR (l.member_type IS NOT NULL AND s.member_type IS NULL)),
       COUNT(*), 'agent_name=' || COUNT_IF(l.agent_name IS NOT NULL AND s.agent_name IS NULL)
FROM STAGING.MEMBER_PROFILE s
JOIN LANDING.MEMBER_PROFILE_RAW l
  ON l.batch_id = s.batch_id AND l.source_file = s.source_file
 AND l.source_row_number = s.source_row_number
WHERE s.batch_id = $BATCH_ID

UNION ALL
-- same member twice in one file (latest-wins resolves it, but the source should know)
SELECT 'duplicate_member_in_file', 'WARN', 'STAGING.MEMBER_PROFILE',
       COUNT(*), NULL, NULL
FROM (SELECT source_file, member_id FROM STAGING.MEMBER_PROFILE WHERE batch_id = $BATCH_ID
      GROUP BY 1, 2 HAVING COUNT(*) > 1)

UNION ALL
-- ids that don't look like the rest of their source (flat file: 22345, 2256 among 6-digit ids)
SELECT 'member_id_length_outlier', 'WARN', 'STAGING.MEMBER_PROFILE',
       COUNT_IF(LENGTH(s.member_id) <> m.usual), COUNT(*),
       ARRAY_TO_STRING(ARRAY_SLICE(ARRAY_AGG(IFF(LENGTH(s.member_id) <> m.usual, s.member_id, NULL)), 0, 10), ', ')
FROM STAGING.MEMBER_PROFILE s
JOIN (SELECT source_system, MODE(LENGTH(member_id)) AS usual FROM STAGING.MEMBER_PROFILE
      WHERE batch_id = $BATCH_ID GROUP BY 1) m USING (source_system)
WHERE s.batch_id = $BATCH_ID

UNION ALL
-- nearly everyone stale => suspect the dates or the as_of_date before believing it
SELECT 'stale_rate_anomaly', 'WARN', 'STAGING.MEMBER_PROFILE',
       IFF(COUNT(*) > 0 AND COUNT_IF(is_stale_member) / COUNT(*) >= 0.95, 1, 0), COUNT(*),
       COUNT_IF(is_stale_member) || '/' || COUNT(*) || ' stale'
FROM STAGING.MEMBER_PROFILE WHERE batch_id = $BATCH_ID

-- current state / targets -----------------------------------------------------------------------

UNION ALL
SELECT 'member_in_exactly_one_country', 'ERROR', 'TARGET.*', COUNT(*), NULL, NULL
FROM (SELECT member_id FROM TARGET.V_ALL_MEMBERS GROUP BY 1 HAVING COUNT(*) > 1)

UNION ALL
SELECT 'target_country_matches_table', 'ERROR', 'TARGET.*',
       COUNT_IF(country_code <> expected_country), COUNT(*), NULL
FROM TARGET.V_ALL_MEMBERS

UNION ALL
-- snowflake does not enforce PRIMARY KEY, so this check is the only real protection
SELECT 'target_key_unique', 'ERROR', 'TARGET.*', COUNT(*), NULL, NULL
FROM (SELECT table_name, member_id FROM TARGET.V_ALL_MEMBERS GROUP BY 1, 2 HAVING COUNT(*) > 1)

UNION ALL
SELECT 'target_mandatory_not_null', 'ERROR', 'TARGET.*',
       COUNT_IF(member_id IS NULL OR member_name IS NULL OR enrollment_date IS NULL
                OR country_code IS NULL), COUNT(*), NULL
FROM TARGET.V_ALL_MEMBERS

UNION ALL
SELECT 'core_matches_targets', 'ERROR', 'CORE.MEMBER_CURRENT',
       COUNT_IF(c.member_id IS NULL OR t.member_id IS NULL), COUNT(*), NULL
FROM CORE.MEMBER_CURRENT c
FULL OUTER JOIN TARGET.V_ALL_MEMBERS t
  ON t.member_id = c.member_id AND t.country_code = c.country_code

UNION ALL
-- the spec calls Member Name the key; this is the evidence that it can't be
SELECT 'member_name_not_unique', 'WARN', 'CORE.MEMBER_CURRENT', COUNT(*), NULL, NULL
FROM (SELECT member_name FROM CORE.MEMBER_CURRENT GROUP BY 1 HAVING COUNT(DISTINCT member_id) > 1)

UNION ALL
-- same person under two local ids in two countries? (Mike: USA-3 / AUS-1). flagged, never auto-merged
SELECT 'possible_cross_country_duplicate', 'WARN', 'CORE.MEMBER_CURRENT',
       COUNT(*), NULL, LISTAGG(nm, ', ')
FROM (SELECT LOWER(TRIM(member_name)) AS nm FROM CORE.MEMBER_CURRENT GROUP BY 1
      HAVING COUNT(DISTINCT country_code) > 1 AND COUNT(DISTINCT dob) <= 1)

-- redemptions -------------------------------------------------------------------------------------

UNION ALL
SELECT 'orphan_redemption', 'WARN', 'CORE.REDEMPTION_CURRENT',
       COUNT_IF(m.member_id IS NULL), COUNT(*), NULL
FROM CORE.REDEMPTION_CURRENT r
LEFT JOIN CORE.MEMBER_CURRENT m ON m.member_id = r.member_id
WHERE r.batch_id = $BATCH_ID

UNION ALL
SELECT 'conflicting_duplicate_txn', 'WARN', 'STAGING.REDEMPTION_TXN', COUNT(*), NULL, NULL
FROM (SELECT txn_id FROM STAGING.REDEMPTION_TXN WHERE batch_id = $BATCH_ID
      GROUP BY 1 HAVING COUNT(DISTINCT member_id || '|' || miles_redeemed) > 1)
) checks;

-- gate: the orchestration task fails the run if this returns rows
SELECT check_name, failed_count, detail
FROM AUDIT.DQ_RESULT
WHERE batch_id = $BATCH_ID AND severity = 'ERROR' AND NOT passed;
