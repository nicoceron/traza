-- Questions in SQL that somebody wants to ask again.
CREATE TABLE saved_query (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 query_id TEXT NOT NULL,
 title TEXT NOT NULL,
 sql TEXT NOT NULL,
 version INTEGER NOT NULL,
 created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL,
 PRIMARY KEY(tenant_id,query_id)
);
