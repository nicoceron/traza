-- Work that Traza does on its own is recorded under its own identity. Attempts and
-- reservations refer to an existing identity, so it needs a row. Nobody can sign in with it.

INSERT OR IGNORE INTO identity_principal
    (principal_id, principal_type, tenant_id, roles_json, permissions_json, active, created_at)
VALUES
    ('svc_traza', 'internal_service', NULL, '["internal_service"]', '[]', 1,
     strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
