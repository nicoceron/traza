-- What people ask Traza to do better and what was decided about it. Each decision adds a row.

CREATE TABLE suggestion_revision (
    suggestion_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant (tenant_id),
    status TEXT NOT NULL CHECK (status IN ('open', 'in_review', 'resolved', 'declined')),
    submitted_by TEXT NOT NULL REFERENCES identity_principal (principal_id),
    actor_id TEXT NOT NULL REFERENCES identity_principal (principal_id),
    updated_key TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND length(payload_json) <= 16384),
    PRIMARY KEY (suggestion_id, revision)
);
CREATE INDEX suggestion_submitter
    ON suggestion_revision (tenant_id, submitted_by, updated_key DESC);
CREATE TRIGGER suggestion_revision_no_update BEFORE UPDATE ON suggestion_revision
BEGIN SELECT RAISE(ABORT, 'Suggestion revisions are immutable'); END;
CREATE TRIGGER suggestion_revision_no_delete BEFORE DELETE ON suggestion_revision
BEGIN SELECT RAISE(ABORT, 'Suggestion revisions are immutable'); END;

-- Whoever answers everybody opens a request without knowing its workspace.
CREATE INDEX support_request_id ON support_request_revision (request_id);

-- The last answer that the person who asked has read, about a request or about a suggestion.
CREATE TABLE support_seen (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant (tenant_id),
    subject_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    PRIMARY KEY (tenant_id, subject_id)
) WITHOUT ROWID;
