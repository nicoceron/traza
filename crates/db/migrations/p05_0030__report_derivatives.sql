-- Additive immutable derivative lineage. Original reports and objects are untouched.
CREATE TABLE report_derivative (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    report_id TEXT NOT NULL PRIMARY KEY REFERENCES reports_report_request(report_id),
    parent_report_id TEXT NOT NULL REFERENCES reports_report_request(report_id),
    case_id TEXT NOT NULL,
    case_revision INTEGER NOT NULL CHECK(case_revision>=1),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    operation_key_sha256 TEXT NOT NULL CHECK(length(operation_key_sha256)=64),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256)=64),
    UNIQUE(tenant_id,operation_key_sha256),
    FOREIGN KEY(tenant_id,case_id,case_revision) REFERENCES work_revision(tenant_id,case_id,revision),
    CHECK(report_id<>parent_report_id)
);
CREATE INDEX report_derivative_parent ON report_derivative(tenant_id,parent_report_id,report_id);
CREATE TRIGGER report_derivative_no_update BEFORE UPDATE ON report_derivative
BEGIN SELECT RAISE(ABORT,'Report derivative lineage is immutable'); END;
CREATE TRIGGER report_derivative_no_delete BEFORE DELETE ON report_derivative
BEGIN SELECT RAISE(ABORT,'Report derivative lineage is immutable'); END;
