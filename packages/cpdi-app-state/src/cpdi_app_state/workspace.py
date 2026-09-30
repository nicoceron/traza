"""Private recoverable drafts and the complete authorized case library.

Drafts are one actor's disposable scratch: a single current row per exact target
under an optimistic version, physically removed on explicit discard or expiry.
Only hash-only operation receipts are immutable. The library filters and orders
the full authorized case set in SQL before pagination and binds each page to a
projection watermark so concurrently revised workflows cannot repeat or vanish.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import wraps
from typing import TYPE_CHECKING

from pydantic import ValidationError

from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_text
from cpdi_contracts import (
    AuditEventInput,
    CaseDetail,
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    NotFound,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.review_queue import QueueProjection, project_review
from cpdi_contracts.workspace import (
    DRAFT_TTL_DAYS,
    DRAFTS_PER_ACTOR,
    DiscardDraft,
    DraftPage,
    DraftPurgeResult,
    DraftReceipt,
    DraftRecord,
    DraftSummary,
    LibraryFilters,
    LibraryItem,
    LibraryPage,
    SaveDraft,
    draft_id_for,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

LIBRARY_SNAPSHOT_MINUTES = 60
_CASE_VISIBLE = (
    "NOT EXISTS (SELECT 1 FROM cases_active_quarantine q WHERE q.tenant_id={t}.tenant_id "
    "AND q.case_id={t}.case_id) "
    "AND EXISTS (SELECT 1 FROM identity_tenant a WHERE a.tenant_id={t}.tenant_id "
    "AND a.status='active') "
    "AND NOT EXISTS (SELECT 1 FROM lifecycle_case l WHERE l.tenant_id={t}.tenant_id "
    "AND l.case_id={t}.case_id AND (l.access='restricted' OR "
    "cpdi_utc_deadline(l.retain_until)<=cpdi_utc_deadline(:now)))"
)


def _micro(value: datetime) -> str:
    """The fixed-width UTC form used by the queue projection and ``cpdi_utc_deadline``."""
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT workspace_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE workspace_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO workspace_command")
            db.execute("RELEASE workspace_command")
            raise

    return invoke


class DraftRepository:
    """Each actor reads and writes only their own drafts; no administrator bypass."""

    def __init__(self, repository: ApplicationRepositories) -> None:
        self._r = repository

    def _scope(self, context, action="case:read"):
        tenant = self._r._tenant_context(context)
        self._r._require(action, "workspace_draft", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        active = self._r._db.execute(
            "SELECT 1 FROM identity_tenant WHERE tenant_id=? AND status='active'", (tenant,)
        ).fetchone()
        if active is None:
            raise NotFound("Draft not found.", code="DRAFT_NOT_FOUND")
        return tenant

    def _now(self):
        return utc_text(self._r._guard.now())

    def _verify(self, row) -> DraftRecord:
        try:
            value = DraftRecord.model_validate_json(row["payload_json"])
            bindings = (
                value.tenant_id,
                value.principal_id,
                value.draft_id,
                value.target.kind,
                value.target.form,
                value.target.case_id,
                value.base_revision,
                value.version,
                value.payload_sha256,
                value.sha256,
                utc_text(value.updated_at),
                utc_text(value.expires_at),
            )
            stored = tuple(
                row[key]
                for key in (
                    "tenant_id",
                    "principal_id",
                    "draft_id",
                    "target_kind",
                    "form",
                    "case_id",
                    "base_revision",
                    "version",
                    "payload_sha256",
                    "sha256",
                    "updated_at",
                    "expires_at",
                )
            )
            if bindings != stored:
                raise ValueError("DRAFT_ROW_BINDING")
        except (ValidationError, ValueError, TypeError):
            raise IntegrityFailure(
                "Stored draft failed verification.", code="DRAFT_INTEGRITY_INVALID"
            ) from None
        return value

    def _current(self, tenant, principal, draft_id):
        return self._r._db.execute(
            "SELECT * FROM workspace_draft WHERE tenant_id=? AND principal_id=? AND draft_id=? "
            "AND cpdi_utc_deadline(expires_at)>cpdi_utc_deadline(?)",
            (tenant, principal, draft_id, self._now()),
        ).fetchone()

    def get(self, draft_id: str, context) -> DraftRecord:
        tenant = self._scope(context)
        row = self._current(tenant, context.principal_id, draft_id)
        if row is None:
            raise NotFound("Draft not found or expired.", code="DRAFT_NOT_FOUND")
        value = self._verify(row)
        if value.target.case_id:
            self._r._visible_case_row(tenant, value.target.case_id)
        return value

    def list(self, context, *, limit: int = 20, cursor: str | None = None) -> DraftPage:
        tenant = self._scope(context)
        if not 1 <= limit <= 50:
            raise ContractViolation("Invalid draft page.", code="DRAFT_PAGE_INVALID")
        scope = f"drafts:{tenant}:{context.principal_id}"
        anchor = cursor_decode(cursor, scope)
        clauses = [
            "d.tenant_id=:tenant",
            "d.principal_id=:principal",
            "cpdi_utc_deadline(d.expires_at)>cpdi_utc_deadline(:now)",
            "(d.case_id IS NULL OR EXISTS (SELECT 1 FROM cases_case c WHERE "  # noqa: S608
            "c.tenant_id=d.tenant_id AND c.case_id=d.case_id AND "
            + _CASE_VISIBLE.format(t="c")
            + "))",
        ]
        args = dict(tenant=tenant, principal=context.principal_id, now=self._now())
        if anchor:
            if len(anchor) != 2:
                raise ContractViolation("Invalid draft cursor.", code="CURSOR_INVALID")
            clauses.append(
                "(cpdi_utc_deadline(d.updated_at)<:updated OR "
                "(cpdi_utc_deadline(d.updated_at)=:updated AND d.draft_id>:draft))"
            )
            args.update(updated=anchor[0], draft=anchor[1])
        rows = self._r._db.execute(
            "SELECT d.* FROM workspace_draft d WHERE "  # noqa: S608 - fixed clauses
            + " AND ".join(clauses)
            + " ORDER BY cpdi_utc_deadline(d.updated_at) DESC, d.draft_id LIMIT :limit",
            {**args, "limit": limit + 1},
        ).fetchall()
        items = []
        for row in rows[:limit]:
            value = self._verify(row)
            title = value.payload.get("title")
            items.append(
                DraftSummary(
                    draft_id=value.draft_id,
                    target=value.target,
                    label=title[:300] if isinstance(title, str) else "",
                    version=value.version,
                    base_revision=value.base_revision,
                    payload_sha256=value.payload_sha256,
                    sha256=value.sha256,
                    updated_at=value.updated_at,
                    expires_at=value.expires_at,
                )
            )
        next_cursor = None
        if len(rows) > limit:
            tail = self._verify(rows[limit - 1])
            next_cursor = cursor_encode(scope, [_micro(tail.updated_at), tail.draft_id])
        return DraftPage(items=items, next_cursor=next_cursor)

    def operation(self, key: str, digest: str, context) -> DraftReceipt:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM workspace_draft_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound("Draft command not yet committed.", code="DRAFT_OPERATION_NOT_FOUND")
        if row["principal_id"] != context.principal_id or row["request_sha256"] != digest:
            raise Conflict("Draft command differs.", code="DRAFT_OPERATION_MISMATCH")
        try:
            return DraftReceipt.model_validate_json(row["receipt_json"])
        except ValidationError:
            raise IntegrityFailure(
                "Draft receipt failed verification.", code="DRAFT_INTEGRITY_INVALID"
            ) from None

    def _replay(self, action, draft_id, body, context):
        digest = canonical_json_hash(
            {"action": action, "draft_id": draft_id, "body": body.model_dump(mode="json")}
        )
        try:
            return self.operation(context.idempotency_key, digest, context), digest
        except NotFound as error:
            if error.to_error_detail().code != "DRAFT_OPERATION_NOT_FOUND":
                raise
            return None, digest

    def _purge_tenant(self, tenant):
        # Expired private text is deleted opportunistically, bounded per command.
        self._r._write().execute(
            "DELETE FROM workspace_draft WHERE rowid IN (SELECT rowid FROM workspace_draft "
            "WHERE tenant_id=? AND cpdi_utc_deadline(expires_at)<=cpdi_utc_deadline(?) LIMIT 50)",
            (tenant, self._now()),
        )

    def _record(self, tenant, context, action, receipt, audit_resource, metadata):
        self._r._db.execute(
            "INSERT INTO workspace_draft_operation VALUES(?,?,?,?,?,?,?)",
            (
                tenant,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                metadata.pop("request_sha256"),
                action,
                receipt.draft_id,
                canonical_json_dumps(receipt),
            ),
        )
        self._r.append_audit(
            AuditEventInput(
                event_type="workspace_draft." + ("saved" if action == "save" else "discarded"),
                action="case:write",
                resource=audit_resource,
                decision="allowed",
                reason_code="recoverable_private_draft",
                metadata=metadata,
            ),
            context,
        )

    def _resource(self, tenant, target, draft_id):
        return ResourceRef(
            resource_type="case" if target.case_id else "workspace_draft",
            resource_id=target.case_id or draft_id,
            tenant_id=tenant,
        )

    @_atomic
    def save(self, draft_id: str, body: SaveDraft, context) -> DraftReceipt:
        tenant = self._scope(context, "case:write")
        replay, digest = self._replay("save", draft_id, body, context)
        if replay is not None:
            return replay
        if draft_id != draft_id_for(body.target):
            raise ContractViolation(
                "Draft identity differs from its target.", code="DRAFT_ID_MISMATCH"
            )
        if body.target.case_id:
            from cpdi_app_state.workflows import WorkflowRepository

            self._r._require("case:write", "case", body.target.case_id, tenant)
            work = WorkflowRepository(self._r).get(body.target.case_id, context)
            if body.base_revision is None or body.base_revision > work.revision:
                raise ContractViolation(
                    "A draft must start from a retained case revision.",
                    code="DRAFT_BASE_REVISION_INVALID",
                )
        self._purge_tenant(tenant)
        row = self._current(tenant, context.principal_id, draft_id)
        prior = self._verify(row) if row is not None else None
        if (prior.version if prior else 0) != body.expected_version:
            raise Conflict(
                "The draft changed in another window.",
                code="DRAFT_VERSION_CONFLICT",
                details={"actual_version": prior.version if prior else 0},
            )
        if prior is None:
            count = self._r._db.execute(
                "SELECT count(*) FROM workspace_draft WHERE tenant_id=? AND principal_id=?",
                (tenant, context.principal_id),
            ).fetchone()[0]
            if count >= DRAFTS_PER_ACTOR:
                raise Conflict(
                    "Discard an older draft before starting another.", code="DRAFT_LIMIT_REACHED"
                )
        now = self._r._guard.now()
        raw = dict(
            schema_version="workspace-draft/1",
            draft_id=draft_id,
            tenant_id=tenant,
            principal_id=context.principal_id,
            target=body.target.model_dump(mode="json"),
            version=(prior.version if prior else 0) + 1,
            base_revision=body.base_revision,
            payload=body.payload,
            payload_sha256=canonical_json_hash(body.payload),
            previous_sha256=prior.sha256 if prior else None,
            updated_at=utc_text(now),
            expires_at=utc_text(now + timedelta(days=DRAFT_TTL_DAYS)),
        )
        value = DraftRecord.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._db.execute(
            "INSERT INTO workspace_draft VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(tenant_id,principal_id,draft_id) DO UPDATE SET "
            "base_revision=excluded.base_revision,version=excluded.version,"
            "payload_sha256=excluded.payload_sha256,sha256=excluded.sha256,"
            "updated_at=excluded.updated_at,expires_at=excluded.expires_at,"
            "payload_json=excluded.payload_json",
            (
                tenant,
                context.principal_id,
                draft_id,
                value.target.kind,
                value.target.form,
                value.target.case_id,
                value.base_revision,
                value.version,
                value.payload_sha256,
                value.sha256,
                utc_text(value.updated_at),
                utc_text(value.expires_at),
                canonical_json_dumps(value),
            ),
        )
        receipt = DraftReceipt(
            draft_id=draft_id,
            target=value.target,
            action="save",
            version=value.version,
            base_revision=value.base_revision,
            payload_sha256=value.payload_sha256,
            sha256=value.sha256,
            recorded_at=now,
            expires_at=value.expires_at,
        )
        self._record(
            tenant,
            context,
            "save",
            receipt,
            self._resource(tenant, value.target, draft_id),
            {
                "request_sha256": digest,
                "draft_id": draft_id,
                "version": value.version,
                "sha256": value.sha256,
                "target_kind": value.target.kind,
                "form": value.target.form,
            },
        )
        return receipt

    @_atomic
    def discard(self, draft_id: str, body: DiscardDraft, context) -> DraftReceipt:
        tenant = self._scope(context, "case:write")
        replay, digest = self._replay("discard", draft_id, body, context)
        if replay is not None:
            return replay
        row = self._current(tenant, context.principal_id, draft_id)
        if row is None:
            raise NotFound("Draft not found or expired.", code="DRAFT_NOT_FOUND")
        value = self._verify(row)
        if value.version != body.expected_version:
            raise Conflict(
                "The draft changed in another window.",
                code="DRAFT_VERSION_CONFLICT",
                details={"actual_version": value.version},
            )
        self._r._write().execute(
            "DELETE FROM workspace_draft WHERE tenant_id=? AND principal_id=? AND draft_id=?",
            (tenant, context.principal_id, draft_id),
        )
        receipt = DraftReceipt(
            draft_id=draft_id,
            target=value.target,
            action="discard",
            version=value.version,
            base_revision=value.base_revision,
            payload_sha256=value.payload_sha256,
            sha256=value.sha256,
            recorded_at=self._r._guard.now(),
            expires_at=None,
        )
        self._record(
            tenant,
            context,
            "discard",
            receipt,
            self._resource(tenant, value.target, draft_id),
            {
                "request_sha256": digest,
                "draft_id": draft_id,
                "version": value.version,
                "sha256": value.sha256,
                "target_kind": value.target.kind,
                "form": value.target.form,
            },
        )
        return receipt

    @_atomic
    def purge_expired(self, context, limit: int = 100) -> DraftPurgeResult:
        """Trusted bounded deletion of expired drafts and drafts of inactive tenants."""
        self._r._context_matches(context)
        principal = self._r._context_principal()
        if context.tenant_id is not None or principal.principal_type != "internal_service":
            raise Forbidden(
                "Only the internal service purges expired drafts.",
                code="DRAFT_PURGE_INTERNAL_REQUIRED",
            )
        self._r._require("internal:draft_purge", "workspace_draft", "expired", None)
        if not 1 <= limit <= 100:
            raise ContractViolation("Purge batch must contain between one and 100 drafts.")
        condition = (
            "cpdi_utc_deadline(expires_at)<=cpdi_utc_deadline(?) OR NOT EXISTS (SELECT 1 FROM "
            "identity_tenant t WHERE t.tenant_id=workspace_draft.tenant_id AND t.status='active')"
        )
        now = self._now()
        cursor = self._r._write().execute(
            "DELETE FROM workspace_draft WHERE rowid IN (SELECT rowid FROM workspace_draft "  # noqa: S608
            f"WHERE {condition} LIMIT ?)",
            (now, limit),
        )
        remaining = self._r._db.execute(
            f"SELECT 1 FROM workspace_draft WHERE {condition} LIMIT 1",  # noqa: S608
            (now,),
        ).fetchone()
        return DraftPurgeResult(purged=cursor.rowcount, remaining=remaining is not None)


class CaseLibraryRepository:
    """Tenant case readers see the complete library; filters never widen access."""

    def __init__(self, repository: ApplicationRepositories) -> None:
        self._r = repository

    def _scope(self, context):
        tenant = self._r._tenant_context(context)
        self._r._require("case:read", "case_collection", tenant, tenant)
        self._r._context_matches(context)
        return tenant

    def _snapshot(self, tenant, anchor, now):
        maximum = self._r._db.execute(
            "SELECT COALESCE(MAX(sequence),0) FROM review_queue_projection WHERE tenant_id=?",
            (tenant,),
        ).fetchone()[0]
        if not anchor:
            return now, maximum
        try:
            if len(anchor) != 4:
                raise ValueError()
            as_of = datetime.fromisoformat(anchor[0])
            watermark = int(anchor[1])
            if (
                as_of.tzinfo is None
                or not now - timedelta(minutes=LIBRARY_SNAPSHOT_MINUTES) <= as_of <= now
                or not 0 <= watermark <= maximum
            ):
                raise ValueError()
            return as_of.astimezone(UTC), watermark
        except (ValueError, TypeError):
            raise ContractViolation(
                "Library cursor expired or is invalid; refresh the library.",
                code="CASE_LIBRARY_CURSOR_INVALID",
            ) from None

    def list(
        self, filters: LibraryFilters, context, *, limit: int = 20, cursor: str | None = None
    ) -> LibraryPage:
        from cpdi_app_state.review_queue import ReviewQueueRepository

        tenant = self._scope(context)
        if not 1 <= limit <= 50:
            raise ContractViolation("Invalid library page.", code="CASE_LIBRARY_QUERY_INVALID")
        if ReviewQueueRepository(self._r)._pending(tenant):
            raise DependencyUnavailable(
                "The complete case library is still being indexed.",
                code="REVIEW_QUEUE_INDEX_PENDING",
            )
        scope = (
            f"case-library:{tenant}:{context.principal_id}:"
            f"{canonical_json_hash(filters.model_dump(mode='json'))}"
        )
        anchor = cursor_decode(cursor, scope)
        now = self._r._guard.now()
        as_of, watermark = self._snapshot(tenant, anchor, now)
        args: dict = dict(
            tenant=tenant,
            actor=context.principal_id,
            watermark=watermark,
            asof=_micro(as_of),
            now=_micro(now),
        )
        sql = (
            """
        WITH latest AS (
          SELECT p.* FROM review_queue_projection p
          WHERE p.tenant_id=:tenant AND p.sequence<=:watermark
            AND p.revision=(SELECT MAX(v.revision) FROM review_queue_projection v
              WHERE v.tenant_id=p.tenant_id AND v.case_id=p.case_id AND v.sequence<=:watermark)
        ), library AS (
          SELECT c.case_id, c.title, c.payload_json AS case_payload, l.sequence, l.revision,
            l.kind, l.owner_id, l.review_state, l.work_sha256, l.candidate_findings,
            COALESCE(l.updated_at, cpdi_utc_deadline(c.updated_at)) AS sort_at
          FROM cases_case c LEFT JOIN latest l ON l.tenant_id=c.tenant_id AND l.case_id=c.case_id
          WHERE c.tenant_id=:tenant AND """  # noqa: S608 - fixed clauses, bound values
            + _CASE_VISIBLE.format(t="c")
            + """
            AND (l.sequence IS NOT NULL OR cpdi_utc_deadline(c.updated_at)<=:asof)
        ), measured AS (
          SELECT library.*,
            (SELECT count(*) FROM review_queue_evidence e WHERE e.sequence=library.sequence AND
              (e.missing=1 OR e.observed_from>:asof)) AS missing_required,
            (SELECT count(*) FROM review_queue_evidence e WHERE e.sequence=library.sequence AND
              e.missing=0 AND e.observed_from<=:asof AND e.valid_until<=:asof) AS stale_required,
            (SELECT count(*) FROM review_queue_task t WHERE t.sequence=library.sequence)
              AS open_tasks,
            EXISTS(SELECT 1 FROM review_queue_task t WHERE t.sequence=library.sequence AND
              t.owner_id=:actor) AS assigned_to_me
          FROM library
        )
        SELECT * FROM measured WHERE """
        )
        clauses = ["1=1"]
        if filters.query:
            clauses.append(
                "(instr(lower(title),lower(:query))>0 OR EXISTS(SELECT 1 FROM cases_case_subject s "
                "WHERE s.tenant_id=:tenant AND s.case_id=measured.case_id AND "
                "instr(lower(s.label),lower(:query))>0))"
            )
            args["query"] = filters.query
        if filters.kind == "case":
            clauses.append("sequence IS NULL")
        elif filters.kind:
            clauses.append("kind=:kind")
            args["kind"] = filters.kind
        for name, column in (("owner", "owner_id"), ("disposition", "review_state")):
            if getattr(filters, name):
                clauses.append(f"{column}=:{name}")
                args[name] = getattr(filters, name)
        if filters.assignee:
            clauses.append(
                "EXISTS(SELECT 1 FROM review_queue_task t WHERE t.sequence=measured.sequence "
                "AND t.owner_id=:assignee)"
            )
            args["assignee"] = filters.assignee
        work = (
            "SELECT 1 FROM work_revision w{join} WHERE w.tenant_id=:tenant AND "
            "w.case_id=measured.case_id AND w.revision=measured.revision"
        )
        if filters.reviewer:
            clauses.append(
                "EXISTS(" + work.format(join="") + " AND "
                "json_extract(w.payload_json,'$.decision_by')=:reviewer)"
            )
            args["reviewer"] = filters.reviewer
        if filters.review:
            checks = work.format(join=", json_each(w.payload_json,'$.content.checks') j")
            if filters.review == "complete":
                clauses.append(
                    f"EXISTS({checks}) AND NOT EXISTS({checks} AND "
                    "json_extract(j.value,'$.review') NOT IN ('accepted','rejected_match'))"
                )
            else:
                clauses.append(f"EXISTS({checks} AND json_extract(j.value,'$.review')=:review)")
                args["review"] = filters.review
        if filters.freshness != "all":
            clauses.append(
                "sequence IS NOT NULL AND "
                + {
                    "missing": "missing_required>0",
                    "stale": "stale_required>0",
                    "current": "missing_required=0 AND stale_required=0",
                }[filters.freshness]
            )
        if filters.updated_from:
            clauses.append("sort_at>=:updated_from")
            args["updated_from"] = f"{filters.updated_from.isoformat()}T00:00:00.000000Z"
        if filters.updated_to:
            clauses.append("sort_at<:updated_before")
            following = filters.updated_to + timedelta(days=1)
            args["updated_before"] = f"{following.isoformat()}T00:00:00.000000Z"
        if anchor:
            clauses.append("(sort_at<:sort_at OR (sort_at=:sort_at AND case_id<:case_id))")
            args.update(sort_at=anchor[2], case_id=anchor[3])
        args["limit"] = limit + 1
        rows = self._r._db.execute(
            sql + " AND ".join(clauses) + " ORDER BY sort_at DESC, case_id DESC LIMIT :limit",
            args,
        ).fetchall()
        items = [self._item(tenant, row, context) for row in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            tail = rows[limit - 1]
            next_cursor = cursor_encode(
                scope, [utc_text(as_of), str(watermark), tail["sort_at"], tail["case_id"]]
            )
        return LibraryPage(
            items=items, next_cursor=next_cursor, as_of=as_of, projection_watermark=watermark
        )

    def _item(self, tenant, row, context) -> LibraryItem:
        subjects = [
            item[0]
            for item in self._r._db.execute(
                "SELECT label FROM cases_case_subject WHERE tenant_id=? AND case_id=? "
                "ORDER BY added_at, case_subject_id LIMIT 5",
                (tenant, row["case_id"]),
            )
        ]
        subject_count = self._r._db.execute(
            "SELECT count(*) FROM cases_case_subject WHERE tenant_id=? AND case_id=?",
            (tenant, row["case_id"]),
        ).fetchone()[0]
        opportunity = (
            self._r._db.execute(
                "SELECT 1 FROM cases_opportunity_evidence WHERE tenant_id=? AND case_id=?",
                (tenant, row["case_id"]),
            ).fetchone()
            is not None
        )
        common = dict(
            case_id=row["case_id"],
            subjects=[label[:500] for label in subjects],
            subject_count=subject_count,
            missing_required=row["missing_required"],
            stale_required=row["stale_required"],
            open_tasks=row["open_tasks"],
            assigned_to_me=bool(row["assigned_to_me"]),
            has_opportunity_evidence=opportunity,
            updated_at=datetime.fromisoformat(row["sort_at"]),
        )
        if row["sequence"] is None:
            detail = CaseDetail.model_validate_json(row["case_payload"])
            return LibraryItem(
                **common,
                title=row["title"][:300] or detail.case_id,
                kind="case",
                status=detail.status,
                revision=None,
                work_sha256=None,
                owner=None,
                disposition=None,
                decided_by=None,
                unreviewed_checks=0,
                candidate_findings=0,
            )
        from cpdi_app_state.workflows import WorkflowRepository

        work = WorkflowRepository(self._r).get(row["case_id"], context, row["revision"])
        stored = self._r._db.execute(
            "SELECT payload_json FROM review_queue_projection WHERE sequence=?",
            (row["sequence"],),
        ).fetchone()
        try:
            if (
                stored is None
                or work.sha256 != row["work_sha256"]
                or QueueProjection.model_validate_json(stored[0]) != project_review(work)
            ):
                raise ValueError("CASE_LIBRARY_PROJECTION_MISMATCH")
        except (ValidationError, ValueError):
            raise IntegrityFailure(
                "Library projection failed verification.", code="CASE_LIBRARY_INTEGRITY"
            ) from None
        content = work.content
        status = (
            content.qualification.status
            if content.qualification
            else content.shortlist.status
            if content.shortlist
            else content.decision.disposition
        )
        return LibraryItem(
            **common,
            title=work.title,
            kind=work.kind,
            status=status,
            revision=work.revision,
            work_sha256=work.sha256,
            owner=content.owner,
            disposition=content.decision.disposition,
            decided_by=work.decision_by,
            unreviewed_checks=sum(check.review == "unreviewed" for check in content.checks),
            candidate_findings=row["candidate_findings"],
        )
