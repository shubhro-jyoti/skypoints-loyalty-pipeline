-- per-country targets. all share one layout, defined once on a template.
-- members are routed by REF.COUNTRY.target_table; a member who moves is deleted from the old table.

USE DATABASE SKYPOINTS;

CREATE TABLE IF NOT EXISTS TARGET.MEMBER_COUNTRY_TEMPLATE (
    member_id               VARCHAR(18)   NOT NULL,
    member_name             VARCHAR(255)  NOT NULL,
    enrollment_date         DATE          NOT NULL,
    last_flight_date        DATE,
    tier_code               VARCHAR(5),
    agent_name              VARCHAR(255),
    state                   VARCHAR(5),
    country_code            CHAR(3)       NOT NULL,
    post_code               VARCHAR(10),
    dob                     DATE,
    is_active               CHAR(1),
    member_type             CHAR(1),
    age                     NUMBER(3),
    days_since_last_flight  NUMBER(6),
    is_stale_member         BOOLEAN       NOT NULL,
    as_of_date              DATE          NOT NULL,
    source_system           VARCHAR(20)   NOT NULL,
    source_file             VARCHAR(500)  NOT NULL,
    batch_id                VARCHAR(500)  NOT NULL,
    updated_at              TIMESTAMP_NTZ NOT NULL,
    CONSTRAINT pk_member PRIMARY KEY (member_id)     -- informational only in snowflake
);

CREATE TABLE IF NOT EXISTS TARGET.TABLE_USA         LIKE TARGET.MEMBER_COUNTRY_TEMPLATE;
CREATE TABLE IF NOT EXISTS TARGET.TABLE_INDIA       LIKE TARGET.MEMBER_COUNTRY_TEMPLATE;
CREATE TABLE IF NOT EXISTS TARGET.TABLE_AUSTRALIA   LIKE TARGET.MEMBER_COUNTRY_TEMPLATE;
CREATE TABLE IF NOT EXISTS TARGET.TABLE_PHILIPPINES LIKE TARGET.MEMBER_COUNTRY_TEMPLATE;
CREATE TABLE IF NOT EXISTS TARGET.TABLE_CANADA      LIKE TARGET.MEMBER_COUNTRY_TEMPLATE;

-- onboarding a country = insert into REF.COUNTRY + REF.COUNTRY_ALIAS, then call this.
CREATE OR REPLACE PROCEDURE TARGET.SP_ENSURE_COUNTRY_TABLES()
RETURNS VARCHAR
LANGUAGE SQL
AS
$$
DECLARE
    c CURSOR FOR SELECT target_table FROM REF.COUNTRY WHERE is_enabled;
    n INTEGER DEFAULT 0;
BEGIN
    FOR r IN c DO
        EXECUTE IMMEDIATE 'CREATE TABLE IF NOT EXISTS TARGET.' || r.target_table ||
                          ' LIKE TARGET.MEMBER_COUNTRY_TEMPLATE';
        n := n + 1;
    END FOR;
    RETURN n || ' country tables ensured';
END;
$$;
