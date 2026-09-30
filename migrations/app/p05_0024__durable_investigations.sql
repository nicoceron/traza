-- database: app
-- package: P05
-- migration: p05_0024
-- depends-on: p05_0019
-- reversible: no

-- Durable bounded investigations. Approved plans, observations, events,
-- attachments and command receipts are immutable; only the run/step execution
-- state (leases, attempts, per-step outcome) is updated in place by P05.
CREATE TABLE investigation (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    investigation_id TEXT NOT NULL,
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 500),
    created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
    created_at TEXT NOT NULL,
    latest_plan_version INTEGER NOT NULL CHECK(latest_plan_version>=1),
    PRIMARY KEY(tenant_id,investigation_id)
);
CREATE INDEX investigation_recent ON investigation(tenant_id,created_at DESC,investigation_id DESC);
CREATE TABLE investigation_plan_revision (
    tenant_id TEXT NOT NULL,
    investigation_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>=1),
    approved_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    previous_sha256 TEXT CHECK(previous_sha256 IS NULL OR length(previous_sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=262144),
    PRIMARY KEY(tenant_id,investigation_id,version),
    FOREIGN KEY(tenant_id,investigation_id) REFERENCES investigation(tenant_id,investigation_id)
);
CREATE TABLE investigation_run (
    tenant_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    investigation_id TEXT NOT NULL,
    plan_version INTEGER NOT NULL,
    plan_sha256 TEXT NOT NULL CHECK(length(plan_sha256)=64),
    budget_json TEXT NOT NULL CHECK(json_valid(budget_json) AND length(budget_json)<=4096),
    state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','partial','failed','cancelled')),
    control_version INTEGER NOT NULL CHECK(control_version>=1),
    version INTEGER NOT NULL CHECK(version>=1),
    cancel_requested INTEGER NOT NULL CHECK(cancel_requested IN (0,1)),
    created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id,run_id),
    FOREIGN KEY(tenant_id,investigation_id,plan_version)
        REFERENCES investigation_plan_revision(tenant_id,investigation_id,version)
);
-- Scheduler tickets carry only the opaque run identifier.
CREATE UNIQUE INDEX investigation_run_identity ON investigation_run(run_id);
CREATE INDEX investigation_run_active ON investigation_run(state,run_id);
CREATE INDEX investigation_run_parent ON investigation_run(tenant_id,investigation_id,created_at DESC);
CREATE TABLE investigation_step (
    tenant_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 1 AND 8),
    capability_id TEXT NOT NULL,
    title TEXT NOT NULL,
    parameters_json TEXT NOT NULL CHECK(json_valid(parameters_json) AND length(parameters_json)<=4096),
    depends_on_json TEXT NOT NULL CHECK(json_valid(depends_on_json)),
    limits_json TEXT NOT NULL CHECK(json_valid(limits_json)),
    state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','partial','failed','cancelled','skipped')),
    generation INTEGER NOT NULL CHECK(generation>=1),
    attempts INTEGER NOT NULL CHECK(attempts BETWEEN 0 AND 3),
    lease_token TEXT,
    lease_until TEXT,
    heartbeat_at TEXT,
    started_at TEXT,
    completed_at TEXT,
    executor TEXT CHECK(executor IS NULL OR executor IN ('api_session','p21_dagster')),
    operation_key TEXT,
    outcome_sha256 TEXT CHECK(outcome_sha256 IS NULL OR length(outcome_sha256)=64),
    result_sha256 TEXT CHECK(result_sha256 IS NULL OR length(result_sha256)=64),
    error_code TEXT CHECK(error_code IS NULL OR length(error_code)<=120),
    observation_count INTEGER NOT NULL DEFAULT 0 CHECK(observation_count>=0),
    source_calls INTEGER NOT NULL DEFAULT 0 CHECK(source_calls>=0),
    cost_units INTEGER NOT NULL DEFAULT 0 CHECK(cost_units>=0),
    rows_read INTEGER NOT NULL DEFAULT 0 CHECK(rows_read>=0),
    bytes_read INTEGER NOT NULL DEFAULT 0 CHECK(bytes_read>=0),
    PRIMARY KEY(tenant_id,run_id,step_id),
    UNIQUE(tenant_id,run_id,ordinal),
    FOREIGN KEY(tenant_id,run_id) REFERENCES investigation_run(tenant_id,run_id),
    CHECK((state='running')=(lease_token IS NOT NULL AND lease_until IS NOT NULL))
);
CREATE INDEX investigation_step_due ON investigation_step(state,lease_until);
CREATE TABLE investigation_observation (
    tenant_id TEXT NOT NULL,
    observation_id TEXT NOT NULL CHECK(length(observation_id)=44),
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    sort_key TEXT NOT NULL CHECK(length(sort_key)=12),
    generation INTEGER NOT NULL CHECK(generation>=1),
    ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 1 AND 200),
    kind TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384),
    PRIMARY KEY(tenant_id,observation_id),
    UNIQUE(tenant_id,run_id,step_id,generation,ordinal),
    UNIQUE(tenant_id,run_id,sort_key),
    FOREIGN KEY(tenant_id,run_id,step_id) REFERENCES investigation_step(tenant_id,run_id,step_id)
);
CREATE TABLE investigation_event (
    tenant_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK(sequence>=1),
    event_type TEXT NOT NULL,
    step_id TEXT,
    actor_id TEXT NOT NULL,
    at TEXT NOT NULL,
    detail_json TEXT NOT NULL CHECK(json_valid(detail_json) AND length(detail_json)<=4096),
    PRIMARY KEY(tenant_id,run_id,sequence),
    FOREIGN KEY(tenant_id,run_id) REFERENCES investigation_run(tenant_id,run_id)
);
CREATE TABLE investigation_attachment (
    tenant_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    observation_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    case_revision INTEGER NOT NULL CHECK(case_revision>=1),
    evidence_id TEXT NOT NULL,
    attached_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
    attached_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id,observation_id,case_id),
    FOREIGN KEY(tenant_id,observation_id) REFERENCES investigation_observation(tenant_id,observation_id),
    FOREIGN KEY(tenant_id,case_id,case_revision) REFERENCES work_revision(tenant_id,case_id,revision)
);
CREATE TABLE investigation_operation (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    action TEXT NOT NULL CHECK(action IN ('create','revise','start','cancel','resume','attach')),
    result_json TEXT NOT NULL CHECK(json_valid(result_json) AND length(result_json)<=1048576),
    PRIMARY KEY(tenant_id,key_hash)
);
CREATE TRIGGER investigation_plan_no_update BEFORE UPDATE ON investigation_plan_revision
BEGIN SELECT RAISE(ABORT,'Investigation plans are immutable'); END;
CREATE TRIGGER investigation_plan_no_delete BEFORE DELETE ON investigation_plan_revision
BEGIN SELECT RAISE(ABORT,'Investigation plans are immutable'); END;
CREATE TRIGGER investigation_observation_no_update BEFORE UPDATE ON investigation_observation
BEGIN SELECT RAISE(ABORT,'Investigation observations are immutable'); END;
CREATE TRIGGER investigation_observation_no_delete BEFORE DELETE ON investigation_observation
BEGIN SELECT RAISE(ABORT,'Investigation observations are immutable'); END;
CREATE TRIGGER investigation_event_no_update BEFORE UPDATE ON investigation_event
BEGIN SELECT RAISE(ABORT,'Investigation receipts are immutable'); END;
CREATE TRIGGER investigation_event_no_delete BEFORE DELETE ON investigation_event
BEGIN SELECT RAISE(ABORT,'Investigation receipts are immutable'); END;
CREATE TRIGGER investigation_attachment_no_update BEFORE UPDATE ON investigation_attachment
BEGIN SELECT RAISE(ABORT,'Investigation attachments are immutable'); END;
CREATE TRIGGER investigation_attachment_no_delete BEFORE DELETE ON investigation_attachment
BEGIN SELECT RAISE(ABORT,'Investigation attachments are immutable'); END;
CREATE TRIGGER investigation_operation_no_update BEFORE UPDATE ON investigation_operation
BEGIN SELECT RAISE(ABORT,'Investigation receipts are immutable'); END;
CREATE TRIGGER investigation_operation_no_delete BEFORE DELETE ON investigation_operation
BEGIN SELECT RAISE(ABORT,'Investigation receipts are immutable'); END;
-- A retained step outcome is never rewritten; only a user resume starts a new generation.
CREATE TRIGGER investigation_step_outcome_retained BEFORE UPDATE OF result_sha256 ON investigation_step
WHEN OLD.result_sha256 IS NOT NULL AND NEW.result_sha256 IS NOT NULL
    AND NEW.result_sha256<>OLD.result_sha256 AND NEW.generation=OLD.generation
BEGIN SELECT RAISE(ABORT,'Investigation step outcomes are immutable'); END;

-- Add only the newly defined privileges to existing exact role assignments.
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json,'$[#]','investigation:read')
WHERE EXISTS (SELECT 1 FROM json_each(roles_json)
              WHERE value IN ('analyst','workspace_admin','reviewer','viewer'))
AND NOT EXISTS (SELECT 1 FROM json_each(permissions_json) WHERE value='investigation:read');
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json,'$[#]','investigation:run')
WHERE EXISTS (SELECT 1 FROM json_each(roles_json) WHERE value IN ('analyst','workspace_admin'))
AND NOT EXISTS (SELECT 1 FROM json_each(permissions_json) WHERE value='investigation:run');
