-- reference data: canonical countries + every alias a source has been seen sending.
-- a new alias is a one-row insert, not a code change. unknown country => reject, never a new table.

USE DATABASE SKYPOINTS;

CREATE TABLE IF NOT EXISTS REF.COUNTRY (
    country_code    CHAR(3)      NOT NULL PRIMARY KEY,   -- iso-3166 alpha-3
    country_name    VARCHAR(100) NOT NULL,
    target_table    VARCHAR(100) NOT NULL,               -- TARGET.<target_table>
    is_enabled      BOOLEAN      NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS REF.COUNTRY_ALIAS (
    alias           VARCHAR(100) NOT NULL PRIMARY KEY,   -- stored upper-case, trimmed
    country_code    CHAR(3)      NOT NULL REFERENCES REF.COUNTRY (country_code)
);

CREATE TABLE IF NOT EXISTS REF.TIER (
    tier_code       VARCHAR(5)   NOT NULL PRIMARY KEY,
    tier_name       VARCHAR(50)  NOT NULL,
    tier_rank       NUMBER(2)    NOT NULL
);

CREATE TABLE IF NOT EXISTS REF.PARTNER (
    partner_name    VARCHAR(100) NOT NULL PRIMARY KEY,
    is_internal     BOOLEAN      NOT NULL DEFAULT FALSE  -- 'SkyPoints' itself shows up as a partner
);

MERGE INTO REF.COUNTRY t USING (
    SELECT * FROM VALUES
        ('USA', 'United States', 'TABLE_USA'),
        ('IND', 'India',         'TABLE_INDIA'),
        ('AUS', 'Australia',     'TABLE_AUSTRALIA'),
        ('PHL', 'Philippines',   'TABLE_PHILIPPINES'),
        ('CAN', 'Canada',        'TABLE_CANADA')
) s (country_code, country_name, target_table)
ON t.country_code = s.country_code
WHEN NOT MATCHED THEN INSERT (country_code, country_name, target_table)
VALUES (s.country_code, s.country_name, s.target_table);

MERGE INTO REF.COUNTRY_ALIAS t USING (
    SELECT * FROM VALUES
        ('USA', 'USA'), ('US', 'USA'), ('UNITED STATES', 'USA'),
        ('IND', 'IND'), ('IN', 'IND'), ('INDIA', 'IND'),
        ('AUS', 'AUS'), ('AU', 'AUS'), ('AUSTRALIA', 'AUS'),
        ('PHL', 'PHL'), ('PH', 'PHL'), ('PHIL', 'PHL'), ('PHILIPPINES', 'PHL'),
        ('CAN', 'CAN'), ('CA', 'CAN'), ('CANADA', 'CAN')
) s (alias, country_code)
ON t.alias = s.alias
WHEN NOT MATCHED THEN INSERT (alias, country_code) VALUES (s.alias, s.country_code);

MERGE INTO REF.TIER t USING (
    SELECT * FROM VALUES ('SLV', 'Silver', 1), ('GLD', 'Gold', 2), ('PLT', 'Platinum', 3)
) s (tier_code, tier_name, tier_rank)
ON t.tier_code = s.tier_code
WHEN NOT MATCHED THEN INSERT VALUES (s.tier_code, s.tier_name, s.tier_rank);

MERGE INTO REF.PARTNER t USING (
    SELECT * FROM VALUES ('AeroLink', FALSE), ('SkyPoints', TRUE)
) s (partner_name, is_internal)
ON t.partner_name = s.partner_name
WHEN NOT MATCHED THEN INSERT VALUES (s.partner_name, s.is_internal);
