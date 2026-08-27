-- database: catalog
-- package: P04
-- migration: p04_0001
-- depends-on: none
-- reversible: no

CREATE TABLE registry_source_system (
    source_system_id TEXT PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    payload_json TEXT NOT NULL
);

CREATE TABLE registry_catalog_scan (
    scan_run_id TEXT PRIMARY KEY,
    source_system_id TEXT NOT NULL REFERENCES registry_source_system(source_system_id),
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    payload_json TEXT NOT NULL
);
CREATE INDEX registry_catalog_scan_source_started_idx
    ON registry_catalog_scan(source_system_id, started_at DESC, scan_run_id DESC);

CREATE TABLE registry_source_asset (
    asset_id TEXT PRIMARY KEY,
    source_system_id TEXT NOT NULL REFERENCES registry_source_system(source_system_id),
    external_identity TEXT NOT NULL,
    external_id TEXT,
    canonical_url TEXT NOT NULL,
    title TEXT,
    resource_kind TEXT NOT NULL,
    access_class TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    last_scan_run_id TEXT REFERENCES registry_catalog_scan(scan_run_id),
    version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    payload_json TEXT NOT NULL,
    UNIQUE(source_system_id, external_identity)
);
CREATE INDEX registry_source_asset_search_idx
    ON registry_source_asset(resource_kind, access_class, status, title);

CREATE TABLE registry_scan_observation (
    observation_id TEXT PRIMARY KEY,
    scan_run_id TEXT NOT NULL REFERENCES registry_catalog_scan(scan_run_id) ON DELETE CASCADE,
    source_system_id TEXT NOT NULL REFERENCES registry_source_system(source_system_id),
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE registry_source_revision (
    revision_id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL REFERENCES registry_source_asset(asset_id),
    status TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    manifest_json TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX registry_source_revision_asset_idx
    ON registry_source_revision(asset_id, retrieved_at DESC, revision_id DESC);

CREATE TABLE registry_checkpoint (
    source_system_id TEXT NOT NULL REFERENCES registry_source_system(source_system_id),
    asset_id TEXT NOT NULL REFERENCES registry_source_asset(asset_id),
    checkpoint_kind TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 0),
    payload_json TEXT NOT NULL,
    PRIMARY KEY(source_system_id, asset_id, checkpoint_kind)
);

CREATE TABLE registry_asset_assertion (
    assertion_id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL REFERENCES registry_source_asset(asset_id),
    source_revision_id TEXT REFERENCES registry_source_revision(revision_id),
    field_path TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX registry_asset_assertion_asset_idx
    ON registry_asset_assertion(asset_id, created_at, assertion_id);

CREATE TABLE registry_review_decision (
    review_decision_id TEXT PRIMARY KEY,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE registry_replacement_event (
    replacement_event_id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL REFERENCES registry_source_asset(asset_id),
    detected_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE quality_result (
    quality_result_id TEXT PRIMARY KEY,
    target_id TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX quality_result_target_idx ON quality_result(target_id);

CREATE TABLE quality_anomaly (
    anomaly_id TEXT PRIMARY KEY,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    anomaly_type TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX quality_anomaly_open_idx
    ON quality_anomaly(status, severity, target_type, target_id, last_seen_at DESC);

CREATE TABLE materialization_state (
    materialization_id TEXT PRIMARY KEY,
    table_contract_id TEXT NOT NULL,
    partition_hash TEXT NOT NULL,
    idempotency_hash TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 0),
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX materialization_current_idx
    ON materialization_state(table_contract_id, partition_hash, created_at DESC);

CREATE TABLE search_index_state (
    index_name TEXT NOT NULL,
    index_version TEXT NOT NULL,
    status TEXT NOT NULL,
    built_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(index_name, index_version)
);
CREATE UNIQUE INDEX search_index_one_current_idx
    ON search_index_state(index_name) WHERE status = 'current';

CREATE TABLE catalog_event (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    object_type TEXT NOT NULL,
    object_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX catalog_event_object_idx
    ON catalog_event(object_type, object_id, created_at DESC, event_id DESC);
