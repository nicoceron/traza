-- database: app
-- package: P05
-- migration: p05_0027
-- depends-on: p05_0026
-- reversible: no

-- Operator decisions govern the shared public serving path, so they are
-- platform-scoped. The deciding operator and organization are retained for
-- attribution; no tenant-private record is read or changed by a decision.
CREATE TABLE source_capability_decision (
    capability_id TEXT NOT NULL CHECK(length(capability_id) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision>=1),
    action TEXT NOT NULL CHECK(action IN ('quarantine','withdraw','restore')),
    state TEXT NOT NULL CHECK(state IN ('active','quarantined','withdrawn')),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    actor_tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    decided_key TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384),
    PRIMARY KEY(capability_id,revision),
    CHECK((action='quarantine' AND state='quarantined') OR (action='withdraw' AND state='withdrawn')
          OR (action='restore' AND state='active'))
);
CREATE TRIGGER source_capability_decision_no_update BEFORE UPDATE ON source_capability_decision
BEGIN SELECT RAISE(ABORT,'Capability decisions are immutable'); END;
CREATE TRIGGER source_capability_decision_no_delete BEFORE DELETE ON source_capability_decision
BEGIN SELECT RAISE(ABORT,'Capability decisions are immutable'); END;

-- Versioned human review of one exact meaning contract (by content hash).
-- A current rejection blocks every capability that used the contract.
CREATE TABLE source_meaning_decision (
    mapping_id TEXT NOT NULL CHECK(length(mapping_id) BETWEEN 1 AND 300),
    revision INTEGER NOT NULL CHECK(revision>=1),
    decision TEXT NOT NULL CHECK(decision IN ('approve','reject')),
    contract_sha256 TEXT NOT NULL CHECK(length(contract_sha256)=64),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    actor_tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    decided_key TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384),
    PRIMARY KEY(mapping_id,revision)
);
CREATE INDEX source_meaning_decision_current ON source_meaning_decision(mapping_id,revision DESC);
CREATE TRIGGER source_meaning_decision_no_update BEFORE UPDATE ON source_meaning_decision
BEGIN SELECT RAISE(ABORT,'Meaning decisions are immutable'); END;
CREATE TRIGGER source_meaning_decision_no_delete BEFORE DELETE ON source_meaning_decision
BEGIN SELECT RAISE(ABORT,'Meaning decisions are immutable'); END;

-- Idempotency receipts are bound to the operator, organization and request digest.
CREATE TABLE source_operation_receipt (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('capability','meaning')),
    subject_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    PRIMARY KEY(tenant_id,key_hash)
);
CREATE TRIGGER source_operation_receipt_no_update BEFORE UPDATE ON source_operation_receipt
BEGIN SELECT RAISE(ABORT,'Source operation receipts are immutable'); END;
CREATE TRIGGER source_operation_receipt_no_delete BEFORE DELETE ON source_operation_receipt
BEGIN SELECT RAISE(ABORT,'Source operation receipts are immutable'); END;

-- Source stewards (never customer roles) operate capabilities and review meaning.
UPDATE identity_principal SET permissions_json=json_insert(permissions_json,'$[#]','source:operate')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value='data_steward')
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='source:operate');
UPDATE identity_principal SET permissions_json=json_insert(permissions_json,'$[#]','semantics:review')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value='data_steward')
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='semantics:review');
