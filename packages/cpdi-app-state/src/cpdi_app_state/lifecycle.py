"""Lifecycle restrictions preserve retained evidence; shares grant one pinned report only."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import timedelta
from functools import wraps

from pydantic import SecretStr

from cpdi_app_state.sqlite import utc_deadline_key, utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    NotFound,
    ReadContext,
    ReportRequestState,
    ResourceRef,
    Unauthorized,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.lifecycle import (
    CaseLifecycle,
    CreateReportShare,
    Hold,
    HoldCommand,
    LifecycleCommand,
    OffboardWorkspace,
    ReportShare,
    RetentionObject,
    RetentionPlan,
    SharedArtifact,
    ShareDerivative,
    SharedReportView,
    ShareSecretOnce,
)


def _report_state(payload):
    value = json.loads(payload)
    value.pop("_request", None)
    return ReportRequestState.model_validate(value)


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _atomic(function):
    @wraps(function)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT lifecycle_command")
        try:
            result = function(self, *args, **kwargs)
            db.execute("RELEASE lifecycle_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO lifecycle_command")
            db.execute("RELEASE lifecycle_command")
            raise

    return invoke


class LifecycleRepository:
    def __init__(self, repository):
        self._r = repository

    def _scope(self, context, permission="case:lifecycle"):
        tenant = self._r._tenant_context(context)
        self._r._require(permission, "workspace", tenant, tenant)
        return tenant

    def _raw_case(self, tenant, case_id):
        row = self._r._db.execute(
            "SELECT 1 FROM cases_case WHERE tenant_id=? AND case_id=?", (tenant, case_id)
        ).fetchone()
        if row is None:
            raise NotFound("Case not found.")

    def assert_case_access(self, tenant, case_id):
        """Read gate used by all ordinary case/report readers, with no admin bypass."""
        active = self._r._db.execute(
            "SELECT 1 FROM identity_tenant WHERE tenant_id=? AND status='active'",
            (tenant,),
        ).fetchone()
        blocked = self._r._db.execute(
            "SELECT 1 FROM lifecycle_case WHERE tenant_id=? AND case_id=? "
            "AND (access='restricted' OR cpdi_utc_deadline(retain_until)<=cpdi_utc_deadline(?))",
            (tenant, case_id, utc_text(self._r._guard.now())),
        ).fetchone()
        if active is None or blocked:
            raise NotFound("Case not found.")

    def _audit(self, identity, event, context, metadata=None):
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action="case:lifecycle",
                resource=ResourceRef(
                    resource_type="case_lifecycle",
                    resource_id=identity,
                    tenant_id=context.tenant_id,
                ),
                decision="allowed",
                reason_code="private_lifecycle",
                metadata=metadata or {},
            ),
            context,
        )

    def _replay(self, action, body, context):
        self._r._context_matches(context)
        digest = canonical_json_hash({"action": action, "body": body})
        row = self._r._db.execute(
            "SELECT * FROM lifecycle_operation WHERE tenant_id=? AND key_hash=?",
            (context.tenant_id, _hash(context.idempotency_key)),
        ).fetchone()
        if row:
            if row["principal_id"] != context.principal_id or row["request_hash"] != digest:
                raise Conflict(
                    "Operation key belongs to a different request.", code="LIFECYCLE_KEY_CONFLICT"
                )
            return row["payload_json"]
        return None

    def _remember(self, action, body, result, context):
        self._r._write().execute(
            "INSERT INTO lifecycle_operation VALUES(?,?,?,?,?)",
            (
                context.tenant_id,
                _hash(context.idempotency_key),
                context.principal_id,
                canonical_json_hash({"action": action, "body": body}),
                canonical_json_dumps(result),
            ),
        )
        return result

    def get(self, case_id, context):
        tenant = self._scope(context)
        self._raw_case(tenant, case_id)
        row = self._r._db.execute(
            "SELECT payload_json FROM lifecycle_case WHERE tenant_id=? AND case_id=?",
            (tenant, case_id),
        ).fetchone()
        value = (
            CaseLifecycle.model_validate_json(row[0])
            if row
            else CaseLifecycle(case_id=case_id, tenant_id=tenant, version=0)
        )
        value.holds = [
            Hold.model_validate_json(r[0])
            for r in self._r._db.execute(
                "SELECT payload_json FROM lifecycle_hold WHERE tenant_id=? AND "
                "case_id=? ORDER BY released_at IS NOT NULL, hold_id DESC LIMIT 201",
                (tenant, case_id),
            )
        ]
        value.holds_history_truncated = len(value.holds) > 200
        value.holds = value.holds[:200]
        return value

    def _save(self, value, context):
        value.holds.sort(key=lambda item: item.hold_id, reverse=True)
        value.holds.sort(key=lambda item: item.released_at is not None)
        value.holds_history_truncated = value.holds_history_truncated or len(value.holds) > 200
        value.holds = value.holds[:200]
        value.version += 1
        value.updated_by, value.updated_at = context.principal_id, self._r._guard.now()
        self._r._write().execute(
            "INSERT INTO lifecycle_case VALUES(?,?,?,?,?,?) ON "
            "CONFLICT(tenant_id,case_id) DO UPDATE "
            "SET version=excluded.version, access=excluded.access, "
            "retain_until=excluded.retain_until, payload_json=excluded.payload_json",
            (
                value.tenant_id,
                value.case_id,
                value.version,
                value.access,
                utc_text(value.retain_until) if value.retain_until else None,
                canonical_json_dumps(value.model_copy(update={"holds": []})),
            ),
        )

    @_atomic
    def update(self, case_id, body: LifecycleCommand, context):
        value = self.get(case_id, context)
        payload = {"case_id": case_id, **body.model_dump(mode="json")}
        replay = self._replay("lifecycle.update", payload, context)
        if replay:
            return CaseLifecycle.model_validate_json(replay)
        if value.version != body.expected_version:
            raise Conflict("Lifecycle changed; reload first.", code="LIFECYCLE_VERSION_CONFLICT")
        value.access, value.retain_until, value.reason = body.access, body.retain_until, body.reason
        self._save(value, context)
        self._audit(
            case_id,
            "case_lifecycle_updated",
            context,
            {"version": value.version, "reason": body.reason},
        )
        return self._remember("lifecycle.update", payload, value, context)

    @_atomic
    def hold(self, case_id, body: HoldCommand, context, *, release_id=None):
        value = self.get(case_id, context)
        payload = {"case_id": case_id, "release_id": release_id, **body.model_dump(mode="json")}
        replay = self._replay("lifecycle.hold", payload, context)
        if replay:
            return CaseLifecycle.model_validate_json(replay)
        if value.version != body.expected_version:
            raise Conflict("Lifecycle changed; reload first.", code="LIFECYCLE_VERSION_CONFLICT")
        now = self._r._guard.now()
        if release_id:
            entry = next((item for item in value.holds if item.hold_id == release_id), None)
            if entry is None:
                raise NotFound("Hold not found.")
            if entry.released_at:
                raise Conflict("Hold was already released.")
            entry.released_at, entry.released_by, entry.release_reason = (
                now,
                context.principal_id,
                body.reason,
            )
            self._r._write().execute(
                "UPDATE lifecycle_hold SET released_at=?,payload_json=? WHERE "
                "hold_id=? AND tenant_id=?",
                (utc_text(now), canonical_json_dumps(entry), release_id, context.tenant_id),
            )
        else:
            if sum(item.released_at is None for item in value.holds) >= 50:
                raise ContractViolation(
                    "Review existing holds before creating more.", code="HOLD_LIMIT"
                )
            entry = Hold(
                hold_id=self._r._guard.new_id("hold"),
                reason=body.reason,
                created_by=context.principal_id,
                created_at=now,
            )
            self._r._write().execute(
                "INSERT INTO lifecycle_hold VALUES(?,?,?,NULL,?)",
                (entry.hold_id, context.tenant_id, case_id, canonical_json_dumps(entry)),
            )
            value.holds.append(entry)
        self._save(value, context)
        self._audit(
            case_id,
            "case_hold_released" if release_id else "case_hold_created",
            context,
            {"hold_id": entry.hold_id, "version": value.version, "reason": body.reason},
        )
        return self._remember("lifecycle.hold", payload, value, context)

    def retention_plan(self, case_id, context):
        value = self.get(case_id, context)
        now = self._r._guard.now()
        blockers = []
        if value.retain_until is None:
            blockers.append("RETENTION_DEADLINE_NOT_SET")
        elif value.retain_until > now:
            blockers.append("RETENTION_NOT_DUE")
        if any(item.released_at is None for item in value.holds):
            blockers.append("ACTIVE_HOLD")
        if value.access == "active":
            blockers.append("CASE_ACCESS_NOT_RESTRICTED")
        objects = []
        report_rows = self._r._db.execute(
            "SELECT r.payload_json FROM reports_report_request r JOIN work_report w "
            "ON w.report_id=r.report_id "
            "AND w.tenant_id=r.tenant_id WHERE w.case_id=? AND w.tenant_id=? "
            "ORDER BY w.report_id LIMIT 201",
            (case_id, context.tenant_id),
        ).fetchall()
        if len(report_rows) > 200:
            blockers.append("REPORT_OBJECT_INVENTORY_TRUNCATED_REQUIRES_OWNER_EXPORT")
        for row in report_rows[:200]:
            report = _report_state(row[0])
            if report.result:
                objects.extend(
                    RetentionObject(
                        report_id=str(report.report_id),
                        artifact_kind=a.kind,
                        object_key=str(a.object.key),
                        sha256=a.artifact_hash.hex_digest,
                        size_bytes=a.object.size_bytes,
                    )
                    for a in report.result.artifacts
                )
        counts = {}
        for table in (
            "cases_case_subject",
            "cases_case_note",
            "work_revision",
            "work_report",
            "cases_opportunity_evidence",
            "document_state",
            "kyb_request_state",
            "kyb_submission",
            "ownership_declaration_revision",
        ):
            # Table identifiers are fixed by this producer, never a request field.
            counts[table] = self._r._db.execute(
                f"SELECT count(*) FROM {table} WHERE tenant_id=? AND case_id=?",  # noqa: S608
                (context.tenant_id, case_id),
            ).fetchone()[0]
        body = dict(
            case_id=case_id,
            tenant_id=context.tenant_id,
            lifecycle_version=value.version,
            generated_at=now,
            eligible_for_review=not blockers,
            blockers=blockers,
            managed_objects=objects,
            retained_record_counts=counts,
            required_follow_up=[
                "Tenant documents use their own hold-aware deletion workflow; other P03 "
                "retained objects still need a purge capability and deletion receipts",
                "P05 approved purge of immutable private evidence with minimal audit preservation",
                "Verify derived indexes, caches, backups and restore manifests",
                "Downloaded or externally copied artifacts cannot be recalled",
            ],
            physical_deletion_enabled=False,
        )
        plan = RetentionPlan(**body, sha256="")
        plan.sha256 = canonical_json_hash(plan.model_dump(mode="json", exclude={"sha256"}))
        return plan

    @_atomic
    def offboard(self, body: OffboardWorkspace, context):
        tenant = self._scope(context, "membership:manage")
        if body.confirm_tenant_id != tenant:
            raise ContractViolation(
                "Confirm the current organization identifier.",
                code="OFFBOARD_CONFIRMATION_REQUIRED",
            )
        payload = body.model_dump(mode="json")
        replay = self._replay("workspace.offboard", payload, context)
        if replay:
            return json.loads(replay)
        now = utc_text(self._r._guard.now())
        self._r._write().execute(
            "UPDATE identity_tenant SET status='offboarded' WHERE tenant_id=?", (tenant,)
        )
        self._r._write().execute(
            "UPDATE identity_customer_session SET revoked_at=? WHERE tenant_id=? AND "
            "revoked_at IS NULL",
            (now, tenant),
        )
        self._r._write().execute(
            "UPDATE identity_api_client SET active=0,revoked_at=? WHERE tenant_id=? "
            "AND revoked_at IS NULL",
            (now, tenant),
        )
        self._r._write().execute(
            "UPDATE identity_invite SET revoked_at=? WHERE tenant_id=? AND "
            "accepted_at IS NULL AND revoked_at IS NULL",
            (now, tenant),
        )
        self._r._write().execute(
            "UPDATE lifecycle_report_share SET revoked_at=? WHERE tenant_id=? AND "
            "revoked_at IS NULL",
            (now, tenant),
        )
        # Counterparty portal sessions are disposable; request links already fail closed
        # because capability checks require an active workspace.
        self._r._write().execute("DELETE FROM kyb_portal_session WHERE tenant_id=?", (tenant,))
        self._audit(
            tenant,
            "workspace_offboarded",
            context,
            {"reason": body.reason, "physical_deletion": False},
        )
        return self._remember(
            "workspace.offboard",
            payload,
            {
                "tenant_id": tenant,
                "status": "offboarded",
                "physical_deletion": False,
                "retained_evidence": "Preserved under retention policy and holds; "
                "purge requires a separate verified plan.",
            },
            context,
        )

    def shares(self, case_id, context, *, limit=50, offset=0):
        self._scope(context, "report:share")
        self._raw_case(context.tenant_id, case_id)
        return [
            self._share_record(row)
            for row in self._r._db.execute(
                "SELECT * FROM lifecycle_report_share WHERE tenant_id=? AND case_id=? "
                "ORDER BY share_id DESC LIMIT ? OFFSET ?",
                (context.tenant_id, case_id, min(100, max(1, limit)), max(0, offset)),
            )
        ]

    def share(self, share_id, context):
        self._scope(context, "report:share")
        row = self._r._db.execute(
            "SELECT * FROM lifecycle_report_share WHERE tenant_id=? AND share_id=?",
            (context.tenant_id, share_id),
        ).fetchone()
        if row is None:
            raise NotFound("Share not found.")
        return self._share_record(row)

    def operation(self, key, context):
        tenant = self._r._tenant_context(context)
        row = self._r._db.execute(
            "SELECT principal_id,payload_json FROM lifecycle_operation "
            "WHERE tenant_id=? AND key_hash=?",
            (tenant, _hash(key)),
        ).fetchone()
        if row is None or row["principal_id"] != context.principal_id:
            raise NotFound("Committed lifecycle operation not found.")
        value = json.loads(row["payload_json"])
        permission = (
            "report:share"
            if "share_id" in value
            else ("membership:manage" if value.get("status") == "offboarded" else "case:lifecycle")
        )
        self._scope(context, permission)
        return value

    @staticmethod
    def _share_record(row):
        value = ReportShare.model_validate_json(row["payload_json"])
        return ReportShare.model_validate({**value.model_dump(), "revoked_at": row["revoked_at"]})

    def _derivative_source(self, report):
        if report.template_code != "case_workflow_redacted_v1":
            return None
        from cpdi_app_state.report_views import ReportViewRepository

        row = self._r._db.execute(
            "SELECT * FROM report_derivative WHERE tenant_id=? AND report_id=?",
            (report.tenant_id, str(report.report_id)),
        ).fetchone()
        if row is None:
            raise ContractViolation("Derivative lineage missing.", code="SHARE_DERIVATIVE_INVALID")
        receipt = ReportViewRepository(self._r)._record(row)
        return ShareDerivative(
            derivative_sha256=receipt.sha256,
            parent_input_sha256=receipt.parent.input_sha256,
            policy_sha256=receipt.policy_sha256,
            field_count=len(receipt.field_ids),
        )

    @_atomic
    def create_share(self, case_id, body: CreateReportShare, context):
        self._scope(context, "report:share")
        self.assert_case_access(context.tenant_id, case_id)
        self._r._visible_case_row(context.tenant_id, case_id)
        self._r._require("case:read", "case", case_id, context.tenant_id)
        binding = self._r._db.execute(
            "SELECT revision FROM work_report WHERE tenant_id=? AND case_id=? AND report_id=?",
            (context.tenant_id, case_id, body.report_id),
        ).fetchone()
        if binding is None:
            raise NotFound("Report not found.")
        if binding[0] != body.expected_case_revision:
            raise Conflict(
                "Select the report's exact retained case revision.", code="SHARE_REVISION_MISMATCH"
            )
        report = self._r.get_report(body.report_id, context)
        if report.status not in {"ready_for_review", "released"} or not report.result:
            raise ContractViolation(
                "A completed retained report is required.", code="SHARE_REPORT_NOT_READY"
            )
        derivative = self._derivative_source(report)
        if (derivative is not None and body.expected_report_version is None) or (
            body.expected_report_version is not None
            and body.expected_report_version != report.version
        ):
            raise Conflict("Reviewed report version changed.", code="SHARE_VERSION_MISMATCH")
        if body.expected_derivative_sha256 != (
            derivative.derivative_sha256 if derivative else None
        ):
            raise Conflict(
                "Review the exact derivative before sharing.", code="SHARE_DERIVATIVE_MISMATCH"
            )
        # Absent additive fields preserve historical idempotency request hashes.
        action = {"case_id": case_id, **body.model_dump(mode="json", exclude_none=True)}
        if self._replay("share.create", action, context):
            raise Conflict(
                "The share was created; its secret is shown once. Revoke and reissue if lost.",
                code="SHARE_SECRET_ALREADY_ISSUED",
            )
        kinds = set(body.artifact_kinds)
        artifacts = [a for a in report.result.artifacts if a.kind in kinds]
        if (
            len(kinds) != len(body.artifact_kinds)
            or len(artifacts) != len(kinds)
            or {a.kind for a in artifacts} != kinds
        ):
            raise ContractViolation(
                "Requested report artifacts are unavailable.", code="SHARE_ARTIFACT_INVALID"
            )
        if any(a.object.sha256 != a.artifact_hash for a in artifacts):
            raise ContractViolation(
                "Report artifact hashes do not agree.", code="SHARE_ARTIFACT_INTEGRITY"
            )
        if any(
            a.object.size_bytes > (25_000_000 if a.kind == "pdf" else 2_000_000) for a in artifacts
        ):
            raise ContractViolation(
                "Report exceeds the sharing size bound.", code="SHARE_ARTIFACT_BOUND"
            )
        now = self._r._guard.now()
        share = ReportShare(
            derivative=derivative,
            share_id=self._r._guard.new_id("share"),
            tenant_id=context.tenant_id,
            case_id=case_id,
            report_id=body.report_id,
            case_revision=binding[0],
            report_version=report.version,
            title=body.title,
            audience=body.audience,
            rationale=body.rationale,
            artifacts=[
                SharedArtifact(
                    kind=a.kind, sha256=a.artifact_hash.hex_digest, size_bytes=a.object.size_bytes
                )
                for a in artifacts
            ],
            created_by=context.principal_id,
            created_at=now,
            expires_at=now + timedelta(hours=body.expires_in_hours),
        )
        token = secrets.token_urlsafe(32)
        self._r._write().execute(
            "INSERT INTO lifecycle_report_share VALUES(?,?,?,?,?,?,NULL,?)",
            (
                share.share_id,
                context.tenant_id,
                case_id,
                body.report_id,
                _hash(token),
                utc_text(share.expires_at),
                canonical_json_dumps(share),
            ),
        )
        self._audit(
            case_id,
            "report_share_created",
            context,
            {
                "share_id": share.share_id,
                "report_id": body.report_id,
                "case_revision": binding[0],
                "artifact_kinds": body.artifact_kinds,
                "audience": body.audience,
                "rationale": body.rationale,
            },
        )
        self._remember("share.create", action, share, context)
        return ShareSecretOnce(share=share, token=SecretStr(token))

    @_atomic
    def revoke_share(self, share_id, reason, context):
        self._scope(context, "report:share")
        payload = {"share_id": share_id, "reason": reason}
        replay = self._replay("share.revoke", payload, context)
        if replay:
            return ReportShare.model_validate_json(replay)
        row = self._r._db.execute(
            "SELECT * FROM lifecycle_report_share WHERE tenant_id=? AND share_id=?",
            (context.tenant_id, share_id),
        ).fetchone()
        if row is None:
            raise NotFound("Share not found.")
        if row["revoked_at"] is None:
            self._r._write().execute(
                "UPDATE lifecycle_report_share SET revoked_at=? WHERE share_id=?",
                (utc_text(self._r._guard.now()), share_id),
            )
            self._audit(
                row["case_id"],
                "report_share_revoked",
                context,
                {"share_id": share_id, "reason": reason},
            )
        value = self._share_record(
            self._r._db.execute(
                "SELECT * FROM lifecycle_report_share WHERE share_id=?", (share_id,)
            ).fetchone()
        )
        return self._remember("share.revoke", payload, value, context)

    def _valid_share(self, row):
        if (
            row is None
            or row["revoked_at"]
            or utc_deadline_key(row["expires_at"]) <= utc_deadline_key(self._r._guard.now())
        ):
            raise Unauthorized("Share is invalid or unavailable.", code="SHARE_UNAVAILABLE")
        share = self._share_record(row)
        try:
            from cpdi_app_state.report_retention import ReportRetentionRepository

            ReportRetentionRepository(self._r).assert_available(share.report_id)
            self.assert_case_access(share.tenant_id, share.case_id)
            self._r._visible_case_row(share.tenant_id, share.case_id)
            grantor = self._r.get_principal(share.created_by)
            client = self._r._db.execute(
                "SELECT active,expires_at,revoked_at FROM identity_api_client "
                "WHERE api_client_id=?",
                (share.created_by,),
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
                raise ValueError("SHARE_GRANTOR_REVOKED")
            binding = self._r._db.execute(
                "SELECT revision FROM work_report WHERE tenant_id=? AND case_id=? AND report_id=?",
                (share.tenant_id, share.case_id, share.report_id),
            ).fetchone()
            if binding is None or binding[0] != share.case_revision:
                raise ValueError("SHARE_BINDING_CHANGED")
            for action in ("report:share", "report:read", "case:read"):
                self._r._policy.require(
                    grantor,
                    action,
                    ResourceRef(
                        resource_type="case", resource_id=share.case_id, tenant_id=share.tenant_id
                    ),
                )
            report_row = self._r._db.execute(
                "SELECT payload_json FROM reports_report_request WHERE tenant_id=? AND report_id=?",
                (share.tenant_id, share.report_id),
            ).fetchone()
            report = _report_state(report_row[0])
            if self._derivative_source(report) != share.derivative:
                raise ValueError("SHARE_DERIVATIVE_CHANGED")
            if report.version != share.report_version or not report.result:
                raise ValueError("SHARE_REPORT_CHANGED")
            for allowed in share.artifacts:
                artifact = next(a for a in report.result.artifacts if a.kind == allowed.kind)
                if (
                    artifact.artifact_hash.hex_digest,
                    artifact.object.sha256.hex_digest,
                    artifact.object.size_bytes,
                ) != (
                    allowed.sha256,
                    allowed.sha256,
                    allowed.size_bytes,
                ):
                    raise ValueError("SHARE_ARTIFACT_CHANGED")
        except (Forbidden, Unauthorized, NotFound, ValueError, StopIteration, TypeError):
            raise Unauthorized(
                "Share is invalid or unavailable.", code="SHARE_UNAVAILABLE"
            ) from None
        return share

    def resolve_secret(self, token):
        if not 40 <= len(token) <= 128:
            raise Unauthorized("Share is invalid or unavailable.", code="SHARE_UNAVAILABLE")
        return self._valid_share(
            self._r._db.execute(
                "SELECT * FROM lifecycle_report_share WHERE token_hash=?", (_hash(token),)
            ).fetchone()
        )

    @_atomic
    def exchange(self, token, context):
        share = self.resolve_secret(token)
        self._r._context_matches(context)
        if (
            context.tenant_id != share.tenant_id
            or context.principal_id != f"share:{share.share_id}"
        ):
            raise Forbidden("Share context does not match.")
        now = self._r._guard.now()
        # Only disposable session verifiers are removed. The grant and immutable
        # exchange/download audit records remain retained under the evidence policy.
        self._r._write().execute(
            "DELETE FROM lifecycle_share_session WHERE token_hash IN ("
            "SELECT token_hash FROM lifecycle_share_session WHERE share_id=? "
            "AND (cpdi_utc_deadline(expires_at)<=cpdi_utc_deadline(?) OR "
            "revoked_at IS NOT NULL) LIMIT 100)",
            (share.share_id, utc_text(now)),
        )
        count = self._r._db.execute(
            "SELECT count(*) FROM lifecycle_share_session WHERE share_id=? AND "
            "cpdi_utc_deadline(expires_at)>cpdi_utc_deadline(?) AND revoked_at IS NULL",
            (share.share_id, utc_text(now)),
        ).fetchone()[0]
        if count >= 50:
            raise ContractViolation(
                "Share session capacity reached; retry later.", code="SHARE_SESSION_LIMIT"
            )
        session_token = secrets.token_urlsafe(32)
        until = min(share.expires_at, now + timedelta(minutes=10))
        self._r._write().execute(
            "INSERT INTO lifecycle_share_session VALUES(?,?,?,NULL)",
            (_hash(session_token), share.share_id, utc_text(until)),
        )
        self._audit(
            share.case_id,
            "report_share_exchanged",
            context,
            {"share_id": share.share_id, "recipient_identity": "capability_holder_not_identified"},
        )
        return share, session_token, until

    def resolve_shared_session(self, token):
        row = self._r._db.execute(
            "SELECT s.* FROM lifecycle_report_share s JOIN lifecycle_share_session c "
            "ON c.share_id=s.share_id WHERE c.token_hash=? AND "
            "cpdi_utc_deadline(c.expires_at)>cpdi_utc_deadline(?) AND "
            "c.revoked_at IS NULL",
            (_hash(token), utc_text(self._r._guard.now())),
        ).fetchone()
        return self._valid_share(row)

    @_atomic
    def record_shared_access(self, token, kind, context):
        share = self.resolve_shared_session(token)
        self._r._context_matches(context)
        if (
            context.tenant_id != share.tenant_id
            or context.principal_id != f"share:{share.share_id}"
        ):
            raise Forbidden("Share context does not match.")
        if kind not in {a.kind for a in share.artifacts}:
            raise NotFound("Shared artifact not found.")
        self._audit(
            share.case_id,
            "report_shared_artifact_accessed",
            context,
            {
                "share_id": share.share_id,
                "artifact_kind": kind,
                "report_id": share.report_id,
                "recipient_identity": "capability_holder_not_identified",
            },
        )
        return share

    @_atomic
    def close_shared_session(self, token, context):
        share = self.resolve_shared_session(token)
        if (
            context.tenant_id != share.tenant_id
            or context.principal_id != f"share:{share.share_id}"
        ):
            raise Forbidden("Share context does not match.")
        self._r._context_matches(context)
        self._r._write().execute(
            "UPDATE lifecycle_share_session SET revoked_at=? WHERE token_hash=?",
            (utc_text(self._r._guard.now()), _hash(token)),
        )

    @staticmethod
    def shared_view(share):
        return SharedReportView(
            derivative=share.derivative,
            title=share.title,
            case_revision=share.case_revision,
            report_version=share.report_version,
            artifacts=share.artifacts,
            expires_at=share.expires_at,
        )

    @staticmethod
    def grantor_context(share, trace_id):
        return ReadContext(
            trace_id=trace_id,
            principal_id=share.created_by,
            tenant_id=share.tenant_id,
            purpose_code="authorized_report_share",
        )
