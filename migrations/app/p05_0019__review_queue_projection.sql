-- database: app
-- package: P05
-- migration: p05_0019
-- depends-on: p05_0018
-- reversible: no
CREATE TABLE review_queue_projection (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    work_sha256 TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    review_state TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    decision_expires_on TEXT,
    candidate_findings INTEGER NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=262144),
    UNIQUE(tenant_id,case_id,revision),
    FOREIGN KEY(tenant_id,case_id,revision) REFERENCES work_revision(tenant_id,case_id,revision)
);
CREATE INDEX review_queue_latest ON review_queue_projection(tenant_id,case_id,revision DESC,sequence);
CREATE INDEX review_queue_owner ON review_queue_projection(tenant_id,owner_id,kind,review_state);
CREATE INDEX review_queue_snapshot ON review_queue_projection(tenant_id,sequence);
CREATE TABLE review_queue_evidence (
    sequence INTEGER NOT NULL REFERENCES review_queue_projection(sequence),
    check_id TEXT NOT NULL,
    missing INTEGER NOT NULL,
    observed_from TEXT,
    valid_until TEXT,
    PRIMARY KEY(sequence,check_id)
);
CREATE TABLE review_queue_task (
    sequence INTEGER NOT NULL REFERENCES review_queue_projection(sequence),
    task_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    due_date TEXT,
    PRIMARY KEY(sequence,task_id)
);
CREATE INDEX review_queue_task_owner ON review_queue_task(owner_id,sequence,due_date);
CREATE TABLE review_queue_acknowledgement (
    tenant_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    attention_sha256 TEXT NOT NULL,
    missing_required INTEGER NOT NULL,
    stale_required INTEGER NOT NULL,
    overdue_tasks INTEGER NOT NULL,
    decision_expired INTEGER NOT NULL,
    acknowledged_at TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    PRIMARY KEY(tenant_id,case_id,revision,principal_id,attention_sha256),
    FOREIGN KEY(tenant_id,case_id,revision) REFERENCES work_revision(tenant_id,case_id,revision)
);
CREATE TABLE review_queue_operation (
    tenant_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(tenant_id,key_hash)
);
CREATE TRIGGER review_queue_projection_no_update BEFORE UPDATE ON review_queue_projection
BEGIN SELECT RAISE(ABORT,'Review projection revisions are immutable'); END;
CREATE TRIGGER review_queue_projection_no_delete BEFORE DELETE ON review_queue_projection
BEGIN SELECT RAISE(ABORT,'Review projection revisions are immutable'); END;
CREATE TRIGGER review_queue_ack_no_update BEFORE UPDATE ON review_queue_acknowledgement
BEGIN SELECT RAISE(ABORT,'Review acknowledgements are immutable'); END;
CREATE TRIGGER review_queue_ack_no_delete BEFORE DELETE ON review_queue_acknowledgement
BEGIN SELECT RAISE(ABORT,'Review acknowledgements are immutable'); END;
CREATE TRIGGER review_queue_evidence_no_update BEFORE UPDATE ON review_queue_evidence
BEGIN SELECT RAISE(ABORT,'Review evidence windows are immutable'); END;
CREATE TRIGGER review_queue_evidence_no_delete BEFORE DELETE ON review_queue_evidence
BEGIN SELECT RAISE(ABORT,'Review evidence windows are immutable'); END;
CREATE TRIGGER review_queue_task_no_update BEFORE UPDATE ON review_queue_task
BEGIN SELECT RAISE(ABORT,'Review task projections are immutable'); END;
CREATE TRIGGER review_queue_task_no_delete BEFORE DELETE ON review_queue_task
BEGIN SELECT RAISE(ABORT,'Review task projections are immutable'); END;
CREATE TRIGGER review_queue_operation_no_update BEFORE UPDATE ON review_queue_operation
BEGIN SELECT RAISE(ABORT,'Review operation receipts are immutable'); END;
CREATE TRIGGER review_queue_operation_no_delete BEFORE DELETE ON review_queue_operation
BEGIN SELECT RAISE(ABORT,'Review operation receipts are immutable'); END;
