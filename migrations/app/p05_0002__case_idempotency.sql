-- database: app
-- package: P05
-- migration: p05_0002
-- depends-on: p05_0001
-- reversible: no

ALTER TABLE cases_case ADD COLUMN idempotency_key_hash TEXT;
ALTER TABLE cases_case ADD COLUMN request_hash TEXT;
CREATE UNIQUE INDEX cases_case_idempotency_idx
    ON cases_case(tenant_id, idempotency_key_hash)
    WHERE idempotency_key_hash IS NOT NULL;

ALTER TABLE cases_case_note ADD COLUMN idempotency_key_hash TEXT;
ALTER TABLE cases_case_note ADD COLUMN request_hash TEXT;
CREATE UNIQUE INDEX cases_note_idempotency_idx
    ON cases_case_note(tenant_id, idempotency_key_hash)
    WHERE idempotency_key_hash IS NOT NULL;
