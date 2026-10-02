"""SQL-filtered live unfinished work over existing persisted owners.

Creation ordering and per-table high waters prevent later/backdated inserts from
joining a cursor. Current status and authorization are re-evaluated each page;
this is not a historical execution-state snapshot or an approximate total.
"""

# SQL fragments/table names below are closed code constants; every request value is bound.
# ruff: noqa: S608

from datetime import datetime, timedelta

from cpdi_app_state.investigations import InvestigationRepository
from cpdi_app_state.repeated_work import RepeatedWorkRepository
from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_text
from cpdi_app_state.workflows import WorkflowRepository
from cpdi_app_state.workspace import _CASE_VISIBLE, _micro
from cpdi_contracts import (
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    ResourceRef,
    canonical_json_hash,
)
from cpdi_contracts.unfinished_work import (
    BatchPendingRun,
    InvestigationPendingRun,
    ReportPendingRun,
    RunFilters,
    UnfinishedWorkPage,
    WatchPendingRun,
)

_TABLES = (
    "investigation_run",
    "repeat_batch",
    "repeat_scheduled_dispatch",
    "reports_report_request",
    "work_report",
)
_PERMISSIONS = {
    "investigation": ("investigation:read",),
    "batch": ("case:read",),
    "watch": ("case:read",),
    "case_report": ("case:read", "report:read"),
}


