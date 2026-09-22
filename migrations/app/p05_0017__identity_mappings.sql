-- Human assertions remain private and version-specific; source records are immutable.
CREATE TABLE identity_mapping_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    mapping_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    subject_case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    subject_identity TEXT NOT NULL,
    source_case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    source_identity TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('unresolved','accepted','rejected','disputed')),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=262144),
    PRIMARY KEY(tenant_id,mapping_id,revision)
);
CREATE INDEX identity_mapping_subject ON identity_mapping_revision(tenant_id,subject_case_id,mapping_id,revision DESC);
CREATE INDEX identity_mapping_source ON identity_mapping_revision(tenant_id,source_identity,mapping_id,revision DESC);
CREATE TABLE identity_mapping_operation (
    tenant_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL,
    mapping_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(tenant_id,key_hash),
    FOREIGN KEY(tenant_id,mapping_id,revision) REFERENCES identity_mapping_revision(tenant_id,mapping_id,revision)
);
CREATE TRIGGER identity_mapping_revision_no_update BEFORE UPDATE ON identity_mapping_revision
BEGIN SELECT RAISE(ABORT,'Identity mapping revisions are immutable'); END;
CREATE TRIGGER identity_mapping_revision_no_delete BEFORE DELETE ON identity_mapping_revision
BEGIN SELECT RAISE(ABORT,'Identity mapping revisions are immutable'); END;
CREATE TRIGGER identity_mapping_operation_no_update BEFORE UPDATE ON identity_mapping_operation
BEGIN SELECT RAISE(ABORT,'Identity mapping receipts are immutable'); END;
CREATE TRIGGER identity_mapping_operation_no_delete BEFORE DELETE ON identity_mapping_operation
BEGIN SELECT RAISE(ABORT,'Identity mapping receipts are immutable'); END;

-- Grant only the two explicit review roles; never reactivate an inactive principal.
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json, '$[#]', 'identity:review')
WHERE EXISTS (
    SELECT 1 FROM json_each(roles_json) WHERE value IN ('reviewer','workspace_admin')
)
AND NOT EXISTS (SELECT 1 FROM json_each(permissions_json) WHERE value='identity:review');
