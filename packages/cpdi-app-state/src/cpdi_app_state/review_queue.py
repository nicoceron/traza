"""Complete-library SQL queue ranking over verified, transactionally derived revisions."""

from datetime import UTC, datetime, timedelta
from functools import wraps

from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    Forbidden,
    IntegrityFailure,
    NotFound,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.policy import DEFAULT_PRIORITY_RULE, PRIORITY_TIERS, priority_category
from cpdi_contracts.review_queue import (
    AcknowledgeReview,
    QueueBackfillResult,
    QueueFilters,
    QueueItem,
    QueuePage,
    QueueProjection,
    ReviewAcknowledgement,
    project_review,
)
from cpdi_contracts.workflows import WorkRevision

_CONDITIONS = {
    "mandatory_evidence": "missing_required+stale_required>0",
    "candidate_findings": "candidate_findings>0",
}
# Fixed SQL from the closed rule registry: each case's own pinned rule selects its tier.
_TIER_SQL = (
    "CASE priority_rule "
    + " ".join(
        f"WHEN '{rule}' THEN CASE WHEN {_CONDITIONS[first]} THEN 0 "
        f"WHEN {_CONDITIONS[second]} THEN 1 ELSE 2 END"
        for rule, (first, second, _routine) in PRIORITY_TIERS.items()
    )
    + " END"
)


def _queue_time(value):
    """Fixed microseconds preserve exact lexical ordering, including whole seconds."""
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _atomic(function):
    @wraps(function)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT review_queue_command")
        try:
            result = function(self, *args, **kwargs)
            db.execute("RELEASE review_queue_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO review_queue_command")
            db.execute("RELEASE review_queue_command")
            raise

    return invoke


