-- Every saved draft and published policy is retained as an immutable revision.
CREATE TABLE review_policy_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    policy_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    status TEXT NOT NULL CHECK (status IN ('draft','published')),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK (length(sha256)=64),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND length(payload_json)<=65536),
    PRIMARY KEY(tenant_id, policy_id, revision)
);
CREATE INDEX review_policy_list ON review_policy_revision(tenant_id, status, policy_id, revision DESC);
CREATE TABLE review_policy_operation (
    tenant_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(tenant_id,key_hash),
    FOREIGN KEY(tenant_id,policy_id,revision)
      REFERENCES review_policy_revision(tenant_id,policy_id,revision)
);
CREATE TRIGGER review_policy_revision_no_update BEFORE UPDATE ON review_policy_revision
BEGIN SELECT RAISE(ABORT,'Policy revisions are immutable'); END;
CREATE TRIGGER review_policy_revision_no_delete BEFORE DELETE ON review_policy_revision
BEGIN SELECT RAISE(ABORT,'Policy revisions are immutable'); END;
CREATE TRIGGER review_policy_operation_no_update BEFORE UPDATE ON review_policy_operation
BEGIN SELECT RAISE(ABORT,'Policy operation receipts are immutable'); END;
CREATE TRIGGER review_policy_operation_no_delete BEFORE DELETE ON review_policy_operation
BEGIN SELECT RAISE(ABORT,'Policy operation receipts are immutable'); END;
