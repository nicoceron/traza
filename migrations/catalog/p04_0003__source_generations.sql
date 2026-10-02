-- database: catalog
-- package: P04
-- migration: p04_0003
-- depends-on: p04_0002
-- Immutable content-addressed files outlive every accepted/previous pointer.
CREATE TABLE source_generation (
    generation_id TEXT PRIMARY KEY,
    projection TEXT NOT NULL CHECK(projection='supersoc-company-directory/1'),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    artifact_sha256 TEXT NOT NULL CHECK(length(artifact_sha256)=64),
    artifact_bytes INTEGER NOT NULL CHECK(artifact_bytes>0 AND artifact_bytes<=100000000),
    staged_at TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384)
);
CREATE INDEX source_generation_page ON source_generation(projection,staged_at DESC,generation_id DESC);
CREATE TRIGGER source_generation_no_update BEFORE UPDATE ON source_generation
BEGIN SELECT RAISE(ABORT,'Source generations are immutable'); END;
CREATE TRIGGER source_generation_no_delete BEFORE DELETE ON source_generation
BEGIN SELECT RAISE(ABORT,'Retained source generations cannot be deleted'); END;
CREATE TABLE source_generation_stage (
    tenant_id TEXT NOT NULL,
    operation_key_sha256 TEXT NOT NULL CHECK(length(operation_key_sha256)=64),
    actor_id TEXT NOT NULL,
    projection TEXT NOT NULL CHECK(projection='supersoc-company-directory/1'),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    generation_id TEXT NOT NULL REFERENCES source_generation(generation_id),
    generation_sha256 TEXT NOT NULL CHECK(length(generation_sha256)=64),
    recorded_at TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    PRIMARY KEY(tenant_id,operation_key_sha256)
);
CREATE TRIGGER source_generation_stage_no_update BEFORE UPDATE ON source_generation_stage
BEGIN SELECT RAISE(ABORT,'Source staging receipts are immutable'); END;
CREATE TRIGGER source_generation_stage_no_delete BEFORE DELETE ON source_generation_stage
BEGIN SELECT RAISE(ABORT,'Source staging receipts are immutable'); END;
CREATE TABLE source_generation_head (
    projection TEXT PRIMARY KEY CHECK(projection='supersoc-company-directory/1'),
    version INTEGER NOT NULL CHECK(version>=1),
    current_generation_id TEXT NOT NULL REFERENCES source_generation(generation_id),
    previous_generation_id TEXT REFERENCES source_generation(generation_id),
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256)=64)
);
CREATE TRIGGER source_generation_head_no_delete BEFORE DELETE ON source_generation_head
BEGIN SELECT RAISE(ABORT,'Adoption cannot be reversed into legacy fallback'); END;
CREATE TABLE source_generation_promotion (
    projection TEXT NOT NULL CHECK(projection='supersoc-company-directory/1'),
    version INTEGER NOT NULL CHECK(version>=1),
    tenant_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    operation_key_sha256 TEXT NOT NULL CHECK(length(operation_key_sha256)=64),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    generation_id TEXT NOT NULL REFERENCES source_generation(generation_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384),
    PRIMARY KEY(projection,version),
    UNIQUE(tenant_id,operation_key_sha256)
);
CREATE TRIGGER source_generation_promotion_no_update BEFORE UPDATE ON source_generation_promotion
BEGIN SELECT RAISE(ABORT,'Source promotion receipts are immutable'); END;
CREATE TRIGGER source_generation_promotion_no_delete BEFORE DELETE ON source_generation_promotion
BEGIN SELECT RAISE(ABORT,'Source promotion receipts are immutable'); END;
