CREATE TABLE repeat_portfolio (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 portfolio_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version > 0),
 payload_json TEXT NOT NULL CHECK(length(payload_json) <= 262144),
 PRIMARY KEY(tenant_id, portfolio_id)
);
CREATE TABLE repeat_batch (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id), batch_id TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version > 0), payload_json TEXT NOT NULL CHECK(length(payload_json) <= 1048576),
 PRIMARY KEY(tenant_id, batch_id)
);
CREATE TABLE repeat_item_lease (
 tenant_id TEXT NOT NULL, batch_id TEXT NOT NULL, row_id TEXT NOT NULL,
 lease_token TEXT NOT NULL, lease_until TEXT NOT NULL,
 PRIMARY KEY(tenant_id, batch_id, row_id),
 FOREIGN KEY(tenant_id, batch_id) REFERENCES repeat_batch(tenant_id, batch_id)
);
CREATE TABLE repeat_watch (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id), watch_id TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version > 0), next_due TEXT NOT NULL,
 enabled INTEGER NOT NULL CHECK(enabled IN(0,1)), payload_json TEXT NOT NULL CHECK(length(payload_json) <= 262144),
 observation_json TEXT CHECK(length(observation_json) <= 2097152),
 lease_token TEXT, lease_until TEXT, operation_key TEXT, claim_revision INTEGER,
 PRIMARY KEY(tenant_id, watch_id)
);
CREATE INDEX repeat_watch_due ON repeat_watch(tenant_id, enabled, next_due);
CREATE TABLE repeat_change (
 tenant_id TEXT NOT NULL, change_id TEXT NOT NULL, watch_id TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version > 0), dedupe_sha256 TEXT NOT NULL,
 payload_json TEXT NOT NULL CHECK(length(payload_json) <= 4194304),
 PRIMARY KEY(tenant_id, change_id), UNIQUE(tenant_id, watch_id, dedupe_sha256),
 FOREIGN KEY(tenant_id, watch_id) REFERENCES repeat_watch(tenant_id, watch_id)
);
CREATE TABLE repeat_operation (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id), key_hash TEXT NOT NULL,
 principal_id TEXT NOT NULL, request_hash TEXT NOT NULL, payload_json TEXT NOT NULL CHECK(length(payload_json) <= 4194304),
 PRIMARY KEY(tenant_id, key_hash)
);
CREATE TABLE repeat_usage (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id), operation_key TEXT NOT NULL,
 payload_json TEXT NOT NULL CHECK(length(payload_json) <= 16384),
 PRIMARY KEY(tenant_id, operation_key)
);
