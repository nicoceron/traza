"""Durable private portfolios, bounded refresh queues, watches and usage in P05."""

from __future__ import annotations

from datetime import timedelta
from functools import wraps
from typing import TYPE_CHECKING

from cpdi_app_state.sqlite import utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    MutationContext,
    NotFound,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.repeated_work import (
    Batch,
    BatchInput,
    BatchItem,
    BatchPreview,
    Change,
    ChangeCommand,
    ClaimedItem,
    ClaimedWatch,
    ConfirmBatch,
    Portfolio,
    PortfolioContent,
    PreviewRow,
    RefreshResult,
    UpdatePortfolio,
    UpdateWatch,
    UsageEntry,
    Watch,
    WatchContent,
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
        self._scope(context)
        rows, seen = [], {}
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
            maximum_source_calls=count * 6,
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
    def claim_item(self, batch_id, context):
        self._scope(context, True)
        value = self.batch(batch_id, context)
        if value.state in {"cancelled", "completed", "partial"}:
            return None
        now = self._r._guard.now()
        if (
            sum(i.state == "running" and i.lease_until and i.lease_until > now for i in value.items)
            >= 2
        ):
            return None
        for item in value.items:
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
                token = self._r._guard.new_id("lease")
                until = now + timedelta(minutes=5)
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
        if result:
            self._result(result, item.case_id, value.policy_version, context)
            self._usage(f"repeat:{claim.batch_id}:{item.row_id}", result, context)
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
        token, until = self._r._guard.new_id("lease"), now + timedelta(minutes=5)
        revision = row["claim_revision"] or self._work(value.case_id, context).revision
        operation = row["operation_key"] or (
            f"watch:{watch_id}:{canonical_json_hash([utc_text(value.next_due), value.version])}"
        )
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
        if result:
            self._result(result, value.case_id, value.policy_version, context)
            self._usage(claim.operation_key, result, context)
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
            if complete:
                value.last_success = result.observed_at
                observation = canonical_json_dumps(result)
                value.source_revisions = {c.source_identity: c.revision for c in result.collections}
            value.last_error = None if complete else "SOURCE_INCOMPLETE"
        else:
            if not error_code or len(error_code) > 120:
                raise ContractViolation("A bounded failure code is required.")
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

    def changes(self, context, *, after="", limit=20):
        self._scope(context)
        limit = max(1, min(50, limit))
        rows = self._r._db.execute(
            (
                "SELECT change_id FROM repeat_change WHERE tenant_id=? AND "
                "change_id>? ORDER BY change_id LIMIT ?"
            ),
            (context.tenant_id, after, limit + 1),
        ).fetchall()
        return {
            "items": [self.change(r["change_id"], context) for r in rows[:limit]],
            "next_cursor": rows[limit - 1]["change_id"] if len(rows) > limit else None,
        }

    @atomic
    def command_change(self, change_id, body: ChangeCommand, context):
        self._scope(context, True)
        value = self.change(change_id, context)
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
