-- Additive, immutable admission and outcomes; retained report/work payloads unchanged.
CREATE TABLE report_removal_admission (
    sha256 TEXT PRIMARY KEY CHECK(length(sha256)=64),
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    selected_report_id TEXT NOT NULL REFERENCES reports_report_request(report_id),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    key_sha256 TEXT NOT NULL CHECK(length(key_sha256)=64),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=262144),
    UNIQUE(tenant_id,key_sha256)
);
CREATE TABLE report_removal_member (
    report_id TEXT PRIMARY KEY REFERENCES reports_report_request(report_id),
    admission_sha256 TEXT NOT NULL REFERENCES report_removal_admission(sha256),
    UNIQUE(report_id,admission_sha256)
);
CREATE TABLE report_removal_outcome (
    sequence INTEGER PRIMARY KEY,
    admission_sha256 TEXT NOT NULL REFERENCES report_removal_admission(sha256),
    report_id TEXT NOT NULL REFERENCES report_removal_member(report_id),
    artifact_kind TEXT NOT NULL CHECK(artifact_kind IN ('input_json','evidence_json','html','pdf')),
    outcome TEXT NOT NULL CHECK(outcome IN ('deleted','already_absent','failed')),
    sha256 TEXT NOT NULL UNIQUE CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=8192),
    FOREIGN KEY(report_id,admission_sha256)
        REFERENCES report_removal_member(report_id,admission_sha256)
);
CREATE UNIQUE INDEX report_removal_confirmed ON report_removal_outcome(report_id,artifact_kind)
    WHERE outcome IN ('deleted','already_absent');
CREATE INDEX report_removal_progress ON report_removal_outcome(admission_sha256,sequence);
CREATE TABLE report_removal_lease (
    admission_sha256 TEXT PRIMARY KEY REFERENCES report_removal_admission(sha256),
    token TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TRIGGER report_removal_admission_no_update BEFORE UPDATE ON report_removal_admission
BEGIN SELECT RAISE(ABORT,'Report removal admission is immutable'); END;
CREATE TRIGGER report_removal_admission_no_delete BEFORE DELETE ON report_removal_admission
BEGIN SELECT RAISE(ABORT,'Report removal admission is immutable'); END;
CREATE TRIGGER report_removal_member_no_update BEFORE UPDATE ON report_removal_member
BEGIN SELECT RAISE(ABORT,'Report removal membership is immutable'); END;
CREATE TRIGGER report_removal_member_no_delete BEFORE DELETE ON report_removal_member
BEGIN SELECT RAISE(ABORT,'Report removal membership is immutable'); END;
CREATE TRIGGER report_removal_outcome_no_update BEFORE UPDATE ON report_removal_outcome
BEGIN SELECT RAISE(ABORT,'Report removal outcome is immutable'); END;
CREATE TRIGGER report_removal_outcome_no_delete BEFORE DELETE ON report_removal_outcome
BEGIN SELECT RAISE(ABORT,'Report removal outcome is immutable'); END;

CREATE TRIGGER report_removed_no_state_update BEFORE UPDATE ON reports_report_request
WHEN EXISTS(SELECT 1 FROM report_removal_member m WHERE m.report_id=OLD.report_id)
BEGIN SELECT RAISE(ABORT,'Removed report history cannot be rewritten'); END;
