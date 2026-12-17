-- Membership and checkout belong to the verified, immutable owner of this workspace.
CREATE TABLE billing_workspace (
    tenant_id TEXT PRIMARY KEY REFERENCES identity_tenant(tenant_id),
    owner_id TEXT NOT NULL UNIQUE REFERENCES identity_membership(principal_id),
    external_id TEXT NOT NULL UNIQUE,
    checkout_id TEXT,
    attempt_at TEXT,
    created_at TEXT NOT NULL
);
