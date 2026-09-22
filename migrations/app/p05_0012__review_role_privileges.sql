-- database: app
-- package: P05
-- migration: p05_0012
-- depends-on: p05_0011
-- reversible: no

-- Add only the newly defined privileges to existing exact role assignments.
-- Active flags, revocation, custom grants and all unrelated roles remain unchanged.
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json, '$[#]', 'case:lifecycle')
WHERE EXISTS (SELECT 1 FROM json_each(roles_json) WHERE value IN ('workspace_admin','reviewer'))
AND NOT EXISTS (SELECT 1 FROM json_each(permissions_json) WHERE value='case:lifecycle');
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json, '$[#]', 'report:share')
WHERE EXISTS (SELECT 1 FROM json_each(roles_json) WHERE value IN ('workspace_admin','reviewer'))
AND NOT EXISTS (SELECT 1 FROM json_each(permissions_json) WHERE value='report:share');
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json, '$[#]', 'policy:manage')
WHERE EXISTS (SELECT 1 FROM json_each(roles_json) WHERE value='workspace_admin')
AND NOT EXISTS (SELECT 1 FROM json_each(permissions_json) WHERE value='policy:manage');
