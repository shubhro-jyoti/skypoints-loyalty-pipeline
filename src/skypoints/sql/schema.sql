-- local (duckdb) mirror of sql/snowflake/*. same layers, same columns, so the demo exercises
-- the real design. differences: no stages/pipes/streams (python feeds landing directly).

CREATE SCHEMA IF NOT EXISTS landing;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS target;
CREATE SCHEMA IF NOT EXISTS audit;

CREATE TABLE IF NOT EXISTS landing.member_profile_raw (
    record_type VARCHAR, member_name VARCHAR, member_id VARCHAR, enrollment_date VARCHAR,
    last_flight_date VARCHAR, tier_code VARCHAR, agent_name VARCHAR, state VARCHAR,
    country VARCHAR, post_code VARCHAR, dob VARCHAR, is_active VARCHAR, member_type VARCHAR,
    source_system VARCHAR NOT NULL, source_file VARCHAR NOT NULL,
    source_row_number INTEGER NOT NULL, file_date DATE, batch_id VARCHAR NOT NULL,
    loaded_at TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS landing.redemption_raw (
    payload JSON NOT NULL, source_file VARCHAR NOT NULL, source_row_number INTEGER NOT NULL,
    file_date DATE, batch_id VARCHAR NOT NULL, loaded_at TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS staging.member_profile (
    member_id VARCHAR(18) NOT NULL,
    member_name VARCHAR(255) NOT NULL,
    enrollment_date DATE NOT NULL,
    last_flight_date DATE,
    tier_code VARCHAR(5),
    agent_name VARCHAR(255),
    state VARCHAR(5),
    country_code VARCHAR(3) NOT NULL,
    post_code VARCHAR(10),
    dob DATE,
    is_active VARCHAR(1),
    member_type VARCHAR(1),
    age INTEGER,
    days_since_last_flight INTEGER,
    is_stale_member BOOLEAN NOT NULL,
    as_of_date DATE NOT NULL,
    source_system VARCHAR NOT NULL,
    source_file VARCHAR NOT NULL,
    source_row_number INTEGER NOT NULL,
    file_date DATE,
    batch_id VARCHAR NOT NULL,
    staged_at TIMESTAMP DEFAULT current_timestamp
);

-- one row per member: their latest known state. PRIMARY KEY is enforced here (unlike snowflake)
CREATE TABLE IF NOT EXISTS core.member_current (
    member_id VARCHAR(18) PRIMARY KEY,
    member_name VARCHAR(255) NOT NULL,
    enrollment_date DATE NOT NULL,
    last_flight_date DATE,
    tier_code VARCHAR(5),
    agent_name VARCHAR(255),
    state VARCHAR(5),
    country_code VARCHAR(3) NOT NULL,
    post_code VARCHAR(10),
    dob DATE,
    is_active VARCHAR(1),
    member_type VARCHAR(1),
    age INTEGER,
    days_since_last_flight INTEGER,
    is_stale_member BOOLEAN NOT NULL,
    as_of_date DATE NOT NULL,
    source_system VARCHAR NOT NULL,
    source_file VARCHAR NOT NULL,
    source_row_number INTEGER NOT NULL,
    file_date DATE,
    batch_id VARCHAR NOT NULL,
    updated_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS target.member_country_template (
    member_id VARCHAR(18) PRIMARY KEY,
    member_name VARCHAR(255) NOT NULL,
    enrollment_date DATE NOT NULL,
    last_flight_date DATE,
    tier_code VARCHAR(5),
    agent_name VARCHAR(255),
    state VARCHAR(5),
    country_code VARCHAR(3) NOT NULL,
    post_code VARCHAR(10),
    dob DATE,
    is_active VARCHAR(1),
    member_type VARCHAR(1),
    age INTEGER,
    days_since_last_flight INTEGER,
    is_stale_member BOOLEAN NOT NULL,
    as_of_date DATE NOT NULL,
    source_system VARCHAR NOT NULL,
    source_file VARCHAR NOT NULL,
    batch_id VARCHAR NOT NULL,
    updated_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS staging.redemption_txn (
    txn_id VARCHAR(30) NOT NULL,
    member_id VARCHAR(18) NOT NULL,
    feed_date DATE NOT NULL,
    txn_date DATE NOT NULL,
    partner VARCHAR(100) NOT NULL,
    miles_redeemed BIGINT NOT NULL,
    status VARCHAR(20) NOT NULL,
    source_file VARCHAR NOT NULL,
    batch_id VARCHAR NOT NULL,
    staged_at TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS core.redemption_current (
    txn_id VARCHAR(30) PRIMARY KEY,
    member_id VARCHAR(18) NOT NULL,
    feed_date DATE NOT NULL,
    txn_date DATE NOT NULL,
    partner VARCHAR(100) NOT NULL,
    miles_redeemed BIGINT NOT NULL,
    status VARCHAR(20) NOT NULL,
    source_file VARCHAR NOT NULL,
    batch_id VARCHAR NOT NULL,
    updated_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS audit.rejected_record (
    feed VARCHAR NOT NULL, source_system VARCHAR, source_file VARCHAR NOT NULL,
    source_row_number INTEGER, record_key VARCHAR, rule_name VARCHAR NOT NULL,
    reason VARCHAR NOT NULL, raw_record JSON, batch_id VARCHAR NOT NULL,
    rejected_at TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS audit.data_warning (
    feed VARCHAR NOT NULL, source_file VARCHAR NOT NULL, source_row_number INTEGER,
    record_key VARCHAR, rule_name VARCHAR NOT NULL, reason VARCHAR NOT NULL,
    batch_id VARCHAR NOT NULL, raised_at TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS audit.dq_result (
    batch_id VARCHAR NOT NULL, check_name VARCHAR NOT NULL, severity VARCHAR NOT NULL,
    table_name VARCHAR NOT NULL, failed_count BIGINT NOT NULL, checked_count BIGINT NOT NULL,
    passed BOOLEAN NOT NULL, detail VARCHAR, checked_at TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS audit.member_country_change (
    member_id VARCHAR NOT NULL, from_country VARCHAR(3) NOT NULL, to_country VARCHAR(3) NOT NULL,
    batch_id VARCHAR NOT NULL, changed_at TIMESTAMP DEFAULT current_timestamp
);

-- redemptions joined back to members. LEFT JOIN on purpose: the feeds arrive independently,
-- so a redemption can land before its member. it stays visible (is_orphan) and heals on its own
-- once the member is loaded - no reprocessing needed.
CREATE OR REPLACE VIEW core.v_member_redemption AS
SELECT
    r.txn_id, r.member_id, r.txn_date, r.feed_date, r.partner, r.miles_redeemed, r.status,
    m.member_name, m.country_code, m.tier_code, m.is_stale_member,
    m.member_id IS NULL AS is_orphan
FROM core.redemption_current r
LEFT JOIN core.member_current m ON m.member_id = r.member_id;
