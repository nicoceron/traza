-- Sealed trail of every attempt to load a city layer. An attempt is a chain of records that share
-- its run and carry the digest of the previous one.

CREATE TABLE geo_refresh (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL CHECK (length(run_id) BETWEEN 17 AND 97),
    layer_id TEXT NOT NULL CHECK (length(layer_id) BETWEEN 3 AND 80),
    phase TEXT NOT NULL
        CHECK (phase IN ('admitted', 'observed', 'prepared', 'published', 'interrupted')),
    sha256 TEXT NOT NULL UNIQUE CHECK (length(sha256) = 64),
    payload_json TEXT NOT NULL
        CHECK (json_valid(payload_json) AND length(payload_json) <= 16384),
    UNIQUE (run_id, phase)
);
CREATE INDEX geo_refresh_layer ON geo_refresh (layer_id, sequence DESC);
CREATE TRIGGER geo_refresh_no_update BEFORE UPDATE ON geo_refresh
BEGIN SELECT RAISE(ABORT, 'Layer refresh records are immutable'); END;
CREATE TRIGGER geo_refresh_no_delete BEFORE DELETE ON geo_refresh
BEGIN SELECT RAISE(ABORT, 'Layer refresh records are immutable'); END;
