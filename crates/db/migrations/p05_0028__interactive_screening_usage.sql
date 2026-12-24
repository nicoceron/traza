-- database: app
-- package: P05
-- migration: p05_0028
-- depends-on: p05_0027
-- reversible: no

-- SQLite cannot widen a CHECK in place. Preserve original column values,
-- immutable payload hashes, indexes and triggers in this additive migration.
CREATE TABLE usage_attempt_next (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    attempt_id TEXT NOT NULL,
    logical_key TEXT NOT NULL CHECK(length(logical_key) BETWEEN 1 AND 300),
    attempt_number INTEGER NOT NULL CHECK(attempt_number>=1),
    workflow TEXT NOT NULL CHECK(workflow IN ('batch_refresh','watch_refresh','interactive_screening')),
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
INSERT INTO usage_attempt_next SELECT * FROM usage_attempt;
DROP TABLE usage_attempt;
ALTER TABLE usage_attempt_next RENAME TO usage_attempt;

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


CREATE TABLE usage_reservation_next (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    logical_key TEXT NOT NULL,
    workflow TEXT NOT NULL CHECK(workflow IN ('batch_refresh','watch_refresh','interactive_screening')),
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
INSERT INTO usage_reservation_next SELECT * FROM usage_reservation;
DROP TABLE usage_reservation;
ALTER TABLE usage_reservation_next RENAME TO usage_reservation;

CREATE INDEX usage_reservation_live ON usage_reservation(tenant_id,expires_key);


-- Actor/request binding is durable from admission through terminal reconciliation.
-- Only state, receipt references and result references can advance; one lease is
-- never reassigned. A terminal key cannot silently start another source run.
CREATE TABLE screening_execution (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    key_hash TEXT NOT NULL CHECK(length(key_hash)=64),
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64),
    case_id TEXT NOT NULL,
    expected_revision INTEGER NOT NULL CHECK(expected_revision>=1),
    work_sha256 TEXT NOT NULL CHECK(length(work_sha256)=64),
    source_ids_json TEXT NOT NULL CHECK(json_valid(source_ids_json)),
    logical_key TEXT NOT NULL,
    lease_token TEXT NOT NULL,
    lease_until TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('running','completed','partial','reused','refused','failed','cancelled','interrupted')),
    attempt_id TEXT,
    result_revision INTEGER,
    result_sha256 TEXT,
    PRIMARY KEY(tenant_id,key_hash),
    FOREIGN KEY(tenant_id,case_id,expected_revision) REFERENCES work_revision(tenant_id,case_id,revision),
    FOREIGN KEY(tenant_id,case_id,result_revision) REFERENCES work_revision(tenant_id,case_id,revision),
    FOREIGN KEY(tenant_id,attempt_id) REFERENCES usage_attempt(tenant_id,attempt_id),
    CHECK((state='running')=(attempt_id IS NULL)),
    CHECK((state IN ('completed','partial','reused'))=(result_revision IS NOT NULL)),
    CHECK((result_revision IS NULL)=(result_sha256 IS NULL))
);
CREATE INDEX screening_execution_expiry ON screening_execution(tenant_id,lease_until) WHERE state='running';
CREATE TRIGGER screening_execution_binding BEFORE UPDATE ON screening_execution
WHEN OLD.state<>'running' OR OLD.tenant_id<>NEW.tenant_id OR OLD.key_hash<>NEW.key_hash
 OR OLD.principal_id<>NEW.principal_id OR OLD.request_sha256<>NEW.request_sha256
 OR OLD.case_id<>NEW.case_id OR OLD.expected_revision<>NEW.expected_revision
 OR OLD.work_sha256<>NEW.work_sha256 OR OLD.source_ids_json<>NEW.source_ids_json
 OR OLD.logical_key<>NEW.logical_key OR OLD.lease_token<>NEW.lease_token OR OLD.lease_until<>NEW.lease_until
BEGIN SELECT RAISE(ABORT,'Screening execution binding is immutable'); END;
CREATE TRIGGER screening_execution_no_delete BEFORE DELETE ON screening_execution
BEGIN SELECT RAISE(ABORT,'Screening execution receipts are immutable'); END;
