-- Programs that somebody connects to their account, such as an AI assistant.
CREATE TABLE oauth_client (
 client_id TEXT PRIMARY KEY,
 name TEXT NOT NULL,
 -- The site that the program says is its own.
 site TEXT,
 redirects_json TEXT NOT NULL CHECK(json_valid(redirects_json)),
 -- Only for a program that can keep a secret.
 secret_hash TEXT CHECK(length(secret_hash)=64),
 created_at TEXT NOT NULL,
 -- The description of a program whose identifier is an address is read there again after this.
 fresh_until TEXT,
 used_at TEXT NOT NULL
) WITHOUT ROWID;
-- What a program asked for and nobody has answered.
CREATE TABLE oauth_request (
 request_hash TEXT PRIMARY KEY CHECK(length(request_hash)=64),
 client_id TEXT NOT NULL REFERENCES oauth_client(client_id),
 asked_json TEXT NOT NULL CHECK(json_valid(asked_json)),
 expires_at TEXT NOT NULL
) WITHOUT ROWID;
-- A program that acts for one person in one workspace, until somebody disconnects it.
CREATE TABLE connection (
 connection_id TEXT PRIMARY KEY,
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
 -- Without one, it is a key that the person made for a program of their own.
 client_id TEXT REFERENCES oauth_client(client_id),
 name TEXT NOT NULL,
 writes INTEGER NOT NULL CHECK(writes IN (0,1)),
 created_at TEXT NOT NULL,
 used_at TEXT,
 ended_at TEXT
) WITHOUT ROWID;
CREATE INDEX connection_person ON connection(tenant_id,principal_id);
CREATE INDEX connection_client ON connection(client_id);
-- What a program changes for its first tokens. It works once.
CREATE TABLE connection_code (
 code_hash TEXT PRIMARY KEY CHECK(length(code_hash)=64),
 connection_id TEXT NOT NULL REFERENCES connection(connection_id),
 challenge TEXT NOT NULL,
 redirect TEXT NOT NULL,
 expires_at TEXT NOT NULL,
 used_at TEXT
) WITHOUT ROWID;
CREATE INDEX connection_code_connection ON connection_code(connection_id);
CREATE TABLE connection_token (
 token_hash TEXT PRIMARY KEY CHECK(length(token_hash)=64),
 connection_id TEXT NOT NULL REFERENCES connection(connection_id),
 kind TEXT NOT NULL CHECK(kind IN ('access','refresh','key')),
 created_at TEXT NOT NULL,
 expires_at TEXT NOT NULL,
 -- When another one took its place.
 used_at TEXT
) WITHOUT ROWID;
CREATE INDEX connection_token_connection ON connection_token(connection_id);
-- What programs asked, with a key or for a person. It stays ninety days.
CREATE TABLE program_use (
 use_id INTEGER PRIMARY KEY,
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
 connection_id TEXT,
 program TEXT NOT NULL,
 action TEXT NOT NULL,
 status INTEGER NOT NULL,
 at TEXT NOT NULL
);
CREATE INDEX program_use_when ON program_use(tenant_id,at);
CREATE INDEX program_use_connection ON program_use(connection_id,at);
CREATE INDEX program_use_principal ON program_use(principal_id,at);
-- The program that somebody was using when they wrote something. Histories find it by the instant.
CREATE TABLE written_through (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 at TEXT NOT NULL,
 principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
 program TEXT NOT NULL,
 PRIMARY KEY(tenant_id,at,principal_id)
) WITHOUT ROWID;
-- What a renewed key was before. It goes on working for some days, so nothing stops meanwhile.
CREATE TABLE identity_api_client_earlier (
 api_client_id TEXT PRIMARY KEY REFERENCES identity_api_client(api_client_id),
 token_verifier TEXT NOT NULL,
 until TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE identity_service_account_operation_next (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 key_hash TEXT NOT NULL,
 principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
 request_hash TEXT NOT NULL,
 action TEXT NOT NULL CHECK(action IN ('create','renew','revoke')),
 api_client_id TEXT NOT NULL REFERENCES identity_service_account(api_client_id),
 PRIMARY KEY(tenant_id,key_hash)
);
INSERT INTO identity_service_account_operation_next SELECT * FROM identity_service_account_operation;
DROP TABLE identity_service_account_operation;
ALTER TABLE identity_service_account_operation_next RENAME TO identity_service_account_operation;
