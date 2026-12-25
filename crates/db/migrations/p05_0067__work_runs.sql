-- Batches that Traza goes on with by itself, with the access of whoever started them.
CREATE TABLE work_batch_run (
 tenant_id TEXT NOT NULL,
 batch_id TEXT NOT NULL,
 asked_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
 asked_at TEXT NOT NULL,
 ended_at TEXT,
 stopped_code TEXT,
 PRIMARY KEY(tenant_id,batch_id),
 FOREIGN KEY(tenant_id,batch_id) REFERENCES repeat_batch(tenant_id,batch_id)
);
CREATE INDEX work_batch_run_open ON work_batch_run(asked_at) WHERE ended_at IS NULL;

-- What people wrote in each row of a batch before it became a case.
CREATE TABLE work_batch_source (
 tenant_id TEXT NOT NULL,
 batch_id TEXT NOT NULL,
 file_name TEXT,
 rows_json TEXT NOT NULL CHECK(length(rows_json) <= 262144),
 PRIMARY KEY(tenant_id,batch_id),
 FOREIGN KEY(tenant_id,batch_id) REFERENCES repeat_batch(tenant_id,batch_id)
);
