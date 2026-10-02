-- database: app
-- package: P05
-- migration: p05_0034
-- depends-on: p05_0033
-- reversible: no

-- Widen only the code-owned capability CHECK. Preserve every original payload,
-- hash, relationship, observation ordinal and AUTOINCREMENT high-water mark.
-- Rebuild referencing tables in the same transaction with foreign_keys ON;
-- no writable_schema or foreign-key bypass is used.
CREATE TEMP TABLE source_incident_saved AS SELECT * FROM source_schema_incident;
CREATE TEMP TABLE source_observation_saved AS SELECT * FROM source_schema_observation;
CREATE TEMP TABLE source_resolution_saved AS SELECT * FROM source_schema_resolution;
CREATE TEMP TABLE source_observation_sequence_saved AS
    SELECT * FROM sqlite_sequence WHERE name='source_schema_observation';
DROP TABLE source_schema_resolution;
DROP TABLE source_schema_observation;
DROP TABLE source_schema_incident;
CREATE TABLE source_schema_incident (
    incident_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
    capability_id TEXT NOT NULL CHECK(capability_id IN ('buyer_discovery','company_directory')),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=8192)
);
CREATE INDEX source_schema_incident_fingerprint ON source_schema_incident(fingerprint);
CREATE TABLE source_schema_observation (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    observation_id TEXT NOT NULL UNIQUE,
    incident_id TEXT NOT NULL REFERENCES source_schema_incident(incident_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=8192)
);
CREATE INDEX source_schema_observation_incident ON source_schema_observation(incident_id,sequence DESC);
CREATE TABLE source_schema_resolution (
    incident_id TEXT PRIMARY KEY REFERENCES source_schema_incident(incident_id),
    capability_id TEXT NOT NULL,
    decision_revision INTEGER NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384),
    FOREIGN KEY(capability_id,decision_revision) REFERENCES source_capability_decision(capability_id,revision)
);
CREATE TRIGGER source_schema_incident_no_update BEFORE UPDATE ON source_schema_incident
BEGIN SELECT RAISE(ABORT,'Source schema incidents are immutable'); END;
CREATE TRIGGER source_schema_incident_no_delete BEFORE DELETE ON source_schema_incident
BEGIN SELECT RAISE(ABORT,'Source schema incidents are immutable'); END;
CREATE TRIGGER source_schema_observation_no_update BEFORE UPDATE ON source_schema_observation
BEGIN SELECT RAISE(ABORT,'Source schema observations are immutable'); END;
CREATE TRIGGER source_schema_observation_no_delete BEFORE DELETE ON source_schema_observation
BEGIN SELECT RAISE(ABORT,'Source schema observations are immutable'); END;
CREATE TRIGGER source_schema_resolution_no_update BEFORE UPDATE ON source_schema_resolution
BEGIN SELECT RAISE(ABORT,'Source schema resolutions are immutable'); END;
CREATE TRIGGER source_schema_resolution_no_delete BEFORE DELETE ON source_schema_resolution
BEGIN SELECT RAISE(ABORT,'Source schema resolutions are immutable'); END;

INSERT INTO source_schema_incident SELECT * FROM source_incident_saved;
INSERT INTO source_schema_observation SELECT * FROM source_observation_saved;
INSERT INTO source_schema_resolution SELECT * FROM source_resolution_saved;
DELETE FROM sqlite_sequence WHERE name='source_schema_observation';
INSERT INTO sqlite_sequence SELECT * FROM source_observation_sequence_saved;
DROP TABLE source_incident_saved;
DROP TABLE source_observation_saved;
DROP TABLE source_resolution_saved;
DROP TABLE source_observation_sequence_saved;

-- Probe admission and terminal result are independent immutable receipts. A
-- lost reply, crash or expired lease never admits a second fetch for one key.
CREATE TABLE source_schema_probe_admission (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    key_hash TEXT NOT NULL CHECK(length(key_hash)=64),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    admitted_at TEXT NOT NULL,
    lease_expires_at TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=8192),
    PRIMARY KEY(tenant_id,key_hash)
);
CREATE INDEX source_schema_probe_time ON source_schema_probe_admission(admitted_at);
CREATE TABLE source_schema_probe_result (
    admission_sha256 TEXT PRIMARY KEY REFERENCES source_schema_probe_admission(sha256),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384)
);
CREATE TRIGGER source_schema_probe_admission_no_update BEFORE UPDATE ON source_schema_probe_admission
BEGIN SELECT RAISE(ABORT,'Source schema probe admissions are immutable'); END;
CREATE TRIGGER source_schema_probe_admission_no_delete BEFORE DELETE ON source_schema_probe_admission
BEGIN SELECT RAISE(ABORT,'Source schema probe admissions are immutable'); END;
CREATE TRIGGER source_schema_probe_result_no_update BEFORE UPDATE ON source_schema_probe_result
BEGIN SELECT RAISE(ABORT,'Source schema probe results are immutable'); END;
CREATE TRIGGER source_schema_probe_result_no_delete BEFORE DELETE ON source_schema_probe_result
BEGIN SELECT RAISE(ABORT,'Source schema probe results are immutable'); END;
