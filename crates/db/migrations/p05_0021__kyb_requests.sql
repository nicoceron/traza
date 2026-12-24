-- database: app
-- package: P05
-- migration: p05_0021
-- depends-on: p05_0020
-- reversible: no (template, request and submission records are immutable)

-- Versioned templates, capability-link requests and attested submissions. The
-- capability secret is stored only as a SHA-256 verifier; portal sessions and
-- drafts are disposable and removed at submission, revocation or expiry.
CREATE TABLE kyb_template_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    template_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    status TEXT NOT NULL CHECK(status IN ('draft','published')),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=131072),
    PRIMARY KEY(tenant_id,template_id,revision)
);
CREATE INDEX kyb_template_list ON kyb_template_revision(tenant_id,status,template_id,revision DESC);
CREATE TABLE kyb_request_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    request_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    status TEXT NOT NULL CHECK(status IN ('issued','opened','submitted','revoked')),
    actor_id TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=131072),
    PRIMARY KEY(tenant_id,request_id,revision)
);
CREATE INDEX kyb_request_case ON kyb_request_revision(tenant_id,case_id,request_id,revision DESC);
CREATE TABLE kyb_request_state (
    tenant_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('issued','opened','submitted','revoked')),
    token_hash TEXT NOT NULL UNIQUE CHECK(length(token_hash)=64),
    expires_at TEXT NOT NULL,
    receipt_id TEXT,
    uploads INTEGER NOT NULL DEFAULT 0 CHECK(uploads BETWEEN 0 AND 25),
    reconciled_at TEXT,
    PRIMARY KEY(tenant_id,request_id),
    UNIQUE(tenant_id,case_id,task_id),
    FOREIGN KEY(tenant_id,request_id,revision) REFERENCES kyb_request_revision(tenant_id,request_id,revision)
);
CREATE INDEX kyb_request_state_expiry ON kyb_request_state(status,expires_at,request_id);
CREATE TABLE kyb_portal_session (
    token_hash TEXT PRIMARY KEY CHECK(length(token_hash)=64),
    tenant_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    closed_at TEXT,
    FOREIGN KEY(tenant_id,request_id) REFERENCES kyb_request_state(tenant_id,request_id)
);
CREATE INDEX kyb_portal_session_scope ON kyb_portal_session(tenant_id,request_id,expires_at);
CREATE TABLE kyb_submission_draft (
    tenant_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>=1),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=262144),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id,request_id),
    FOREIGN KEY(tenant_id,request_id) REFERENCES kyb_request_state(tenant_id,request_id)
);
CREATE TABLE kyb_submission (
    receipt_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    request_id TEXT NOT NULL,
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=262144),
    submitted_at TEXT NOT NULL,
    UNIQUE(tenant_id,request_id)
);
CREATE TRIGGER kyb_template_revision_no_update BEFORE UPDATE ON kyb_template_revision
BEGIN SELECT RAISE(ABORT,'Template revisions are immutable'); END;
CREATE TRIGGER kyb_template_revision_no_delete BEFORE DELETE ON kyb_template_revision
BEGIN SELECT RAISE(ABORT,'Template revisions are immutable'); END;
CREATE TRIGGER kyb_request_revision_no_update BEFORE UPDATE ON kyb_request_revision
BEGIN SELECT RAISE(ABORT,'Request revisions are immutable'); END;
CREATE TRIGGER kyb_request_revision_no_delete BEFORE DELETE ON kyb_request_revision
BEGIN SELECT RAISE(ABORT,'Request revisions are immutable'); END;
CREATE TRIGGER kyb_submission_no_update BEFORE UPDATE ON kyb_submission
BEGIN SELECT RAISE(ABORT,'Submission receipts are immutable'); END;
CREATE TRIGGER kyb_submission_no_delete BEFORE DELETE ON kyb_submission
BEGIN SELECT RAISE(ABORT,'Submission receipts are immutable'); END;

-- Grant the new request/template privileges to exact existing role assignments only.
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json,'$[#]','kyb:request')
WHERE EXISTS (SELECT 1 FROM json_each(roles_json) WHERE value IN ('analyst','reviewer','workspace_admin'))
AND NOT EXISTS (SELECT 1 FROM json_each(permissions_json) WHERE value='kyb:request');
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json,'$[#]','kyb:template')
WHERE EXISTS (SELECT 1 FROM json_each(roles_json) WHERE value='workspace_admin')
AND NOT EXISTS (SELECT 1 FROM json_each(permissions_json) WHERE value='kyb:template');
