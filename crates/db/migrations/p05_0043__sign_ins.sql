-- A sign-in on its way through the provider. The browser holds the secret and this table only its
-- digest, so a copy of the database cannot finish anyone's sign-in. Rows are deleted when used.

CREATE TABLE identity_sign_in (
    flow_hash TEXT PRIMARY KEY CHECK (length(flow_hash) = 64),
    stage TEXT NOT NULL CHECK (stage IN ('started', 'verified')),
    body_json TEXT NOT NULL CHECK (json_valid(body_json)),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
) WITHOUT ROWID;
