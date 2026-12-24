-- database: app
-- package: P05
-- migration: p05_0001
-- depends-on: none
-- reversible: no

CREATE TABLE identity_tenant (
    tenant_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL
);

CREATE TABLE identity_role (
    role_code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tenant_scoped INTEGER NOT NULL CHECK (tenant_scoped IN (0, 1))
);

CREATE TABLE identity_permission (
    permission_code TEXT PRIMARY KEY,
    description TEXT NOT NULL
);

CREATE TABLE identity_role_permission (
    role_code TEXT NOT NULL REFERENCES identity_role(role_code),
    permission_code TEXT NOT NULL REFERENCES identity_permission(permission_code),
    PRIMARY KEY(role_code, permission_code)
);

CREATE TABLE identity_principal (
    principal_id TEXT PRIMARY KEY,
    principal_type TEXT NOT NULL,
    tenant_id TEXT REFERENCES identity_tenant(tenant_id),
    roles_json TEXT NOT NULL,
    permissions_json TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL
);
CREATE INDEX identity_principal_tenant_idx ON identity_principal(tenant_id, active);

CREATE TABLE identity_api_client (
    api_client_id TEXT PRIMARY KEY REFERENCES identity_principal(principal_id),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    display_name TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    token_verifier TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    expires_at TEXT,
    revoked_at TEXT,
    payload_json TEXT NOT NULL
);

CREATE TABLE cases_case (
    case_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    classification TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 0),
    updated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX cases_case_tenant_updated_idx
    ON cases_case(tenant_id, updated_at DESC, case_id DESC);

CREATE TABLE cases_case_subject (
    case_subject_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    subject_type TEXT NOT NULL,
    subject_id TEXT,
    label TEXT NOT NULL,
    added_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX cases_subject_case_idx ON cases_case_subject(tenant_id, case_id, added_at);

CREATE TABLE cases_case_note (
    note_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    author_id TEXT NOT NULL,
    supersedes_note_id TEXT REFERENCES cases_case_note(note_id),
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX cases_note_case_idx ON cases_case_note(tenant_id, case_id, created_at DESC);
CREATE TRIGGER cases_note_no_update BEFORE UPDATE ON cases_case_note
BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY_CASE_NOTE'); END;
CREATE TRIGGER cases_note_no_delete BEFORE DELETE ON cases_case_note
BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY_CASE_NOTE'); END;

CREATE TABLE reports_report_request (
    report_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    requested_by TEXT NOT NULL,
    idempotency_key_hash TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 0),
    updated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE(tenant_id, idempotency_key_hash)
);
CREATE INDEX reports_pending_idx ON reports_report_request(status, updated_at, report_id);

CREATE TABLE agent_agent_run (
    agent_run_id TEXT PRIMARY KEY,
    tenant_scope TEXT NOT NULL,
    tenant_id TEXT REFERENCES identity_tenant(tenant_id),
    principal_id TEXT NOT NULL,
    idempotency_key_hash TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE(tenant_scope, principal_id, idempotency_key_hash)
);
CREATE INDEX agent_run_tenant_updated_idx
    ON agent_agent_run(tenant_scope, updated_at DESC, agent_run_id DESC);

CREATE TABLE agent_tool_call (
    tool_call_id TEXT PRIMARY KEY,
    agent_run_id TEXT NOT NULL REFERENCES agent_agent_run(agent_run_id),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    payload_json TEXT NOT NULL,
    UNIQUE(agent_run_id, ordinal)
);

CREATE TABLE audit_audit_event (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_event_id TEXT NOT NULL UNIQUE,
    tenant_scope TEXT NOT NULL,
    tenant_id TEXT,
    principal_id TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    prior_event_hash TEXT,
    event_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX audit_tenant_sequence_idx ON audit_audit_event(tenant_scope, sequence);
CREATE INDEX audit_object_idx
    ON audit_audit_event(tenant_scope, resource_type, resource_id, sequence DESC);
CREATE TRIGGER audit_event_no_update BEFORE UPDATE ON audit_audit_event
BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY_AUDIT_EVENT'); END;
CREATE TRIGGER audit_event_no_delete BEFORE DELETE ON audit_audit_event
BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY_AUDIT_EVENT'); END;
