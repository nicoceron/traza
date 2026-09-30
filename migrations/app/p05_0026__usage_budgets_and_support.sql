-- database: app
-- package: P05
-- migration: p05_0026
-- depends-on: p05_0019 (independent of concurrently allocated p05_0020-p05_0025)
-- reversible: no

-- Every started, abandoned or refused run attempt is an immutable receipt.
-- A logical unit can be billed at most once, whatever the number of retries.
CREATE TABLE usage_attempt (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    attempt_id TEXT NOT NULL,
    logical_key TEXT NOT NULL CHECK(length(logical_key) BETWEEN 1 AND 300),
    attempt_number INTEGER NOT NULL CHECK(attempt_number>=1),
    workflow TEXT NOT NULL CHECK(workflow IN ('batch_refresh','watch_refresh')),
    outcome TEXT NOT NULL CHECK(outcome IN ('completed','partial','failed','cancelled','interrupted','reused','refused')),
    units INTEGER NOT NULL CHECK(units IN (0,1) AND (units=0 OR outcome='completed')),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    credential_id TEXT,
    initiator TEXT NOT NULL CHECK(initiator IN ('member','service_account','scheduler')),
    period TEXT NOT NULL CHECK(length(period)=7),
    occurred_key TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=32768),
    PRIMARY KEY(tenant_id,attempt_id),
    UNIQUE(tenant_id,logical_key,attempt_number)
);
CREATE UNIQUE INDEX usage_attempt_billed_once ON usage_attempt(tenant_id,logical_key) WHERE units=1;
CREATE INDEX usage_attempt_period ON usage_attempt(tenant_id,period,occurred_key DESC,attempt_id DESC);
CREATE INDEX usage_attempt_credential ON usage_attempt(tenant_id,credential_id,period)
    WHERE credential_id IS NOT NULL;
CREATE INDEX usage_attempt_trace ON usage_attempt(tenant_id,trace_id);
CREATE INDEX usage_attempt_unsuccessful ON usage_attempt(tenant_id,occurred_key DESC,attempt_id DESC)
    WHERE outcome IN ('failed','partial','cancelled','interrupted','refused');
CREATE TRIGGER usage_attempt_no_update BEFORE UPDATE ON usage_attempt
BEGIN SELECT RAISE(ABORT,'Usage attempts are immutable'); END;
CREATE TRIGGER usage_attempt_no_delete BEFORE DELETE ON usage_attempt
BEGIN SELECT RAISE(ABORT,'Usage attempts are immutable'); END;

-- An admitted in-flight attempt holds its reservation until its receipt is written.
-- Expired reservations are converted into interrupted attempts, never silently dropped.
CREATE TABLE usage_reservation (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    logical_key TEXT NOT NULL,
    workflow TEXT NOT NULL CHECK(workflow IN ('batch_refresh','watch_refresh')),
    resource_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    case_revision INTEGER,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    credential_id TEXT,
    initiator TEXT NOT NULL CHECK(initiator IN ('member','service_account','scheduler')),
    trace_id TEXT NOT NULL,
    reserved_key TEXT NOT NULL,
    expires_key TEXT NOT NULL,
    PRIMARY KEY(tenant_id,logical_key)
);
CREATE INDEX usage_reservation_live ON usage_reservation(tenant_id,expires_key);

CREATE TABLE usage_budget_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    budget_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    scope TEXT NOT NULL CHECK(scope IN ('workspace','service_account')),
    credential_id TEXT,
    metric TEXT NOT NULL CHECK(metric IN ('billable_units','run_attempts')),
    limit_value INTEGER CHECK(limit_value IS NULL OR limit_value>=0),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=8192),
    PRIMARY KEY(tenant_id,budget_id,revision),
    CHECK((scope='service_account')=(credential_id IS NOT NULL))
);
CREATE TABLE usage_operation (
    tenant_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('set_budget')),
    budget_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(tenant_id,key_hash),
    FOREIGN KEY(tenant_id,budget_id,revision) REFERENCES usage_budget_revision(tenant_id,budget_id,revision)
);
CREATE TRIGGER usage_budget_revision_no_update BEFORE UPDATE ON usage_budget_revision
BEGIN SELECT RAISE(ABORT,'Usage budget revisions are immutable'); END;
CREATE TRIGGER usage_budget_revision_no_delete BEFORE DELETE ON usage_budget_revision
BEGIN SELECT RAISE(ABORT,'Usage budget revisions are immutable'); END;
CREATE TRIGGER usage_operation_no_update BEFORE UPDATE ON usage_operation
BEGIN SELECT RAISE(ABORT,'Usage receipts are immutable'); END;
CREATE TRIGGER usage_operation_no_delete BEFORE DELETE ON usage_operation
BEGIN SELECT RAISE(ABORT,'Usage receipts are immutable'); END;

