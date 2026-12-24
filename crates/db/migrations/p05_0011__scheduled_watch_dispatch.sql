-- Durable scheduler tickets bind work to its original tenant and authorizers.
ALTER TABLE repeat_watch ADD COLUMN created_by TEXT REFERENCES identity_principal(principal_id);
ALTER TABLE repeat_watch ADD COLUMN schedule_generation INTEGER NOT NULL DEFAULT 1;
UPDATE repeat_watch SET created_by = (
    SELECT o.principal_id FROM repeat_operation o
    WHERE o.tenant_id = repeat_watch.tenant_id
      AND json_extract(o.payload_json, '$.watch_id') = repeat_watch.watch_id
      AND json_extract(o.payload_json, '$.change_id') IS NULL
      AND json_extract(o.payload_json, '$.version') = 1
    LIMIT 1
);
CREATE TABLE repeat_scheduled_dispatch (
    dispatch_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    watch_id TEXT NOT NULL,
    due_at TEXT NOT NULL,
    schedule_generation INTEGER NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
    owner_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    state TEXT NOT NULL CHECK(state IN ('pending','running','completed','cancelled','failed')),
    attempt INTEGER NOT NULL DEFAULT 0 CHECK(attempt BETWEEN 0 AND 3),
    dagster_run_id TEXT,
    lease_until TEXT,
    error_code TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE(tenant_id,watch_id,due_at,schedule_generation),
    FOREIGN KEY(tenant_id,watch_id) REFERENCES repeat_watch(tenant_id,watch_id)
);
CREATE INDEX repeat_scheduled_dispatch_active ON repeat_scheduled_dispatch(state,lease_until);
