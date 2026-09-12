CREATE TABLE work_report_lease (
    report_id TEXT PRIMARY KEY REFERENCES work_report(report_id),
    tenant_id TEXT NOT NULL,
    execution_token TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