-- Support requests are tenant-private, append-only conversations bound to a trace
-- and/or case. Operator responses never alter cases, evidence or sources.
CREATE TABLE support_request_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    request_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    status TEXT NOT NULL CHECK(status IN ('open','in_progress','waiting_on_customer','resolved','closed')),
    submitted_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    case_id TEXT,
    trace_id TEXT,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=32768),
    PRIMARY KEY(tenant_id,request_id,revision)
);
CREATE INDEX support_request_submitter ON support_request_revision(tenant_id,submitted_by,request_id);
CREATE TABLE support_operation (
    tenant_id TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('submit','respond','inform')),
    request_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(tenant_id,key_hash),
    FOREIGN KEY(tenant_id,request_id,revision) REFERENCES support_request_revision(tenant_id,request_id,revision)
);
CREATE TRIGGER support_request_revision_no_update BEFORE UPDATE ON support_request_revision
BEGIN SELECT RAISE(ABORT,'Support revisions are immutable'); END;
CREATE TRIGGER support_request_revision_no_delete BEFORE DELETE ON support_request_revision
BEGIN SELECT RAISE(ABORT,'Support revisions are immutable'); END;
CREATE TRIGGER support_operation_no_update BEFORE UPDATE ON support_operation
BEGIN SELECT RAISE(ABORT,'Support receipts are immutable'); END;
CREATE TRIGGER support_operation_no_delete BEFORE DELETE ON support_operation
BEGIN SELECT RAISE(ABORT,'Support receipts are immutable'); END;

-- Server failures of authenticated tenant requests: route templates and safe codes
-- only (no URL, query, body, host or stack). Insertion is bounded per tenant and day.
CREATE TABLE support_request_failure (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    trace_id TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    method TEXT NOT NULL CHECK(method IN ('GET','POST')),
    route TEXT NOT NULL CHECK(length(route) BETWEEN 1 AND 160),
    status_code INTEGER NOT NULL CHECK(status_code IN (429,500,502,503,504)),
    error_code TEXT NOT NULL CHECK(length(error_code) BETWEEN 2 AND 120),
    occurred_key TEXT NOT NULL,
    PRIMARY KEY(tenant_id,trace_id)
);
CREATE INDEX support_request_failure_recent ON support_request_failure(tenant_id,occurred_key DESC,trace_id DESC);
CREATE TRIGGER support_request_failure_no_update BEFORE UPDATE ON support_request_failure
BEGIN SELECT RAISE(ABORT,'Failure receipts are immutable'); END;

-- Support can confirm that a reported trace belongs to this workspace's audit trail.
CREATE INDEX audit_trace_idx ON audit_audit_event(tenant_scope,json_extract(payload_json,'$.trace_id'));

-- Grant the new privileges to existing exact role assignments only.
UPDATE identity_principal SET permissions_json=json_insert(permissions_json,'$[#]','usage:read')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value IN ('workspace_admin','analyst','reviewer'))
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='usage:read');
UPDATE identity_principal SET permissions_json=json_insert(permissions_json,'$[#]','usage:manage')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value='workspace_admin')
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='usage:manage');
UPDATE identity_principal SET permissions_json=json_insert(permissions_json,'$[#]','support:write')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value IN ('workspace_admin','analyst','reviewer','viewer','data_steward'))
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='support:write');
