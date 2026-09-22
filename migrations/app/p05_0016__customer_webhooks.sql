CREATE TABLE webhook_subscription (
 subscription_id TEXT PRIMARY KEY,
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 case_id TEXT NOT NULL REFERENCES cases_case(case_id),
 created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
 endpoint_key TEXT NOT NULL,
 endpoint_url TEXT NOT NULL,
 sealed_secret TEXT NOT NULL,
 revoked_at TEXT,
 payload_json TEXT NOT NULL
);
CREATE INDEX webhook_subscription_case ON webhook_subscription(tenant_id,case_id,revoked_at);
CREATE TABLE webhook_delivery (
 delivery_id TEXT PRIMARY KEY,
 subscription_id TEXT NOT NULL REFERENCES webhook_subscription(subscription_id),
 tenant_id TEXT NOT NULL,
 case_id TEXT NOT NULL,
 event_id TEXT NOT NULL,
 revision INTEGER NOT NULL,
 payload TEXT NOT NULL,
 payload_sha256 TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('pending','sending','delivered','dead','cancelled')),
 attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 15),
 redrives INTEGER NOT NULL DEFAULT 0 CHECK(redrives BETWEEN 0 AND 2),
 next_attempt_at TEXT NOT NULL,
 lease_token TEXT,
 lease_until TEXT,
 last_error TEXT,
 last_http_status INTEGER,
 delivered_at TEXT,
 UNIQUE(subscription_id,event_id)
);
CREATE INDEX webhook_delivery_due ON webhook_delivery(state,next_attempt_at,lease_until);
CREATE INDEX webhook_delivery_tenant ON webhook_delivery(tenant_id,delivery_id);
CREATE INDEX webhook_delivery_subscription ON webhook_delivery(subscription_id,state);
CREATE TABLE webhook_attempt (
 delivery_id TEXT NOT NULL REFERENCES webhook_delivery(delivery_id),
 attempt INTEGER NOT NULL,
 lease_token TEXT NOT NULL,
 started_at TEXT NOT NULL,
 completed_at TEXT,
 outcome TEXT NOT NULL,
 http_status INTEGER,
 error_code TEXT,
 response_sha256 TEXT,
 PRIMARY KEY(delivery_id,attempt)
);
CREATE TABLE webhook_operation (
 tenant_id TEXT NOT NULL,
 key_hash TEXT NOT NULL,
 actor_id TEXT NOT NULL,
 request_hash TEXT NOT NULL,
 payload_json TEXT NOT NULL,
 PRIMARY KEY(tenant_id,key_hash)
);

UPDATE identity_principal SET permissions_json=json_insert(permissions_json,'$[#]','webhook:manage')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value='workspace_admin')
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='webhook:manage');
