-- database: app
-- package: P05
-- migration: p05_0029
-- depends-on: p05_0028
-- reversible: no

-- Producer incidents are system observations, not fabricated human decisions.
CREATE TABLE source_schema_incident (
    incident_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
    capability_id TEXT NOT NULL CHECK(capability_id='buyer_discovery'),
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
