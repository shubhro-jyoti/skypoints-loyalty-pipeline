-- orchestration: streams + tasks, event driven. nothing runs unless new data landed.
--
--   snowpipe -> LANDING.MEMBER_PROFILE_RAW --stream--> TASK_MEMBERS_STAGE -> TASK_MEMBERS_SPLIT -> TASK_DQ
--   snowpipe -> LANDING.REDEMPTION_RAW     --stream--> TASK_REDEMPTIONS
--
-- 07 / 09 are deployed as files to @REF.SQL_SCRIPTS (CI does `PUT`), so the task runs exactly the
-- reviewed script. serverless tasks: snowflake sizes compute to the backlog.

USE DATABASE SKYPOINTS;

CREATE STAGE IF NOT EXISTS REF.SQL_SCRIPTS;

CREATE OR REPLACE TASK LANDING.TASK_MEMBERS_STAGE
    SCHEDULE = '5 MINUTE'
    USER_TASK_MANAGED_INITIAL_WAREHOUSE_SIZE = 'MEDIUM'
    WHEN SYSTEM$STREAM_HAS_DATA('LANDING.MEMBER_PROFILE_RAW_STREAM')
AS
    EXECUTE IMMEDIATE FROM @REF.SQL_SCRIPTS/07_load_staging.sql;

-- one batch per file, oldest file first. order is a tidiness choice, not a correctness one:
-- the split compares against CORE, so any order gives the same result.
CREATE OR REPLACE TASK CORE.TASK_MEMBERS_SPLIT
    AFTER LANDING.TASK_MEMBERS_STAGE
AS
DECLARE
    batches CURSOR FOR
        SELECT batch_id, MIN(file_date) AS fd FROM STAGING.MEMBER_WORK GROUP BY 1 ORDER BY 2;
BEGIN
    FOR b IN batches DO
        CALL CORE.SP_APPLY_COUNTRY_SPLIT(b.batch_id);
    END FOR;
END;

-- 10_validations.sql with $BATCH_ID bound per batch; any failed ERROR check fails the task,
-- which fails the graph run and fires the alert below.
CREATE OR REPLACE TASK AUDIT.TASK_DQ
    AFTER CORE.TASK_MEMBERS_SPLIT
AS
DECLARE
    batches CURSOR FOR SELECT DISTINCT batch_id FROM STAGING.MEMBER_WORK;
    failures INTEGER DEFAULT 0;
BEGIN
    FOR b IN batches DO
        EXECUTE IMMEDIATE FROM @REF.SQL_SCRIPTS/10_validations.sql USING (BATCH_ID => b.batch_id);
    END FOR;
    SELECT COUNT(*) INTO :failures FROM AUDIT.DQ_RESULT d
    JOIN (SELECT DISTINCT batch_id FROM STAGING.MEMBER_WORK) w USING (batch_id)
    WHERE d.severity = 'ERROR' AND NOT d.passed;
    IF (failures > 0) THEN
        RAISE STATEMENT_ERROR;   -- surfaces in TASK_HISTORY; downstream consumers hold
    END IF;
END;

CREATE OR REPLACE TASK LANDING.TASK_REDEMPTIONS
    SCHEDULE = '5 MINUTE'
    USER_TASK_MANAGED_INITIAL_WAREHOUSE_SIZE = 'MEDIUM'
    WHEN SYSTEM$STREAM_HAS_DATA('LANDING.REDEMPTION_RAW_STREAM')
AS
    EXECUTE IMMEDIATE FROM @REF.SQL_SCRIPTS/09_redemptions.sql;

-- children first, then roots
ALTER TASK AUDIT.TASK_DQ RESUME;
ALTER TASK CORE.TASK_MEMBERS_SPLIT RESUME;
ALTER TASK LANDING.TASK_MEMBERS_STAGE RESUME;
ALTER TASK LANDING.TASK_REDEMPTIONS RESUME;

-- tell a human when an invariant breaks or a file is rejected outright
CREATE OR REPLACE ALERT AUDIT.ALERT_DQ_FAILURE
    WAREHOUSE = SKYPOINTS_OPS_WH
    SCHEDULE = '15 MINUTE'
    IF (EXISTS (
        SELECT 1 FROM AUDIT.DQ_RESULT
        WHERE severity = 'ERROR' AND NOT passed
          AND checked_at > SNOWFLAKE.ALERT.LAST_SUCCESSFUL_SCHEDULED_TIME()))
    THEN CALL SYSTEM$SEND_EMAIL('skypoints_data_alerts', 'data-oncall@skypoints.example',
                                'SkyPoints DQ failure', 'See AUDIT.DQ_RESULT for failed ERROR checks.');
ALTER ALERT AUDIT.ALERT_DQ_FAILURE RESUME;
