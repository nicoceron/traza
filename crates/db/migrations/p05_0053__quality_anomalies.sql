-- Answers of a public source that a person should look at before anyone relies on them, and what
-- the reviewers decided. Every workspace has its own list, so none learns what another asked.

CREATE TABLE quality_anomaly (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    anomaly_id TEXT NOT NULL,
    anomaly_type TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('info', 'low', 'medium', 'high', 'critical')),
    status TEXT NOT NULL
        CHECK (status IN ('open', 'under_review', 'accepted', 'resolved', 'rejected')),
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    evidence_json TEXT NOT NULL CHECK (json_valid(evidence_json)),
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, anomaly_id)
) WITHOUT ROWID;

CREATE INDEX quality_anomaly_by_target ON quality_anomaly (tenant_id, target_type, target_id);

-- Decisions are only added. The newest one of an anomaly is the one in force.
CREATE TABLE quality_review (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    anomaly_id TEXT NOT NULL,
    review_decision_id TEXT NOT NULL,
    request_hash TEXT NOT NULL CHECK (length(request_hash) = 64),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    created_at TEXT NOT NULL,
    UNIQUE (tenant_id, review_decision_id),
    FOREIGN KEY (tenant_id, anomaly_id) REFERENCES quality_anomaly (tenant_id, anomaly_id)
);

CREATE INDEX quality_review_by_anomaly ON quality_review (tenant_id, anomaly_id, sequence);
