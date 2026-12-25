-- Links that let one person in once, for installations without a sign-in provider, and the
-- sessions they open. People who came by link have no membership, so their sessions refer to the
-- person directly.

CREATE TABLE identity_entry_link (
    token_hash TEXT PRIMARY KEY CHECK (length(token_hash) = 64),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    revoked_at TEXT
) WITHOUT ROWID;

CREATE INDEX identity_entry_link_person ON identity_entry_link(principal_id);

CREATE TABLE identity_entry_session (
    token_hash TEXT PRIMARY KEY CHECK (length(token_hash) = 64),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    csrf_token TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
) WITHOUT ROWID;

CREATE INDEX identity_entry_session_person ON identity_entry_session(principal_id, created_at);