class ReviewQueueRepository:
    def __init__(self, repository):
        self._r = repository

    def _scope(self, context, action="case:read"):
        tenant = self._r._tenant_context(context)
        self._r._require(action, "case_collection", tenant, tenant)
        self._r._context_matches(context)
        return tenant

    def _verified_work(self, row):
        try:
            work = WorkRevision.model_validate_json(row["payload_json"])
            if (
                work.tenant_id,
                work.case_id,
                work.revision,
                work.sha256,
                work.kind,
                work.content.owner,
                utc_text(work.updated_at),
            ) != (
                row["tenant_id"],
                row["case_id"],
                row["revision"],
                row["sha256"],
                row["kind"],
                row["owner_id"],
                row["updated_at"],
            ):
                raise ValueError("WORK_BINDING_INVALID")
            if work.revision > 1:
                previous = self._r._db.execute(
                    "SELECT sha256 FROM work_revision WHERE tenant_id=? AND case_id=? AND "
                    "revision=?",
                    (work.tenant_id, work.case_id, work.revision - 1),
                ).fetchone()
                if previous is None or previous[0] != work.previous_sha256:
                    raise ValueError("WORK_CHAIN_INVALID")
            return work
        except (ValueError, TypeError):
            raise IntegrityFailure(
                "Retained workflow failed projection verification.", code="REVIEW_QUEUE_INTEGRITY"
            ) from None

    def project(self, work: WorkRevision):
        """Called only in the same transaction after the authoritative revision insert."""
        self._r._write()
        current = self._r._guard.context
        principal = self._r._context_principal()
        if principal.principal_type == "internal_service" and current.tenant_id is None:
            self._r._require("internal:review_queue_backfill", "review_queue", "projection", None)
        else:
            if current.tenant_id != work.tenant_id:
                raise Forbidden("Projection belongs to another tenant.")
            # A tenant-bound internal service writes only through decision expiry.
            self._r._require(
                "internal:decision_expiry"
                if principal.principal_type == "internal_service"
                else "case:write",
                "case",
                work.case_id,
                work.tenant_id,
            )
        row = self._r._db.execute(
            "SELECT * FROM work_revision WHERE tenant_id=? AND case_id=? AND revision=?",
            (work.tenant_id, work.case_id, work.revision),
        ).fetchone()
        if row is None or self._verified_work(row) != work:
            raise IntegrityFailure(
                "Projection must bind an exact retained revision.", code="REVIEW_QUEUE_INTEGRITY"
            )
        value = project_review(work)
        existing = self._r._db.execute(
            "SELECT payload_json FROM review_queue_projection WHERE tenant_id=? AND case_id=? "
            "AND revision=?",
            (work.tenant_id, work.case_id, work.revision),
        ).fetchone()
        if existing:
            if QueueProjection.model_validate_json(existing[0]) != value:
                raise IntegrityFailure(
                    "Projection conflicts with retained work.", code="REVIEW_QUEUE_INTEGRITY"
                )
            return
        cursor = self._r._db.execute(
            "INSERT INTO "
            "review_queue_projection(tenant_id,case_id,revision,work_sha256,kind,title,owner_id,"
            "review_state,updated_at,decision_expires_on,candidate_findings,payload_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                work.tenant_id,
                work.case_id,
                work.revision,
                work.sha256,
                work.kind,
                work.title,
                work.content.owner,
                value.review_state,
                _queue_time(work.updated_at),
                value.decision_expires_on.isoformat() if value.decision_expires_on else None,
                value.candidate_findings,
                canonical_json_dumps(value),
            ),
        )
        for window in value.windows:
            self._r._db.execute(
                "INSERT INTO review_queue_evidence VALUES(?,?,?,?,?)",
                (
                    cursor.lastrowid,
                    window.check_id,
                    int(window.missing),
                    _queue_time(window.observed_from) if window.observed_from else None,
                    _queue_time(window.valid_until) if window.valid_until else None,
                ),
            )
        for task in value.tasks:
            self._r._db.execute(
                "INSERT INTO review_queue_task VALUES(?,?,?,?)",
                (
                    cursor.lastrowid,
                    task.task_id,
                    task.owner,
                    task.due_date.isoformat() if task.due_date else None,
                ),
            )

    def _pending(self, tenant=None):
        return (
            self._r._db.execute(
                "SELECT 1 FROM work_revision w WHERE (? IS NULL OR w.tenant_id=?) "
                "AND w.revision=(SELECT MAX(v.revision) FROM work_revision v WHERE "
                "v.tenant_id=w.tenant_id AND v.case_id=w.case_id)"
                "AND NOT EXISTS(SELECT 1 FROM review_queue_projection p WHERE "
                "p.tenant_id=w.tenant_id AND p.case_id=w.case_id AND p.revision=w.revision) "
                "LIMIT 1",
                (tenant, tenant),
            ).fetchone()
            is not None
        )

    @_atomic
    def backfill(self, context, limit=100):
        self._r._context_matches(context)
        principal = self._r._context_principal()
        if context.tenant_id is not None or principal.principal_type != "internal_service":
            raise Forbidden(
                "Only the internal service can index retained workflows.",
                code="REVIEW_QUEUE_INTERNAL_REQUIRED",
            )
        self._r._require("internal:review_queue_backfill", "review_queue", "projection", None)
        if not 1 <= limit <= 100:
            raise ContractViolation("Backfill batch must contain between one and 100 cases.")
        rows = self._r._db.execute(
            "SELECT w.* FROM work_revision w WHERE w.revision=(SELECT MAX(v.revision) FROM "
            "work_revision v WHERE v.tenant_id=w.tenant_id AND v.case_id=w.case_id)"
            "AND NOT EXISTS(SELECT 1 FROM review_queue_projection p WHERE "
            "p.tenant_id=w.tenant_id AND p.case_id=w.case_id AND p.revision=w.revision)"
            "ORDER BY w.tenant_id,w.case_id LIMIT ?",
            (limit,),
        ).fetchall()
        for row in rows:
            self.project(self._verified_work(row))
        return QueueBackfillResult(processed=len(rows), remaining=self._pending())

    def _ranked(self, tenant, actor, as_of, watermark, now):
        # Filtering and sorting happen over the full SQL relation before pagination.
        return (
            """
        WITH available AS (
          SELECT p.*,
            (SELECT count(*) FROM review_queue_evidence e WHERE e.sequence=p.sequence AND
              (e.missing=1 OR e.observed_from>:asof)) AS missing_required,
            (SELECT count(*) FROM review_queue_evidence e WHERE e.sequence=p.sequence AND
              e.missing=0 AND e.observed_from<=:asof AND e.valid_until<=:asof)
            + (SELECT count(*) FROM review_queue_evidence e WHERE e.sequence=p.sequence AND
              e.missing=0 AND e.observed_from<=:asof AND e.valid_until>:asof AND EXISTS(
                SELECT 1 FROM private_list_case_use u WHERE u.tenant_id=p.tenant_id AND
                u.case_id=p.case_id AND u.case_revision=p.revision AND u.check_id=e.check_id
                AND u.required=1 AND NOT EXISTS(
                  SELECT 1 FROM private_list_revision h WHERE h.tenant_id=u.tenant_id AND
                  h.list_id=u.list_id AND h.revision=(SELECT MAX(r.revision) FROM
                  private_list_revision r WHERE r.tenant_id=u.tenant_id AND r.list_id=u.list_id)
                  AND h.status='active' AND h.content_version=u.list_version AND
                  h.retain_until>=:day AND h.review_due_on>=:day))) AS stale_required,
            (SELECT count(*) FROM review_queue_task t WHERE t.sequence=p.sequence AND
            t.due_date<:day) AS overdue_tasks,
            EXISTS(SELECT 1 FROM review_queue_task t WHERE t.sequence=p.sequence AND
            t.owner_id=:actor) AS assigned_to_me,
            (p.decision_expires_on IS NOT NULL AND p.decision_expires_on<=:day) AS decision_expired,
            COALESCE(json_extract(p.payload_json,'$.priority_rule'),:default_rule) AS priority_rule
          FROM review_queue_projection p
          WHERE p.tenant_id=:tenant AND p.sequence<=:watermark
            AND p.revision=(SELECT MAX(v.revision) FROM review_queue_projection v
              WHERE v.tenant_id=p.tenant_id AND v.case_id=p.case_id AND v.sequence<=:watermark)
            AND EXISTS(SELECT 1 FROM identity_tenant t WHERE t.tenant_id=p.tenant_id AND
            t.status='active')
            AND NOT EXISTS(SELECT 1 FROM cases_active_quarantine q WHERE q.tenant_id=p.tenant_id
            AND q.case_id=p.case_id)
            AND NOT EXISTS(SELECT 1 FROM lifecycle_case l WHERE l.tenant_id=p.tenant_id AND
            l.case_id=p.case_id
              AND (l.access='restricted' OR
                   cpdi_utc_deadline(l.retain_until)<=cpdi_utc_deadline(:now)))
        ), ranked AS (
          SELECT a.*,
            """  # noqa: S608 - fixed tier SQL from the closed rule registry; values are bound
            + _TIER_SQL
            + """ AS priority_rank,
            EXISTS(SELECT 1 FROM review_queue_acknowledgement k WHERE k.tenant_id=a.tenant_id AND
            k.case_id=a.case_id
              AND k.revision=a.revision AND k.principal_id=:actor AND
            k.missing_required=a.missing_required
              AND k.stale_required=a.stale_required AND k.overdue_tasks=a.overdue_tasks
              AND k.decision_expired=a.decision_expired AND k.acknowledged_at<=:asof) AS
            acknowledged
          FROM available a
        )
        """,
            dict(
                tenant=tenant,
                actor=actor,
                asof=_queue_time(as_of),
                day=as_of.date().isoformat(),
                watermark=watermark,
                now=_queue_time(now),
                default_rule=DEFAULT_PRIORITY_RULE,
            ),
        )

    def _item(self, row):
        try:
            value = QueueProjection.model_validate_json(row["payload_json"])
            bindings = (
                value.tenant_id,
                value.case_id,
                value.revision,
                value.work_sha256,
                value.kind,
                value.title,
                value.owner,
                value.review_state,
                _queue_time(value.updated_at),
                value.candidate_findings,
                value.decision_expires_on.isoformat() if value.decision_expires_on else None,
            )
            if bindings != tuple(
                row[key]
                for key in (
                    "tenant_id",
                    "case_id",
                    "revision",
                    "work_sha256",
                    "kind",
                    "title",
                    "owner_id",
                    "review_state",
                    "updated_at",
                    "candidate_findings",
                    "decision_expires_on",
                )
            ):
                raise ValueError("QUEUE_BINDING_INVALID")
            source = self._r._db.execute(
                "SELECT * FROM work_revision WHERE tenant_id=? AND case_id=? AND revision=?",
                (value.tenant_id, value.case_id, value.revision),
            ).fetchone()
            if source is None or project_review(self._verified_work(source)) != value:
                raise ValueError("QUEUE_WORK_MISMATCH")
            windows = [
                (
                    w.check_id,
                    int(w.missing),
                    _queue_time(w.observed_from) if w.observed_from else None,
                    _queue_time(w.valid_until) if w.valid_until else None,
                )
                for w in value.windows
            ]
            actual = [
                tuple(item)
                for item in self._r._db.execute(
                    "SELECT check_id,missing,observed_from,valid_until FROM "
                    "review_queue_evidence WHERE sequence=? ORDER BY check_id",
                    (row["sequence"],),
                )
            ]
            if sorted(windows) != actual:
                raise ValueError("QUEUE_WINDOW_MISMATCH")
            tasks = sorted(
                (t.task_id, t.owner, t.due_date.isoformat() if t.due_date else None)
                for t in value.tasks
            )
            actual_tasks = [
                tuple(item)
                for item in self._r._db.execute(
                    "SELECT task_id,owner_id,due_date FROM review_queue_task WHERE sequence=? "
                    "ORDER BY task_id",
                    (row["sequence"],),
                )
            ]
            if tasks != actual_tasks:
                raise ValueError("QUEUE_TASK_MISMATCH")
            rule = value.priority_rule or DEFAULT_PRIORITY_RULE
            tier, category = priority_category(
                rule,
                mandatory_gaps=row["missing_required"] + row["stale_required"],
                candidate_findings=value.candidate_findings,
            )
            if (row["priority_rule"], row["priority_rank"]) != (rule, tier):
                raise ValueError("QUEUE_PRIORITY_MISMATCH")
        except (ValueError, TypeError, KeyError):
            raise IntegrityFailure(
                "Review projection failed verification.", code="REVIEW_QUEUE_INTEGRITY"
            ) from None
        attention = dict(
            work_sha256=value.work_sha256,
            missing_required=row["missing_required"],
            stale_required=row["stale_required"],
            overdue_tasks=row["overdue_tasks"],
            decision_expired=bool(row["decision_expired"]),
        )
        return QueueItem(
            tenant_id=value.tenant_id,
            case_id=value.case_id,
            revision=value.revision,
            work_sha256=value.work_sha256,
            kind=value.kind,
            title=value.title,
            owner=value.owner,
            review_state=value.review_state,
            updated_at=value.updated_at,
            priority=category,
            priority_rule=rule,
            priority_tier=tier,
            missing_required=row["missing_required"],
            stale_required=row["stale_required"],
            candidate_findings=value.candidate_findings,
            identity_reviews_pending=value.identity_reviews_pending,
            overdue_tasks=row["overdue_tasks"],
            decision_expired=bool(row["decision_expired"]),
            tasks=value.tasks,
            assigned_to_me=bool(row["assigned_to_me"]),
            acknowledged=bool(row["acknowledged"]),
            attention_sha256=canonical_json_hash(attention),
        )

    def list(self, filters: QueueFilters, context, *, limit=20, cursor=None):
        tenant = self._scope(context)
        if not 1 <= limit <= 50:
            raise ContractViolation("Invalid queue page.", code="REVIEW_QUEUE_QUERY_INVALID")
        if self._pending(tenant):
            raise DependencyUnavailable(
                "The complete case queue is still being indexed.", code="REVIEW_QUEUE_INDEX_PENDING"
            )
        scope = f"review-queue:{tenant}:{context.principal_id}:{canonical_json_hash(filters)}"
        anchor = cursor_decode(cursor, scope)
        now = self._r._guard.now()
        maximum = self._r._db.execute(
            "SELECT COALESCE(MAX(sequence),0) FROM review_queue_projection WHERE tenant_id=?",
            (tenant,),
        ).fetchone()[0]
        as_of, watermark = now, maximum
        if anchor:
            try:
                if len(anchor) != 5:
                    raise ValueError()
                as_of = datetime.fromisoformat(anchor[0])
                if as_of.tzinfo is None:
                    raise ValueError()
                as_of = as_of.astimezone(UTC)
                watermark = int(anchor[1])
                if (
                    not now - timedelta(minutes=15) <= as_of <= now
                    or not 0 <= watermark <= maximum
                    or int(anchor[2]) not in (0, 1, 2)
                ):
                    raise ValueError()
            except (ValueError, TypeError):
                raise ContractViolation(
                    "Queue cursor expired or is invalid; refresh the queue.",
                    code="REVIEW_QUEUE_CURSOR_INVALID",
                ) from None
        sql, args = self._ranked(tenant, context.principal_id, as_of, watermark, now)
        clauses = ["1=1"]
        if filters.query:
            clauses.append("instr(lower(title),lower(:query))>0")
            args["query"] = filters.query
        for name, column in (
            ("kind", "kind"),
            ("owner", "owner_id"),
            ("review_state", "review_state"),
        ):
            value = getattr(filters, name)
            if value:
                clauses.append(f"{column}=:{name}")
                args[name] = value
        if filters.assignment != "all":
            clauses.append(
                {
                    "mine": "(owner_id=:actor OR assigned_to_me=1)",
                    "owned": "owner_id=:actor",
                    "assigned": "assigned_to_me=1",
                }[filters.assignment]
            )
        if filters.overdue:
            clauses.append("(overdue_tasks>0 OR decision_expired=1)")
        if filters.freshness != "all":
            clauses.append(
                {
                    "missing": "missing_required>0",
                    "stale": "stale_required>0",
                    "current": "missing_required=0 AND stale_required=0",
                }[filters.freshness]
            )
        if filters.acknowledged != "all":
            clauses.append("acknowledged=" + ("1" if filters.acknowledged == "only" else "0"))
        if anchor:
            clauses.append(
                "(priority_rank>:priority OR (priority_rank=:priority AND (updated_at<:updated "
                "OR (updated_at=:updated AND case_id>:case))))"
            )
            args.update(priority=int(anchor[2]), updated=anchor[3], case=anchor[4])
        args["limit"] = limit + 1
        rows = self._r._db.execute(
            sql  # noqa: S608 - fixed clauses, bound values
            + "SELECT * FROM ranked WHERE "
            + " AND ".join(clauses)
            + " ORDER BY priority_rank,updated_at DESC,case_id LIMIT :limit",
            args,
        ).fetchall()
        next_cursor = None
        if len(rows) > limit:
            tail = rows[limit - 1]
            next_cursor = cursor_encode(
                scope,
                [
                    utc_text(as_of),
                    str(watermark),
                    str(tail["priority_rank"]),
                    tail["updated_at"],
                    tail["case_id"],
                ],
            )
        return QueuePage(
            items=[self._item(row) for row in rows[:limit]],
            next_cursor=next_cursor,
            as_of=as_of,
            projection_watermark=watermark,
        )

    @_atomic
    def acknowledge(self, case_id, body: AcknowledgeReview, context):
        tenant = self._scope(context, "case:write")
        self._r._visible_case_row(tenant, case_id)
        payload = {"case_id": case_id, **body.model_dump(mode="json")}
        key_hash = canonical_json_hash(context.idempotency_key)
        old = self._r._db.execute(
            "SELECT * FROM review_queue_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, key_hash),
        ).fetchone()
        if old:
            if old["principal_id"] != context.principal_id or old[
                "request_sha256"
            ] != canonical_json_hash(payload):
                raise Conflict(
                    "Queue operation key belongs to another request.",
                    code="REVIEW_QUEUE_KEY_CONFLICT",
                )
            return ReviewAcknowledgement.model_validate_json(old["payload_json"])
        now = self._r._guard.now()
        latest = self._r._db.execute(
            "SELECT * FROM work_revision WHERE tenant_id=? AND case_id=? ORDER BY revision DESC "
            "LIMIT 1",
            (tenant, case_id),
        ).fetchone()
        if latest is None:
            raise NotFound("Workflow not found.")
        work = self._verified_work(latest)
        if (work.revision, work.sha256) != (body.expected_revision, body.work_sha256):
            raise Conflict("Case changed; reopen the current revision.", code="REVIEW_QUEUE_STALE")
        sql, args = self._ranked(tenant, context.principal_id, now, 2**63 - 1, now)
        args["case_id"] = case_id
        row = self._r._db.execute(
            sql + "SELECT * FROM ranked WHERE case_id=:case_id",  # noqa: S608 - fixed SQL
            args,
        ).fetchone()
        if row is None:
            raise DependencyUnavailable(
                "Review projection unavailable.", code="REVIEW_QUEUE_INDEX_PENDING"
            )
        item = self._item(row)
        if item.revision != work.revision or item.attention_sha256 != body.attention_sha256:
            raise Conflict(
                "Review attention changed; refresh the queue.", code="REVIEW_QUEUE_STALE"
            )
        record = ReviewAcknowledgement(
            tenant_id=tenant,
            case_id=case_id,
            revision=work.revision,
            work_sha256=work.sha256,
            attention_sha256=item.attention_sha256,
            principal_id=context.principal_id,
            acknowledged_at=now,
            reason=body.reason,
        )
        self._r._db.execute(
            "INSERT OR IGNORE INTO review_queue_acknowledgement VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                tenant,
                case_id,
                work.revision,
                context.principal_id,
                item.attention_sha256,
                item.missing_required,
                item.stale_required,
                item.overdue_tasks,
                int(item.decision_expired),
                _queue_time(now),
                canonical_json_dumps(record),
            ),
        )
        saved = self._r._db.execute(
            "SELECT payload_json FROM review_queue_acknowledgement WHERE tenant_id=? AND "
            "case_id=? AND revision=? AND principal_id=? AND attention_sha256=?",
            (tenant, case_id, work.revision, context.principal_id, item.attention_sha256),
        ).fetchone()[0]
        self._r._db.execute(
            "INSERT INTO review_queue_operation VALUES(?,?,?,?,?)",
            (tenant, key_hash, context.principal_id, canonical_json_hash(payload), saved),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type="review_attention_acknowledged",
                action="case:write",
                resource=ResourceRef(resource_type="case", resource_id=case_id, tenant_id=tenant),
                decision="allowed",
                reason_code="attention_only_not_approval",
                metadata={
                    "revision": work.revision,
                    "attention_sha256": item.attention_sha256,
                    "reason": body.reason,
                },
            ),
            context,
        )
        return ReviewAcknowledgement.model_validate_json(saved)
