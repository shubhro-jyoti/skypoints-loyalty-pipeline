-- landing: exact copy of what the source sent, plus lineage. no types, no rules.
-- transient: the files on the stage are the system of record, so fail-safe storage here is waste.

USE DATABASE SKYPOINTS;

CREATE TRANSIENT TABLE IF NOT EXISTS LANDING.MEMBER_PROFILE_RAW (
    record_type         VARCHAR,        -- H / D / T
    member_name         VARCHAR,
    member_id           VARCHAR,
    enrollment_date     VARCHAR,
    last_flight_date    VARCHAR,
    tier_code           VARCHAR,
    agent_name          VARCHAR,
    state               VARCHAR,
    country             VARCHAR,
    post_code           VARCHAR,        -- in the layout, absent from the sample file
    dob                 VARCHAR,
    is_active           VARCHAR,
    member_type         VARCHAR,        -- I/C, only sent by some country extracts
    -- lineage
    source_system       VARCHAR NOT NULL,   -- FLATFILE / AUS_XLSX / USA_XLSX / IND_XLSX
    source_file         VARCHAR NOT NULL,
    source_row_number   NUMBER  NOT NULL,
    file_date           DATE,               -- parsed from the file name
    batch_id            VARCHAR NOT NULL,
    loaded_at           TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
)
DATA_RETENTION_TIME_IN_DAYS = 1
COMMENT = 'Raw member profile records, all text. One row per source line.';

CREATE TRANSIENT TABLE IF NOT EXISTS LANDING.REDEMPTION_RAW (
    payload             VARIANT NOT NULL,   -- one member document {member_id, feed_date, redemptions[]}
    source_file         VARCHAR NOT NULL,
    source_row_number   NUMBER  NOT NULL,
    file_date           DATE,
    batch_id            VARCHAR NOT NULL,
    loaded_at           TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
)
DATA_RETENTION_TIME_IN_DAYS = 1
COMMENT = 'Raw partner redemption documents as VARIANT.';

-- snowpipe: continuous, file-at-a-time ingestion as files land (scales to billions/day without a warehouse loop)
CREATE PIPE IF NOT EXISTS LANDING.PIPE_MEMBER_PROFILE AUTO_INGEST = TRUE AS
COPY INTO LANDING.MEMBER_PROFILE_RAW (
    record_type, member_name, member_id, enrollment_date, last_flight_date, tier_code,
    agent_name, state, country, dob, is_active,
    source_system, source_file, source_row_number, file_date, batch_id)
FROM (
    SELECT $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12,
           'FLATFILE',
           METADATA$FILENAME,
           METADATA$FILE_ROW_NUMBER,
           TRY_TO_DATE(REGEXP_SUBSTR(METADATA$FILENAME, '_(\\d{8})_', 1, 1, 'e'), 'YYYYMMDD'),
           METADATA$FILENAME            -- one file = one batch
    FROM @LANDING.STG_SOURCE_DROP
)
PATTERN = '.*SKYPOINTS_MEMBER_[0-9]{8}_[0-9]{8}\\.dat'
FILE_FORMAT = (FORMAT_NAME = 'LANDING.FF_MEMBER_PIPE')
ON_ERROR = CONTINUE;

CREATE PIPE IF NOT EXISTS LANDING.PIPE_REDEMPTION AUTO_INGEST = TRUE AS
COPY INTO LANDING.REDEMPTION_RAW (payload, source_file, source_row_number, file_date, batch_id)
FROM (
    SELECT $1,
           METADATA$FILENAME,
           METADATA$FILE_ROW_NUMBER,
           TRY_TO_DATE(REGEXP_SUBSTR(METADATA$FILENAME, '_(\\d{8})_', 1, 1, 'e'), 'YYYYMMDD'),
           METADATA$FILENAME
    FROM @LANDING.STG_SOURCE_DROP
)
PATTERN = '.*SKYPOINTS_REDEMPTION_[0-9]{8}_[0-9]{8}\\.json'
FILE_FORMAT = (FORMAT_NAME = 'LANDING.FF_REDEMPTION_JSON')
ON_ERROR = CONTINUE;

-- the country xlsx extracts can't be COPY'd (snowflake doesn't read xlsx). the python adapter
-- (src/skypoints/sources.py) maps each layout to the canonical columns above and writes them
-- to the stage as csv/parquet, so everything downstream of landing is source-agnostic.
