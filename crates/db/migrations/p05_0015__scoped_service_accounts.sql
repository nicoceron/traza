-- database: app
-- package: P05
-- migration: p05_0015
-- depends-on: p05_0014
-- reversible: no
CREATE TABLE identity_service_account (
    api_client_id TEXT PRIMARY KEY REFERENCES identity_api_client(api_client_id),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
    scopes_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX identity_service_account_tenant ON identity_service_account(tenant_id, api_client_id);
CREATE TABLE identity_service_account_operation (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_hash TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('create','revoke')),
    api_client_id TEXT NOT NULL REFERENCES identity_service_account(api_client_id),
    PRIMARY KEY(tenant_id,key_hash)
);
UPDATE identity_principal SET permissions_json=json_insert(permissions_json,'$[#]','service_account:manage')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value='workspace_admin')
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='service_account:manage');
UPDATE identity_principal SET permissions_json=json_insert(permissions_json,'$[#]','api_client:create')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value='workspace_admin')
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='api_client:create');
UPDATE identity_principal SET permissions_json=json_insert(permissions_json,'$[#]','api_client:revoke')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value='workspace_admin')
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='api_client:revoke');
