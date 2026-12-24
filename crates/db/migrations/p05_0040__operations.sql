-- One receipt per idempotency key, shared by every command.

CREATE TABLE app_operation (
    tenant_scope TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    action TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant_scope, principal_id, key_hash)
) WITHOUT ROWID;
CREATE INDEX app_operation_age_idx ON app_operation(created_at);

-- Small settings owned by the installation: data mode, last backup, scheduler positions.
CREATE TABLE app_setting (
    name TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
) WITHOUT ROWID;
