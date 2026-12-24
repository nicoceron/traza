-- database: app
-- package: P05
-- migration: p05_0020
-- depends-on: p05_0019
-- reversible: no (document revisions, extraction revisions and command receipts are immutable)

-- Uploaded bytes live in P03 under tenant-scoped keys. SQLite keeps hash-bound
-- revisions, a mutable processing projection, in-flight upload reservations and
-- private text that the deletion workflow can remove while receipts remain.
CREATE TABLE document_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    request_id TEXT,
    quarantine TEXT NOT NULL CHECK(quarantine IN ('received','scanning','clean','infected','scan_unavailable','deletion_pending','deleted')),
    extraction TEXT NOT NULL CHECK(extraction IN ('not_started','queued','running','completed','no_text_layer','failed','not_applicable','withdrawn')),
    actor_id TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=32768),
    PRIMARY KEY(tenant_id,document_id,revision)
);
CREATE INDEX document_revision_case ON document_revision(tenant_id,case_id,document_id,revision DESC);
CREATE TABLE document_state (
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    request_id TEXT,
    revision INTEGER NOT NULL,
    quarantine TEXT NOT NULL,
    work_step TEXT CHECK(work_step IS NULL OR work_step IN ('scan','extract','purge')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 20),
    next_attempt_at TEXT,
    lease_token TEXT,
    lease_until TEXT,
    PRIMARY KEY(tenant_id,document_id),
    FOREIGN KEY(tenant_id,document_id,revision) REFERENCES document_revision(tenant_id,document_id,revision)
);
CREATE INDEX document_state_due ON document_state(work_step,document_id) WHERE work_step IS NOT NULL;
CREATE INDEX document_state_case ON document_state(tenant_id,case_id,document_id);
CREATE INDEX document_state_request ON document_state(tenant_id,request_id,document_id) WHERE request_id IS NOT NULL;
CREATE TABLE document_upload (
    upload_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    document_id TEXT NOT NULL,
    object_json TEXT NOT NULL CHECK(json_valid(object_json) AND length(object_json)<=4096),
    media_type TEXT NOT NULL,
    created_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 20),
    lease_token TEXT,
    lease_until TEXT
);
CREATE INDEX document_upload_created ON document_upload(created_at,upload_id);
CREATE TABLE document_content (
    tenant_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('name','page','quote','value')),
    item_key TEXT NOT NULL,
    text TEXT NOT NULL CHECK(length(text)<=20000),
    text_sha256 TEXT NOT NULL CHECK(length(text_sha256)=64),
    PRIMARY KEY(tenant_id,document_id,kind,item_key)
);
CREATE TABLE document_extraction_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    extraction_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    document_id TEXT NOT NULL,
    review TEXT NOT NULL CHECK(review IN ('unreviewed','accepted','rejected','needs_information')),
    corroboration TEXT NOT NULL CHECK(corroboration IN ('not_corroborated','corroborated','contradicted')),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=32768),
    PRIMARY KEY(tenant_id,extraction_id,revision)
);
CREATE INDEX document_extraction_document ON document_extraction_revision(tenant_id,document_id,extraction_id,revision DESC);
CREATE INDEX document_extraction_case ON document_extraction_revision(tenant_id,case_id,extraction_id,revision DESC);
CREATE TABLE document_operation (
    tenant_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL CHECK(resource_type IN ('document','extraction','kyb_template','kyb_request','ownership')),
    resource_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    PRIMARY KEY(tenant_id,key_hash)
);
CREATE TRIGGER document_revision_no_update BEFORE UPDATE ON document_revision
BEGIN SELECT RAISE(ABORT,'Document revisions are immutable'); END;
CREATE TRIGGER document_revision_no_delete BEFORE DELETE ON document_revision
BEGIN SELECT RAISE(ABORT,'Document revisions are immutable'); END;
CREATE TRIGGER document_extraction_no_update BEFORE UPDATE ON document_extraction_revision
BEGIN SELECT RAISE(ABORT,'Extraction revisions are immutable'); END;
CREATE TRIGGER document_extraction_no_delete BEFORE DELETE ON document_extraction_revision
BEGIN SELECT RAISE(ABORT,'Extraction revisions are immutable'); END;
CREATE TRIGGER document_operation_no_update BEFORE UPDATE ON document_operation
BEGIN SELECT RAISE(ABORT,'Document receipts are immutable'); END;
CREATE TRIGGER document_operation_no_delete BEFORE DELETE ON document_operation
BEGIN SELECT RAISE(ABORT,'Document receipts are immutable'); END;
