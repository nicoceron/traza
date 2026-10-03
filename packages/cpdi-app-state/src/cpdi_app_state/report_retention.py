"""P05 admission, permanent report fences and append-only removal evidence."""

import json
from datetime import timedelta

from cpdi_app_state.lifecycle import LifecycleRepository, _atomic, _report_state
from cpdi_app_state.report_views import ReportViewRepository
from cpdi_app_state.sqlite import utc_deadline_key, utc_text
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    IntegrityFailure,
    NotFound,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.report_retention import (
    ReportRemovalAdmission,
    ReportRemovalOutcome,
    ReportRemovalStatus,
    ReportRetentionCandidate,
    ReportRetentionPage,
    ReportRetentionPlan,
    RetainedReportObjects,
    retention_request_hash,
    sign,
)
from cpdi_contracts.workflows import WorkRevision


class ReportRetentionRepository:
    def __init__(self, repository):
        self._r = repository
        self.lifecycle = LifecycleRepository(repository)

    def assert_available(self, report_id):
        present = self._r._db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_removal_member'"
        ).fetchone()
        if not present:
            latest = self._r._db.execute(
                "SELECT max(migration_id) FROM schema_migration"
            ).fetchone()[0]
            if latest is None or latest >= "p05_0038":
                raise IntegrityFailure(
                    "Report removal fence is missing.", code="REPORT_REMOVAL_INTEGRITY"
                )
            # Historical pre-0038 repositories have no report-removal commands.
            return
        if self._r._db.execute(
            "SELECT 1 FROM report_removal_member WHERE report_id=?", (str(report_id),)
        ).fetchone():
            raise NotFound(
                "Retained report artifacts were removed or are pending removal.",
                code="REPORT_CONTENT_REMOVED",
            )

    def _scope(self, case_id, context):
        tenant = self.lifecycle._scope(context)
        self.lifecycle._raw_case(tenant, case_id)
        return tenant

    def _report(self, report_id, context):
        tenant = self._r._tenant_context(context)
        row = self._r._db.execute(
            "SELECT r.*,w.case_id,w.revision FROM reports_report_request r JOIN work_report w "
            "ON r.report_id=w.report_id AND r.tenant_id=w.tenant_id WHERE r.tenant_id=? "
            "AND r.report_id=?",
            (tenant, report_id),
        ).fetchone()
        if row is None:
            raise NotFound("Case report not found.", code="REPORT_RETENTION_NOT_FOUND")
        self._scope(row["case_id"], context)
        return row

    def reports(self, case_id, context, *, after="", limit=20):
        tenant = self._scope(case_id, context)
        if not 1 <= limit <= 50 or len(after) > 160:
            raise ContractViolation("Invalid report page.", code="REPORT_RETENTION_PAGE")
        rows = self._r._db.execute(
            "SELECT r.report_id,r.version,r.template_code,r.status,w.revision,"
            "m.admission_sha256 FROM (SELECT report_id,version,status,payload_json,tenant_id,"
            "json_extract(payload_json,'$.template_code') AS template_code "
            "FROM reports_report_request) r JOIN work_report w ON r.report_id=w.report_id "
            "AND r.tenant_id=w.tenant_id LEFT JOIN report_removal_member m "
            "ON r.report_id=m.report_id WHERE w.tenant_id=? AND w.case_id=? "
            "AND r.report_id>? ORDER BY r.report_id LIMIT ?",
            (tenant, case_id, after, limit + 1),
        ).fetchall()
        return ReportRetentionPage(
            tenant_id=tenant,
            case_id=case_id,
            items=[
                ReportRetentionCandidate(
                    report_id=r["report_id"],
                    report_version=r["version"],
                    case_revision=r["revision"],
                    template_code=r["template_code"],
                    status=r["status"],
                    removal_sha256=r["admission_sha256"],
                )
                for r in rows[:limit]
            ],
            next_cursor=rows[limit - 1]["report_id"] if len(rows) > limit else None,
        )

    def plan(self, report_id, context):
        original = self._report(report_id, context)
        case_id, tenant = original["case_id"], context.tenant_id
        lifecycle = self.lifecycle.get(case_id, context)
        self.assert_available(report_id)
        child_rows = self._r._db.execute(
            "SELECT report_id FROM report_derivative WHERE parent_report_id=? ORDER BY "
            "report_id LIMIT 21",
            (report_id,),
        ).fetchall()
        if len(child_rows) > 20:
            raise ContractViolation(
                "Report family exceeds the reviewed bound.", code="REPORT_RETENTION_CAPACITY"
            )
        ids = sorted({report_id, *(row["report_id"] for row in child_rows)})
        family = []
        for identity in ids:
            self.assert_available(identity)
            row = self._report(identity, context)
            state = _report_state(row["payload_json"])
            request = json.loads(row["payload_json"]).get("_request")
            if (
                row["case_id"] != case_id
                or not isinstance(request, dict)
                or canonical_json_hash(request) != row["request_hash"]
                or str(state.report_id) != identity
                or state.tenant_id != tenant
                or state.version != row["version"]
                or state.status != row["status"]
                or state.requested_by != row["requested_by"]
                or request.get("report_id") != identity
                or request.get("tenant_id") != tenant
                or request.get("template_code") != state.template_code
                or request.get("template_version") != state.template_version
                or request.get("requested_by") != state.requested_by
                or state.parameters_hash.hex_digest
                != canonical_json_hash(request.get("parameters"))
            ):
                raise IntegrityFailure(
                    "Report family ownership differs.", code="REPORT_RETENTION_BINDING"
                )
            if state.status not in {"ready_for_review", "released"} or state.result is None:
                raise ContractViolation(
                    "Every selected report must be complete.", code="REPORT_RETENTION_UNFINISHED"
                )
            if str(state.result.report_id) != identity or not any(
                a.kind == "input_json" and a.artifact_hash == state.result.input_hash
                for a in state.result.artifacts
            ):
                raise IntegrityFailure("Report input differs.", code="REPORT_RETENTION_BINDING")
            if state.template_version != 1 or state.template_code not in {
                "case_workflow_v1",
                "case_workflow_redacted_v1",
            }:
                raise ContractViolation(
                    "Report producer is not supported.", code="REPORT_RETENTION_UNSUPPORTED"
                )
            work_row = self._r._db.execute(
                "SELECT payload_json FROM work_revision WHERE tenant_id=? AND case_id=? AND "
                "revision=?",
                (tenant, case_id, row["revision"]),
            ).fetchone()
            if work_row is None:
                raise IntegrityFailure("Report work is missing.", code="REPORT_RETENTION_BINDING")
            work = WorkRevision.model_validate_json(work_row[0])
            if (
                (
                    work.tenant_id,
                    work.case_id,
                    work.revision,
                    request.get("parameters", {}).get("sha256"),
                )
                != (tenant, case_id, row["revision"], work.sha256)
                or request["parameters"].get("case_id") != case_id
                or request["parameters"].get("revision") != work.revision
            ):
                raise IntegrityFailure(
                    "Report work binding differs.", code="REPORT_RETENTION_BINDING"
                )
            derivative_row = self._r._db.execute(
                "SELECT * FROM report_derivative WHERE report_id=?", (identity,)
            ).fetchone()
            derivative = (
                ReportViewRepository(self._r)._record(derivative_row) if derivative_row else None
            )
            if (state.template_code == "case_workflow_redacted_v1") != bool(derivative) or (
                derivative
                and (
                    derivative.parent.tenant_id != tenant
                    or derivative.parent.case_id != case_id
                    or derivative.parent.case_revision != work.revision
                    or derivative.parent.work_sha256 != work.sha256
                    or request["parameters"].get("derivative_sha256") != derivative.sha256
                )
            ):
                raise IntegrityFailure(
                    "Report derivative binding differs.", code="REPORT_RETENTION_BINDING"
                )
            if identity != report_id and (
                derivative is None or derivative.parent.report_id != report_id
            ):
                raise IntegrityFailure("Report family changed.", code="REPORT_RETENTION_BINDING")
            family.append(
                RetainedReportObjects(
                    report_id=identity,
                    report_version=state.version,
                    report_state_sha256=canonical_json_hash(json.loads(row["payload_json"])),
                    request_sha256=row["request_hash"],
                    case_revision=work.revision,
                    work_sha256=work.sha256,
                    derivative_sha256=derivative.sha256 if derivative else None,
                    parent_report_id=derivative.parent.report_id if derivative else None,
                    artifacts=state.result.artifacts,
                )
            )
        holds = [
            dict(row)
            for row in self._r._db.execute(
                "SELECT hold_id,payload_json FROM lifecycle_hold WHERE tenant_id=? AND "
                "case_id=? AND released_at IS NULL ORDER BY hold_id LIMIT 51",
                (tenant, case_id),
            )
        ]
        shares = [
            dict(row)
            for row in self._r._db.execute(
                "SELECT share_id,report_id,payload_json,revoked_at FROM "
                "lifecycle_report_share WHERE tenant_id=? AND case_id=? ORDER BY share_id "
                "LIMIT 1001",
                (tenant, case_id),
            )
        ]
        if len(shares) > 1000 or len(holds) > 50:
            raise ContractViolation(
                "Retention inventory exceeds its bound.", code="REPORT_RETENTION_CAPACITY"
            )
        blockers = []
        if lifecycle.access != "restricted":
            blockers.append("CASE_ACCESS_NOT_RESTRICTED")
        if lifecycle.retain_until is None:
            blockers.append("RETENTION_DEADLINE_NOT_SET")
        elif lifecycle.retain_until > self._r._guard.now():
            blockers.append("RETENTION_NOT_DUE")
        if holds:
            blockers.append("ACTIVE_HOLD")
        size = sum(a.object.size_bytes for item in family for a in item.artifacts)
        if size > 100_000_000:
            raise ContractViolation(
                "Report family exceeds byte bound.", code="REPORT_RETENTION_CAPACITY"
            )
        return sign(
            ReportRetentionPlan,
            tenant_id=tenant,
            principal_id=context.principal_id,
            case_id=case_id,
            selected_report_id=report_id,
            lifecycle_version=lifecycle.version,
            retain_until=lifecycle.retain_until,
            family=family,
            shares_sha256=canonical_json_hash(shares),
            holds_sha256=canonical_json_hash(holds),
            artifact_count=len(family) * 4,
            artifact_bytes=size,
            parent_preserved=family[ids.index(report_id)].parent_report_id is not None,
            blockers=blockers,
        )

    def _admission(self, row):
        value = ReportRemovalAdmission.model_validate_json(row["payload_json"])
        if (
            value.sha256,
            value.plan.tenant_id,
            value.plan.case_id,
            value.plan.selected_report_id,
            value.created_by,
            value.key_sha256,
            value.request_sha256,
        ) != (
            row["sha256"],
            row["tenant_id"],
            row["case_id"],
            row["selected_report_id"],
            row["principal_id"],
            row["key_sha256"],
            row["request_sha256"],
        ):
            raise IntegrityFailure(
                "Report removal receipt differs.", code="REPORT_REMOVAL_INTEGRITY"
            )
        return value

    def operation(self, key, digest, context, *, missing_ok=False):
        tenant = self.lifecycle._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM report_removal_admission WHERE tenant_id=? AND key_sha256=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            if missing_ok:
                return None
            raise NotFound(
                "Committed report removal not found.", code="REPORT_REMOVAL_OPERATION_NOT_FOUND"
            )
        value = self._admission(row)
        self._scope(value.plan.case_id, context)
        if value.created_by != context.principal_id or value.request_sha256 != digest:
            raise Conflict(
                "Report removal belongs to another command.",
                code="REPORT_REMOVAL_OPERATION_CONFLICT",
            )
        return value

    @_atomic
    def admit(self, report_id, body, observed_plan, context):
        self._r._context_matches(context)
        self.lifecycle._scope(context)
        digest = retention_request_hash(report_id, body)
        replay = self.operation(context.idempotency_key, digest, context, missing_ok=True)
        if replay:
            return replay
        current = self.plan(report_id, context)
        if (
            body.confirm_report_id != report_id
            or current.sha256 != body.plan_sha256
            or current != observed_plan
        ):
            raise Conflict(
                "Review the current exact report family.", code="REPORT_RETENTION_PLAN_CHANGED"
            )
        if current.blockers:
            raise ContractViolation(
                "Report retention conditions are not satisfied.", code="REPORT_RETENTION_BLOCKED"
            )
        admission = sign(
            ReportRemovalAdmission,
            plan=current,
            created_by=context.principal_id,
            created_at=self._r._guard.now(),
            key_sha256=canonical_json_hash(context.idempotency_key),
            request_sha256=digest,
            reason=body.reason,
        )
        db = self._r._write()
        db.execute(
            "INSERT INTO report_removal_admission VALUES(?,?,?,?,?,?,?,?)",
            (
                admission.sha256,
                context.tenant_id,
                current.case_id,
                report_id,
                context.principal_id,
                admission.key_sha256,
                digest,
                canonical_json_dumps(admission),
            ),
        )
        for member in current.family:
            db.execute(
                "INSERT INTO report_removal_member VALUES(?,?)",
                (member.report_id, admission.sha256),
            )
            db.execute(
                "UPDATE lifecycle_report_share SET revoked_at=? WHERE tenant_id=? AND "
                "report_id=? AND revoked_at IS NULL",
                (utc_text(admission.created_at), context.tenant_id, member.report_id),
            )
            db.execute(
                "UPDATE lifecycle_share_session SET revoked_at=? WHERE share_id IN (SELECT "
                "share_id FROM lifecycle_report_share WHERE tenant_id=? AND report_id=?) "
                "AND revoked_at IS NULL",
                (utc_text(admission.created_at), context.tenant_id, member.report_id),
            )
        self.lifecycle._audit(
            current.case_id,
            "report_artifacts_removal_admitted",
            context,
            {
                "admission_sha256": admission.sha256,
                "report_count": len(current.family),
                "artifact_count": current.artifact_count,
                "reason": body.reason,
            },
        )
        return admission

    def status(self, digest, context):
        tenant = self.lifecycle._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM report_removal_admission WHERE tenant_id=? AND sha256=?",
            (tenant, digest),
        ).fetchone()
        if row is None:
            raise NotFound("Report removal not found.", code="REPORT_REMOVAL_NOT_FOUND")
        admission = self._admission(row)
        self._scope(admission.plan.case_id, context)
        expected = {(m.report_id, a.kind): a for m in admission.plan.family for a in m.artifacts}
        members = [
            r[0]
            for r in self._r._db.execute(
                "SELECT report_id FROM report_removal_member WHERE admission_sha256=? ORDER "
                "BY report_id",
                (digest,),
            )
        ]
        if members != [m.report_id for m in admission.plan.family]:
            raise IntegrityFailure(
                "Report removal membership differs.", code="REPORT_REMOVAL_INTEGRITY"
            )
        if (
            self._r._db.execute(
                "SELECT count(*) FROM report_removal_outcome WHERE admission_sha256=?", (digest,)
            ).fetchone()[0]
            > 8400
        ):
            raise IntegrityFailure(
                "Report removal history exceeds its bound.", code="REPORT_REMOVAL_INTEGRITY"
            )
        latest = {}
        for row in self._r._db.execute(
            "SELECT * FROM report_removal_outcome WHERE admission_sha256=? ORDER BY "
            "sequence LIMIT 8401",
            (digest,),
        ):
            value = ReportRemovalOutcome.model_validate_json(row["payload_json"])
            key = (value.report_id, value.artifact_kind)
            if (
                key not in expected
                or (
                    value.admission_sha256,
                    value.report_id,
                    value.artifact_kind,
                    value.outcome,
                    value.sha256,
                )
                != (digest, row["report_id"], row["artifact_kind"], row["outcome"], row["sha256"])
                or value.object_sha256 != expected[key].artifact_hash.hex_digest
                or (key in latest and latest[key].outcome != "failed")
            ):
                raise IntegrityFailure(
                    "Report removal outcome differs.", code="REPORT_REMOVAL_INTEGRITY"
                )
            latest[key] = value
        return sign(
            ReportRemovalStatus,
            admission=admission,
            completed=len(latest) == len(expected)
            and all(i.outcome != "failed" for i in latest.values()),
            outcomes=[latest[k] for k in sorted(latest)],
        )

    @_atomic
    def claim(self, digest, token, context):
        status = self.status(digest, context)
        if status.completed:
            return False
        now = self._r._guard.now()
        row = self._r._db.execute(
            "SELECT * FROM report_removal_lease WHERE admission_sha256=?", (digest,)
        ).fetchone()
        if row and utc_deadline_key(row["expires_at"]) > utc_deadline_key(now):
            return False
        self._r._write().execute(
            "INSERT INTO report_removal_lease VALUES(?,?,?) ON "
            "CONFLICT(admission_sha256) DO UPDATE SET "
            "token=excluded.token,expires_at=excluded.expires_at",
            (digest, token, utc_text(now + timedelta(minutes=2))),
        )
        return True

    @_atomic
    def complete(self, digest, token, report_id, kind, outcome, code, context):
        status = self.status(digest, context)
        row = self._r._db.execute(
            "SELECT * FROM report_removal_lease WHERE admission_sha256=?", (digest,)
        ).fetchone()
        if (
            row is None
            or row["token"] != token
            or utc_deadline_key(row["expires_at"]) <= utc_deadline_key(self._r._guard.now())
        ):
            raise Conflict("Report removal lease is stale.", code="REPORT_REMOVAL_LEASE_STALE")
        artifact = next(
            (
                a
                for m in status.admission.plan.family
                if m.report_id == report_id
                for a in m.artifacts
                if a.kind == kind
            ),
            None,
        )
        if artifact is None:
            raise ContractViolation(
                "Removal artifact is outside admission.", code="REPORT_REMOVAL_SCOPE"
            )
        if any(
            i.report_id == report_id and i.artifact_kind == kind and i.outcome != "failed"
            for i in status.outcomes
        ):
            return status
        count = self._r._db.execute(
            "SELECT count(*) FROM report_removal_outcome WHERE admission_sha256=?", (digest,)
        ).fetchone()[0]
        if count >= 8400:
            raise ContractViolation(
                "Removal history needs operator review.", code="REPORT_REMOVAL_CAPACITY"
            )
        receipt = sign(
            ReportRemovalOutcome,
            admission_sha256=digest,
            report_id=report_id,
            artifact_kind=kind,
            object_sha256=artifact.artifact_hash.hex_digest,
            outcome=outcome,
            safe_code=code,
            recorded_at=self._r._guard.now(),
            lease_sha256=canonical_json_hash(token),
        )
        self._r._write().execute(
            "INSERT INTO "
            "report_removal_outcome(admission_sha256,report_id,artifact_kind,outcome,"
            "sha256,payload_json) VALUES(?,?,?,?,?,?)",
            (digest, report_id, kind, outcome, receipt.sha256, canonical_json_dumps(receipt)),
        )
        self.lifecycle._audit(
            status.admission.plan.case_id,
            "report_artifact_removal_observed",
            context,
            {"admission_sha256": digest, "outcome_sha256": receipt.sha256, "outcome": outcome},
        )
        return self.status(digest, context)

    def release(self, digest, token, context):
        self.status(digest, context)
        self._r._write().execute(
            "DELETE FROM report_removal_lease WHERE admission_sha256=? AND token=?", (digest, token)
        )
