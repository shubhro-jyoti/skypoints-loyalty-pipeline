-- skypoints: database, schemas, file formats, stages
-- layers: LANDING (raw, all varchar) -> STAGING (typed + derived) -> CORE (current member state)
--         -> TARGET (one table per country). REF holds reference data, AUDIT holds rejects + dq results.

CREATE DATABASE IF NOT EXISTS SKYPOINTS;
USE DATABASE SKYPOINTS;

CREATE SCHEMA IF NOT EXISTS LANDING;
CREATE SCHEMA IF NOT EXISTS STAGING;
CREATE SCHEMA IF NOT EXISTS CORE;
CREATE SCHEMA IF NOT EXISTS TARGET;
CREATE SCHEMA IF NOT EXISTS REF;
CREATE SCHEMA IF NOT EXISTS AUDIT;

-- member flat file: |H|...  /  |D|...  (leading pipe => $1 is always empty)
-- everything lands as text; typing happens in staging so a bad value never fails the whole COPY.
CREATE FILE FORMAT IF NOT EXISTS LANDING.FF_MEMBER_PIPE
    TYPE = CSV
    FIELD_DELIMITER = '|'
    SKIP_HEADER = 0                 -- the H record is loaded too and validated, not skipped blindly
    FIELD_OPTIONALLY_ENCLOSED_BY = NONE
    TRIM_SPACE = TRUE
    NULL_IF = ('', 'NULL', 'null', 'N/A', 'NA')
    ERROR_ON_COLUMN_COUNT_MISMATCH = FALSE  -- column-count drift is caught by validations instead
    ENCODING = 'UTF8';

CREATE FILE FORMAT IF NOT EXISTS LANDING.FF_REDEMPTION_JSON
    TYPE = JSON
    STRIP_OUTER_ARRAY = TRUE        -- accepts one object, a json array, or ndjson
    ALLOW_DUPLICATE = FALSE;

-- external stage over the source system drop zone (storage integration created by platform team)
CREATE STAGE IF NOT EXISTS LANDING.STG_SOURCE_DROP
    URL = 's3://skypoints-source-drop/'
    STORAGE_INTEGRATION = SKYPOINTS_S3_INT
    DIRECTORY = (ENABLE = TRUE);

-- file name spec (see docs/architecture.md):
--   SKYPOINTS_MEMBER_<YYYYMMDD>_<HHMMSSTT>.dat
--   SKYPOINTS_REDEMPTION_<YYYYMMDD>_<HHMMSSTT>.json
