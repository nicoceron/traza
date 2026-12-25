-- Addresses that a workspace adds to receive its messages, besides those its operator approved.
CREATE TABLE webhook_address (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 endpoint_key TEXT NOT NULL,
 url TEXT NOT NULL,
 created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
 created_at TEXT NOT NULL,
 removed_at TEXT,
 PRIMARY KEY(tenant_id,endpoint_key)
);

-- Messages about every case of a workspace, also about the ones it opens later.
CREATE TABLE webhook_rule (
 rule_id TEXT PRIMARY KEY,
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 endpoint_key TEXT NOT NULL,
 endpoint_url TEXT NOT NULL,
 event_type TEXT NOT NULL,
 title TEXT NOT NULL,
 sealed_secret TEXT NOT NULL,
 created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
 created_at TEXT NOT NULL,
 revoked_at TEXT
);
CREATE INDEX webhook_rule_tenant ON webhook_rule(tenant_id,event_type) WHERE revoked_at IS NULL;

-- What a rule subscribed. A case that somebody took out of it stays out.
CREATE TABLE webhook_rule_subscription (
 subscription_id TEXT PRIMARY KEY REFERENCES webhook_subscription(subscription_id),
 rule_id TEXT NOT NULL REFERENCES webhook_rule(rule_id),
 case_id TEXT NOT NULL,
 UNIQUE(rule_id,case_id)
);
