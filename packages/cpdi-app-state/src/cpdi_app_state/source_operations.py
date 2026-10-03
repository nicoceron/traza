"""Platform-scoped capability decisions, meaning review and tenant impact in P05.

Decisions are made by source stewards and read, without a principal, by the serving
gate. Impact on private work is computed only inside the caller's own tenant.
"""

from __future__ import annotations

from functools import wraps
from typing import TYPE_CHECKING

from cpdi_app_state.department_source_impact import department_evidence_bound
from cpdi_app_state.geo_source_impact import geo_evidence_capabilities
from cpdi_app_state.profile_source_impact import profile_evidence_bound
from cpdi_app_state.sqlite import cursor_decode, cursor_encode, utc_deadline_key, utc_text
from cpdi_app_state.workflows import WorkflowRepository
from cpdi_contracts import (
    AuditEventInput,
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
from cpdi_contracts.geo_capabilities import GEO_CAPABILITY_IDS
from cpdi_contracts.source_operations import (
    CAPABILITY_BINDINGS,
    MEANING_SCOPE_STATEMENT,
    AffectedWork,
    AffectedWorkPage,
    CapabilityDecision,
    CapabilityDecisionCommand,
    CapabilityDecisionPage,
    MeaningContract,
    MeaningDecision,
    MeaningDecisionCommand,
    MeaningDecisionPage,
    ServingState,
    WorkflowCapabilityImpact,
    WorkflowSourceImpact,
    capability_command_digest,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

_TRANSITIONS = {
    "quarantine": ({"active"}, "quarantined"),
    "withdraw": ({"active", "quarantined"}, "withdrawn"),
    "restore": ({"quarantined", "withdrawn"}, "active"),
}
_MEANING_BLOCK_MESSAGE = (
    "Temporalmente fuera de servicio mientras se revisa el significado de sus datos."
)
# Impact scans stop after this many matching rows; counts then become lower bounds.
IMPACT_SCAN_LIMIT = 1000


def _atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT source_operation_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE source_operation_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO source_operation_command")
            db.execute("RELEASE source_operation_command")
            raise

    return invoke


def _capability(capability_id):
    if capability_id not in CAPABILITY_BINDINGS:
        raise NotFound("Capability not found.", code="CAPABILITY_NOT_FOUND")
    return CAPABILITY_BINDINGS[capability_id]


class SourceOperationRepository:
    """Stewards decide; every reader of shared public data honours the decision."""

    def __init__(self, repository: ApplicationRepositories):
        self._r = repository

    def _scope(self, context, action):
        tenant = self._r._tenant_context(context)
        self._r._require(action, "source_capability", "platform", tenant)
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    # Capability decisions
    def _decision(self, row) -> CapabilityDecision:
        try:
            value = CapabilityDecision.model_validate_json(row["payload_json"])
            if (
                value.capability_id,
                value.revision,
                value.action,
                value.state,
                value.decided_by,
                value.decided_by_tenant,
                value.sha256,
            ) != (
                row["capability_id"],
                row["revision"],
                row["action"],
                row["state"],
                row["actor_id"],
                row["actor_tenant_id"],
                row["sha256"],
            ):
                raise ValueError("CAPABILITY_DECISION_ROW_BINDING")
            prior = self._r._db.execute(
                "SELECT sha256 FROM source_capability_decision WHERE capability_id=? "
                "AND revision=?",
                (value.capability_id, value.revision - 1),
            ).fetchone()
            if value.previous_sha256 != (prior["sha256"] if prior else None):
                raise ValueError("CAPABILITY_DECISION_CHAIN_BINDING")
        except ValueError:
            raise IntegrityFailure(
                "Capability decision integrity failed.", code="CAPABILITY_DECISION_INVALID"
            ) from None
        return value

    def _latest_decision(self, capability_id, revision=None):
        row = self._r._db.execute(
            "SELECT * FROM source_capability_decision WHERE capability_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (capability_id, revision, revision),
        ).fetchone()
        return self._decision(row) if row else None

    def serving_state(self, capability_id) -> ServingState:
        """Public operational state; readable by the serving gate without a principal."""

        self._r._guard.check()
        _capability(capability_id)
        decision = self._latest_decision(capability_id)
        blocking = self._blocking(capability_id)
        if decision is not None and decision.state != "active":
            return ServingState(
                capability_id=capability_id,
                state=decision.state,
                since=decision.decided_at,
                customer_message=decision.customer_message,
                decision_revision=decision.revision,
                blocking_contracts=[item.mapping_id for item in blocking],
            )
        if blocking:
            return ServingState(
                capability_id=capability_id,
                state="blocked_by_meaning_review",
                since=max(item.decided_at for item in blocking),
                customer_message=_MEANING_BLOCK_MESSAGE,
                decision_revision=decision.revision if decision else None,
                blocking_contracts=[item.mapping_id for item in blocking],
            )
        from cpdi_app_state.source_incidents import INCIDENT_MESSAGES, SourceIncidentRepository

        incidents = SourceIncidentRepository(self._r).active(capability_id)
        if incidents:
            return ServingState(
                capability_id=capability_id,
                state="quarantined",
                since=min(item.incident.recorded_at for item in incidents),
                customer_message=INCIDENT_MESSAGES[capability_id],
                decision_revision=decision.revision if decision else None,
                blocking_contracts=[],
            )
        return ServingState(
            capability_id=capability_id,
            state="active",
            since=decision.decided_at if decision else None,
            customer_message=None,
            decision_revision=decision.revision if decision else None,
            blocking_contracts=[],
        )

    def require_active(self, capability_id) -> None:
        """Use the caller's existing read/write snapshot; never open a nested session."""

        state = self.serving_state(capability_id)
        if state.state != "active":
            code = {
                "quarantined": "CAPABILITY_QUARANTINED",
                "withdrawn": "CAPABILITY_WITHDRAWN",
                "blocked_by_meaning_review": "CAPABILITY_MEANING_BLOCKED",
            }[state.state]
            raise DependencyUnavailable(
                "This capability is temporarily out of service.",
                code=code,
                details={
                    "capability_id": capability_id,
                    "customer_message": state.customer_message,
                },
            )

    def serving_states(self) -> list[ServingState]:
        return [self.serving_state(capability_id) for capability_id in CAPABILITY_BINDINGS]

    def decisions(self, capability_id, context, *, before=None, limit=20):
        self._scope(context, "source:operate")
        _capability(capability_id)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("Decision page limit invalid.", code="SOURCE_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT * FROM source_capability_decision WHERE capability_id=? "
            "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (capability_id, before, before, limit + 1),
        ).fetchall()
        return CapabilityDecisionPage(
            items=[self._decision(row) for row in rows[:limit]],
            next_cursor=str(rows[limit - 1]["revision"]) if len(rows) > limit else None,
        )

    def _receipt(self, key, digest, context):
        tenant = self._r._tenant_context(context)
        row = self._r._db.execute(
            "SELECT * FROM source_operation_receipt WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            return None
        if row["principal_id"] != context.principal_id or row["request_sha256"] != digest:
            raise Conflict("Source operation differs.", code="SOURCE_OPERATION_MISMATCH")
        return row

    def operation(self, key, digest, context):
        self._r._tenant_context(context)
        row = self._receipt(key, digest, context)
        if row is None:
            raise NotFound("Source operation not yet committed.", code="SOURCE_OPERATION_NOT_FOUND")
        if row["action"] == "capability":
            self._scope(context, "source:operate")
            return self._latest_decision(row["subject_id"], row["revision"])
        self._scope(context, "semantics:review")
        return self.meaning_decision(row["subject_id"], context, row["revision"])

    def _remember(self, tenant, digest, action, subject, revision, context):
        self._r._db.execute(
            "INSERT INTO source_operation_receipt VALUES(?,?,?,?,?,?,?)",
            (
                tenant,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                digest,
                action,
                subject,
                revision,
            ),
        )

    def _audit(self, tenant, event, resource_type, resource_id, action, metadata, context):
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action=action,
                resource=ResourceRef(
                    resource_type=resource_type, resource_id=resource_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="platform_source_operation",
                metadata=metadata,
            ),
            context,
        )

    @_atomic
    def decide(
        self,
        capability_id,
        body: CapabilityDecisionCommand,
        context,
        *,
        gates,
        index_sha256,
        schema_proof=None,
    ) -> CapabilityDecision:
        """Record one transition; restoration requires current passing evidence."""

        tenant = self._scope(context, "source:operate")
        _capability(capability_id)
        digest = capability_command_digest(capability_id, body)
        replay = self._receipt(context.idempotency_key, digest, context)
        if replay is not None:
            return self._latest_decision(replay["subject_id"], replay["revision"])
        current = self._latest_decision(capability_id)
        if body.expected_revision != (current.revision if current else None):
            raise Conflict("Capability state changed; reload.", code="CAPABILITY_VERSION_CONFLICT")
        from cpdi_app_state.source_incidents import SourceIncidentRepository
        from cpdi_contracts.source_incidents import incident_snapshot

        incidents = SourceIncidentRepository(self._r)
        active = incidents.active(capability_id)
        current_state = current.state if current else "active"
        if current_state == "active" and active:
            current_state = "quarantined"
        allowed, state = _TRANSITIONS[body.action]
        if current_state not in allowed:
            raise Conflict(
                "This transition is not allowed from the current state.",
                code="CAPABILITY_TRANSITION_INVALID",
            )
        if body.action == "restore":
            if active and body.incident_snapshot_sha256 != incident_snapshot(active):
                raise Conflict("Incident set changed; reload.", code="CAPABILITY_INCIDENT_CHANGED")
            incidents.validate_restore(capability_id, schema_proof)
            if self._blocking(capability_id):
                raise ContractViolation(
                    "A rejected meaning contract still blocks this capability.",
                    code="CAPABILITY_MEANING_REJECTED",
                )
            if index_sha256 is None:
                raise ContractViolation(
                    "Restoration requires current operational evidence.",
                    code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
                )
            if capability_id in GEO_CAPABILITY_IDS and not any(
                gate.gate == "schema"
                and gate.state == "passed"
                and gate.code == "GEO_RETAINED_REVISION_VERIFIED"
                for gate in gates
            ):
                raise ContractViolation(
                    "Restore requires verified retained geo data and its current specification.",
                    code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
                )
            if capability_id == "dane_profiles" and not any(
                gate.gate == "schema"
                and gate.state == "passed"
                and gate.code == "DANE_RETAINED_PROFILE_VERIFIED"
                for gate in gates
            ):
                raise ContractViolation(
                    "Verified retained DANE projection required.",
                    code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
                )
            if any(
                gate.state == "failed" and gate.gate in {"schema", "semantic"} for gate in gates
            ):
                raise ContractViolation(
                    "A schema or meaning gate is failing.", code="CAPABILITY_GATE_FAILED"
                )
        now = self._r._guard.now()
        raw = dict(
            schema_version="capability-decision/1",
            capability_id=capability_id,
            revision=current.revision + 1 if current else 1,
            action=body.action,
            state=state,
            reason=body.reason,
            customer_message=body.customer_message,
            gate_snapshot=[gate.model_dump(mode="json") for gate in gates],
            index_sha256=index_sha256,
            decided_by=context.principal_id,
            decided_by_tenant=tenant,
            decided_at=utc_text(now),
            previous_sha256=current.sha256 if current else None,
        )
        value = CapabilityDecision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO source_capability_decision VALUES(?,?,?,?,?,?,?,?,?)",
            (
                capability_id,
                value.revision,
                value.action,
                value.state,
                context.principal_id,
                tenant,
                utc_deadline_key(now),
                value.sha256,
                canonical_json_dumps(value),
            ),
        )
        if body.action == "restore":
            incidents.resolve(value, schema_proof)
        self._remember(tenant, digest, "capability", capability_id, value.revision, context)
        self._audit(
            tenant,
            "source_capability." + body.action,
            "source_capability",
            capability_id,
            "source:operate",
            {"revision": value.revision, "state": value.state, "sha256": value.sha256},
            context,
        )
        return value

    # Meaning review
    def _meaning(self, row) -> MeaningDecision:
        try:
            value = MeaningDecision.model_validate_json(row["payload_json"])
            if (
                value.mapping_id,
                value.revision,
                value.decision,
                value.contract_sha256,
                value.decided_by,
                value.decided_by_tenant,
                value.sha256,
            ) != (
                row["mapping_id"],
                row["revision"],
                row["decision"],
                row["contract_sha256"],
                row["actor_id"],
                row["actor_tenant_id"],
                row["sha256"],
            ):
                raise ValueError("MEANING_DECISION_ROW_BINDING")
            prior = self._r._db.execute(
                "SELECT sha256 FROM source_meaning_decision WHERE mapping_id=? AND revision=?",
                (value.mapping_id, value.revision - 1),
            ).fetchone()
            if value.previous_sha256 != (prior["sha256"] if prior else None):
                raise ValueError("MEANING_DECISION_CHAIN_BINDING")
        except ValueError:
            raise IntegrityFailure(
                "Meaning decision integrity failed.", code="MEANING_DECISION_INVALID"
            ) from None
        return value

    def _current_meaning(self) -> dict[str, MeaningDecision]:
        rows = self._r._db.execute(
            "SELECT d.* FROM source_meaning_decision d WHERE d.revision=(SELECT MAX(x.revision) "
            "FROM source_meaning_decision x WHERE x.mapping_id=d.mapping_id)"
        ).fetchall()
        return {row["mapping_id"]: self._meaning(row) for row in rows}

    def _blocking(self, capability_id) -> list[MeaningDecision]:
        # A rejection keeps blocking even if the contract later changes: fail closed
        # until an approval of the current content is recorded.
        return sorted(
            (
                item
                for item in self._current_meaning().values()
                if item.decision == "reject" and capability_id in item.affected_capabilities
            ),
            key=lambda item: item.mapping_id,
        )

    def meaning_decisions(self, context, action="semantics:review") -> dict[str, MeaningDecision]:
        """Current decision per contract; operators read them to evaluate gates."""
        if action not in {"semantics:review", "source:operate"}:
            raise Forbidden("Meaning decisions are steward-only.", code="PERMISSION_DENIED")
        self._scope(context, action)
        return self._current_meaning()

    def meaning_decision(self, mapping_id, context, revision=None) -> MeaningDecision | None:
        self._scope(context, "semantics:review")
        row = self._r._db.execute(
            "SELECT * FROM source_meaning_decision WHERE mapping_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (mapping_id, revision, revision),
        ).fetchone()
        return self._meaning(row) if row else None

    def meaning_history(self, mapping_id, context, *, before=None, limit=20):
        self._scope(context, "semantics:review")
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("Decision page limit invalid.", code="SOURCE_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT * FROM source_meaning_decision WHERE mapping_id=? "
            "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (mapping_id, before, before, limit + 1),
        ).fetchall()
        return MeaningDecisionPage(
            items=[self._meaning(row) for row in rows[:limit]],
            next_cursor=str(rows[limit - 1]["revision"]) if len(rows) > limit else None,
        )

    @_atomic
    def decide_meaning(
        self, body: MeaningDecisionCommand, context, *, contract: MeaningContract
    ) -> MeaningDecision:
        """Approve or reject the exact current content; never promotes a workflow."""

        tenant = self._scope(context, "semantics:review")
        digest = canonical_json_hash({"action": "meaning", "body": body.model_dump(mode="json")})
        replay = self._receipt(context.idempotency_key, digest, context)
        if replay is not None:
            return self.meaning_decision(replay["subject_id"], context, replay["revision"])
        if contract.mapping_id != body.mapping_id:
            raise ContractViolation("Contract binding differs.", code="MEANING_CONTRACT_MISMATCH")
        if contract.contract_sha256 != body.contract_sha256:
            raise Conflict(
                "The contract changed since it was reviewed.", code="MEANING_CONTRACT_CHANGED"
            )
        current = self.meaning_decision(body.mapping_id, context)
        if body.expected_revision != (current.revision if current else None):
            raise Conflict("Review changed; reload first.", code="MEANING_VERSION_CONFLICT")
        if (
            current is not None
            and current.decision == body.decision
            and current.contract_sha256 == body.contract_sha256
        ):
            raise ContractViolation(
                "This decision is already current.", code="MEANING_DECISION_UNCHANGED"
            )
        now = self._r._guard.now()
        raw = dict(
            schema_version="meaning-decision/1",
            mapping_id=body.mapping_id,
            revision=current.revision + 1 if current else 1,
            decision=body.decision,
            contract_sha256=body.contract_sha256,
            rationale=body.rationale,
            evidence_checked=body.evidence_checked,
            affected_capabilities=sorted(contract.used_by),
            scope_statement=MEANING_SCOPE_STATEMENT,
            decided_by=context.principal_id,
            decided_by_tenant=tenant,
            decided_at=utc_text(now),
            previous_sha256=current.sha256 if current else None,
        )
        value = MeaningDecision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO source_meaning_decision VALUES(?,?,?,?,?,?,?,?,?)",
            (
                value.mapping_id,
                value.revision,
                value.decision,
                value.contract_sha256,
                context.principal_id,
                tenant,
                utc_deadline_key(now),
                value.sha256,
                canonical_json_dumps(value),
            ),
        )
        self._remember(tenant, digest, "meaning", value.mapping_id, value.revision, context)
        self._audit(
            tenant,
            "source_meaning." + body.decision,
            "source_meaning_contract",
            canonical_json_hash(value.mapping_id)[:40],
            "semantics:review",
            {
                "mapping_id": value.mapping_id,
                "revision": value.revision,
                "contract_sha256": value.contract_sha256,
                "sha256": value.sha256,
            },
            context,
        )
        return value

    # Tenant impact, always inside the caller's tenant and case visibility
    def workflow_impact(self, case_id, context, *, revision: int) -> WorkflowSourceImpact:
        """Check only evidence from one authorized, integrity-verified saved revision."""

        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise ContractViolation("Exact revision required.", code="IMPACT_REVISION_INVALID")
        work = WorkflowRepository(self._r).get(case_id, context, revision)
        capabilities, assessed = [], set()
        geo = {
            item.evidence_id: geo_evidence_capabilities(item, work.tenant_id)
            for item in work.evidence
            if item.kind == "market"
        }
        departments = {
            item.evidence_id
            for item in work.evidence
            if department_evidence_bound(item, work.tenant_id)
        }
        profiles = {
            item.evidence_id
            for item in work.evidence
            if profile_evidence_bound(item, work.tenant_id)
        }
        for capability_id, binding in CAPABILITY_BINDINGS.items():
            evidence_ids = [
                item.evidence_id
                for item in work.evidence
                if (
                    item.evidence_id in departments
                    if capability_id == "decision_reads"
                    else item.evidence_id in profiles
                    if capability_id == "dane_profiles"
                    else capability_id in geo.get(item.evidence_id, ())
                    if capability_id in GEO_CAPABILITY_IDS
                    else item.kind in binding.evidence_kinds
                )
            ]
            if not evidence_ids:
                continue
            state = self.serving_state(capability_id)
            capabilities.append(
                WorkflowCapabilityImpact(
                    capability_id=capability_id,
                    label=binding.label,
                    evidence_ids=evidence_ids,
                    serving_state=state.state,
                    since=state.since,
                    customer_message=state.customer_message,
                    decision_revision=state.decision_revision,
                )
            )
            assessed.update(evidence_ids)
        return WorkflowSourceImpact(
            tenant_id=work.tenant_id,
            case_id=work.case_id,
            revision=work.revision,
            work_sha256=work.sha256,
            checked_at=self._r._guard.now(),
            capabilities=capabilities,
            unassessed_evidence_ids=[
                item.evidence_id for item in work.evidence if item.evidence_id not in assessed
            ],
        )

    def _visible(self, tenant, case_id) -> bool:
        try:
            self._r._visible_case_row(tenant, case_id)
        except NotFound:
            return False
        return True

    @staticmethod
    def _evidence_filter(kinds, capability_id):
        if capability_id == "dane_profiles":
            return (
                "json_extract(e.value,'$.kind')='market' "
                "AND json_extract(e.value,'$.payload.schema_version')='dane-profile-brief/1'",
                (),
            )
        if capability_id == "decision_reads":
            return (
                "json_extract(e.value,'$.kind')='market' "
                "AND json_extract(e.value,'$.payload.schema_version')='department-brief/1'",
                (),
            )
        if capability_id in GEO_CAPABILITY_IDS:
            layer = capability_id.removeprefix("geo:")
            return (
                "json_extract(e.value,'$.kind')='market' "
                "AND json_extract(e.value,'$.payload.schema_version')='city-brief/1' "
                "AND EXISTS(SELECT 1 FROM json_each(e.value,'$.payload.snapshots') s "
                "WHERE json_extract(s.value,'$.selector.layer_id')=? OR EXISTS("
                "SELECT 1 FROM json_each(s.value,'$.selector.related_revisions') d WHERE d.key=?))",
                (layer, layer),
            )
        placeholders = ",".join("?" for _ in kinds)
        return f"json_extract(e.value,'$.kind') IN ({placeholders})", tuple(kinds)

    def _case_rows(self, tenant, kinds, after, limit, capability_id):
        predicate, values = self._evidence_filter(kinds, capability_id)
        # Only a closed number of placeholders is composed; every value is bound.
        return self._r._db.execute(
            "SELECT w.case_id, w.revision FROM work_revision w WHERE w.tenant_id=? "  # noqa: S608
            "AND w.revision=(SELECT MAX(x.revision) FROM work_revision x "
            "WHERE x.tenant_id=w.tenant_id AND x.case_id=w.case_id) AND w.case_id>? "
            "AND EXISTS(SELECT 1 FROM json_each(w.payload_json,'$.evidence') e "
            f"WHERE {predicate}) "
            "ORDER BY w.case_id LIMIT ?",
            (tenant, after, *values, limit),
        ).fetchall()

    def _report_rows(self, tenant, kinds, after, limit, capability_id):
        predicate, values = self._evidence_filter(kinds, capability_id)
        return self._r._db.execute(
            "SELECT r.report_id, r.case_id, r.revision, q.status FROM work_report r "  # noqa: S608
            "JOIN work_revision w ON w.tenant_id=r.tenant_id AND w.case_id=r.case_id "
            "AND w.revision=r.revision LEFT JOIN reports_report_request q "
            "ON q.report_id=r.report_id AND q.tenant_id=r.tenant_id "
            "WHERE r.tenant_id=? AND r.report_id>? AND EXISTS(SELECT 1 FROM "
            "json_each(w.payload_json,'$.evidence') e "
            f"WHERE {predicate}) "
            "ORDER BY r.report_id LIMIT ?",
            (tenant, after, *values, limit),
        ).fetchall()

    def _watch_rows(self, tenant, after, limit):
        return self._r._db.execute(
            "SELECT watch_id, json_extract(payload_json,'$.case_id') AS case_id "
            "FROM repeat_watch WHERE tenant_id=? AND enabled=1 AND watch_id>? "
            "ORDER BY watch_id LIMIT ?",
            (tenant, after, limit),
        ).fetchall()

    def _work(self, tenant, capability_id, kind, after, limit, serving, context):
        """Up to ``limit`` visible items after ``after`` and the cursor to resume from."""

        binding = _capability(capability_id)
        kinds = list(binding.evidence_kinds)
        if kind == "case" and kinds:
            fetch, field = (
                lambda last: self._case_rows(tenant, kinds, last, limit, capability_id),
                "case_id",
            )
        elif kind == "report" and kinds:
            fetch, field = (
                lambda last: self._report_rows(tenant, kinds, last, limit, capability_id),
                "report_id",
            )
        elif kind == "watch" and binding.watches_depend:
            fetch, field = lambda last: self._watch_rows(tenant, last, limit), "watch_id"
        else:
            return [], None
        items, last, scanned = [], after, 0
        while True:
            rows = fetch(last)
            for row in rows:
                last = row[field]
                scanned += 1
                if not self._visible(tenant, row["case_id"]):
                    continue
                if capability_id in GEO_CAPABILITY_IDS:
                    work = WorkflowRepository(self._r).get(row["case_id"], context, row["revision"])
                    if not any(
                        capability_id in geo_evidence_capabilities(item, tenant)
                        for item in work.evidence
                    ):
                        continue
                if capability_id == "decision_reads":
                    work = WorkflowRepository(self._r).get(row["case_id"], context, row["revision"])
                    if not any(department_evidence_bound(item, tenant) for item in work.evidence):
                        continue
                if capability_id == "dane_profiles":
                    work = WorkflowRepository(self._r).get(row["case_id"], context, row["revision"])
                    if not any(profile_evidence_bound(item, tenant) for item in work.evidence):
                        continue
                items.append(
                    AffectedWork(
                        kind=kind,
                        item_id=row[field],
                        case_id=row["case_id"],
                        case_revision=row["revision"] if kind != "watch" else None,
                        capability_id=capability_id,
                        serving_state=serving.state,
                        report_status=row["status"] if kind == "report" else None,
                        since=serving.since,
                    )
                )
                if len(items) == limit:
                    return items, last
            if len(rows) < limit:
                return items, None
            if scanned >= IMPACT_SCAN_LIMIT:
                return items, last

    def affected_work(self, context, capability_id, kind, *, cursor=None, limit=20):
        """The caller's own work produced by a capability that is no longer serving."""

        tenant = self._r._tenant_context(context)
        self._r._require("case:read", "case_collection", tenant, tenant)
        if kind not in {"case", "report", "watch"} or not 1 <= limit <= 50:
            raise ContractViolation("Affected work scope invalid.", code="IMPACT_QUERY_INVALID")
        serving = self.serving_state(capability_id)
        if serving.state == "active":
            return AffectedWorkPage(items=[], next_cursor=None)
        scope = f"affected:{tenant}:{capability_id}:{kind}:{serving.decision_revision}"
        position = cursor_decode(cursor, scope)
        items, last = self._work(
            tenant, capability_id, kind, position[0] if position else "", limit, serving, context
        )
        return AffectedWorkPage(
            items=items, next_cursor=cursor_encode(scope, [last]) if last is not None else None
        )

    def impact(self, context, capability_id):
        """Bounded counts and a sample of the caller's own dependent work."""

        tenant = self._r._tenant_context(context)
        principal = self._r._context_principal()
        if not ("*" in principal.permissions or "case:read" in principal.permissions):
            return None
        serving = self.serving_state(capability_id)
        counts, sample, capped = {}, [], False
        for kind in ("case", "report", "watch"):
            items, last = self._work(
                tenant, capability_id, kind, "", IMPACT_SCAN_LIMIT, serving, context
            )
            counts[kind] = len(items)
            capped = capped or last is not None
            sample.extend(items[: 20 - len(sample)])
        return counts, sample, capped
