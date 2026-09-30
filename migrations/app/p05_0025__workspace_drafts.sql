-- database: app
-- package: P05
-- migration: p05_0025
-- depends-on: p05_0019
-- reversible: no

-- Recoverable drafts are disposable private scratch: one current row per tenant,
-- actor and exact target, overwritten under an optimistic version and physically
-- deleted on explicit discard or expiry. Receipts retain only hashes, never text.
CREATE TABLE workspace_draft (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    draft_id TEXT NOT NULL CHECK(length(draft_id)=46 AND draft_id LIKE 'draft-%'),
    target_kind TEXT NOT NULL CHECK(target_kind IN ('new_case','case_revision')),
    form TEXT NOT NULL CHECK(form IN ('workflow','case_note')),
    case_id TEXT,
    base_revision INTEGER CHECK(base_revision IS NULL OR base_revision>=1),
    version INTEGER NOT NULL CHECK(version>=1),
    payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256)=64),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=131072),
    PRIMARY KEY(tenant_id,principal_id,draft_id),
    CHECK((target_kind='case_revision')=(case_id IS NOT NULL AND base_revision IS NOT NULL))
);
CREATE INDEX workspace_draft_recent ON workspace_draft(tenant_id,principal_id,updated_at DESC,draft_id);
CREATE INDEX workspace_draft_expiry ON workspace_draft(expires_at,tenant_id);
CREATE TABLE workspace_draft_operation (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    action TEXT NOT NULL CHECK(action IN ('save','discard')),
    draft_id TEXT NOT NULL,
    receipt_json TEXT NOT NULL CHECK(json_valid(receipt_json) AND length(receipt_json)<=4096),
    PRIMARY KEY(tenant_id,key_hash)
);
CREATE TRIGGER workspace_draft_operation_no_update BEFORE UPDATE ON workspace_draft_operation
BEGIN SELECT RAISE(ABORT,'Draft receipts are immutable'); END;
CREATE TRIGGER workspace_draft_operation_no_delete BEFORE DELETE ON workspace_draft_operation
BEGIN SELECT RAISE(ABORT,'Draft receipts are immutable'); END;
