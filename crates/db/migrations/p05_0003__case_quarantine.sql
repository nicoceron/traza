-- database: app
-- package: P05
-- migration: p05_0003
-- depends-on: p05_0002
-- reversible: no (restore appends an event; never erase the ledger)

CREATE TABLE cases_quarantine_event (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    action TEXT NOT NULL CHECK (action IN ('quarantine', 'restore')),
    case_version INTEGER NOT NULL CHECK (case_version >= 0),
    reason_code TEXT NOT NULL CHECK (length(reason_code) BETWEEN 1 AND 100),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    created_at TEXT NOT NULL,
    prior_event_id TEXT REFERENCES cases_quarantine_event(event_id),
    audit_event_id TEXT NOT NULL UNIQUE REFERENCES audit_audit_event(audit_event_id)
);
CREATE INDEX cases_quarantine_case_idx
    ON cases_quarantine_event(tenant_id, case_id, sequence DESC);

CREATE TRIGGER cases_quarantine_no_update BEFORE UPDATE ON cases_quarantine_event
BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY_CASE_QUARANTINE'); END;
CREATE TRIGGER cases_quarantine_no_delete BEFORE DELETE ON cases_quarantine_event
BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY_CASE_QUARANTINE'); END;

CREATE TRIGGER cases_quarantine_scope BEFORE INSERT ON cases_quarantine_event
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM cases_case c WHERE c.tenant_id = NEW.tenant_id
        AND c.case_id = NEW.case_id AND c.version = NEW.case_version
    ) THEN RAISE(ABORT, 'QUARANTINE_CASE_SCOPE_OR_VERSION') END;
    SELECT CASE WHEN NEW.prior_event_id IS NOT (
        SELECT event_id FROM cases_quarantine_event
        WHERE tenant_id = NEW.tenant_id AND case_id = NEW.case_id
        ORDER BY sequence DESC LIMIT 1
    ) THEN RAISE(ABORT, 'QUARANTINE_PRIOR_EVENT_MISMATCH') END;
    SELECT CASE WHEN NEW.action = COALESCE((
        SELECT action FROM cases_quarantine_event
        WHERE tenant_id = NEW.tenant_id AND case_id = NEW.case_id
        ORDER BY sequence DESC LIMIT 1
    ), 'restore') THEN RAISE(ABORT, 'QUARANTINE_TRANSITION_INVALID') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM audit_audit_event a WHERE a.audit_event_id = NEW.audit_event_id
        AND a.tenant_id = NEW.tenant_id AND a.principal_id = NEW.principal_id
        AND a.resource_type = 'case' AND a.resource_id = NEW.case_id
    ) THEN RAISE(ABORT, 'QUARANTINE_AUDIT_REQUIRED') END;
END;

CREATE VIEW cases_active_quarantine AS
SELECT q.* FROM cases_quarantine_event q
WHERE q.action = 'quarantine' AND NOT EXISTS (
    SELECT 1 FROM cases_quarantine_event newer
    WHERE newer.tenant_id = q.tenant_id AND newer.case_id = q.case_id
    AND newer.sequence > q.sequence
);
