CREATE TABLE lifecycle_case (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    version INTEGER NOT NULL CHECK(version >= 1),
    access TEXT NOT NULL CHECK(access IN ('active','restricted')),
    retain_until TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(tenant_id, case_id)
);
CREATE TABLE lifecycle_hold (
    hold_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    released_at TEXT,
    payload_json TEXT NOT NULL
);
CREATE INDEX lifecycle_hold_case ON lifecycle_hold(tenant_id, case_id, released_at);
CREATE TABLE lifecycle_operation (
    tenant_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(tenant_id, key_hash)
);
CREATE TABLE lifecycle_report_share (
    share_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    report_id TEXT NOT NULL REFERENCES work_report(report_id),
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    payload_json TEXT NOT NULL
);
CREATE INDEX lifecycle_report_share_case ON lifecycle_report_share(tenant_id, case_id);
CREATE TABLE lifecycle_share_session (
    token_hash TEXT PRIMARY KEY,
    share_id TEXT NOT NULL REFERENCES lifecycle_report_share(share_id),
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
