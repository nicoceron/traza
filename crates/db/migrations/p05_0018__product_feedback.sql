-- Feedback is a private assertion, separate from accepted mappings and source data.
CREATE TABLE product_feedback_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    feedback_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    case_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('open','in_review','resolved','declined')),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384),
    PRIMARY KEY(tenant_id,feedback_id,revision)
);
CREATE INDEX product_feedback_case ON product_feedback_revision(tenant_id,case_id,feedback_id,revision DESC);
CREATE TABLE product_feedback_operation (
    tenant_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('submit','triage')),
    feedback_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(tenant_id,key_hash),
    FOREIGN KEY(tenant_id,feedback_id,revision) REFERENCES product_feedback_revision(tenant_id,feedback_id,revision)
);
CREATE TRIGGER product_feedback_revision_no_update BEFORE UPDATE ON product_feedback_revision
BEGIN SELECT RAISE(ABORT,'Feedback revisions are immutable'); END;
CREATE TRIGGER product_feedback_revision_no_delete BEFORE DELETE ON product_feedback_revision
BEGIN SELECT RAISE(ABORT,'Feedback revisions are immutable'); END;
CREATE TRIGGER product_feedback_operation_no_update BEFORE UPDATE ON product_feedback_operation
BEGIN SELECT RAISE(ABORT,'Feedback receipts are immutable'); END;
CREATE TRIGGER product_feedback_operation_no_delete BEFORE DELETE ON product_feedback_operation
BEGIN SELECT RAISE(ABORT,'Feedback receipts are immutable'); END;
