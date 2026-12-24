-- database: app
-- package: P05
-- migration: p05_0022
-- depends-on: p05_0021
-- reversible: no (declaration revisions are immutable)

-- Declared ownership is a private case record with its own review and
-- corroboration dimensions. It is never a public-register or RUB fact.
CREATE TABLE ownership_declaration_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    declaration_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    provenance TEXT NOT NULL CHECK(provenance IN ('counterparty_declaration','customer_record','official_record_reference')),
    review TEXT NOT NULL CHECK(review IN ('unreviewed','accepted','rejected','needs_information')),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=262144),
    PRIMARY KEY(tenant_id,declaration_id,revision)
);
CREATE INDEX ownership_declaration_case ON ownership_declaration_revision(tenant_id,case_id,declaration_id,revision DESC);
CREATE TRIGGER ownership_declaration_no_update BEFORE UPDATE ON ownership_declaration_revision
BEGIN SELECT RAISE(ABORT,'Ownership declarations are immutable'); END;
CREATE TRIGGER ownership_declaration_no_delete BEFORE DELETE ON ownership_declaration_revision
BEGIN SELECT RAISE(ABORT,'Ownership declarations are immutable'); END;
