-- staging: typed, normalised, derived. one row per valid source record (not yet deduplicated -
-- a member can appear many times across files/days; "latest wins" is resolved in CORE).
-- note: snowflake does not enforce PRIMARY KEY / UNIQUE, only NOT NULL. uniqueness is a dq check.

USE DATABASE SKYPOINTS;

CREATE TABLE IF NOT EXISTS STAGING.MEMBER_PROFILE (
    member_id               VARCHAR(18)   NOT NULL,   -- the key (spec says member name, but names repeat)
    member_name             VARCHAR(255)  NOT NULL,
    enrollment_date         DATE          NOT NULL,
    last_flight_date        DATE,
    tier_code               VARCHAR(5),
    agent_name              VARCHAR(255),
    state                   VARCHAR(5),
    country_code            CHAR(3)       NOT NULL,   -- normalised via REF.COUNTRY_ALIAS
    post_code               VARCHAR(10),              -- spec says INT(5); text keeps leading zeros + alphanumeric codes
    dob                     DATE,
    is_active               CHAR(1),
    member_type             CHAR(1),                  -- I = individual, C = corporate (IND extract only)
    -- derived
    age                     NUMBER(3),                -- whole years at as_of_date
    days_since_last_flight  NUMBER(6),
    is_stale_member         BOOLEAN       NOT NULL,   -- days since last flight (or enrollment, if never flown) > 90
    as_of_date              DATE          NOT NULL,   -- the date age/staleness were computed against
    -- lineage
    source_system           VARCHAR(20)   NOT NULL,
    source_file             VARCHAR(500)  NOT NULL,
    source_row_number       NUMBER        NOT NULL,
    file_date               DATE,
    batch_id                VARCHAR(500)  NOT NULL,
    staged_at               TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY (file_date)
COMMENT = 'Typed member records with Age and Stale_Member. Not deduplicated.';

-- current state: exactly one row per member, in their latest country. drives the country split.
CREATE TABLE IF NOT EXISTS CORE.MEMBER_CURRENT LIKE STAGING.MEMBER_PROFILE;
ALTER TABLE CORE.MEMBER_CURRENT ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP_NTZ;
-- clustered on the MERGE key so the daily upsert prunes micro-partitions instead of scanning
-- the whole member base. country routing reads the (much smaller) per-country tables.
ALTER TABLE CORE.MEMBER_CURRENT CLUSTER BY (member_id);
