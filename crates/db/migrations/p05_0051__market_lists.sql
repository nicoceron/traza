-- The copy of each official list kept in this installation and how the last attempt to read it
-- went. The names themselves are stored beside the other downloaded tables.
CREATE TABLE market_list (
    list_id TEXT PRIMARY KEY,
    tried_at TEXT NOT NULL,
    error_code TEXT,
    copy_json TEXT CHECK (copy_json IS NULL OR json_valid(copy_json))
) WITHOUT ROWID;
