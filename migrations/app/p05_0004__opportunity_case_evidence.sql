-- database: app
-- package: P05
-- migration: p05_0004
-- depends-on: p05_0003
-- reversible: no (opportunity evidence and operation receipts are immutable)

CREATE TABLE cases_opportunity_evidence (
    case_id TEXT PRIMARY KEY REFERENCES cases_case(case_id),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    operation_key_hash TEXT NOT NULL,
    request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
    operation_sha256 TEXT NOT NULL CHECK (length(operation_sha256) = 64),
    evidence_sha256 TEXT NOT NULL CHECK (length(evidence_sha256) = 64),
    envelope_sha256 TEXT NOT NULL CHECK (length(envelope_sha256) = 64),
    case_version INTEGER NOT NULL CHECK (case_version >= 1),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    purpose_code TEXT NOT NULL CHECK (purpose_code = 'public_procurement_research'),
    saved_at TEXT NOT NULL,
    note_id TEXT NOT NULL UNIQUE REFERENCES cases_case_note(note_id),
    audit_event_id TEXT NOT NULL UNIQUE REFERENCES audit_audit_event(audit_event_id),
    bindings_json TEXT NOT NULL CHECK (
        length(CAST(bindings_json AS BLOB)) <= 16384 AND json_valid(bindings_json)
        AND json_array_length(bindings_json, '$.subjects') BETWEEN 1 AND 10
    ),
    payload_json TEXT NOT NULL CHECK (
        length(CAST(payload_json AS BLOB)) <= 1048576 AND json_valid(payload_json)
    ),
    UNIQUE (tenant_id, operation_key_hash)
);

CREATE TRIGGER cases_opportunity_no_update BEFORE UPDATE ON cases_opportunity_evidence
BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY_OPPORTUNITY_EVIDENCE'); END;
CREATE TRIGGER cases_opportunity_no_delete BEFORE DELETE ON cases_opportunity_evidence
BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY_OPPORTUNITY_EVIDENCE'); END;
CREATE TRIGGER cases_opportunity_scope BEFORE INSERT ON cases_opportunity_evidence
BEGIN
    -- Also reject INSERT OR REPLACE, independently of recursive_triggers.
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM cases_opportunity_evidence e WHERE e.case_id = NEW.case_id
        OR (e.tenant_id = NEW.tenant_id AND e.operation_key_hash = NEW.operation_key_hash)
        OR e.note_id = NEW.note_id OR e.audit_event_id = NEW.audit_event_id
    ) THEN RAISE(ABORT, 'APPEND_ONLY_OPPORTUNITY_EVIDENCE') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM cases_case c WHERE c.case_id = NEW.case_id
        AND c.tenant_id = NEW.tenant_id AND c.version = NEW.case_version
    ) OR EXISTS (
        SELECT 1 FROM cases_active_quarantine q
        WHERE q.tenant_id = NEW.tenant_id AND q.case_id = NEW.case_id
    ) THEN RAISE(ABORT, 'OPPORTUNITY_CASE_SCOPE_OR_VERSION') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM cases_case_note n WHERE n.note_id = NEW.note_id
        AND n.tenant_id = NEW.tenant_id AND n.case_id = NEW.case_id
        AND n.author_id = NEW.principal_id
    ) THEN RAISE(ABORT, 'OPPORTUNITY_NOTE_REQUIRED') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_each(NEW.bindings_json, '$.subjects') b WHERE NOT EXISTS (
            SELECT 1 FROM cases_case_subject s
            WHERE s.case_subject_id = json_extract(b.value, '$.id')
            AND s.tenant_id = NEW.tenant_id AND s.case_id = NEW.case_id
            AND s.subject_type = 'free_text'
        )
    ) THEN RAISE(ABORT, 'OPPORTUNITY_SUBJECT_REQUIRED') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM audit_audit_event a WHERE a.audit_event_id = NEW.audit_event_id
        AND a.tenant_id = NEW.tenant_id AND a.principal_id = NEW.principal_id
        AND a.resource_type = 'case' AND a.resource_id = NEW.case_id
    ) THEN RAISE(ABORT, 'OPPORTUNITY_AUDIT_REQUIRED') END;
END;

CREATE TRIGGER cases_opportunity_subject_no_update BEFORE UPDATE ON cases_case_subject
WHEN EXISTS (
    SELECT 1 FROM cases_opportunity_evidence e, json_each(e.bindings_json, '$.subjects') b
    WHERE json_extract(b.value, '$.id') IN (OLD.case_subject_id, NEW.case_subject_id)
)
BEGIN SELECT RAISE(ABORT, 'IMMUTABLE_OPPORTUNITY_SUBJECT'); END;
CREATE TRIGGER cases_opportunity_subject_no_delete BEFORE DELETE ON cases_case_subject
WHEN EXISTS (
    SELECT 1 FROM cases_opportunity_evidence e, json_each(e.bindings_json, '$.subjects') b
    WHERE json_extract(b.value, '$.id') = OLD.case_subject_id
)
BEGIN SELECT RAISE(ABORT, 'IMMUTABLE_OPPORTUNITY_SUBJECT'); END;
CREATE TRIGGER cases_opportunity_subject_no_replace BEFORE INSERT ON cases_case_subject
WHEN EXISTS (
    SELECT 1 FROM cases_opportunity_evidence e, json_each(e.bindings_json, '$.subjects') b
    WHERE json_extract(b.value, '$.id') = NEW.case_subject_id
)
BEGIN SELECT RAISE(ABORT, 'IMMUTABLE_OPPORTUNITY_SUBJECT'); END;
CREATE TRIGGER cases_opportunity_note_no_replace BEFORE INSERT ON cases_case_note
WHEN EXISTS (SELECT 1 FROM cases_opportunity_evidence WHERE note_id = NEW.note_id)
BEGIN SELECT RAISE(ABORT, 'IMMUTABLE_OPPORTUNITY_NOTE'); END;
CREATE TRIGGER cases_opportunity_audit_no_replace BEFORE INSERT ON audit_audit_event
WHEN EXISTS (
    SELECT 1 FROM cases_opportunity_evidence e JOIN audit_audit_event a
    ON a.audit_event_id = e.audit_event_id
    WHERE a.audit_event_id = NEW.audit_event_id OR a.sequence = NEW.sequence
)
BEGIN SELECT RAISE(ABORT, 'IMMUTABLE_OPPORTUNITY_AUDIT'); END;
