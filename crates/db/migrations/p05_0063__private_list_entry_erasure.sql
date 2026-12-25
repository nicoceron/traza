-- database: app
-- package: P05
-- migration: p05_0063
-- depends-on: p05_0036
-- reversible: no

-- One person or company can be erased from every version of a list while the rest of it stays
-- in use. The receipt comes first; only then may the revisions of that one entry become
-- tombstones and its match keys be deleted. Seals, keys and versions stay, so the digest of
-- every version can still be checked.
CREATE TABLE private_list_entry_erasure (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    list_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    list_revision INTEGER NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    erased_at TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=8192),
    PRIMARY KEY(tenant_id,list_id,entry_id),
    FOREIGN KEY(tenant_id,list_id,list_revision)
        REFERENCES private_list_revision(tenant_id,list_id,revision)
);
CREATE TRIGGER private_list_entry_erasure_no_update BEFORE UPDATE ON private_list_entry_erasure
BEGIN SELECT RAISE(ABORT,'Private list erasure receipts are immutable'); END;
CREATE TRIGGER private_list_entry_erasure_no_delete BEFORE DELETE ON private_list_entry_erasure
BEGIN SELECT RAISE(ABORT,'Private list erasure receipts are immutable'); END;

DROP TRIGGER private_list_entry_no_update;
CREATE TRIGGER private_list_entry_no_update BEFORE UPDATE ON private_list_entry_revision
WHEN NOT (
    NEW.payload_json='{"purged":true}' AND OLD.payload_json<>'{"purged":true}'
    AND NEW.tenant_id=OLD.tenant_id AND NEW.list_id=OLD.list_id
    AND NEW.entry_id=OLD.entry_id AND NEW.revision=OLD.revision
    AND NEW.list_version=OLD.list_version AND NEW.status=OLD.status
    AND NEW.key_sha256=OLD.key_sha256 AND NEW.sha256=OLD.sha256
    AND (EXISTS(SELECT 1 FROM private_list_purge p
            WHERE p.tenant_id=OLD.tenant_id AND p.list_id=OLD.list_id)
        OR EXISTS(SELECT 1 FROM private_list_entry_erasure x WHERE x.tenant_id=OLD.tenant_id
            AND x.list_id=OLD.list_id AND x.entry_id=OLD.entry_id))
)
BEGIN SELECT RAISE(ABORT,'Private list entries are immutable outside receipted purge'); END;

DROP TRIGGER private_list_match_key_no_delete;
CREATE TRIGGER private_list_match_key_no_delete BEFORE DELETE ON private_list_match_key
WHEN NOT EXISTS(SELECT 1 FROM private_list_purge p
        WHERE p.tenant_id=OLD.tenant_id AND p.list_id=OLD.list_id)
    AND NOT EXISTS(SELECT 1 FROM private_list_entry_erasure x WHERE x.tenant_id=OLD.tenant_id
        AND x.list_id=OLD.list_id AND x.entry_id=OLD.entry_id)
BEGIN SELECT RAISE(ABORT,'Private list match keys require a purge receipt'); END;

CREATE TRIGGER private_list_erased_entry_no_reinsert BEFORE INSERT ON private_list_entry_revision
WHEN EXISTS(SELECT 1 FROM private_list_entry_erasure x WHERE x.tenant_id=NEW.tenant_id
    AND x.list_id=NEW.list_id AND x.entry_id=NEW.entry_id)
BEGIN SELECT RAISE(ABORT,'Erased private list content cannot return'); END;
CREATE TRIGGER private_list_erased_key_no_reinsert BEFORE INSERT ON private_list_match_key
WHEN EXISTS(SELECT 1 FROM private_list_entry_erasure x WHERE x.tenant_id=NEW.tenant_id
    AND x.list_id=NEW.list_id AND x.entry_id=NEW.entry_id)
BEGIN SELECT RAISE(ABORT,'Erased private list match keys cannot return'); END;
