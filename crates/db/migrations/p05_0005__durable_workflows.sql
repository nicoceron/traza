CREATE TABLE work_revision (
    tenant_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    kind TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK (length(payload_json) <= 1048576),
    PRIMARY KEY (tenant_id, case_id, revision),
    FOREIGN KEY (case_id) REFERENCES cases_case(case_id),
    FOREIGN KEY (tenant_id) REFERENCES identity_tenant(tenant_id)
);
CREATE INDEX work_revision_recent ON work_revision(tenant_id, updated_at DESC, case_id DESC);
CREATE TABLE work_operation (
    tenant_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    case_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, key_hash),
    FOREIGN KEY (tenant_id, case_id, revision) REFERENCES work_revision(tenant_id, case_id, revision)
);
CREATE TABLE work_report (
    tenant_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    report_id TEXT NOT NULL UNIQUE,
    requested_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, case_id, report_id),
    FOREIGN KEY (tenant_id, case_id, revision) REFERENCES work_revision(tenant_id, case_id, revision)
);
