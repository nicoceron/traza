-- Versions of the directory of companies that people accept one by one. The files are kept by
-- their digest beside the tables, so these records outlive every change of the one in use.

CREATE TABLE source_generation (
    generation_id TEXT PRIMARY KEY,
    projection TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    artifact_sha256 TEXT NOT NULL CHECK (length(artifact_sha256) = 64),
    artifact_bytes INTEGER NOT NULL CHECK (artifact_bytes > 0),
    staged_at TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND length(payload_json) <= 16384)
);
CREATE INDEX source_generation_page
    ON source_generation (projection, staged_at DESC, generation_id DESC);
CREATE TRIGGER source_generation_no_update BEFORE UPDATE ON source_generation
BEGIN SELECT RAISE(ABORT, 'Source generations are immutable'); END;
CREATE TRIGGER source_generation_no_delete BEFORE DELETE ON source_generation
BEGIN SELECT RAISE(ABORT, 'Source generations are immutable'); END;

CREATE TABLE source_generation_stage (
    tenant_id TEXT NOT NULL,
    operation_key_sha256 TEXT NOT NULL CHECK (length(operation_key_sha256) = 64),
    actor_id TEXT NOT NULL,
    projection TEXT NOT NULL,
    request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
    generation_id TEXT NOT NULL REFERENCES source_generation (generation_id),
    generation_sha256 TEXT NOT NULL CHECK (length(generation_sha256) = 64),
    recorded_at TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    PRIMARY KEY (tenant_id, operation_key_sha256)
);
CREATE TRIGGER source_generation_stage_no_update BEFORE UPDATE ON source_generation_stage
BEGIN SELECT RAISE(ABORT, 'Source staging receipts are immutable'); END;
CREATE TRIGGER source_generation_stage_no_delete BEFORE DELETE ON source_generation_stage
BEGIN SELECT RAISE(ABORT, 'Source staging receipts are immutable'); END;

CREATE TABLE source_generation_head (
    projection TEXT PRIMARY KEY,
    version INTEGER NOT NULL CHECK (version >= 1),
    current_generation_id TEXT NOT NULL REFERENCES source_generation (generation_id),
    previous_generation_id TEXT REFERENCES source_generation (generation_id),
    receipt_sha256 TEXT NOT NULL CHECK (length(receipt_sha256) = 64)
);
CREATE TRIGGER source_generation_head_no_delete BEFORE DELETE ON source_generation_head
BEGIN SELECT RAISE(ABORT, 'An accepted version can only be followed by another one'); END;

CREATE TABLE source_generation_promotion (
    projection TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    tenant_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    operation_key_sha256 TEXT NOT NULL CHECK (length(operation_key_sha256) = 64),
    request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
    generation_id TEXT NOT NULL REFERENCES source_generation (generation_id),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND length(payload_json) <= 16384),
    PRIMARY KEY (projection, version),
    UNIQUE (tenant_id, operation_key_sha256)
);
CREATE TRIGGER source_generation_promotion_no_update BEFORE UPDATE ON source_generation_promotion
BEGIN SELECT RAISE(ABORT, 'Source promotion receipts are immutable'); END;
CREATE TRIGGER source_generation_promotion_no_delete BEFORE DELETE ON source_generation_promotion
BEGIN SELECT RAISE(ABORT, 'Source promotion receipts are immutable'); END;

-- What each table looked like the last time its columns were compared with the ones its readers
-- expect, in the copy of this installation and at the source.
CREATE TABLE source_table_check (
    dataset TEXT NOT NULL,
    place TEXT NOT NULL CHECK (place IN ('stored', 'published')),
    checked_at TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    PRIMARY KEY (dataset, place)
);

-- Digest each stored file had when it was first seen. A published file never changes, so
-- another digest under the same record means that it is damaged.
CREATE TABLE source_file (
    dataset TEXT PRIMARY KEY,
    manifest_sha256 TEXT NOT NULL CHECK (length(manifest_sha256) = 64),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    bytes INTEGER NOT NULL,
    seen_at TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
