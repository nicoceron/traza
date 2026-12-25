-- Letters that wait for the mail service, and what came of each one. What a letter says can open
-- a door, so it is sealed while it waits and erased as soon as it is over.
CREATE TABLE mail_letter (
 letter_id TEXT PRIMARY KEY,
 tenant_id TEXT REFERENCES identity_tenant(tenant_id),
 kind TEXT NOT NULL,
 recipient TEXT NOT NULL,
 -- What it is about. Nobody gets two letters about the same thing.
 about TEXT NOT NULL UNIQUE,
 sealed TEXT,
 state TEXT NOT NULL CHECK(state IN ('waiting','sent','failed')),
 attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt_at TEXT NOT NULL,
 lease_token TEXT,
 lease_until TEXT,
 trouble TEXT,
 expires_at TEXT NOT NULL,
 created_at TEXT NOT NULL,
 finished_at TEXT
);
CREATE INDEX mail_letter_waiting ON mail_letter(state,next_attempt_at);
CREATE INDEX mail_letter_recipient ON mail_letter(recipient,created_at);
-- Links to enter that travel by email. Whoever opens one proves that the mailbox is theirs.
CREATE TABLE identity_mailed_link (
 token_hash TEXT PRIMARY KEY CHECK(length(token_hash)=64),
 email TEXT NOT NULL,
 wish_json TEXT NOT NULL CHECK(json_valid(wish_json)),
 created_at TEXT NOT NULL,
 expires_at TEXT NOT NULL
) WITHOUT ROWID;
-- An invitation whose link only travelled by email also proves whose mailbox it is.
ALTER TABLE identity_invite ADD COLUMN mailed INTEGER NOT NULL DEFAULT 0 CHECK(mailed IN (0,1));
-- Somebody who comes with another account of the same mailbox already tried the service.
ALTER TABLE billing_trial ADD COLUMN mailbox TEXT;
CREATE INDEX billing_trial_mailbox ON billing_trial(mailbox);
-- What each person wants to receive and where. Somebody without a row has not got a letter yet,
-- and receives everything at the address they enter with.
CREATE TABLE mail_reader (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
 -- Only for people who enter without an address of their own. They confirmed it.
 address TEXT,
 news INTEGER NOT NULL DEFAULT 1 CHECK(news IN (0,1)),
 weekly INTEGER NOT NULL DEFAULT 1 CHECK(weekly IN (0,1)),
 account INTEGER NOT NULL DEFAULT 1 CHECK(account IN (0,1)),
 hour INTEGER NOT NULL DEFAULT 7 CHECK(hour BETWEEN 0 AND 23),
 -- It travels in the letters, and only serves to stop them.
 stop_token TEXT NOT NULL UNIQUE,
 -- An address that still has to be confirmed.
 asked TEXT,
 asked_hash TEXT,
 asked_until TEXT,
 updated_at TEXT NOT NULL,
 PRIMARY KEY(tenant_id,principal_id)
) WITHOUT ROWID;
