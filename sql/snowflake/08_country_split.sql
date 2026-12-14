-- staging -> core -> per-country targets, "latest record wins". python twin: Warehouse.apply_country_split
--
-- winner per member = most recent last_flight_date, then newer file, then the incoming row
-- (a restatement beats what we hold), then file/row order. compared against CORE, not just the
-- batch, so a late-arriving older file can't move a member back.
--
-- only members whose incoming row wins are touched; the work per run scales with the day's
-- changes, not with the size of the member base.

USE DATABASE SKYPOINTS;

CREATE OR REPLACE PROCEDURE CORE.SP_APPLY_COUNTRY_SPLIT(P_BATCH_ID VARCHAR)
RETURNS VARIANT
LANGUAGE SQL
EXECUTE AS CALLER
AS
$$
DECLARE
    staged_rows INTEGER;
    applied     INTEGER;
    moved       INTEGER;
    countries CURSOR FOR SELECT country_code, target_table FROM REF.COUNTRY WHERE is_enabled;
BEGIN
    CREATE OR REPLACE TEMPORARY TABLE CORE.TMP_RESOLVED AS
    WITH incoming AS (
        SELECT * EXCLUDE (staged_at), 1 AS is_incoming
        FROM STAGING.MEMBER_PROFILE
        WHERE batch_id = :P_BATCH_ID
    ),
    candidates AS (
        SELECT * FROM incoming
        UNION ALL
        SELECT c.* EXCLUDE (staged_at, updated_at), 0 AS is_incoming
        FROM CORE.MEMBER_CURRENT c
        WHERE c.member_id IN (SELECT member_id FROM incoming)
    )
    SELECT *
    FROM candidates
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY member_id
        ORDER BY last_flight_date DESC NULLS LAST,
                 file_date        DESC NULLS LAST,
                 is_incoming      DESC,
                 source_file      DESC,
                 source_row_number DESC) = 1;

    CREATE OR REPLACE TEMPORARY TABLE CORE.TMP_WINNERS AS
    SELECT * EXCLUDE (is_incoming) FROM CORE.TMP_RESOLVED WHERE is_incoming = 1;

    -- who is moving, and out of which table, captured before core changes
    CREATE OR REPLACE TEMPORARY TABLE CORE.TMP_MOVERS AS
    SELECT w.member_id, c.country_code AS from_country, w.country_code AS to_country
    FROM CORE.TMP_WINNERS w
    JOIN CORE.MEMBER_CURRENT c ON c.member_id = w.member_id
    WHERE c.country_code <> w.country_code;

    SELECT COUNT(*) INTO :staged_rows FROM STAGING.MEMBER_PROFILE WHERE batch_id = :P_BATCH_ID;
    SELECT COUNT(*) INTO :applied FROM CORE.TMP_WINNERS;
    SELECT COUNT(*) INTO :moved FROM CORE.TMP_MOVERS;

    BEGIN TRANSACTION;

    INSERT INTO AUDIT.MEMBER_COUNTRY_CHANGE (member_id, from_country, to_country, batch_id)
    SELECT member_id, from_country, to_country, :P_BATCH_ID FROM CORE.TMP_MOVERS;

    MERGE INTO CORE.MEMBER_CURRENT t
    USING CORE.TMP_WINNERS s
        ON t.member_id = s.member_id
    WHEN MATCHED THEN UPDATE SET
        member_name = s.member_name, enrollment_date = s.enrollment_date,
        last_flight_date = s.last_flight_date, tier_code = s.tier_code,
        agent_name = s.agent_name, state = s.state, country_code = s.country_code,
        post_code = s.post_code, dob = s.dob, is_active = s.is_active,
        member_type = s.member_type, age = s.age,
        days_since_last_flight = s.days_since_last_flight,
        is_stale_member = s.is_stale_member, as_of_date = s.as_of_date,
        source_system = s.source_system, source_file = s.source_file,
        source_row_number = s.source_row_number, file_date = s.file_date,
        batch_id = s.batch_id, updated_at = CURRENT_TIMESTAMP()
    WHEN NOT MATCHED THEN INSERT (
        member_id, member_name, enrollment_date, last_flight_date, tier_code, agent_name,
        state, country_code, post_code, dob, is_active, member_type, age,
        days_since_last_flight, is_stale_member, as_of_date, source_system, source_file,
        source_row_number, file_date, batch_id, updated_at)
    VALUES (
        s.member_id, s.member_name, s.enrollment_date, s.last_flight_date, s.tier_code,
        s.agent_name, s.state, s.country_code, s.post_code, s.dob, s.is_active,
        s.member_type, s.age, s.days_since_last_flight, s.is_stale_member, s.as_of_date,
        s.source_system, s.source_file, s.source_row_number, s.file_date, s.batch_id,
        CURRENT_TIMESTAMP());

    FOR c IN countries DO
        -- members who left this country
        EXECUTE IMMEDIATE
            'DELETE FROM TARGET.' || c.target_table ||
            ' WHERE member_id IN (SELECT member_id FROM CORE.TMP_MOVERS WHERE from_country = ''' ||
            c.country_code || ''')';

        -- members who are (now) in this country
        EXECUTE IMMEDIATE
            'MERGE INTO TARGET.' || c.target_table || ' t
             USING (SELECT * FROM CORE.TMP_WINNERS WHERE country_code = ''' || c.country_code || ''') s
                ON t.member_id = s.member_id
             WHEN MATCHED THEN UPDATE SET
                member_name = s.member_name, enrollment_date = s.enrollment_date,
                last_flight_date = s.last_flight_date, tier_code = s.tier_code,
                agent_name = s.agent_name, state = s.state, country_code = s.country_code,
                post_code = s.post_code, dob = s.dob, is_active = s.is_active,
                member_type = s.member_type, age = s.age,
                days_since_last_flight = s.days_since_last_flight,
                is_stale_member = s.is_stale_member, as_of_date = s.as_of_date,
                source_system = s.source_system, source_file = s.source_file,
                batch_id = s.batch_id, updated_at = CURRENT_TIMESTAMP()
             WHEN NOT MATCHED THEN INSERT (
                member_id, member_name, enrollment_date, last_flight_date, tier_code,
                agent_name, state, country_code, post_code, dob, is_active, member_type, age,
                days_since_last_flight, is_stale_member, as_of_date, source_system,
                source_file, batch_id, updated_at)
             VALUES (
                s.member_id, s.member_name, s.enrollment_date, s.last_flight_date,
                s.tier_code, s.agent_name, s.state, s.country_code, s.post_code, s.dob,
                s.is_active, s.member_type, s.age, s.days_since_last_flight,
                s.is_stale_member, s.as_of_date, s.source_system, s.source_file,
                s.batch_id, CURRENT_TIMESTAMP())';
    END FOR;

    COMMIT;

    RETURN OBJECT_CONSTRUCT(
        'batch_id', :P_BATCH_ID,
        'staged_rows', :staged_rows,
        'applied', :applied,
        'moved', :moved,
        'stale_ignored', (SELECT COUNT(*) FROM CORE.TMP_RESOLVED) - :applied);
EXCEPTION
    WHEN OTHER THEN
        ROLLBACK;
        RAISE;
END;
$$;

-- usage: CALL CORE.SP_APPLY_COUNTRY_SPLIT('s3://.../SKYPOINTS_MEMBER_20240115_09300000.dat');

-- design note: at this scale I'd seriously consider ONE clustered table + a secure view per
-- country (CREATE SECURE VIEW TARGET.TABLE_INDIA AS SELECT ... FROM CORE.MEMBER_CURRENT WHERE
-- country_code = 'IND'). a move becomes a single-row update with no cross-table delete, and
-- row access policies give each country team only its rows. physical tables are built here
-- because the brief asks for them.
