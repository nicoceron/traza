-- Customer identities are scoped to an explicit workspace membership. Provider
-- claims cannot confer tenant selection, roles or permissions.
CREATE TABLE identity_membership (
    principal_id TEXT PRIMARY KEY REFERENCES identity_principal(principal_id),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    email TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('workspace_admin','analyst','reviewer','viewer')),
    version INTEGER NOT NULL CHECK (version >= 1),
    joined_at TEXT NOT NULL,
    UNIQUE(tenant_id, issuer, subject)
);
CREATE INDEX identity_membership_subject ON identity_membership(issuer, subject);

CREATE TABLE identity_invite (
    invite_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    principal_id TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('workspace_admin','analyst','reviewer','viewer')),
    token_hash TEXT NOT NULL UNIQUE,
    created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    accepted_at TEXT,
    revoked_at TEXT
);
CREATE INDEX identity_invite_tenant ON identity_invite(tenant_id, created_at DESC);

CREATE TABLE identity_customer_session (
    token_hash TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL REFERENCES identity_membership(principal_id),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    csrf_token TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX identity_customer_session_principal
    ON identity_customer_session(principal_id, expires_at);
