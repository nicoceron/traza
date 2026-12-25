-- Files that support the checks a person does for a review policy. Someone proposes a file of the
-- case and another person accepts it. Each answer is a new version; none is ever rewritten.

CREATE TABLE document_proof_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    proof_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    check_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('proposed', 'accepted', 'rejected', 'withdrawn')),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND length(payload_json) <= 32768),
    PRIMARY KEY (tenant_id, proof_id, revision)
) WITHOUT ROWID;

CREATE INDEX document_proof_case ON document_proof_revision (tenant_id, case_id, proof_id, revision);

CREATE TRIGGER document_proof_no_update BEFORE UPDATE ON document_proof_revision
BEGIN SELECT RAISE(ABORT, 'Document proofs are immutable'); END;
CREATE TRIGGER document_proof_no_delete BEFORE DELETE ON document_proof_revision
BEGIN SELECT RAISE(ABORT, 'Document proofs are immutable'); END;
