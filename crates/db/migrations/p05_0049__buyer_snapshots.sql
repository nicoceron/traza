-- Answers to searches over public purchases, sealed when they were read. They hold public
-- records only, so every workspace may reuse them. A case keeps its own copy.

CREATE TABLE market_buyer_snapshot (
    snapshot_id TEXT PRIMARY KEY,
    scope_sha256 TEXT NOT NULL CHECK (length(scope_sha256) = 64),
    -- It came from made-up data and only answers while the installation shows that data.
    sample INTEGER NOT NULL CHECK (sample IN (0, 1)),
    stored_at TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
) WITHOUT ROWID;

CREATE INDEX market_buyer_snapshot_scope ON market_buyer_snapshot (scope_sha256, stored_at);
