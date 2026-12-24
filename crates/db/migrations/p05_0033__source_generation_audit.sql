-- database: app
-- package: P05
-- migration: p05_0033
-- depends-on: p05_0032
-- reversible: no

-- A recoverable projection of P04's authoritative, atomically committed receipt.
CREATE TABLE source_generation_audit (
    catalog_receipt_sha256 TEXT PRIMARY KEY CHECK(length(catalog_receipt_sha256)=64),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    audit_event_id TEXT NOT NULL UNIQUE REFERENCES audit_audit_event(audit_event_id),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384)
);
CREATE TRIGGER source_generation_audit_no_update BEFORE UPDATE ON source_generation_audit
BEGIN SELECT RAISE(ABORT,'Source generation audit projection is immutable'); END;
CREATE TRIGGER source_generation_audit_no_delete BEFORE DELETE ON source_generation_audit
BEGIN SELECT RAISE(ABORT,'Source generation audit projection is immutable'); END;
