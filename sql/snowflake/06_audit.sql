-- rejects + dq results. nothing is dropped silently: every rejected record lands here with a reason.

USE DATABASE SKYPOINTS;

CREATE TABLE IF NOT EXISTS AUDIT.REJECTED_RECORD (
    feed                VARCHAR(20)   NOT NULL,   -- MEMBER / REDEMPTION
    source_system       VARCHAR(20),
    source_file         VARCHAR(500)  NOT NULL,
    source_row_number   NUMBER,
    record_key          VARCHAR(100),             -- member_id / txn_id when parseable
    rule_name           VARCHAR(100)  NOT NULL,
    reason              VARCHAR(1000) NOT NULL,
    raw_record          VARIANT,
    batch_id            VARCHAR(500)  NOT NULL,
    rejected_at         TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

CREATE TABLE IF NOT EXISTS AUDIT.DQ_RESULT (
    batch_id            VARCHAR(500)  NOT NULL,
    check_name          VARCHAR(100)  NOT NULL,
    severity            VARCHAR(10)   NOT NULL,   -- ERROR rejects rows / fails batch; WARN reports only
    table_name          VARCHAR(200)  NOT NULL,
    failed_count        NUMBER        NOT NULL,
    checked_count       NUMBER        NOT NULL,
    passed              BOOLEAN       NOT NULL,
    detail              VARCHAR(2000),
    checked_at          TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

-- history of country moves (the current tables only hold where a member is now)
CREATE TABLE IF NOT EXISTS AUDIT.MEMBER_COUNTRY_CHANGE (
    member_id           VARCHAR(18)   NOT NULL,
    from_country        CHAR(3)       NOT NULL,
    to_country          CHAR(3)       NOT NULL,
    batch_id            VARCHAR(500)  NOT NULL,
    changed_at          TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);
