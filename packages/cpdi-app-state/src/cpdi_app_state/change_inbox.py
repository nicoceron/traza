"""Immutable review history and actor-scoped snapshot pagination for changes."""

from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_text
from cpdi_contracts import ContractViolation, NotFound, canonical_json_dumps, canonical_json_hash
from cpdi_contracts.repeated_work import Change, ChangeHistoryEntry, ChangeRevision


class ChangeInboxRepository:
    def __init__(self, repeated):
        self._repeat = repeated
        self._r = repeated._r

    @staticmethod
    def _entry(value, tenant, event, principal, recorded_at):
        body = dict(
            tenant_id=tenant,
            change_id=value.change_id,
            case_id=value.case_id,
            version=value.version,
            event=event,
            principal_id=principal,
            recorded_at=recorded_at,
            state=value.state,
            owner=value.owner,
            receipt=value.receipt,
            acknowledged_by=value.acknowledged_by,
            acknowledged_at=value.acknowledged_at,
            before_revision=value.before.case_revision,
            after_revision=value.after.case_revision,
            change_sha256=canonical_json_hash(value),
        )
        # Normalize timestamps with the same contract used for the public receipt.
        entry = ChangeHistoryEntry(**body, sha256="0" * 64)
        entry.sha256 = canonical_json_hash(entry.model_dump(mode="json", exclude={"sha256"}))
        return entry

    def record(self, value, event, context):
        entry = self._entry(
            value, context.tenant_id, event, context.principal_id, self._r._guard.now()
        )
        self._r._write().execute(
            "INSERT INTO repeat_change_revision "
            "(tenant_id,change_id,version,case_id,state,owner,event,principal_id,"
            "recorded_at,payload_json,sha256) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                context.tenant_id,
                value.change_id,
                value.version,
                value.case_id,
                value.state,
                value.owner,
                event,
                context.principal_id,
                utc_text(entry.recorded_at),
                canonical_json_dumps(value),
                entry.sha256,
            ),
        )

        if event in {"detected", "recurred"}:
            # Shares the existing repeat command savepoint: history, usage and outbox
            # either all persist or all roll back. P05 performs no network I/O.
            from cpdi_app_state.webhooks import WebhookRepository

            WebhookRepository(self._r).enqueue_change(value.change_id, value.version, context)

    @classmethod
    def decode_revision(cls, row, tenant):
        """Verify immutable bytes without manufacturing a different actor context."""
        value = Change.model_validate_json(row["payload_json"])
        if (value.change_id, value.version, value.case_id, value.state, value.owner) != (
            row["change_id"],
            row["version"],
            row["case_id"],
            row["state"],
            row["owner"],
        ) or row["tenant_id"] != tenant:
            raise ContractViolation(
                "Change history binding changed.", code="CHANGE_HISTORY_INVALID"
            )
        entry = cls._entry(
            value, row["tenant_id"], row["event"], row["principal_id"], row["recorded_at"]
        )
        if row["event"] != "legacy_baseline" and entry.sha256 != row["sha256"]:
            raise ContractViolation("Change history hash changed.", code="CHANGE_HISTORY_INVALID")
        return ChangeRevision(entry=entry, value=value)

    def _revision(self, row, context):
        retained = self.decode_revision(row, context.tenant_id)
        self._repeat._work(retained.value.case_id, context)
        return retained

    def _window(self, context, cursor, filters):
        tenant = self._repeat._scope(context)
        scope = canonical_json_hash({"tenant": tenant, "actor": context.principal_id, **filters})
        highest = self._r._db.execute(
            "SELECT COALESCE(MAX(event_id),0) FROM repeat_change_revision WHERE tenant_id=?",
            (tenant,),
        ).fetchone()[0]
        values = cursor_decode(cursor or None, "change-inbox-v1")
        if values is not None:
            if len(values) != 3 or values[0] != scope or not all(v.isdecimal() for v in values[1:]):
                raise ContractViolation(
                    "Change cursor does not match this query.", code="CURSOR_SCOPE_MISMATCH"
                )
            snapshot, last = map(int, values[1:])
            if not 0 < last <= snapshot <= highest:
                raise ContractViolation("Change cursor is invalid.", code="CURSOR_INVALID")
        else:
            snapshot, last = highest, highest + 1
        return tenant, scope, snapshot, last

    @staticmethod
    def _cursor(scope, snapshot, rows, limit):
        return (
            cursor_encode(
                "change-inbox-v1", [scope, str(snapshot), str(rows[limit - 1]["event_id"])]
            )
            if len(rows) > limit
            else None
        )

    def changes(self, context, *, after="", limit=20, state="all", owner="", case_id=""):
        if state not in {"all", "open", "acknowledged"} or len(owner) > 160 or len(case_id) > 160:
            raise ContractViolation("Invalid change inbox filter.", code="CHANGE_FILTER_INVALID")
        limit = max(1, min(50, limit))
        tenant, scope, snapshot, last = self._window(
            context, after, dict(state=state, owner=owner, case_id=case_id)
        )
        rows = self._r._db.execute(
            "SELECT h.* FROM repeat_change_revision h WHERE tenant_id=? "
            "AND event_id<? AND event_id<=? "
            "AND NOT EXISTS (SELECT 1 FROM repeat_change_revision newer "
            "WHERE newer.tenant_id=h.tenant_id "
            "AND newer.change_id=h.change_id AND newer.event_id>h.event_id AND newer.event_id<=?) "
            "AND (?='all' OR state=?) AND (?='' OR owner=?) AND (?='' OR case_id=?) "
            "ORDER BY event_id DESC LIMIT ?",
            (
                tenant,
                last,
                snapshot,
                snapshot,
                state,
                state,
                owner,
                owner,
                case_id,
                case_id,
                limit + 1,
            ),
        ).fetchall()
        values = [self._revision(row, context).value for row in rows[:limit]]
        return {"items": values, "next_cursor": self._cursor(scope, snapshot, rows, limit)}

    def history(self, change_id, context, *, after="", limit=10):
        self._repeat.change(change_id, context)
        limit = max(1, min(20, limit))
        tenant, scope, snapshot, last = self._window(context, after, {"history": change_id})
        rows = self._r._db.execute(
            "SELECT * FROM repeat_change_revision WHERE tenant_id=? AND change_id=? "
            "AND event_id<? AND event_id<=? ORDER BY event_id DESC LIMIT ?",
            (tenant, change_id, last, snapshot, limit + 1),
        ).fetchall()
        return {
            "items": [self._revision(row, context).entry for row in rows[:limit]],
            "next_cursor": self._cursor(scope, snapshot, rows, limit),
        }

    def revision(self, change_id, version, context):
        self._repeat._scope(context)
        self._repeat.change(change_id, context)
        row = self._r._db.execute(
            "SELECT * FROM repeat_change_revision WHERE tenant_id=? AND change_id=? AND version=?",
            (context.tenant_id, change_id, version),
        ).fetchone()
        if row is None:
            raise NotFound(
                "Change history version was not retained.", code="CHANGE_REVISION_NOT_FOUND"
            )
        return self._revision(row, context)
