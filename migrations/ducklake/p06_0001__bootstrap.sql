-- database: ducklake
-- package: P06
-- migration: p06_0001
-- depends-on: none
-- reversible: no

CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS quality;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS report;

CREATE TABLE IF NOT EXISTS main.cpdi_schema_migration (
    migration_id VARCHAR NOT NULL,
    package_id VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS main.cpdi_commit_log (
    commit_id VARCHAR NOT NULL,
    idempotency_hash VARCHAR NOT NULL,
    request_hash VARCHAR NOT NULL,
    table_contract_id VARCHAR NOT NULL,
    table_contract_version VARCHAR NOT NULL,
    target_table VARCHAR NOT NULL,
    snapshot_id VARCHAR,
    schema_hash VARCHAR NOT NULL,
    row_count BIGINT NOT NULL,
    committed_at TIMESTAMPTZ NOT NULL,
    result_json VARCHAR NOT NULL
);
