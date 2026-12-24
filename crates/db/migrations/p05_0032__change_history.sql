-- Preserve only the current legacy snapshot. Earlier review events are not invented.
CREATE TABLE repeat_change_revision (
 event_id INTEGER PRIMARY KEY AUTOINCREMENT,
 tenant_id TEXT NOT NULL,
 change_id TEXT NOT NULL,
 version INTEGER NOT NULL CHECK(version > 0),
 case_id TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('open','acknowledged')),
 owner TEXT NOT NULL,
 event TEXT NOT NULL CHECK(event IN ('legacy_baseline','detected','reviewed','recurred')),
 principal_id TEXT,
 recorded_at TEXT,
 payload_json TEXT NOT NULL CHECK(length(payload_json) <= 4194304),
 sha256 TEXT,
 UNIQUE(tenant_id,change_id,version),
 FOREIGN KEY(tenant_id,change_id) REFERENCES repeat_change(tenant_id,change_id),
 CHECK((event='legacy_baseline' AND principal_id IS NULL AND recorded_at IS NULL AND sha256 IS NULL)
    OR (event!='legacy_baseline' AND principal_id IS NOT NULL AND recorded_at IS NOT NULL AND length(sha256)=64))
);
INSERT INTO repeat_change_revision
 (tenant_id,change_id,version,case_id,state,owner,event,payload_json)
SELECT tenant_id,change_id,version,json_extract(payload_json,'$.case_id'),
 json_extract(payload_json,'$.state'),json_extract(payload_json,'$.owner'),
 'legacy_baseline',payload_json FROM repeat_change
ORDER BY cpdi_utc_deadline(json_extract(payload_json,'$.created_at')),tenant_id,change_id;
CREATE INDEX repeat_change_revision_inbox ON repeat_change_revision(tenant_id,event_id DESC);
CREATE INDEX repeat_change_revision_history ON repeat_change_revision(tenant_id,change_id,event_id DESC);
CREATE TRIGGER repeat_change_revision_immutable_update BEFORE UPDATE ON repeat_change_revision
BEGIN SELECT RAISE(ABORT,'CHANGE_HISTORY_IMMUTABLE'); END;
CREATE TRIGGER repeat_change_revision_immutable_delete BEFORE DELETE ON repeat_change_revision
BEGIN SELECT RAISE(ABORT,'CHANGE_HISTORY_IMMUTABLE'); END;
