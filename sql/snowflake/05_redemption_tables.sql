-- flattened redemptions: one row per transaction, typed. txn_id is the natural key.

USE DATABASE SKYPOINTS;

CREATE TABLE IF NOT EXISTS STAGING.REDEMPTION_TXN (
    txn_id              VARCHAR(30)   NOT NULL,
    member_id           VARCHAR(18)   NOT NULL,
    feed_date           DATE          NOT NULL,
    txn_date            DATE          NOT NULL,
    partner             VARCHAR(100)  NOT NULL,
    miles_redeemed      NUMBER(12,0)  NOT NULL,
    status              VARCHAR(20)   NOT NULL,
    source_file         VARCHAR(500)  NOT NULL,
    batch_id            VARCHAR(500)  NOT NULL,
    staged_at           TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY (txn_date)
COMMENT = 'One row per redemption transaction, flattened from LANDING.REDEMPTION_RAW.';

-- latest status per transaction (a txn can arrive PENDING then COMPLETED on a later feed)
CREATE TABLE IF NOT EXISTS CORE.REDEMPTION_CURRENT LIKE STAGING.REDEMPTION_TXN;
