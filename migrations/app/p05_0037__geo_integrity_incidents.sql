-- database: app
-- package: P05
-- migration: p05_0037
-- depends-on: p05_0036
-- reversible: no

-- Preserve all prior incident bytes, hashes, foreign keys, triggers and sequence.
-- Expand the closed capability set and bounded restore envelope for 20 incident
-- revisions plus a separately verified current head; no historical row is rewritten.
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
    capability_id TEXT NOT NULL CHECK(capability_id IN ('buyer_discovery','company_directory','geo:barranquilla-census-2018','geo:bogota-buildings','geo:bogota-census-2018','geo:bogota-crashes','geo:bogota-facilities-2025','geo:bogota-hazard-flood','geo:bogota-hazard-landslide','geo:bogota-hazard-ponding','geo:bogota-hazard-torrential','geo:bogota-land-use-2026','geo:bogota-land-value-2026','geo:bogota-population-upz-2026','geo:bogota-stratification','geo:bucaramanga-census-2018','geo:cali-census-2018','geo:medellin-census-2018')),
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
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=65536),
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
