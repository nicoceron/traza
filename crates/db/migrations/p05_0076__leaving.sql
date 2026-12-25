-- A workspace that somebody asked to erase, and the day it goes. The row goes with it.
CREATE TABLE leaving (
 tenant_id TEXT PRIMARY KEY REFERENCES identity_tenant(tenant_id),
 asked_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
 asked_at TEXT NOT NULL,
 due_at TEXT NOT NULL,
 -- What opens the receipt. Whoever administers the workspace can copy its link again.
 token_hash TEXT NOT NULL UNIQUE CHECK(length(token_hash)=64),
 sealed_token TEXT NOT NULL,
 -- Since then nobody can enter, so nothing new is saved while it goes.
 closed_at TEXT
) WITHOUT ROWID;
-- What is left of a workspace that was erased. Nothing here says whose it was: the receipt is
-- sealed with a key that only its link has.
CREATE TABLE leaving_receipt (
 receipt_id TEXT PRIMARY KEY,
 token_hash TEXT NOT NULL UNIQUE CHECK(length(token_hash)=64),
 -- Recognizes the workspace if an old copy of the database brings it back.
 mark TEXT NOT NULL CHECK(length(mark)=64),
 erased_at TEXT NOT NULL,
 copies_until TEXT NOT NULL,
 records INTEGER NOT NULL,
 sha256 TEXT NOT NULL CHECK(length(sha256)=64),
 sealed TEXT NOT NULL
) WITHOUT ROWID;
-- Each person tries the service once. A mark of their account and of their mailbox is enough to
-- know it, and it says nothing of them once their workspace is erased.
DROP TABLE billing_trial;
CREATE TABLE billing_tried (
 mark TEXT PRIMARY KEY CHECK(length(mark)=64),
 started_at TEXT NOT NULL
) WITHOUT ROWID;
