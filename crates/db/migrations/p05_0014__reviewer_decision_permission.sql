-- database: app
-- package: P05
-- migration: p05_0014
-- depends-on: p05_0013
-- reversible: no

-- Existing reviewer memberships predate the case:review action introduced by
-- durable workflows. Align that exact role without reactivating any identity.
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json, '$[#]', 'case:review')
WHERE EXISTS (SELECT 1 FROM json_each(roles_json) WHERE value='reviewer')
AND NOT EXISTS (SELECT 1 FROM json_each(permissions_json) WHERE value='case:review');
