-- The exact publication of a contract a person was shown, kept until they save their review.
-- Reading the source again would give another answer, and the review must hold what they saw.

CREATE TABLE work_contract_proof (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    principal_id TEXT NOT NULL,
    proof_id TEXT NOT NULL CHECK (length(proof_id) = 67),
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK (length(payload_json) <= 262144),
    PRIMARY KEY (tenant_id, principal_id, proof_id)
) WITHOUT ROWID;

CREATE INDEX work_contract_proof_age ON work_contract_proof (created_at);
