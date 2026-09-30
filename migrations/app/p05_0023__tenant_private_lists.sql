-- database: app
-- package: P05
-- migration: p05_0023
-- depends-on: p05_0019
-- reversible: no

-- Tenant-private customer lists. Every table is append-only: metadata revisions,
-- content versions, entry revisions (tombstones included), match keys, command
-- receipts and case-use projections. List content never leaves its tenant and is
-- never written to a shared cache.
CREATE TABLE private_list_revision (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    list_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    status TEXT NOT NULL CHECK(status IN ('active','retired')),
    content_version INTEGER NOT NULL CHECK(content_version>=0),
    retain_until TEXT NOT NULL,
    review_due_on TEXT NOT NULL,
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384),
    PRIMARY KEY(tenant_id,list_id,revision)
);
CREATE TABLE private_list_version (
    tenant_id TEXT NOT NULL,
    list_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>=1),
    list_revision INTEGER NOT NULL,
    actor_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    manifest_sha256 TEXT NOT NULL CHECK(length(manifest_sha256)=64),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=65536),
    PRIMARY KEY(tenant_id,list_id,version),
    UNIQUE(tenant_id,list_id,list_revision),
    FOREIGN KEY(tenant_id,list_id,list_revision)
        REFERENCES private_list_revision(tenant_id,list_id,revision)
);
CREATE TABLE private_list_entry_revision (
    tenant_id TEXT NOT NULL,
    list_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    list_version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','removed')),
    key_sha256 TEXT NOT NULL CHECK(length(key_sha256)=64),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=16384),
    PRIMARY KEY(tenant_id,list_id,entry_id,revision),
    UNIQUE(tenant_id,list_id,entry_id,list_version),
    FOREIGN KEY(tenant_id,list_id,list_version)
        REFERENCES private_list_version(tenant_id,list_id,version)
);
CREATE INDEX private_list_entry_at_version
    ON private_list_entry_revision(tenant_id,list_id,entry_id,list_version DESC);
CREATE INDEX private_list_entry_key
    ON private_list_entry_revision(tenant_id,list_id,key_sha256,list_version DESC);
CREATE TABLE private_list_match_key (
    tenant_id TEXT NOT NULL,
    list_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('co_nit','name')),
    value TEXT NOT NULL CHECK(length(value) BETWEEN 1 AND 400),
    PRIMARY KEY(tenant_id,list_id,entry_id,revision,kind,value),
    FOREIGN KEY(tenant_id,list_id,entry_id,revision)
        REFERENCES private_list_entry_revision(tenant_id,list_id,entry_id,revision)
);
CREATE INDEX private_list_match_lookup ON private_list_match_key(tenant_id,list_id,kind,value);
CREATE TABLE private_list_operation (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    key_hash TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
    request_sha256 TEXT NOT NULL,
    action TEXT NOT NULL,
    list_id TEXT NOT NULL,
    list_revision INTEGER NOT NULL,
    version INTEGER,
    PRIMARY KEY(tenant_id,key_hash),
    FOREIGN KEY(tenant_id,list_id,list_revision)
        REFERENCES private_list_revision(tenant_id,list_id,revision)
);
-- One row per retained private-list check in each case revision, written in the
-- same transaction as the revision. Read-time supersession joins it to the list head.
CREATE TABLE private_list_case_use (
    tenant_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    case_revision INTEGER NOT NULL,
    check_id TEXT NOT NULL,
    list_id TEXT NOT NULL,
    list_version INTEGER NOT NULL CHECK(list_version>=0),
    required INTEGER NOT NULL CHECK(required IN (0,1)),
    evidence_id TEXT NOT NULL,
    evidence_sha256 TEXT NOT NULL CHECK(length(evidence_sha256)=64),
    valid_until TEXT,
    PRIMARY KEY(tenant_id,case_id,case_revision,check_id,evidence_id),
    FOREIGN KEY(tenant_id,case_id,case_revision)
        REFERENCES work_revision(tenant_id,case_id,revision)
);
CREATE INDEX private_list_case_use_list
    ON private_list_case_use(tenant_id,list_id,case_id,case_revision);
CREATE TRIGGER private_list_revision_no_update BEFORE UPDATE ON private_list_revision
BEGIN SELECT RAISE(ABORT,'Private list revisions are immutable'); END;
CREATE TRIGGER private_list_revision_no_delete BEFORE DELETE ON private_list_revision
BEGIN SELECT RAISE(ABORT,'Private list revisions are immutable'); END;
CREATE TRIGGER private_list_version_no_update BEFORE UPDATE ON private_list_version
BEGIN SELECT RAISE(ABORT,'Private list versions are immutable'); END;
CREATE TRIGGER private_list_version_no_delete BEFORE DELETE ON private_list_version
BEGIN SELECT RAISE(ABORT,'Private list versions are immutable'); END;
CREATE TRIGGER private_list_entry_no_update BEFORE UPDATE ON private_list_entry_revision
BEGIN SELECT RAISE(ABORT,'Private list entries are immutable'); END;
CREATE TRIGGER private_list_entry_no_delete BEFORE DELETE ON private_list_entry_revision
BEGIN SELECT RAISE(ABORT,'Private list entries are immutable'); END;
CREATE TRIGGER private_list_match_key_no_update BEFORE UPDATE ON private_list_match_key
BEGIN SELECT RAISE(ABORT,'Private list match keys are immutable'); END;
CREATE TRIGGER private_list_match_key_no_delete BEFORE DELETE ON private_list_match_key
BEGIN SELECT RAISE(ABORT,'Private list match keys are immutable'); END;
CREATE TRIGGER private_list_operation_no_update BEFORE UPDATE ON private_list_operation
BEGIN SELECT RAISE(ABORT,'Private list receipts are immutable'); END;
CREATE TRIGGER private_list_operation_no_delete BEFORE DELETE ON private_list_operation
BEGIN SELECT RAISE(ABORT,'Private list receipts are immutable'); END;
CREATE TRIGGER private_list_case_use_no_update BEFORE UPDATE ON private_list_case_use
BEGIN SELECT RAISE(ABORT,'Private list case uses are immutable'); END;
CREATE TRIGGER private_list_case_use_no_delete BEFORE DELETE ON private_list_case_use
BEGIN SELECT RAISE(ABORT,'Private list case uses are immutable'); END;

-- Administration, screening use and content reading are separate privileges.
-- Only these exact roles gain them; revocation and custom grants are preserved.
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json,'$[#]','private_list:manage')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value='workspace_admin')
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='private_list:manage');
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json,'$[#]','private_list:read')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json) WHERE value IN ('workspace_admin','reviewer'))
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='private_list:read');
UPDATE identity_principal
SET permissions_json=json_insert(permissions_json,'$[#]','private_list:screen')
WHERE EXISTS(SELECT 1 FROM json_each(roles_json)
             WHERE value IN ('workspace_admin','reviewer','analyst'))
AND NOT EXISTS(SELECT 1 FROM json_each(permissions_json) WHERE value='private_list:screen');
