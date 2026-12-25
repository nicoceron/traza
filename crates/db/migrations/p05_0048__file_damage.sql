-- Damage in the files that only this program keeps, and how it was over. The earlier application
-- cannot read these records, so the tables that both of them use keep only what both can read.

CREATE TABLE source_file_incident (
    incident_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    capability_id TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND length(payload_json) <= 8192)
);
CREATE INDEX source_file_incident_source ON source_file_incident (capability_id, incident_id);
CREATE TRIGGER source_file_incident_no_update BEFORE UPDATE ON source_file_incident
BEGIN SELECT RAISE(ABORT, 'Source file incidents are immutable'); END;
CREATE TRIGGER source_file_incident_no_delete BEFORE DELETE ON source_file_incident
BEGIN SELECT RAISE(ABORT, 'Source file incidents are immutable'); END;

-- When a file and a format failed together, one proof closes both, so the incident may be in
-- either table.
CREATE TABLE source_file_resolution (
    incident_id TEXT PRIMARY KEY,
    capability_id TEXT NOT NULL,
    decision_revision INTEGER NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND length(payload_json) <= 65536),
    FOREIGN KEY (capability_id, decision_revision)
        REFERENCES source_capability_decision (capability_id, revision)
);
CREATE TRIGGER source_file_resolution_no_update BEFORE UPDATE ON source_file_resolution
BEGIN SELECT RAISE(ABORT, 'Source file resolutions are immutable'); END;
CREATE TRIGGER source_file_resolution_no_delete BEFORE DELETE ON source_file_resolution
BEGIN SELECT RAISE(ABORT, 'Source file resolutions are immutable'); END;

-- Everything that closed a source on its own, and everything that opened it again.
CREATE VIEW source_incident AS
    SELECT incident_id, fingerprint, capability_id, sha256, payload_json
    FROM source_schema_incident
    UNION ALL
    SELECT incident_id, fingerprint, capability_id, sha256, payload_json
    FROM source_file_incident;
CREATE VIEW source_resolution AS
    SELECT incident_id, capability_id, decision_revision, sha256, payload_json
    FROM source_schema_resolution
    UNION ALL
    SELECT incident_id, capability_id, decision_revision, sha256, payload_json
    FROM source_file_resolution;
