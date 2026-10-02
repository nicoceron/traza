-- Add exact immutable change binding to the existing webhook outbox; no backfill.
CREATE TABLE webhook_change_binding (
    delivery_id TEXT PRIMARY KEY REFERENCES webhook_delivery(delivery_id),
    tenant_id TEXT NOT NULL,
    change_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version > 0),
    FOREIGN KEY(tenant_id,change_id,version)
        REFERENCES repeat_change_revision(tenant_id,change_id,version)
);
CREATE INDEX webhook_change_delivery
    ON webhook_change_binding(tenant_id,change_id,delivery_id);
CREATE TRIGGER webhook_change_binding_immutable_update
BEFORE UPDATE ON webhook_change_binding
BEGIN SELECT RAISE(ABORT,'WEBHOOK_CHANGE_BINDING_IMMUTABLE'); END;
CREATE TRIGGER webhook_change_binding_immutable_delete
BEFORE DELETE ON webhook_change_binding
BEGIN SELECT RAISE(ABORT,'WEBHOOK_CHANGE_BINDING_IMMUTABLE'); END;
