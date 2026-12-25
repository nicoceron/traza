-- The name people gave their workspace. Workspaces created earlier have none and show a neutral one.

CREATE TABLE identity_workspace (
    tenant_id TEXT PRIMARY KEY REFERENCES identity_tenant(tenant_id),
    display_name TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 120),
    updated_at TEXT NOT NULL
) WITHOUT ROWID;
