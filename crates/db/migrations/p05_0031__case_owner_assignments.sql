-- Immutable finite owner-assignment receipts. Existing workflow revisions own content.
CREATE TABLE case_owner_assignment (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    operation_key_sha256 TEXT NOT NULL CHECK(length(operation_key_sha256)=64),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    target_owner TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    preview_sha256 TEXT NOT NULL CHECK(length(preview_sha256)=64),
    payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id,operation_key_sha256)
);
CREATE TRIGGER case_owner_assignment_no_update BEFORE UPDATE ON case_owner_assignment
BEGIN SELECT RAISE(ABORT,'Case owner assignment receipt is immutable'); END;
CREATE TRIGGER case_owner_assignment_no_delete BEFORE DELETE ON case_owner_assignment
BEGIN SELECT RAISE(ABORT,'Case owner assignment receipt is immutable'); END;