class UnfinishedWorkRepository:
    def __init__(self, repository):
        self._r = repository

    def _scope(self, context):
        tenant = self._r._tenant_context(context)
        principal = self._r._context_principal()
        if (
            self._r._db.execute(
                "SELECT 1 FROM identity_tenant WHERE tenant_id=? AND status='active'", (tenant,)
            ).fetchone()
            is None
        ):
            raise Forbidden("The workspace is unavailable.", code="WORKSPACE_UNAVAILABLE")
        resource = ResourceRef(resource_type="workspace_runs", resource_id=tenant, tenant_id=tenant)
        readable = [
            kind
            for kind, actions in _PERMISSIONS.items()
            if all(self._r.authorize(principal, action, resource).allowed for action in actions)
        ]
        if not readable:
            raise Forbidden("No execution category can be read.", code="PERMISSION_DENIED")
        return tenant, readable

    def _bounds(self, tenant, anchor, now):
        maximum = [
            self._r._db.execute(
                f"SELECT COALESCE(MAX(rowid),0) FROM {table} WHERE tenant_id=?",
                (tenant,),
            ).fetchone()[0]
            for table in _TABLES
        ]
        if not anchor:
            return now, maximum
        try:
            if len(anchor) != 9:
                raise ValueError()
            as_of = datetime.fromisoformat(anchor[0])
            bounds = [int(value) for value in anchor[1:6]]
            if (
                as_of.tzinfo is None
                or not now - timedelta(minutes=60) <= as_of <= now
                or any(not 0 <= bound <= high for bound, high in zip(bounds, maximum, strict=True))
            ):
                raise ValueError()
            last_at = datetime.fromisoformat(anchor[6])
            if last_at.tzinfo is None or _micro(last_at) != anchor[6]:
                raise ValueError()
            if anchor[7] not in _PERMISSIONS:
                raise ValueError()
            return as_of, bounds
        except (ValueError, TypeError):
            raise ContractViolation(
                "Refresh this unfinished-work page.", code="WORKSPACE_RUN_CURSOR_INVALID"
            ) from None

    def list(self, filters: RunFilters, context, *, limit=5, cursor=None):
        tenant, readable = self._scope(context)
        if not 1 <= limit <= 50:
            raise ContractViolation("Invalid page size.", code="WORKSPACE_RUN_QUERY_INVALID")
        if filters.kind is not None and filters.kind not in readable:
            raise Forbidden("This execution category cannot be read.", code="PERMISSION_DENIED")
        selected = [filters.kind] if filters.kind else readable
        scope = "unfinished-work:" + canonical_json_hash(
            {
                "tenant": tenant,
                "actor": context.principal_id,
                "filters": filters.model_dump(mode="json"),
                "readable": readable,
            }
        )
        anchor = cursor_decode(cursor, scope)
        now = self._r._guard.now()
        as_of, bounds = self._bounds(tenant, anchor, now)
        args = {"tenant": tenant, "now": _micro(now), "asof": _micro(as_of), "limit": limit + 1}
        args.update({f"high{i}": value for i, value in enumerate(bounds)})
        case_visible = _CASE_VISIBLE.format(t="c")
        queries = {
            "investigation": """
              SELECT 'investigation' AS kind, r.run_id AS identity,
                cpdi_utc_deadline(r.created_at) AS created_at
              FROM investigation_run r WHERE r.tenant_id=:tenant AND r.rowid<=:high0
                AND r.state IN ('queued','running')
            """,
            "batch": """
              SELECT 'batch' AS kind,b.batch_id AS identity,
                cpdi_utc_deadline(json_extract(b.payload_json,'$.created_at')) AS created_at
              FROM repeat_batch b WHERE b.tenant_id=:tenant AND b.rowid<=:high1
                AND json_extract(b.payload_json,'$.state') IN ('queued','running')
                AND NOT EXISTS (SELECT 1 FROM json_each(b.payload_json,'$.items') item
                  WHERE NOT EXISTS (SELECT 1 FROM cases_case c
                    WHERE c.tenant_id=b.tenant_id AND c.case_id=json_extract(item.value,'$.case_id')
                    AND """
            + case_visible
            + "))",
            "watch": """
              SELECT 'watch' AS kind,d.dispatch_id AS identity,
                cpdi_utc_deadline(d.created_at) AS created_at
              FROM repeat_scheduled_dispatch d JOIN repeat_watch w
                ON w.tenant_id=d.tenant_id AND w.watch_id=d.watch_id
              JOIN cases_case c ON c.tenant_id=w.tenant_id
                AND c.case_id=json_extract(w.payload_json,'$.case_id')
              WHERE d.tenant_id=:tenant AND d.rowid<=:high2
                AND d.state IN ('pending','running') AND """
            + case_visible,
            "case_report": """
              SELECT 'case_report' AS kind,r.report_id AS identity,
                cpdi_utc_deadline(json_extract(r.payload_json,'$.created_at')) AS created_at
              FROM reports_report_request r JOIN work_report w
                ON w.tenant_id=r.tenant_id AND w.report_id=r.report_id
              JOIN cases_case c ON c.tenant_id=w.tenant_id AND c.case_id=w.case_id
              WHERE r.tenant_id=:tenant AND r.rowid<=:high3 AND w.rowid<=:high4
                AND r.status IN ('pending','running') AND """
            + case_visible,
        }
        sql = (
            "SELECT * FROM ("
            + " UNION ALL ".join(queries[kind] for kind in selected)
            + ") WHERE created_at<=:asof"
        )
        if anchor:
            sql += " AND (created_at,kind,identity)<(:last_at,:last_kind,:last_id)"
            args.update(last_at=anchor[6], last_kind=anchor[7], last_id=anchor[8])
        rows = self._r._db.execute(
            sql + " ORDER BY created_at DESC,kind DESC,identity DESC LIMIT :limit", args
        ).fetchall()
        items = [self._item(row, context) for row in rows[:limit]]
        following = None
        if len(rows) > limit:
            tail = rows[limit - 1]
            following = cursor_encode(
                scope,
                [
                    utc_text(as_of),
                    *map(str, bounds),
                    tail["created_at"],
                    tail["kind"],
                    tail["identity"],
                ],
            )
        return UnfinishedWorkPage(
            items=items, next_cursor=following, as_of=as_of, readable_kinds=readable
        )

    def _item(self, row, context):
        identity, kind = row["identity"], row["kind"]
        common = dict(resource_id=identity, tenant_id=context.tenant_id)
        if kind == "investigation":
            owner = InvestigationRepository(self._r)
            run = owner.run(identity, context)
            investigation = owner.get(run.investigation_id, context, run.plan_version)
            if investigation.plan.sha256 != run.plan_sha256:
                raise IntegrityFailure("Run plan differs.", code="WORKSPACE_RUN_INTEGRITY")
            item = InvestigationPendingRun(
                **common,
                title=investigation.title,
                state=run.state,
                created_at=run.created_at,
                updated_at=run.updated_at,
                owner_id=run.created_by,
                owner_basis="creator",
                investigation_id=run.investigation_id,
                version=run.version,
                plan_version=run.plan_version,
                plan_sha256=run.plan_sha256,
            )
        elif kind == "batch":
            batch = RepeatedWorkRepository(self._r).batch(identity, context)
            item = BatchPendingRun(
                **common,
                title=batch.title,
                state=batch.state,
                created_at=batch.created_at,
                updated_at=batch.updated_at,
                owner_id=None,
                owner_basis="not_recorded",
                version=batch.version,
            )
        elif kind == "watch":
            occurrence = RepeatedWorkRepository(self._r).scheduled_occurrence(identity, context)
            item = WatchPendingRun(
                **common,
                title=occurrence.title,
                state=occurrence.state,
                created_at=occurrence.created_at,
                updated_at=None,
                owner_id=occurrence.owner_id,
                owner_basis="occurrence_owner",
                watch_id=occurrence.watch_id,
                case_id=occurrence.case_id,
                due_at=occurrence.due_at,
                attempt=occurrence.attempt,
                configuration_current=occurrence.configuration_current,
            )
        else:
            binding = self._r._db.execute(
                "SELECT case_id,revision FROM work_report WHERE tenant_id=? AND report_id=?",
                (context.tenant_id, identity),
            ).fetchone()
            work = WorkflowRepository(self._r).get(binding["case_id"], context, binding["revision"])
            report = self._r.get_report(identity, context)
            item = ReportPendingRun(
                **common,
                title=work.title,
                state=report.status,
                created_at=report.created_at,
                updated_at=report.updated_at,
                owner_id=report.requested_by,
                owner_basis="requester",
                case_id=work.case_id,
                revision=work.revision,
                work_sha256=work.sha256,
                version=report.version,
            )
        if _micro(item.created_at) != row["created_at"]:
            raise IntegrityFailure("Run creation binding differs.", code="WORKSPACE_RUN_INTEGRITY")
        return item
