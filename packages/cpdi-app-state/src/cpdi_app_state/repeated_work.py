"""Durable private portfolios, bounded refresh queues, watches and usage in P05."""

from __future__ import annotations

import hashlib
from datetime import timedelta
from functools import wraps
from typing import TYPE_CHECKING

from cpdi_app_state.change_inbox import ChangeInboxRepository
from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_deadline_key, utc_text
from cpdi_app_state.usage import UsageRepository, refresh_outcome
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    MutationContext,
    NotFound,
    ResourceLimitExceeded,
    ResourceRef,
    Unauthorized,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.repeated_work import (
    MAX_BATCH_EXPORT_BYTES,
    MAX_BATCH_EXPORT_ITEMS,
    MAX_PORTFOLIO_COVERAGE_WATCHES,
    Batch,
    BatchExecution,
    BatchExportFile,
    BatchInput,
    BatchItem,
    BatchPreview,
    Change,
    ChangeCommand,
    ClaimedItem,
    ClaimedWatch,
    ConfirmBatch,
    ExecuteBatch,
    Portfolio,
    PortfolioContent,
    PortfolioMemberWatches,
    PortfolioWatchCoverage,
    PreviewRow,
    RefreshResult,
    ScheduledDispatch,
    ScheduledDispatchPage,
    ScheduledDispatchResult,
    UpdatePortfolio,
    UpdateWatch,
    UsageEntry,
    Watch,
    WatchContent,
    batch_export_filename,
    batch_results_csv,
    batch_results_document,
    compare_observations,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories


def atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT repeated_work_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE repeated_work_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO repeated_work_command")
            db.execute("RELEASE repeated_work_command")
            raise

    return invoke


class RepeatedWorkRepository:
    def __init__(self, repository: ApplicationRepositories):
        self._r = repository

    def _scope(self, context, write=False):
        tenant = self._r._tenant_context(context)
        self._r._require("case:write" if write else "case:read", "case_collection", tenant, tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def _owner(self, owner, tenant):
        row = self._r._db.execute(
            "SELECT active FROM identity_principal WHERE tenant_id=? AND principal_id=?",
            (tenant, owner),
        ).fetchone()
        if row is None or not row["active"]:
            raise ContractViolation(
                "Owner must be an active workspace member.", code="REPEAT_OWNER_INVALID"
            )

    def _work(self, case_id, context, revision=None):
        from cpdi_app_state.workflows import WorkflowRepository

        return WorkflowRepository(self._r).get(case_id, context, revision)

    def _audit(self, resource_id, event, context, metadata=None):
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action="case:write",
                resource=ResourceRef(
                    resource_type="case_collection",
                    resource_id=resource_id,
                    tenant_id=context.tenant_id,
                ),
                decision="allowed",
                reason_code="private_repeated_work",
                metadata=metadata or {},
            ),
            context,
        )

    def _replay(self, action, body, model, context):
        row = self._r._db.execute(
            "SELECT * FROM repeat_operation WHERE tenant_id=? AND key_hash=?",
            (context.tenant_id, canonical_json_hash(context.idempotency_key)),
        ).fetchone()
        digest = canonical_json_hash({"action": action, "body": body})
        if row:
            if row["principal_id"] != context.principal_id or row["request_hash"] != digest:
                raise Conflict(
                    "Idempotency key belongs to a different command.",
                    code="REPEAT_IDEMPOTENCY_CONFLICT",
                )
            return model.model_validate_json(row["payload_json"])
        return None

    def operation(self, key, request_hash, context):
        self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM repeat_operation WHERE tenant_id=? AND key_hash=?",
            (context.tenant_id, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound("Operation is not yet committed.", code="REPEAT_OPERATION_NOT_FOUND")
        if row["principal_id"] != context.principal_id or row["request_hash"] != request_hash:
            raise Conflict(
                "Operation does not match this request.", code="REPEAT_OPERATION_MISMATCH"
            )
        import json

        payload = json.loads(row["payload_json"])
        if payload.get("kind") == "batch.execution/1":
            execution = BatchExecution.model_validate(payload)
            self.batch(execution.batch.batch_id, context)
            return execution.batch
        for field, model, getter in (
            ("portfolio_id", Portfolio, self.portfolio),
            ("batch_id", Batch, self.batch),
            ("watch_id", Watch, self.watch),
        ):
            if field in payload and "change_id" not in payload:
                getter(payload[field], context)
                return model.model_validate(payload)
        self.change(payload["change_id"], context)
        return Change.model_validate(payload)

    def _remember(self, action, body, result, context):
        self._r._write().execute(
            "INSERT INTO repeat_operation VALUES(?,?,?,?,?)",
            (
                context.tenant_id,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                canonical_json_hash({"action": action, "body": body}),
                canonical_json_dumps(result),
            ),
        )
        return result

    def _row(self, table, field, identity, context):
        self._scope(context)
        row = self._r._db.execute(
            {
                "repeat_portfolio": (
                    "SELECT * FROM repeat_portfolio WHERE tenant_id=? AND portfolio_id=?"
                ),
                "repeat_batch": "SELECT * FROM repeat_batch WHERE tenant_id=? AND batch_id=?",
                "repeat_watch": "SELECT * FROM repeat_watch WHERE tenant_id=? AND watch_id=?",
                "repeat_change": "SELECT * FROM repeat_change WHERE tenant_id=? AND change_id=?",
            }[table],
            (context.tenant_id, identity),
        ).fetchone()
        if row is None:
            raise NotFound("Private resource was not found.", code="REPEAT_NOT_FOUND")
        return row

    @staticmethod
    def _version(current, expected):
        if current != expected:
            raise Conflict(
                "Resource changed; reload before saving.", code="REPEAT_VERSION_CONFLICT"
            )

    def _store(self, table, field, value, mode="", extra=()):
        self._r._write().execute(
            {
                (
                    "repeat_portfolio",
                    "",
                ): (
                    "UPDATE repeat_portfolio SET version=?,payload_json=? WHERE "
                    "tenant_id=? AND portfolio_id=?"
                ),
                (
                    "repeat_batch",
                    "",
                ): (
                    "UPDATE repeat_batch SET version=?,payload_json=? WHERE "
                    "tenant_id=? AND batch_id=?"
                ),
                (
                    "repeat_watch",
                    "watch_updated",
                ): (
                    "UPDATE repeat_watch SET "
                    "version=?,payload_json=?,enabled=?,lease_token=NULL,"
                    "schedule_generation=schedule_generation+1,"
                    "lease_until=NULL,operation_key=NULL,claim_revision=NULL WHERE tenant_id=? AND "
                    "watch_id=?"
                ),
                (
                    "repeat_watch",
                    "watch_claimed",
                ): (
                    "UPDATE repeat_watch SET "
                    "version=?,payload_json=?,lease_token=?,lease_until=?,"
                    "operation_key=?,claim_revision=? WHERE tenant_id=? AND watch_id=?"
                ),
                (
                    "repeat_watch",
                    "watch_completed",
                ): (
                    "UPDATE repeat_watch SET "
                    "version=?,payload_json=?,next_due=?,observation_json=?,"
                    "lease_token=NULL,lease_until=NULL,operation_key=NULL,claim_revision=NULL "
                    "WHERE "
                    "tenant_id=? AND watch_id=?"
                ),
            }[(table, mode)],
            (
                value.version,
                canonical_json_dumps(value),
                *extra,
                value.tenant_id,
                getattr(value, field),
            ),
        )

    def portfolio(self, portfolio_id, context):
        value = Portfolio.model_validate_json(
            self._row("repeat_portfolio", "portfolio_id", portfolio_id, context)["payload_json"]
        )
        for member in value.members:
            self._work(member.case_id, context)
        return value

    def portfolios(self, context, *, after="", limit=20):
        self._scope(context)
        limit = max(1, min(50, limit))
        rows = self._r._db.execute(
            (
                "SELECT portfolio_id FROM repeat_portfolio WHERE tenant_id=? AND "
                "portfolio_id>? ORDER BY portfolio_id LIMIT ?"
            ),
            (context.tenant_id, after, limit + 1),
        ).fetchall()
        return {
            "items": [self.portfolio(r["portfolio_id"], context) for r in rows[:limit]],
            "next_cursor": rows[limit - 1]["portfolio_id"] if len(rows) > limit else None,
        }

    def portfolio_watches(self, portfolio_id, context) -> PortfolioWatchCoverage:
        """Current watches for each saved member under normal watch/case authority."""
        tenant = self._scope(context)
        value = self.portfolio(portfolio_id, context)
        cases = [member.case_id for member in value.members]
        rows = self._r._db.execute(
            "SELECT watch_id FROM repeat_watch WHERE tenant_id=? AND "
            "json_extract(payload_json,'$.case_id') IN (SELECT value FROM json_each(?)) "
            "ORDER BY watch_id LIMIT ?",
            (tenant, canonical_json_dumps(cases), MAX_PORTFOLIO_COVERAGE_WATCHES + 1),
        ).fetchall()
        if len(rows) > MAX_PORTFOLIO_COVERAGE_WATCHES:
            raise ResourceLimitExceeded(
                "The portfolio has more watches than one coverage read returns.",
                code="PORTFOLIO_WATCH_COVERAGE_BOUND",
            )
        watches: dict[str, list[Watch]] = {case: [] for case in cases}
        for row in rows:
            watch = self.watch(row["watch_id"], context)
            watches[watch.case_id].append(watch)
        return PortfolioWatchCoverage(
            portfolio_id=value.portfolio_id,
            tenant_id=tenant,
            portfolio_version=value.version,
            members=[PortfolioMemberWatches(case_id=case, watches=watches[case]) for case in cases],
        )

    def _portfolio_content(self, content, context):
        self._owner(content.owner, context.tenant_id)
        for member in content.members:
            self._owner(member.owner, context.tenant_id)
            self._work(member.case_id, context)

    @atomic
    def create_portfolio(self, body: PortfolioContent, context: MutationContext):
        self._scope(context, True)
        payload = body.model_dump(mode="json")
        replay = self._replay("portfolio.create", payload, Portfolio, context)
        if replay:
            self.portfolio(replay.portfolio_id, context)
            return replay
        self._portfolio_content(body, context)
        value = Portfolio(
            **payload,
            portfolio_id=self._r._guard.new_id("portfolio"),
            tenant_id=context.tenant_id,
            version=1,
            updated_at=self._r._guard.now(),
        )
        self._r._write().execute(
            "INSERT INTO repeat_portfolio VALUES(?,?,?,?)",
            (value.tenant_id, value.portfolio_id, 1, canonical_json_dumps(value)),
        )
        self._audit(value.portfolio_id, "portfolio_created", context)
        return self._remember("portfolio.create", payload, value, context)

    @atomic
    def update_portfolio(self, portfolio_id, body: UpdatePortfolio, context):
        self._scope(context, True)
        current = self.portfolio(portfolio_id, context)
        payload = {"id": portfolio_id, **body.model_dump(mode="json")}
        replay = self._replay("portfolio.update", payload, Portfolio, context)
        if replay:
            return replay
        self._version(current.version, body.expected_version)
        self._portfolio_content(body.content, context)
        value = Portfolio(
            **body.content.model_dump(mode="json"),
            portfolio_id=portfolio_id,
            tenant_id=context.tenant_id,
            version=current.version + 1,
            updated_at=self._r._guard.now(),
        )
        self._store("repeat_portfolio", "portfolio_id", value)
        self._audit(portfolio_id, "portfolio_updated", context, {"version": value.version})
        return self._remember("portfolio.update", payload, value, context)

    def preview_batch(self, body: BatchInput, context):
        from cpdi_contracts.workflow_policy import refresh_sources

        self._scope(context)
        rows, seen, source_counts = [], {}, {}
        for item in body.rows:
            row = PreviewRow(**item.model_dump())
            try:
                work = self._work(item.case_id, context)
                if work.kind != "relationship":
                    row.error = "RELATIONSHIP_CASE_REQUIRED"
                elif work.content.scope.policy_version != body.policy_version:
                    row.error = "POLICY_VERSION_MISMATCH"
                elif not any(e.kind == "directory" for e in work.evidence):
                    row.error = "SELECTED_SOURCE_IDENTITY_REQUIRED"
                else:
                    row.case_revision = work.revision
                    source_counts[item.case_id] = len(refresh_sources(work)[0])
                    row.source_identities = [
                        e.source_identity for e in work.evidence if e.kind == "directory"
                    ]
            except (NotFound, Forbidden):
                row.error = "CASE_UNAVAILABLE"
            if item.case_id in seen:
                row.duplicate_of = seen[item.case_id]
            else:
                seen[item.case_id] = item.row_id
            rows.append(row)
        count = sum(row.error is None and row.duplicate_of is None for row in rows)
        digest = canonical_json_hash(
            {
                "input": body.model_dump(mode="json"),
                "rows": [r.model_dump(mode="json") for r in rows],
            }
        )
        return BatchPreview(
            input=body,
            rows=rows,
            preview_sha256=digest,
            executable_items=count,
            maximum_source_calls=sum(
                source_counts[row.case_id] * 3
                for row in rows
                if row.error is None and row.duplicate_of is None
            ),
        )

    @atomic
    def create_batch(self, body: ConfirmBatch, context):
        self._scope(context, True)
        payload = body.model_dump(mode="json")
        replay = self._replay("batch.create", payload, Batch, context)
        if replay:
            self.batch(replay.batch_id, context)
            return replay
        preview = self.preview_batch(body.input, context)
        if preview.preview_sha256 != body.preview_sha256:
            raise Conflict(
                "Preview changed; inspect the current scope before confirming.",
                code="BATCH_PREVIEW_CHANGED",
            )
        if any(row.error for row in preview.rows):
            raise ContractViolation(
                "Resolve invalid rows before execution.", code="BATCH_INVALID_ROWS"
            )
        now = self._r._guard.now()
        value = Batch(
            batch_id=self._r._guard.new_id("batch"),
            tenant_id=context.tenant_id,
            title=body.input.title,
            policy_version=body.input.policy_version,
            version=1,
            state="queued",
            created_at=now,
            updated_at=now,
            items=[
                BatchItem(**r.model_dump(), state="duplicate" if r.duplicate_of else "pending")
                for r in preview.rows
            ],
        )
        self._r._write().execute(
            "INSERT INTO repeat_batch VALUES(?,?,?,?)",
            (value.tenant_id, value.batch_id, 1, canonical_json_dumps(value)),
        )
        self._audit(
            value.batch_id,
            "batch_created",
            context,
            {"items": len(value.items), "maximum_source_calls": preview.maximum_source_calls},
        )
        return self._remember("batch.create", payload, value, context)

    def batch(self, batch_id, context):
        value = Batch.model_validate_json(
            self._row("repeat_batch", "batch_id", batch_id, context)["payload_json"]
        )
        for item in value.items:
            self._work(item.case_id, context)
        return value

    def export_batch(self, batch_id, version, export_format, context) -> BatchExportFile:
        """Audited per-row download of one exact batch version; refused, never truncated."""
        tenant = self._scope(context)
        value = self.batch(batch_id, context)
        # Only the current revision is retained, so an older version cannot be rebuilt.
        if value.version != version:
            raise Conflict(
                "The batch changed; reload it before exporting.",
                code="BATCH_EXPORT_VERSION_CHANGED",
            )
        if len(value.items) > MAX_BATCH_EXPORT_ITEMS:
            raise ResourceLimitExceeded(
                "The batch exceeds the export bound.", code="BATCH_EXPORT_BOUND"
            )
        if export_format == "csv":
            body, neutralized = batch_results_csv(value)
            content_type = "text/csv; charset=utf-8"
        elif export_format == "json":
            document = batch_results_document(value, self._r._guard.now())
            body, neutralized = document.model_dump_json(indent=2), 0
            content_type = "application/json"
        else:
            raise ContractViolation("Unsupported export format.", code="BATCH_EXPORT_FORMAT")
        encoded = body.encode("utf-8")
        if len(encoded) > MAX_BATCH_EXPORT_BYTES:
            raise ResourceLimitExceeded(
                "The batch exceeds the export bound.", code="BATCH_EXPORT_BOUND"
            )
        digest = hashlib.sha256(encoded).hexdigest()
        self._r.append_audit(
            AuditEventInput(
                event_type="batch_results_exported",
                action="case:read",
                resource=ResourceRef(
                    resource_type="case_collection", resource_id=batch_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="private_repeated_work",
                metadata={
                    "version": value.version,
                    "state": value.state,
                    "format": export_format,
                    "rows": len(value.items),
                    "neutralized_cells": neutralized,
                    "export_sha256": digest,
                },
            ),
            context,
        )
        return BatchExportFile(
            batch_id=batch_id,
            version=value.version,
            format=export_format,
            filename=batch_export_filename(batch_id, value.version, export_format),
            content_type=content_type,
            rows=len(value.items),
            neutralized_cells=neutralized,
            sha256=digest,
            body=body,
        )

    def batches(self, context, *, after="", limit=20):
        self._scope(context)
        limit = max(1, min(50, limit))
        rows = self._r._db.execute(
            (
                "SELECT batch_id FROM repeat_batch WHERE tenant_id=? AND "
                "batch_id>? ORDER BY batch_id LIMIT ?"
            ),
            (context.tenant_id, after, limit + 1),
        ).fetchall()
        return {
            "items": [self.batch(r["batch_id"], context) for r in rows[:limit]],
            "next_cursor": rows[limit - 1]["batch_id"] if len(rows) > limit else None,
        }

    def _save_batch(self, value):
        value.version += 1
        value.updated_at = self._r._guard.now()
        if value.state != "cancelled":
            states = {i.state for i in value.items}
            value.state = (
                "running"
                if "running" in states
                else "queued"
                if "pending" in states
                else "partial"
                if "failed" in states
                else "completed"
            )
        self._store("repeat_batch", "batch_id", value)

    def _execution(self, batch_id, context):
        self._scope(context, True)
        row = self._r._db.execute(
            "SELECT principal_id,payload_json FROM repeat_operation "
            "WHERE tenant_id=? AND key_hash=?",
            (context.tenant_id, canonical_json_hash(context.idempotency_key)),
        ).fetchone()
        if row is None or row["principal_id"] != context.principal_id:
            raise Conflict("Execution admission was not found.", code="REPEAT_OPERATION_MISMATCH")
        execution = BatchExecution.model_validate_json(row["payload_json"])
        if execution.batch.batch_id != batch_id:
            raise Conflict("Execution admission changed.", code="REPEAT_OPERATION_MISMATCH")
        return execution

    def _save_execution(self, execution, context):
        self._r._write().execute(
            "UPDATE repeat_operation SET payload_json=? WHERE tenant_id=? AND key_hash=?",
            (
                canonical_json_dumps(execution),
                context.tenant_id,
                canonical_json_hash(context.idempotency_key),
            ),
        )

    def execution_replay(self, batch_id, request: ExecuteBatch, context):
        """Read retained admission before source gates or another reservation."""
        self._scope(context, True)
        self.batch(batch_id, context)
        payload = {"id": batch_id, **request.model_dump(mode="json")}
        replay = self._replay("batch.execute", payload, BatchExecution, context)
        return replay.batch if replay is not None else None

    def refresh_scopes(self, identity, context, *, watch, max_items=10):
        from cpdi_contracts.workflow_policy import refresh_sources

        self._scope(context, True)
        now = self._r._guard.now()
        if watch:
            value = self.watch(identity, context)
            row = self._row("repeat_watch", "watch_id", identity, context)
            if (
                not value.enabled
                or value.next_due > now
                or (
                    row["lease_until"]
                    and utc_deadline_key(row["lease_until"]) > utc_deadline_key(now)
                )
            ):
                return []
            cases = [value.case_id]
        else:
            value = self.batch(identity, context)
            if value.state in {"cancelled", "completed", "partial"}:
                return []
            cases = [item.case_id for item in value.items if item.state in {"pending", "running"}][
                :max_items
            ]
        return [refresh_sources(self._work(case, context)) for case in cases]

    @atomic
    def begin_batch_execution(self, batch_id, request: ExecuteBatch, context):
        """Only the first committed request obtains a plan; replays never extend it."""
        self._scope(context, True)
        value = self.batch(batch_id, context)
        payload = {"id": batch_id, **request.model_dump(mode="json")}
        replay = self._replay("batch.execute", payload, BatchExecution, context)
        if replay is not None:
            return replay.batch
        if request.expected_version is not None:
            self._version(value.version, request.expected_version)
        now = self._r._guard.now()
        if any(item.state == "running" and item.lease_until > now for item in value.items):
            raise Conflict("An item is already executing.", code="REPEAT_EXECUTION_ACTIVE")
        row_ids = (
            [
                item.row_id
                for item in value.items
                if item.state == "pending" or (item.state == "running" and item.lease_until <= now)
            ][: request.max_items]
            if value.state not in {"cancelled", "completed", "partial"}
            else []
        )
        # Admission itself changes the revision, so two confirmations of the same
        # version cannot both acquire a different set of rows.
        self._save_batch(value)
        execution = BatchExecution(
            batch=value,
            row_ids=row_ids,
            next_version=value.version,
            finished=not row_ids,
        )
        self._audit(batch_id, "batch_execution_admitted", context, {"rows": row_ids})
        return self._remember("batch.execute", payload, execution, context)

    @atomic
    def claim_execution_item(self, batch_id, context):
        execution = self._execution(batch_id, context)
        if execution.finished:
            return execution.batch
        claim = self.claim_item(
            batch_id,
            context,
            expected_version=execution.next_version,
            row_ids=set(execution.row_ids) - set(execution.completed_rows),
        )
        execution.batch = self.batch(batch_id, context)
        execution.next_version = execution.batch.version
        execution.finished = not isinstance(claim, ClaimedItem)
        self._save_execution(execution, context)
        return claim if claim is not None else execution.batch

    @atomic
    def complete_execution_item(self, claim, result, error_code, context):
        execution = self._execution(claim.batch_id, context)
        if execution.finished or claim.row_id not in execution.row_ids:
            raise Conflict("Item is outside this execution.", code="REPEAT_OPERATION_MISMATCH")
        self._version(self.batch(claim.batch_id, context).version, execution.next_version)
        value = self.complete_item(claim, result, error_code, context)
        execution.batch, execution.next_version = value, value.version
        execution.completed_rows.append(claim.row_id)
        execution.finished = len(execution.completed_rows) == len(execution.row_ids)
        self._save_execution(execution, context)
        return value

    @atomic
    def stop_batch_execution(self, batch_id, context):
        """An intervening command stops this run; retain its actual current state."""
        execution = self._execution(batch_id, context)
        execution.batch = self.batch(batch_id, context)
        execution.next_version, execution.finished = execution.batch.version, True
        self._save_execution(execution, context)
        return execution.batch

    @atomic
    def command_batch(self, batch_id, action, expected_version, context):
        self._scope(context, True)
        value = self.batch(batch_id, context)
        if action not in {"cancel", "resume"}:
            raise ContractViolation("Unsupported batch command.")
        payload = {"id": batch_id, "action": action, "expected_version": expected_version}
        replay = self._replay("batch.command", payload, Batch, context)
        if replay:
            return replay
        self._version(value.version, expected_version)
        for item in value.items:
            if action == "cancel" and item.state == "running":
                # Calls already made by an admitted attempt remain unknown, not zero.
                UsageRepository(self._r).release(context, f"repeat:{batch_id}:{item.row_id}")
            if action == "cancel" and item.state in {"pending", "running"}:
                item.state, item.lease_until = "cancelled", None
            elif action == "resume" and item.state in {"failed", "cancelled"}:
                if item.result_revision is not None:
                    item.refresh_generation += 1
                    item.case_revision = self._work(item.case_id, context).revision
                    item.ever_started = False
                item.state, item.error_code, item.attempts = "pending", None, 0
        if action == "cancel":
            self._r._write().execute(
                "DELETE FROM repeat_item_lease WHERE tenant_id=? AND batch_id=?",
                (context.tenant_id, batch_id),
            )
        value.state = "cancelled" if action == "cancel" else "queued"
        self._save_batch(value)
        self._audit(batch_id, f"batch_{action}", context)
        return self._remember("batch.command", payload, value, context)

    @atomic
    def claim_item(self, batch_id, context, *, expected_version=None, row_ids=None):
        self._scope(context, True)
        value = self.batch(batch_id, context)
        if expected_version is not None:
            self._version(value.version, expected_version)
        if value.state in {"cancelled", "completed", "partial"}:
            return None
        now = self._r._guard.now()
        if (
            sum(i.state == "running" and i.lease_until and i.lease_until > now for i in value.items)
            >= 2
        ):
            return None
        for item in value.items:
            if row_ids is not None and item.row_id not in row_ids:
                continue
            if item.state == "pending" or (item.state == "running" and item.lease_until <= now):
                if item.attempts >= 3:
                    item.state, item.error_code, item.lease_until = "failed", "ATTEMPT_LIMIT", None
                    continue
                work = self._work(item.case_id, context)
                if work.content.scope.policy_version != value.policy_version:
                    item.state, item.error_code = "failed", "POLICY_VERSION_CHANGED"
                    continue
                self._owner(work.content.owner, context.tenant_id)
                # Once the original preview changes, the user must create a fresh preview.
                if not item.ever_started and work.revision != item.case_revision:
                    item.state, item.error_code = "failed", "CASE_REVISION_CHANGED"
                    continue
                self._refresh_permissions(work, context)
                token = self._r._guard.new_id("lease")
                until = now + timedelta(minutes=5)
                refusal = UsageRepository(self._r).admit(
                    context,
                    workflow="batch_refresh",
                    logical_key=f"repeat:{batch_id}:{item.row_id}",
                    resource_id=batch_id,
                    case_id=item.case_id,
                    case_revision=item.case_revision,
                    until=until,
                )
                if refusal is not None:
                    # Budget exhaustion pauses the batch before any source call.
                    self._save_batch(value)
                    return refusal
                item.state, item.lease_until = "running", until
                item.attempts += 1
                item.ever_started = True
                self._r._write().execute(
                    "INSERT OR REPLACE INTO repeat_item_lease VALUES(?,?,?,?,?)",
                    (context.tenant_id, batch_id, item.row_id, token, utc_text(until)),
                )
                self._save_batch(value)
                return ClaimedItem(
                    batch_id=batch_id,
                    row_id=item.row_id,
                    case_id=item.case_id,
                    case_revision=item.case_revision,
                    policy_version=value.policy_version,
                    lease_token=token,
                    lease_until=until,
                    operation_key=f"repeat:{batch_id}:{item.row_id}:{item.refresh_generation}",
                )
        self._save_batch(value)
        return None

    def _refresh_permissions(self, work, context):
        from cpdi_app_state.repeat_refresh import selected_scope

        public, private, _subject = selected_scope(work)
        self._r._require("entity:read", "case", work.case_id, context.tenant_id)
        if private:
            self._r._require("private_list:screen", "case", work.case_id, context.tenant_id)
        return public, private

    def _refresh_claim(self, claim, context):
        """Recheck the persisted lease before any evidence can be appended."""
        self._scope(context, True)
        now = self._r._guard.now()
        if isinstance(claim, ClaimedItem):
            execution = self._execution(claim.batch_id, context)
            value = self.batch(claim.batch_id, context)
            self._version(value.version, execution.next_version)
            item = next((item for item in value.items if item.row_id == claim.row_id), None)
            lease = self._r._db.execute(
                "SELECT * FROM repeat_item_lease WHERE tenant_id=? AND batch_id=? AND row_id=?",
                (context.tenant_id, claim.batch_id, claim.row_id),
            ).fetchone()
            valid = (
                not execution.finished
                and claim.row_id in execution.row_ids
                and claim.row_id not in execution.completed_rows
                and item is not None
                and item.state == "running"
                and claim.case_id == item.case_id
                and claim.case_revision == item.case_revision
                and claim.policy_version == value.policy_version
                and claim.operation_key
                == f"repeat:{claim.batch_id}:{item.row_id}:{item.refresh_generation}"
            )
        elif isinstance(claim, ClaimedWatch):
            value = self.watch(claim.watch_id, context)
            lease = self._row("repeat_watch", "watch_id", claim.watch_id, context)
            self._watch_content(value, context)
            if context.purpose_code == "scheduled_watch":
                self._scheduled_authorizers(lease)
            valid = (
                value.enabled
                and claim.case_id == value.case_id
                and claim.case_revision == lease["claim_revision"]
                and claim.policy_version == value.policy_version
                and claim.operation_key == lease["operation_key"]
            )
        else:
            raise ContractViolation("A persisted claim is required.", code="REPEAT_RESULT_SCOPE")
        reservation = self._r._db.execute(
            "SELECT * FROM usage_reservation WHERE tenant_id=? AND logical_key=?",
            (
                context.tenant_id,
                f"repeat:{claim.batch_id}:{claim.row_id}"
                if isinstance(claim, ClaimedItem)
                else claim.operation_key,
            ),
        ).fetchone()
        if (
            reservation is None
            or reservation["principal_id"] != context.principal_id
            or reservation["case_id"] != claim.case_id
            or reservation["case_revision"] != claim.case_revision
            or reservation["expires_key"] != utc_deadline_key(claim.lease_until)
        ):
            raise Conflict("Refresh admission changed.", code="REPEAT_LEASE_CONFLICT")
        if not valid or lease is None or lease["lease_token"] != claim.lease_token:
            raise Conflict("Refresh lease changed.", code="REPEAT_LEASE_CONFLICT")
        if not lease["lease_until"] or utc_deadline_key(lease["lease_until"]) <= utc_deadline_key(
            now
        ):
            raise Conflict("Refresh lease expired.", code="REPEAT_LEASE_EXPIRED")

    def refresh_input(self, claim, context):
        from cpdi_app_state.workflows import WorkflowRepository
        from cpdi_contracts.screening_usage import screening_request_hash
        from cpdi_contracts.workflows import RefreshWorkRequest

        self._refresh_claim(claim, context)
        repository = WorkflowRepository(self._r)
        legacy = repository.operation(
            claim.operation_key,
            screening_request_hash(
                claim.case_id, RefreshWorkRequest(expected_revision=claim.case_revision)
            ),
            context,
        )
        if legacy is not None:
            if (
                legacy.case_id != claim.case_id
                or legacy.content.scope.policy_version != claim.policy_version
            ):
                raise ContractViolation("Legacy refresh scope changed.", code="REPEAT_RESULT_SCOPE")
            return legacy, True
        work = self._work(claim.case_id, context)
        if (
            work.revision != claim.case_revision
            or work.content.scope.policy_version != claim.policy_version
        ):
            raise Conflict("Workflow changed during refresh.", code="VERSION_CONFLICT")
        self._owner(work.content.owner, context.tenant_id)
        self._refresh_permissions(work, context)
        return work, False

    @atomic
    def complete_refresh(self, claim, public_evidence, subject, context):
        """One transaction owns evidence, lease completion, usage, changes and receipt."""
        from cpdi_app_state.repeat_refresh import compose, result

        work, legacy = self.refresh_input(claim, context)
        if not legacy:
            work = compose(
                self._r,
                work,
                public_evidence,
                subject,
                context,
                receipt_key=claim.operation_key + ":policy-refresh-v1",
            )
        observed = result(work, legacy=legacy)
        if isinstance(claim, ClaimedItem):
            return self.complete_execution_item(claim, observed, None, context)
        return self.complete_watch(claim, observed, None, context)

    def _result(self, result, case_id, policy, context):
        if result.case_id != case_id or result.policy_version != policy:
            raise ContractViolation(
                "Refresh result scope does not match claim.", code="REPEAT_RESULT_SCOPE"
            )
        work = self._work(case_id, context, result.case_revision)
        if work.content.scope.policy_version != policy:
            raise ContractViolation(
                "Result policy does not match retained case.", code="REPEAT_RESULT_POLICY"
            )
        if result.observed_at > self._r._guard.now() + timedelta(minutes=1):
            raise ContractViolation("Refresh time is in the future.", code="REPEAT_RESULT_TIME")
        if result.source_cost != 0:
            raise ContractViolation(
                "Paid providers are not enabled for this queue.", code="REPEAT_PAID_SOURCE_DISABLED"
            )

    def _usage(self, operation_key, result, context):
        accepted = all(c.accepted and c.complete for c in result.collections)
        value = UsageEntry(
            operation_key=operation_key,
            case_id=result.case_id,
            case_revision=result.case_revision,
            completed_at=self._r._guard.now(),
            units=int(accepted and not result.shared_reuse),
            shared_reuse=result.shared_reuse,
            source_calls=result.source_calls,
            source_cost=result.source_cost,
            cost_currency=result.cost_currency,
        )
        previous = self._r._db.execute(
            "SELECT payload_json FROM repeat_usage WHERE tenant_id=? AND operation_key=?",
            (context.tenant_id, operation_key),
        ).fetchone()
        if previous:
            prior = UsageEntry.model_validate_json(previous["payload_json"])
            # Once charged, a logical result remains one unit. A later accepted retry
            # may upgrade a partial zero-unit result without charging either twice.
            value.units = max(value.units, prior.units)
            value.source_calls += prior.source_calls
            value.source_cost += prior.source_cost
            self._r._write().execute(
                "UPDATE repeat_usage SET payload_json=? WHERE tenant_id=? AND operation_key=?",
                (canonical_json_dumps(value), context.tenant_id, operation_key),
            )
        else:
            self._r._write().execute(
                "INSERT INTO repeat_usage VALUES(?,?,?)",
                (context.tenant_id, operation_key, canonical_json_dumps(value)),
            )

    @atomic
    def complete_item(
        self, claim: ClaimedItem, result: RefreshResult | None, error_code: str | None, context
    ):
        self._scope(context, True)
        value = self.batch(claim.batch_id, context)
        item = next((i for i in value.items if i.row_id == claim.row_id), None)
        lease = self._r._db.execute(
            "SELECT * FROM repeat_item_lease WHERE tenant_id=? AND batch_id=? AND row_id=?",
            (context.tenant_id, claim.batch_id, claim.row_id),
        ).fetchone()
        if (
            lease is None
            or lease["lease_token"] != claim.lease_token
            or item is None
            or item.state != "running"
            or claim.case_id != item.case_id
            or claim.policy_version != value.policy_version
            or claim.operation_key
            != f"repeat:{claim.batch_id}:{item.row_id}:{item.refresh_generation}"
        ):
            raise Conflict("Item lease is no longer current.", code="REPEAT_LEASE_CONFLICT")
        if lease["lease_until"] <= utc_text(self._r._guard.now()):
            raise Conflict("Item lease expired.", code="REPEAT_LEASE_EXPIRED")
        usage = dict(
            workflow="batch_refresh",
            resource_id=claim.batch_id,
            case_id=item.case_id,
            case_revision=result.case_revision if result else item.case_revision,
        )
        if result:
            self._result(result, item.case_id, value.policy_version, context)
            self._usage(f"repeat:{claim.batch_id}:{item.row_id}", result, context)
            UsageRepository(self._r).record(
                context,
                f"repeat:{claim.batch_id}:{item.row_id}",
                outcome=refresh_outcome(result),
                source_calls=result.source_calls,
                sources=[collection.source_identity for collection in result.collections],
                **usage,
            )
            item.result_revision = result.case_revision
            item.state = (
                "succeeded"
                if all(c.accepted and c.complete for c in result.collections)
                else "failed"
            )
            item.error_code = None if item.state == "succeeded" else "SOURCE_INCOMPLETE"
        else:
            if not error_code or len(error_code) > 120:
                raise ContractViolation("A bounded failure code is required.")
            UsageRepository(self._r).record(
                context,
                f"repeat:{claim.batch_id}:{item.row_id}",
                outcome="failed",
                source_calls=None,
                sources=[],
                error_code=error_code,
                **usage,
            )
            item.state, item.error_code = "failed", error_code
        item.lease_until = None
        self._r._write().execute(
            "DELETE FROM repeat_item_lease WHERE tenant_id=? AND batch_id=? AND row_id=?",
            (context.tenant_id, claim.batch_id, claim.row_id),
        )
        for duplicate in value.items:
            if duplicate.duplicate_of == item.row_id:
                duplicate.result_revision, duplicate.error_code = (
                    item.result_revision,
                    item.error_code,
                )
        self._save_batch(value)
        self._audit(
            value.batch_id,
            "batch_item_completed",
            context,
            {"row_id": item.row_id, "state": item.state, "revision": item.result_revision},
        )
        return value

    def watch(self, watch_id, context):
        value = Watch.model_validate_json(
            self._row("repeat_watch", "watch_id", watch_id, context)["payload_json"]
        )
        self._work(value.case_id, context)
        return self._watch_activity(value)

    def _watch_activity(self, value):
        now = self._r._guard.now()
        value.activity = (
            "paused"
            if not value.enabled
            else "failed"
            if value.last_error
            else "never_succeeded"
            if not value.last_success
            else "overdue"
            if value.last_success + timedelta(hours=value.freshness_hours) < now
            else "current"
        )
        return value

    def watches(self, context, *, after="", limit=20, due_only=False):
        self._scope(context)
        limit = max(1, min(50, limit))
        rows = self._r._db.execute(
            "SELECT watch_id FROM repeat_watch WHERE tenant_id=? AND watch_id>? "
            "AND (?=0 OR (enabled=1 AND next_due<=?)) ORDER BY watch_id LIMIT ?",
            (
                context.tenant_id,
                after,
                int(due_only),
                utc_text(self._r._guard.now()),
                limit + 1,
            ),
        ).fetchall()
        return {
            "items": [self.watch(r["watch_id"], context) for r in rows[:limit]],
            "next_cursor": rows[limit - 1]["watch_id"] if len(rows) > limit else None,
        }

    def _watch_content(self, content, context):
        self._owner(content.owner, context.tenant_id)
        work = self._work(content.case_id, context)
        if (
            work.kind != "relationship"
            or work.content.scope.policy_version != content.policy_version
        ):
            raise ContractViolation(
                "Watch requires a relationship case with the same policy version.",
                code="WATCH_SCOPE_INVALID",
            )

    @atomic
    def create_watch(self, body: WatchContent, context):
        self._scope(context, True)
        payload = body.model_dump(mode="json")
        replay = self._replay("watch.create", payload, Watch, context)
        if replay:
            self.watch(replay.watch_id, context)
            return self._watch_activity(replay)
        self._watch_content(body, context)
        value = Watch(
            **payload,
            watch_id=self._r._guard.new_id("watch"),
            tenant_id=context.tenant_id,
            version=1,
            next_due=self._r._guard.now(),
            activity="never_succeeded" if body.enabled else "paused",
        )
        self._r._write().execute(
            (
                "INSERT INTO "
                "repeat_watch(tenant_id,watch_id,version,next_due,enabled,"
                "payload_json) VALUES(?,?,?,?,?,?)"
            ),
            (
                value.tenant_id,
                value.watch_id,
                1,
                utc_text(value.next_due),
                int(value.enabled),
                canonical_json_dumps(value),
            ),
        )
        self._r._write().execute(
            "UPDATE repeat_watch SET created_by=? WHERE tenant_id=? AND watch_id=?",
            (context.principal_id, context.tenant_id, value.watch_id),
        )
        self._audit(value.watch_id, "watch_created", context)
        return self._remember("watch.create", payload, value, context)

    @atomic
    def update_watch(self, watch_id, body: UpdateWatch, context):
        self._scope(context, True)
        value = self.watch(watch_id, context)
        payload = {"id": watch_id, **body.model_dump(mode="json")}
        replay = self._replay("watch.update", payload, Watch, context)
        if replay:
            return self._watch_activity(replay)
        self._version(value.version, body.expected_version)
        self._watch_content(body.content, context)
        if body.content.case_id != value.case_id:
            raise ContractViolation(
                "A watch cannot be moved to another case; create a new watch.",
                code="WATCH_SUBJECT_IMMUTABLE",
            )
        running = self._row("repeat_watch", "watch_id", watch_id, context)["operation_key"]
        if running:
            # The update clears the lease, so its in-flight attempt can never report.
            UsageRepository(self._r).release(context, running)
        value = Watch.model_validate(
            {**value.model_dump(), **body.content.model_dump(), "version": value.version + 1}
        )
        self._store(
            "repeat_watch",
            "watch_id",
            value,
            "watch_updated",
            (int(value.enabled),),
        )
        self._audit(watch_id, "watch_updated", context, {"version": value.version})
        value = self._watch_activity(value)
        return self._remember("watch.update", payload, value, context)

    @atomic
    def claim_watch(self, watch_id, context):
        self._scope(context, True)
        value = self.watch(watch_id, context)
        self._watch_content(value, context)
        row = self._row("repeat_watch", "watch_id", watch_id, context)
        now = self._r._guard.now()
        if (
            not value.enabled
            or value.next_due > now
            or (row["lease_until"] and row["lease_until"] > utc_text(now))
        ):
            return None
        work = self._work(value.case_id, context)
        self._refresh_permissions(work, context)
        if context.purpose_code == "scheduled_watch":
            self._scheduled_authorizers(row)
        token, until = self._r._guard.new_id("lease"), now + timedelta(minutes=5)
        revision = row["claim_revision"] or self._work(value.case_id, context).revision
        operation = row["operation_key"] or (
            f"watch:{watch_id}:{canonical_json_hash([utc_text(value.next_due), value.version])}"
        )
        refusal = UsageRepository(self._r).admit(
            context,
            workflow="watch_refresh",
            logical_key=operation,
            resource_id=watch_id,
            case_id=value.case_id,
            case_revision=revision,
            until=until,
        )
        if refusal is not None:
            return refusal
        value.last_attempt = now
        value.version += 1
        self._store(
            "repeat_watch",
            "watch_id",
            value,
            "watch_claimed",
            (token, utc_text(until), operation, revision),
        )
        return ClaimedWatch(
            watch_id=watch_id,
            case_id=value.case_id,
            case_revision=revision,
            policy_version=value.policy_version,
            lease_token=token,
            lease_until=until,
            operation_key=operation,
        )

    @atomic
    def complete_watch(
        self, claim: ClaimedWatch, result: RefreshResult | None, error_code: str | None, context
    ):
        self._scope(context, True)
        value = self.watch(claim.watch_id, context)
        row = self._row("repeat_watch", "watch_id", claim.watch_id, context)
        if row["lease_token"] != claim.lease_token or row["operation_key"] != claim.operation_key:
            raise Conflict("Watch lease is no longer current.", code="REPEAT_LEASE_CONFLICT")
        now = self._r._guard.now()
        if row["lease_until"] <= utc_text(now):
            raise Conflict("Watch lease expired.", code="REPEAT_LEASE_EXPIRED")
        observation = row["observation_json"]
        usage = dict(
            workflow="watch_refresh",
            resource_id=claim.watch_id,
            case_id=value.case_id,
            case_revision=result.case_revision if result else claim.case_revision,
        )
        if result:
            self._result(result, value.case_id, value.policy_version, context)
            self._usage(claim.operation_key, result, context)
            UsageRepository(self._r).record(
                context,
                claim.operation_key,
                outcome=refresh_outcome(result),
                source_calls=result.source_calls,
                sources=[collection.source_identity for collection in result.collections],
                **usage,
            )
            complete = all(c.accepted and c.complete for c in result.collections)
            if observation:
                before = RefreshResult.model_validate_json(observation)
                differences = compare_observations(before, result)
                if (
                    differences["added"]
                    or differences["changed"]
                    or differences["removed"]
                    or differences["kind"] != "evidence"
                ):
                    # Semantic comparison excludes run timestamps and provider refresh revisions.
                    digest = canonical_json_hash(
                        {
                            "before_policy": before.policy_version,
                            "after_policy": result.policy_version,
                            "before": [
                                {
                                    "source": c.source_identity,
                                    "scope": c.comparison_key,
                                    "records": c.records,
                                }
                                for c in sorted(before.collections, key=lambda c: c.source_identity)
                            ],
                            "after": [
                                {
                                    "source": c.source_identity,
                                    "scope": c.comparison_key,
                                    "records": c.records,
                                }
                                for c in sorted(result.collections, key=lambda c: c.source_identity)
                            ],
                            "differences": differences,
                        }
                    )
                    existing = self._r._db.execute(
                        (
                            "SELECT change_id FROM repeat_change WHERE tenant_id=? AND "
                            "watch_id=? AND dedupe_sha256=?"
                        ),
                        (context.tenant_id, value.watch_id, digest),
                    ).fetchone()
                    if not existing:
                        change = Change(
                            change_id=self._r._guard.new_id("change"),
                            watch_id=value.watch_id,
                            case_id=value.case_id,
                            owner=value.owner,
                            version=1,
                            before=before,
                            after=result,
                            state="open",
                            created_at=now,
                            **differences,
                        )
                        self._r._write().execute(
                            "INSERT INTO repeat_change VALUES(?,?,?,?,?,?)",
                            (
                                context.tenant_id,
                                change.change_id,
                                value.watch_id,
                                1,
                                digest,
                                canonical_json_dumps(change),
                            ),
                        )
                        self._audit(
                            change.change_id,
                            "watch_change_detected",
                            context,
                            {"watch_id": value.watch_id, "case_id": value.case_id},
                        )
                        ChangeInboxRepository(self).record(change, "detected", context)
                    else:
                        recurring = self.change(existing["change_id"], context)
                        if recurring.state == "acknowledged":
                            previous_revision = recurring.after.case_revision
                            recurring.version += 1
                            recurring.state = "open"
                            recurring.before, recurring.after = before, result
                            recurring.acknowledged_by = None
                            recurring.acknowledged_at = None
                            recurring.receipt = None
                            self._r._write().execute(
                                "UPDATE repeat_change SET version=?,payload_json=? "
                                "WHERE tenant_id=? AND change_id=?",
                                (
                                    recurring.version,
                                    canonical_json_dumps(recurring),
                                    context.tenant_id,
                                    recurring.change_id,
                                ),
                            )
                            self._audit(
                                recurring.change_id,
                                "change_recurred",
                                context,
                                {
                                    "previous_after_revision": previous_revision,
                                    "after_revision": result.case_revision,
                                    "version": recurring.version,
                                },
                            )
                            ChangeInboxRepository(self).record(recurring, "recurred", context)
            if complete:
                value.last_success = result.observed_at
                observation = canonical_json_dumps(result)
                value.source_revisions = {c.source_identity: c.revision for c in result.collections}
            value.last_error = None if complete else "SOURCE_INCOMPLETE"
        else:
            if not error_code or len(error_code) > 120:
                raise ContractViolation("A bounded failure code is required.")
            UsageRepository(self._r).record(
                context,
                claim.operation_key,
                outcome="failed",
                source_calls=None,
                sources=[],
                error_code=error_code,
                **usage,
            )
            value.last_error = error_code
        value.next_due = now + timedelta(hours=value.interval_hours)
        value.version += 1
        self._store(
            "repeat_watch",
            "watch_id",
            value,
            "watch_completed",
            (utc_text(value.next_due), observation),
        )
        self._audit(
            value.watch_id,
            "watch_run_completed",
            context,
            {"case_id": value.case_id, "error_code": value.last_error},
        )
        return self.watch(value.watch_id, context)

    def change(self, change_id, context):
        value = Change.model_validate_json(
            self._row("repeat_change", "change_id", change_id, context)["payload_json"]
        )
        self._work(value.case_id, context)
        return value

    def changes(self, context, *, after="", limit=20, state="all", owner="", case_id=""):
        return ChangeInboxRepository(self).changes(
            context, after=after, limit=limit, state=state, owner=owner, case_id=case_id
        )

    def change_history(self, change_id, context, *, after="", limit=10):
        return ChangeInboxRepository(self).history(change_id, context, after=after, limit=limit)

    def change_revision(self, change_id, version, context):
        return ChangeInboxRepository(self).revision(change_id, version, context)

    @atomic
    def command_change(self, change_id, body: ChangeCommand, context):
        self._scope(context, True)
        value = self.change(change_id, context)
        self._r._require("case:write", "case", value.case_id, context.tenant_id)
        payload = {"id": change_id, **body.model_dump(mode="json")}
        replay = self._replay("change.command", payload, Change, context)
        if replay:
            return replay
        self._version(value.version, body.expected_version)
        self._owner(body.owner, context.tenant_id)
        value.state, value.owner, value.receipt = body.state, body.owner, body.receipt
        value.acknowledged_by = context.principal_id if body.state == "acknowledged" else None
        value.acknowledged_at = self._r._guard.now() if body.state == "acknowledged" else None
        value.version += 1
        self._r._write().execute(
            "UPDATE repeat_change SET version=?,payload_json=? WHERE tenant_id=? AND change_id=?",
            (value.version, canonical_json_dumps(value), context.tenant_id, change_id),
        )
        self._audit(
            change_id,
            f"change_{body.state}",
            context,
            {"owner": body.owner, "receipt": body.receipt, "version": value.version},
        )
        ChangeInboxRepository(self).record(value, "reviewed", context)
        return self._remember("change.command", payload, value, context)

    def usage(self, context, *, after="", limit=50):
        self._scope(context)
        limit = max(1, min(100, limit))
        rows = self._r._db.execute(
            (
                "SELECT operation_key,payload_json FROM repeat_usage WHERE "
                "tenant_id=? AND operation_key>? ORDER BY operation_key LIMIT ?"
            ),
            (context.tenant_id, after, limit + 1),
        ).fetchall()
        values = [UsageEntry.model_validate_json(r["payload_json"]) for r in rows[:limit]]
        for value in values:
            self._work(value.case_id, context)
        return {
            "items": values,
            "next_cursor": rows[limit - 1]["operation_key"] if len(rows) > limit else None,
            "policy": (
                "Completed accepted refreshes count once. Shared reuse, "
                "incomplete, failed and cancelled work count zero units. Paid "
                "sources are disabled."
            ),
        }

    def _scheduler_scope(self, context):
        self._r._context_matches(context)
        principal = self._r._context_principal()
        if context.tenant_id is not None or principal.principal_type != "internal_service":
            raise Forbidden(
                "Only the internal scheduler can dispatch watches.", code="SCHEDULER_REQUIRED"
            )
        self._r._require("internal:repeat_scheduler", "repeat_scheduler", "due", None)

    def _scheduled_authorizers(self, row):
        tenant = row["tenant_id"]
        active = self._r._db.execute(
            "SELECT status FROM identity_tenant WHERE tenant_id=?", (tenant,)
        ).fetchone()
        if active is None or active["status"] != "active" or not row["created_by"]:
            raise Forbidden("Watch authorizers are unavailable.", code="WATCH_AUTHORIZER_REVOKED")
        watch = Watch.model_validate_json(row["payload_json"])
        resource = ResourceRef(resource_type="case", resource_id=watch.case_id, tenant_id=tenant)
        self._r._visible_case_row(tenant, watch.case_id)
        from cpdi_contracts.workflow_policy import refresh_sources
        from cpdi_contracts.workflows import WorkRevision

        # The internal scheduler has no tenant context. Validate the exact retained
        # workflow before deriving conditional authorizer permissions, never impersonate.
        stored = self._r._db.execute(
            "SELECT * FROM work_revision WHERE tenant_id=? AND case_id=? "
            "ORDER BY revision DESC LIMIT 1",
            (tenant, watch.case_id),
        ).fetchone()
        if stored is None:
            raise NotFound("Scheduled workflow was not found.")
        work = WorkRevision.model_validate_json(stored["payload_json"])
        if (work.tenant_id, work.case_id, work.revision, work.sha256) != (
            tenant,
            watch.case_id,
            stored["revision"],
            stored["sha256"],
        ):
            raise ContractViolation(
                "Scheduled workflow binding changed.", code="REPEAT_RESULT_SCOPE"
            )
        permissions = ["case:read", "case:write", "entity:read"]
        if refresh_sources(work)[1]:
            permissions.append("private_list:screen")
        for principal_id in {row["created_by"], watch.owner}:
            principal = self._r.get_principal(principal_id)
            if principal.tenant_id != tenant or principal.principal_type == "internal_service":
                raise Forbidden(
                    "Watch authorizer is outside its tenant.", code="WATCH_AUTHORIZER_REVOKED"
                )
            for permission in permissions:
                self._r._policy.require(principal, permission, resource)
            client = self._r._db.execute(
                "SELECT active,expires_at,revoked_at FROM identity_api_client "
                "WHERE api_client_id=? AND tenant_id=?",
                (principal_id, tenant),
            ).fetchone()
            if client and (
                not client["active"]
                or client["revoked_at"]
                or (
                    client["expires_at"]
                    and utc_deadline_key(client["expires_at"])
                    <= utc_deadline_key(self._r._guard.now())
                )
            ):
                raise Forbidden("Watch authorizer expired.", code="WATCH_AUTHORIZER_REVOKED")
        return watch

    def _dispatch_audit(self, row, event, context, metadata=None):
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action="internal:repeat_scheduler",
                resource=ResourceRef(
                    resource_type="watch", resource_id=row["watch_id"], tenant_id=row["tenant_id"]
                ),
                decision="allowed",
                reason_code="scheduled_watch_dispatch",
                metadata=metadata or {},
            ),
            context,
        )

    @atomic
    def discover_scheduled(self, context, *, limit=10, cursor=None):
        self._scheduler_scope(context)
        if not 1 <= limit <= 10:
            raise ContractViolation("Scheduler discovery limit must be between one and ten.")
        position = cursor_decode(cursor, "scheduled-watches:v1") or ["", ""]
        if len(position) != 2:
            raise ContractViolation("Invalid scheduler cursor.", code="CURSOR_INVALID")
        now = utc_text(self._r._guard.now())
        rows = self._r._db.execute(
            "SELECT * FROM repeat_watch WHERE enabled=1 AND next_due<=? "
            "AND (tenant_id>? OR (tenant_id=? AND watch_id>?)) "
            "ORDER BY tenant_id,watch_id LIMIT ?",
            (now, position[0], position[0], position[1], limit),
        ).fetchall()
        items = []
        for row in rows:
            try:
                watch = self._scheduled_authorizers(row)
            except (Forbidden, Unauthorized, NotFound):
                # A schedule remains visibly stale; source calls never run as an admin fallback.
                continue
            dispatch = self._r._db.execute(
                "SELECT * FROM repeat_scheduled_dispatch WHERE tenant_id=? AND watch_id=? "
                "AND due_at=? AND schedule_generation=?",
                (row["tenant_id"], row["watch_id"], row["next_due"], row["schedule_generation"]),
            ).fetchone()
            if dispatch is None:
                dispatch_id = self._r._guard.new_id("dispatch")
                self._r._write().execute(
                    "INSERT INTO repeat_scheduled_dispatch(dispatch_id,tenant_id,watch_id,due_at,"
                    "schedule_generation,created_by,owner_id,state,created_at) "
                    "VALUES(?,?,?,?,?,?,?,'pending',?)",
                    (
                        dispatch_id,
                        row["tenant_id"],
                        row["watch_id"],
                        row["next_due"],
                        row["schedule_generation"],
                        row["created_by"],
                        watch.owner,
                        now,
                    ),
                )
                self._dispatch_audit(
                    row, "scheduled_watch_dispatched", context, {"dispatch_id": dispatch_id}
                )
                items.append(ScheduledDispatch(dispatch_id=dispatch_id, attempt=0))
            elif dispatch["state"] in {"pending", "failed", "running"} and dispatch["attempt"] < 3:
                if not dispatch["lease_until"] or dispatch["lease_until"] <= now:
                    items.append(
                        ScheduledDispatch(
                            dispatch_id=dispatch["dispatch_id"], attempt=dispatch["attempt"]
                        )
                    )
        return ScheduledDispatchPage(
            items=items,
            next_cursor=(
                cursor_encode("scheduled-watches:v1", [rows[-1]["tenant_id"], rows[-1]["watch_id"]])
                if len(rows) == limit
                else None
            ),
        )

    def _dispatch(self, dispatch_id):
        row = self._r._db.execute(
            "SELECT * FROM repeat_scheduled_dispatch WHERE dispatch_id=?", (dispatch_id,)
        ).fetchone()
        if row is None:
            raise NotFound("Scheduled dispatch was not found.", code="SCHEDULED_DISPATCH_NOT_FOUND")
        return row

    def _dispatch_result(self, row):
        return ScheduledDispatchResult(
            dispatch_id=row["dispatch_id"], state=row["state"], error_code=row["error_code"]
        )

    def scheduled_occurrence(self, dispatch_id, context, *, watch_id=None):
        """Read an exact occurrence under current normal watch/case authority."""
        from cpdi_contracts.unfinished_work import WatchOccurrence

        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM repeat_scheduled_dispatch WHERE tenant_id=? AND dispatch_id=?",
            (tenant, dispatch_id),
        ).fetchone()
        if row is None or (watch_id is not None and row["watch_id"] != watch_id):
            raise NotFound("Watch occurrence not found.", code="SCHEDULED_DISPATCH_NOT_FOUND")
        watch = self.watch(row["watch_id"], context)
        current = self._row("repeat_watch", "watch_id", watch.watch_id, context)
        return WatchOccurrence(
            tenant_id=tenant,
            dispatch_id=row["dispatch_id"],
            watch_id=watch.watch_id,
            case_id=watch.case_id,
            title=watch.title,
            state=row["state"],
            created_by=row["created_by"],
            owner_id=row["owner_id"],
            due_at=row["due_at"],
            created_at=row["created_at"],
            completed_at=row["completed_at"],
            attempt=row["attempt"],
            lease_until=row["lease_until"],
            error_code=row["error_code"],
            configuration_current=row["schedule_generation"] == current["schedule_generation"],
        )

    def _dispatch_cancel(self, row, context, reason):
        self._r._write().execute(
            "UPDATE repeat_scheduled_dispatch SET state='cancelled',error_code=?,lease_until=NULL,"
            "completed_at=? WHERE dispatch_id=?",
            (reason, utc_text(self._r._guard.now()), row["dispatch_id"]),
        )
        self._dispatch_audit(
            row,
            "scheduled_watch_cancelled",
            context,
            {"dispatch_id": row["dispatch_id"], "reason": reason},
        )
        return self._dispatch_result(self._dispatch(row["dispatch_id"]))

    def _dispatch_watch(self, row):
        watch_row = self._r._db.execute(
            "SELECT * FROM repeat_watch WHERE tenant_id=? AND watch_id=?",
            (row["tenant_id"], row["watch_id"]),
        ).fetchone()
        if watch_row is None:
            raise NotFound("Scheduled watch was not found.")
        return watch_row, self._scheduled_authorizers(watch_row)

    @atomic
    def begin_scheduled(self, dispatch_id, attempt, run_id, context):
        self._scheduler_scope(context)
        if not 1 <= attempt <= 3 or not run_id or len(run_id) > 128:
            raise ContractViolation("Invalid bounded dispatch attempt.")
        row = self._dispatch(dispatch_id)
        if row["state"] in {"completed", "cancelled"}:
            return self._dispatch_result(row)
        try:
            watch_row, watch = self._dispatch_watch(row)
        except (Forbidden, Unauthorized, NotFound):
            return self._dispatch_cancel(row, context, "WATCH_AUTHORIZER_REVOKED")
        if (
            not watch.enabled
            or watch_row["schedule_generation"] != row["schedule_generation"]
            or watch.owner != row["owner_id"]
            or watch_row["created_by"] != row["created_by"]
        ):
            return self._dispatch_cancel(row, context, "WATCH_CONFIGURATION_CHANGED")
        if watch_row["next_due"] != row["due_at"]:
            # Another authorized run already completed this exact scheduled occurrence.
            return self.finish_scheduled(
                dispatch_id, row["attempt"] or attempt, row["dagster_run_id"] or run_id, context
            )
        now = self._r._guard.now()
        if row["lease_until"] and row["lease_until"] > utc_text(now):
            return self._dispatch_result(row)
        if attempt < row["attempt"]:
            raise Conflict("Stale scheduled attempt.", code="SCHEDULED_ATTEMPT_CONFLICT")
        self._r._write().execute(
            "UPDATE repeat_scheduled_dispatch SET state='running',attempt=?,dagster_run_id=?,"
            "lease_until=?,error_code=NULL WHERE dispatch_id=?",
            (attempt, run_id, utc_text(now + timedelta(minutes=5)), dispatch_id),
        )
        self._dispatch_audit(
            row,
            "scheduled_watch_started",
            context,
            {"dispatch_id": dispatch_id, "attempt": attempt, "dagster_run_id": run_id},
        )
        return MutationContext(
            trace_id=context.trace_id,
            principal_id=watch.owner,
            tenant_id=row["tenant_id"],
            purpose_code="scheduled_watch",
            idempotency_key=f"scheduled:{dispatch_id}:{attempt}",
        ), watch.watch_id

    @atomic
    def finish_scheduled(self, dispatch_id, attempt, run_id, context, error_code=None):
        self._scheduler_scope(context)
        row = self._dispatch(dispatch_id)
        if row["state"] in {"completed", "cancelled"}:
            return self._dispatch_result(row)
        if row["dagster_run_id"] is not None and (
            row["dagster_run_id"] != run_id or row["attempt"] != attempt
        ):
            raise Conflict("Stale scheduled completion.", code="SCHEDULED_ATTEMPT_CONFLICT")
        try:
            watch_row, watch = self._dispatch_watch(row)
        except (Forbidden, Unauthorized, NotFound):
            return self._dispatch_cancel(row, context, "WATCH_AUTHORIZER_REVOKED")
        if not watch.enabled or watch_row["schedule_generation"] != row["schedule_generation"]:
            return self._dispatch_cancel(row, context, "WATCH_CONFIGURATION_CHANGED")
        completed = watch_row["next_due"] != row["due_at"]
        state = "completed" if completed else "failed" if error_code else "running"
        safe_error = (
            watch.last_error if completed else "SCHEDULED_EXECUTION_FAILED" if error_code else None
        )
        self._r._write().execute(
            "UPDATE repeat_scheduled_dispatch SET state=?,error_code=?,"
            "lease_until=CASE WHEN ?='running' THEN lease_until ELSE NULL END,completed_at=? "
            "WHERE dispatch_id=?",
            (
                state,
                safe_error,
                state,
                utc_text(self._r._guard.now()) if state != "running" else None,
                dispatch_id,
            ),
        )
        self._dispatch_audit(
            row,
            "scheduled_watch_finished",
            context,
            {"dispatch_id": dispatch_id, "state": state, "error_code": safe_error},
        )
        return self._dispatch_result(self._dispatch(dispatch_id))
