-- The copy of each official list kept in this installation and how the last attempt to read it
-- went. The names themselves are stored beside the other downloaded tables. A list made up for a
-- demonstration has a row of its own.
CREATE TABLE market_list (
    list_id TEXT NOT NULL,
    sample INTEGER NOT NULL CHECK (sample IN (0, 1)),
    tried_at TEXT NOT NULL,
    error_code TEXT,
    copy_json TEXT CHECK (copy_json IS NULL OR json_valid(copy_json)),
    PRIMARY KEY (list_id, sample)
) WITHOUT ROWID;
