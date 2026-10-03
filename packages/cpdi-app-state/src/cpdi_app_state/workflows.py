"""Private, append-only workflow revisions inside the existing P05 transaction."""

from __future__ import annotations

import re
from datetime import UTC, timedelta
from functools import wraps
from typing import TYPE_CHECKING, Literal

from pydantic import ValidationError

from cpdi_app_state.sqlite import cursor_decode, cursor_encode, ensure_version, utc_text
from cpdi_contracts import (
    AddCaseSubjectRequest,
    AuditEventInput,
    Conflict,
    ContractViolation,
    CreateCaseRequest,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    NotFound,
    ReadContext,
    ReportRequest,
    ResourceRef,
    UpdateCaseRequest,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.commercial_assessments import RecordCommercialAssessment
from cpdi_contracts.policy import ApplyPolicyRequest
from cpdi_contracts.workflow_policy import (
    pinned_policy,
    policy_binding,
    policy_gaps,
    rule_observation,
)
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    IssueWorkReport,
    Qualification,
    RefreshWorkRequest,
    ReviewCheck,
    Shortlist,
    SupplierAssessment,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkEvidence,
    WorkHistoryItem,
    WorkHistoryPage,
    WorkPage,
    WorkRevision,
    WorkSummary,
    WorkTask,
    approval_gaps,
    decision_lapsed,
    owner_changes,
    quote_comparison,
)

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

# Code-owned system commands that may append a revision under an internal permission.
Authority = Literal["decision_expiry"]


def _digest(action: str, body: object) -> str:
    if hasattr(body, "model_dump"):
        body = body.model_dump(mode="json")
    return canonical_json_hash({"action": action, "body": body})


def _atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT workflow_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE workflow_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO workflow_command")
            db.execute("RELEASE workflow_command")
            raise

    return invoke


class WorkflowRepository:
    def __init__(self, repository: ApplicationRepositories) -> None:
        self._r = repository

    def _scope(self, context: ReadContext | MutationContext, action: str = "case:read") -> str:
        tenant = self._r._tenant_context(context)
        self._r._require(action, "case_collection", tenant, tenant)
        if isinstance(context, MutationContext):
            if context != self._r._guard.context:
                raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def _audit(
        self,
        case_id: str,
        event: str,
        metadata: dict,
        context: ReadContext | MutationContext,
        *,
        action: str | None = None,
    ) -> None:
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action=action
                or ("case:read" if event.endswith("report_accessed") else "case:write"),
                resource=ResourceRef(
                    resource_type="case", resource_id=case_id, tenant_id=context.tenant_id
                ),
                decision="allowed",
                reason_code="private_workflow",
                metadata=metadata,
            ),
            context,
        )

    def _writer(self, context: MutationContext, authority: Authority | None = None) -> str:
        """Tenant of an authorized workflow writer.

        A code-owned system command holds only its own internal permission. It never
        receives member case read, write or review authority.
        """
        if authority is None:
            return self._scope(context, "case:write")
        tenant = self._r._tenant_context(context)
        if (
            context != self._r._guard.context
            or self._r._context_principal().principal_type != "internal_service"
        ):
            raise Forbidden(
                "Only the internal service runs this command.", code="WORK_SYSTEM_ACTOR_REQUIRED"
            )
        self._r._require(f"internal:{authority}", "case_collection", tenant, tenant)
        return tenant

    def get(self, case_id: str, context: ReadContext, revision: int | None = None) -> WorkRevision:
        return self._load(self._scope(context), case_id, revision)

    def _load(self, tenant: str, case_id: str, revision: int | None = None) -> WorkRevision:
        """Verified retained revision; the caller has authorized the tenant scope."""
        self._r._visible_case_row(tenant, case_id)
        if revision is None:
            row = self._r._db.execute(
                "SELECT * FROM work_revision WHERE tenant_id = ? AND case_id = ? "
                "ORDER BY revision DESC LIMIT 1",
                (tenant, case_id),
            ).fetchone()
        else:
            row = self._r._db.execute(
                "SELECT * FROM work_revision WHERE tenant_id = ? AND case_id = ? AND revision = ?",
                (tenant, case_id, revision),
            ).fetchone()
        if row is None:
            raise NotFound("Workflow revision was not found.", code="WORK_NOT_FOUND")
        try:
            work = WorkRevision.model_validate_json(row["payload_json"])
            if (
                work.tenant_id,
                work.case_id,
                work.revision,
                work.sha256,
                work.kind,
                work.content.owner,
            ) != (
                row["tenant_id"],
                row["case_id"],
                row["revision"],
                row["sha256"],
                row["kind"],
                row["owner_id"],
            ):
                raise ValueError("WORK_BINDING_INVALID")
            if work.revision > 1:
                previous = self._r._db.execute(
                    "SELECT sha256 FROM work_revision "
                    "WHERE tenant_id = ? AND case_id = ? AND revision = ?",
                    (tenant, case_id, work.revision - 1),
                ).fetchone()
                if previous is None or previous["sha256"] != work.previous_sha256:
                    raise ValueError("WORK_CHAIN_INVALID")
            return work
        except (ValidationError, ValueError, TypeError):
            raise IntegrityFailure(
                "Stored workflow failed verification.", code="WORK_INTEGRITY_INVALID"
            ) from None

    def operation(self, key: str, request_hash: str, context: ReadContext) -> WorkRevision | None:
        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT * FROM work_operation WHERE tenant_id = ? AND key_hash = ?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            return None
        work = self.get(row["case_id"], context, row["revision"])
        if row["principal_id"] != context.principal_id or row["request_hash"] != request_hash:
            raise Conflict(
                "Operation key has a different request or actor.", code="WORK_OPERATION_CONFLICT"
            )
        return work

    def _owners(self, content: WorkContent, tenant: str) -> None:
        # Managed escalation commands validate current reviewer credentials and permissions.
        # Historical assignee revocation must not prevent cancellation or reassignment.
        for owner in {
            content.owner,
            *(task.owner for task in content.tasks if task.escalation is None),
        }:
            row = self._r._db.execute(
                "SELECT active FROM identity_principal WHERE principal_id = ? AND tenant_id = ?",
                (owner, tenant),
            ).fetchone()
            if row is None or not row["active"]:
                raise ContractViolation(
                    "Owner must be an active workspace member.", code="WORK_OWNER_INVALID"
                )

    def _validate(
        self,
        kind: str,
        content: WorkContent,
        evidence: list[WorkEvidence],
        context: MutationContext,
        prior: WorkRevision | None,
        authority: Authority | None = None,
    ) -> WorkContent:
        content = WorkContent.model_validate_json(content.model_dump_json())
        self._owners(content, context.tenant_id)
        alternatives = content.decision.alternatives
        if isinstance(alternatives, str) and (
            prior is None or alternatives != prior.content.decision.alternatives
        ):
            raise ContractViolation(
                "Record each considered alternative with its rationale and rejection reason.",
                code="DECISION_ALTERNATIVES_STRUCTURED_REQUIRED",
            )
        if (kind == "opportunity") != (content.qualification is not None):
            raise ContractViolation(
                "Qualification belongs to opportunity work.", code="WORK_KIND_MISMATCH"
            )
        if (kind == "shortlist") != (content.shortlist is not None):
            raise ContractViolation(
                "Shortlist content does not match work kind.", code="WORK_KIND_MISMATCH"
            )
        commercial = content.scope.commercial_context
        if (
            kind == "opportunity"
            and commercial
            and commercial.buyer_channel != "public_institutions"
        ):
            raise ContractViolation(
                "Public procurement cannot establish another buyer channel.",
                code="BUYER_CHANNEL_UNSUPPORTED",
            )
        if kind == "opportunity" and prior is None:
            for observation in evidence:
                if observation.kind != "procurement":
                    continue
                intent = observation.payload.get("intent", {})
                original = intent.get("commercial_context") if isinstance(intent, dict) else None
                if original is not None and (
                    commercial is None
                    or commercial.model_dump(mode="json") != original
                    or content.scope.offering_kind != intent.get("offering_kind")
                ):
                    raise ContractViolation(
                        "Begin qualification with the saved buyer intent.",
                        code="WORK_BUYER_CONTEXT_MISMATCH",
                    )
        identities = {e.evidence_id: e for e in evidence}
        policy = pinned_policy(evidence)
        if policy is not None:
            from cpdi_app_state.policies import PolicyRepository

            if authority is None:
                PolicyRepository(self._r).published(
                    policy.policy_id, policy.revision, context, policy.sha256
                )
            else:
                PolicyRepository(self._r).retained_publication(
                    context.tenant_id, policy.policy_id, policy.revision, policy.sha256
                )
            if (
                kind != "relationship"
                or content.scope.policy_name != policy.content.name
                or content.scope.policy_version != policy_binding(policy)
                or content.scope.jurisdiction != policy.content.jurisdiction
            ):
                raise ContractViolation(
                    "Use the published-policy command to change the case policy.",
                    code="WORK_POLICY_BINDING_INVALID",
                )
            checks = {check.check_id: check for check in content.checks}
            for rule in policy.content.checks:
                check = checks.get(rule.check_id)
                if (
                    check is None
                    or check.required != (rule.requirement == "required")
                    or check.label != rule.label
                    or (rule.requirement == "required" and check.outcome == "not_applicable")
                    or (
                        rule.requirement == "not_applicable"
                        and (
                            check.outcome != "not_applicable" or check.execution != "not_requested"
                        )
                    )
                ):
                    raise ContractViolation(
                        "Published policy checks cannot be removed or weakened.",
                        code="WORK_POLICY_CHECK_INVALID",
                    )
                if rule.collection == "private_list" and check.evidence_ids:
                    from cpdi_contracts.private_lists import PrivateListMatch, match_check_state

                    linked = [identities.get(key) for key in check.evidence_ids]
                    try:
                        if len(linked) != 1 or linked[0] is None:
                            raise ValueError("PRIVATE_LIST_EVIDENCE_REQUIRED")
                        derived = match_check_state(
                            PrivateListMatch.model_validate(linked[0].payload)
                        )
                    except ValueError:
                        derived = None
                    # Only the producer's own list observation; review cannot rewrite it.
                    if (
                        derived is None
                        or not rule_observation(rule, linked[0])
                        or (check.execution, check.outcome, linked[0].complete) != derived
                        or check.provenance != "customer_record"
                    ):
                        raise ContractViolation(
                            "Policy check requires its own retained list observation.",
                            code="WORK_POLICY_CHECK_INVALID",
                        )
                if rule.collection == "existing_reader" and check.evidence_ids:
                    linked = [identities.get(key) for key in check.evidence_ids]
                    if (
                        len(linked) != 1
                        or linked[0] is None
                        or (
                            linked[0].kind != "screening"
                            or linked[0].payload.get("check", {}).get("source_id") != rule.source_id
                        )
                    ):
                        raise ContractViolation(
                            "Policy check requires its own retained source observation.",
                            code="WORK_POLICY_CHECK_INVALID",
                        )
                    status = linked[0].payload["check"]["status"]
                    execution = (
                        "succeeded"
                        if status in {"matched", "no_name_candidate"}
                        else "partial"
                        if status == "partial"
                        else "failed"
                    )
                    outcome = (
                        "no_match_within_scope"
                        if status == "no_name_candidate"
                        else "candidate_finding"
                        if status in {"matched", "partial"}
                        else "unavailable"
                    )
                    if (check.execution, check.outcome) != (execution, outcome):
                        raise ContractViolation(
                            "Human review cannot rewrite the retained source outcome.",
                            code="WORK_POLICY_CHECK_INVALID",
                        )
        if prior is not None:
            from cpdi_app_state.kyb import KybRepository

            # Document-request tasks close only with a counterparty submission receipt.
            KybRepository(self._r).assert_task_transitions(
                context.tenant_id, prior.case_id, prior.content, content
            )
        for task in content.tasks:
            if not set(task.evidence_ids).issubset(identities):
                raise ContractViolation(
                    "Task references foreign evidence.", code="WORK_EVIDENCE_SCOPE_INVALID"
                )
        for check in content.checks:
            if not set(check.evidence_ids).issubset(identities):
                raise ContractViolation(
                    "Check references foreign evidence.", code="WORK_EVIDENCE_SCOPE_INVALID"
                )
            if check.outcome == "no_match_within_scope" and any(
                identities[i].kind not in {"screening", "private_list"} for i in check.evidence_ids
            ):
                raise ContractViolation(
                    "No-match requires source screening evidence.", code="CHECK_SOURCE_KIND_INVALID"
                )
            # A list result without candidates is scoped to its exact version.
            if check.outcome == "no_match_within_scope" and any(
                (
                    identities[i].payload.get("status") != "no_match_in_version"
                    if identities[i].kind == "private_list"
                    else identities[i].payload.get("check", {}).get("status") != "no_name_candidate"
                )
                or not identities[i].complete
                for i in check.evidence_ids
            ):
                raise ContractViolation(
                    "Source outcome does not establish no-match.",
                    code="CHECK_SOURCE_OUTCOME_INVALID",
                )
        if content.shortlist:
            if any(
                c.evidence_id not in identities or identities[c.evidence_id].kind != "directory"
                for c in content.shortlist.candidates
            ):
                raise ContractViolation(
                    "Supplier must be explicitly source selected.",
                    code="SHORTLIST_EVIDENCE_INVALID",
                )
            if (
                content.shortlist.status == "comparable"
                and not quote_comparison(content.shortlist, content.scope.as_of)["comparable"]
            ):
                raise ContractViolation(
                    "Quotation bases are not comparable.", code="QUOTES_NOT_COMPARABLE"
                )
        if prior and content.qualification:
            allowed = {
                "discovered": {"triage", "needs_information", "not_relevant", "closed"},
                "triage": {"qualified", "needs_information", "not_relevant", "closed"},
                "qualified": {"pursuing", "needs_information", "not_relevant", "closed"},
                "pursuing": {"won", "lost", "closed", "needs_information"},
                "needs_information": {"triage", "qualified", "pursuing", "not_relevant", "closed"},
                "won": {"triage"},
                "lost": {"triage"},
                "closed": {"triage"},
                "not_relevant": {"triage"},
            }
            old, new = prior.content.qualification.status, content.qualification.status
            if new != old and new not in allowed[old]:
                raise Conflict(
                    "Commercial transition requires the preceding stage.",
                    code="QUALIFICATION_TRANSITION_INVALID",
                )
            if new != old and new in {"qualified", "pursuing"}:
                from cpdi_app_state.commercial_assessments import CommercialEvidence, scope_hash

                displayed = prior.model_copy(update={"content": content})
                interpretation = CommercialEvidence(self._r).view(prior, context)
                current_ids = {
                    item.assessment_id
                    for item in interpretation.items
                    if item.status == "current_human_assessment"
                }
                if not any(
                    item.kind == "specification_fit"
                    and item.conclusion == "supported"
                    and item.assessment_id in current_ids
                    and item.scope_sha256 == scope_hash(displayed, None)
                    for item in content.commercial_assessments
                ):
                    raise ContractViolation(
                        "Qualifying requires a current citation-bound human fit assessment.",
                        code="QUALIFICATION_CITED_FIT_REQUIRED",
                    )
        changed_decision = prior is None or content.decision != prior.content.decision
        if authority == "decision_expiry":
            # The system records only the lapse of a retained approval; it never reviews.
            today = self._r._guard.now().astimezone(UTC).date()
            if (
                prior is None
                or not decision_lapsed(prior.content.decision, today)
                or content.decision.disposition != "expired"
                or content.decision.expires_on != prior.content.decision.expires_on
            ):
                raise Forbidden(
                    "Only a lapsed approval can be recorded as expired.",
                    code="DECISION_EXPIRY_TRANSITION_INVALID",
                )
        elif changed_decision and content.decision.disposition not in {
            "pending",
            "needs_information",
        }:
            self._r._require(
                "case:review", "case", prior.case_id if prior else "new", context.tenant_id
            )
            if content.decision.disposition in {"approved", "conditionally_approved"}:
                if (
                    (kind == "relationship" and policy is None)
                    or approval_gaps(
                        content,
                        max(content.scope.as_of, self._r._guard.now().date()),
                        has_published_policy=policy is not None,
                    )
                    or policy_gaps(content, evidence, self._r._guard.now())
                    or self._private_list_gaps(content, evidence, context)
                    or (prior is not None and self.relationship_gaps(prior, context))
                ):
                    raise ContractViolation(
                        "Required evidence is missing or outdated.", code="APPROVAL_REQUIRED_GAPS"
                    )
                from cpdi_app_state.workflow_review import material_preparers, review_material

                if content.owner == context.principal_id or (
                    prior
                    and (
                        context.principal_id in material_preparers(self._r, prior)
                        or review_material(content, evidence)
                        != review_material(prior.content, prior.evidence)
                    )
                ):
                    raise Forbidden(
                        "A separate reviewer must approve the prepared case.",
                        code="INDEPENDENT_REVIEW_REQUIRED",
                    )
                if (
                    content.decision.expires_on
                    and content.decision.expires_on <= self._r._guard.now().date()
                ):
                    raise ContractViolation(
                        "Decision expiry must be in the future.", code="DECISION_EXPIRY_INVALID"
                    )
        return content

    def _private_list_gaps(self, content, evidence, context) -> list[str]:
        """A retained list match no longer describes a newer or retired list."""
        from cpdi_app_state.private_lists import PrivateListRepository

        return PrivateListRepository(self._r).approval_gaps(context.tenant_id, content, evidence)

    def _append(
        self,
        case_id: str,
        kind: str,
        title: str,
        content: WorkContent,
        evidence: list[WorkEvidence],
        request_hash: str,
        context: MutationContext,
        prior: WorkRevision | None = None,
        reopened: str | None = None,
        *,
        receipt_key: str | None = None,
        escalation_command: bool = False,
        relationship_command: bool = False,
        authority: Authority | None = None,
    ) -> WorkRevision:
        self._r._write()
        tenant = self._writer(context, authority)
        self._r._visible_case_row(tenant, case_id)
        from cpdi_app_state.workflow_escalations import guard_managed_tasks, reopen_material_changes

        content = content.model_copy(deep=True)
        from cpdi_app_state.workflow_relationships import basis_changed, guard_relationships

        if not relationship_command:
            guard_relationships(prior, content)
        if basis_changed(prior, content, evidence):
            content.decision = WorkDecision()
            reopened = reopened or "RELATIONSHIP_BASIS_CHANGED"
        if not escalation_command:
            guard_managed_tasks(prior, content)
        if reopen_material_changes(prior, content, evidence):
            reopened = reopened or "ESCALATION_MATERIAL_CHANGED"
        content = self._validate(kind, content, evidence, context, prior, authority)
        raw = dict(
            case_id=case_id,
            tenant_id=tenant,
            kind=kind,
            revision=1 if prior is None else prior.revision + 1,
            title=title,
            content=content.model_dump(mode="json"),
            evidence=[e.model_dump(mode="json") for e in evidence],
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            decision_by=(
                None
                if content.decision.disposition == "pending"
                else prior.decision_by
                if prior and content.decision == prior.content.decision
                else context.principal_id
            ),
            decision_at=(
                None
                if content.decision.disposition == "pending"
                else utc_text(prior.decision_at)
                if prior and content.decision == prior.content.decision and prior.decision_at
                else utc_text(self._r._guard.now())
            ),
            previous_sha256=None if prior is None else prior.sha256,
            reopened_reason=reopened,
        )
        work = WorkRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        payload = canonical_json_dumps(work)
        if len(payload.encode()) > 1_048_576:
            raise ContractViolation("Workflow exceeds the 1 MiB bound.", code="WORK_TOO_LARGE")
        self._r._db.execute(
            "INSERT INTO work_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tenant,
                case_id,
                work.revision,
                kind,
                content.owner,
                utc_text(work.updated_at),
                context.principal_id,
                work.sha256,
                payload,
            ),
        )
        from cpdi_app_state.review_queue import ReviewQueueRepository

        ReviewQueueRepository(self._r).project(work)
        from cpdi_app_state.private_lists import PrivateListRepository

        PrivateListRepository(self._r).project_case_uses(work)
        self._r._db.execute(
            "INSERT INTO work_operation VALUES (?, ?, ?, ?, ?, ?)",
            (
                tenant,
                canonical_json_hash(receipt_key or context.idempotency_key),
                context.principal_id,
                request_hash,
                case_id,
                work.revision,
            ),
        )
        if authority is None:
            self._r.update_case(case_id, UpdateCaseRequest(title=title), context)
        else:
            self._r._apply_case_update(tenant, case_id, UpdateCaseRequest(title=title))
        routing = owner_changes(prior.content if prior else None, content)
        self._audit(
            case_id,
            "case.workflow.revised",
            {
                "revision": work.revision,
                "sha256": work.sha256,
                "previous_sha256": work.previous_sha256,
                "reopened": reopened,
                # Attributable reassignment: the event principal made exactly this change.
                **(
                    {"owner_changes": [item.model_dump(mode="json") for item in routing]}
                    if routing
                    else {}
                ),
            },
            context,
            # Member commands keep the ordinary case:write audit action.
            **({"action": f"internal:{authority}"} if authority else {}),
        )
        from cpdi_app_state.webhooks import WebhookRepository

        WebhookRepository(self._r).enqueue_revision(work, context)
        return work

    @_atomic
    def create(
        self, body: CreateWorkRequest, evidence: list[WorkEvidence], context: MutationContext
    ) -> WorkRevision:
        self._scope(context, "case:create")
        self._scope(context, "case:write")
        request_hash = _digest("create", body)
        replay = self.operation(context.idempotency_key, request_hash, context)
        if replay is not None:
            return replay
        content = body.content.model_copy(deep=True)
        if content.renewal_reviews:
            raise ContractViolation(
                "Use the source-bound renewal review command.", code="RENEWAL_COMMAND_REQUIRED"
            )
        if content.commercial_assessments:
            raise ContractViolation(
                "Use the citation-bound assessment command.", code="COMMERCIAL_COMMAND_REQUIRED"
            )
        if content.decision.disposition != "pending" or any(
            c.review != "unreviewed" for c in content.checks
        ):
            raise ContractViolation(
                "New work starts with pending review.", code="WORK_INITIAL_REVIEW_INVALID"
            )
        if body.kind == "opportunity":
            case = self._r.get_case(body.opportunity_case_id, context)
            try:
                self.get(case.case_id, context)
            except NotFound:
                pass
            else:
                raise Conflict("This case already has a workflow.", code="WORK_ALREADY_EXISTS")
            content.qualification = Qualification()
        else:
            case = self._r.create_case(
                CreateCaseRequest(
                    title=body.title,
                    description=body.content.scope.question,
                    purpose_code="private_workflow",
                    classification="sensitive",
                ),
                context,
                _idempotency_namespace="workflow/1",
            )
        if body.kind == "shortlist":
            content.shortlist = Shortlist(
                candidates=[
                    SupplierAssessment(evidence_id=e.evidence_id)
                    for e in evidence
                    if e.kind == "directory"
                ]
            )
        if body.kind != "opportunity":
            for observation in evidence:
                self._r.add_subject(
                    case.case_id,
                    AddCaseSubjectRequest(
                        subject_type="free_text",
                        subject_id=observation.evidence_id,
                        label=str(observation.payload.get("name") or observation.source_identity)[
                            :500
                        ],
                        reason="Explicit source observation; not a canonical legal-entity merge.",
                    ),
                    context,
                )
        return self._append(
            case.case_id, body.kind, body.title, content, evidence, request_hash, context
        )

    @_atomic
    def update(
        self,
        case_id: str,
        body: UpdateWorkRequest,
        context: MutationContext,
        *,
        receipt_key: str | None = None,
    ) -> WorkRevision:
        self._scope(context, "case:write")
        if receipt_key is not None:
            expected_key = "owner-assignment:" + canonical_json_hash(
                [context.idempotency_key, case_id]
            )
            if receipt_key != expected_key:
                raise ContractViolation("Invalid internal assignment receipt key.")
        request_hash = _digest(f"update:{case_id}", body)
        replay = self.operation(receipt_key or context.idempotency_key, request_hash, context)
        if replay is not None:
            return replay
        prior = self.get(case_id, context)
        ensure_version(prior.revision, body.expected_revision, "Workflow")
        content = body.content.model_copy(deep=True)
        from cpdi_app_state.workflow_escalations import guard_generic_update

        guard_generic_update(prior, content)
        if content.renewal_reviews != prior.content.renewal_reviews:
            raise ContractViolation(
                "Use the source-bound renewal review command.", code="RENEWAL_COMMAND_REQUIRED"
            )
        if content.commercial_assessments != prior.content.commercial_assessments:
            raise ContractViolation(
                "Use the citation-bound assessment command.", code="COMMERCIAL_COMMAND_REQUIRED"
            )
        reopened = None
        review_changed = (
            content.scope != prior.content.scope or content.checks != prior.content.checks
        )
        if review_changed and prior.content.decision.disposition != "pending":
            content.decision = WorkDecision()
            reopened = "REVIEW_SCOPE_OR_CHECKS_CHANGED"
        # A check review is version-scoped; a changed scope invalidates prior dispositions.
        if content.scope != prior.content.scope:
            content.checks = [c.model_copy(update={"review": "unreviewed"}) for c in content.checks]
            if content.qualification and content.qualification.status in {"qualified", "pursuing"}:
                content.qualification = content.qualification.model_copy(
                    update={
                        "status": "needs_information",
                        "rationale": (
                            "Cambió el alcance; requiere nueva evaluación con evidencia citada."
                        ),
                    }
                )
                reopened = "COMMERCIAL_SCOPE_CHANGED"
        return self._append(
            case_id,
            prior.kind,
            prior.title,
            content,
            prior.evidence,
            request_hash,
            context,
            prior,
            reopened,
            receipt_key=receipt_key,
        )

    @_atomic
    def request_escalation(self, case_id, body, context):
        from cpdi_app_state.workflow_escalations import WorkflowEscalations

        self._scope(context, "case:write")
        return WorkflowEscalations(self).request(
            case_id, body, context, _digest(f"escalation.request:{case_id}", body)
        )

    @_atomic
    def change_escalation(self, case_id, task_id, body, context):
        from cpdi_app_state.workflow_escalations import WorkflowEscalations

        self._scope(context, "case:write")
        return WorkflowEscalations(self).change(
            case_id, task_id, body, context, _digest(f"escalation.change:{case_id}:{task_id}", body)
        )

    def due_decision_expiries(self, context, *, limit=100, cursor=None):
        from cpdi_app_state.decision_expiry import DecisionExpiries

        return DecisionExpiries(self).due(context, limit=limit, cursor=cursor)

    def expire_decision(self, ticket, context):
        from cpdi_app_state.decision_expiry import DecisionExpiries

        return DecisionExpiries(self).expire(ticket, context)

    @_atomic
    def _append_expiry(self, prior, content, request_hash, context):
        from cpdi_contracts.decision_expiry import EXPIRY_REASON

        return self._append(
            prior.case_id,
            prior.kind,
            prior.title,
            content,
            prior.evidence,
            request_hash,
            context,
            prior,
            EXPIRY_REASON,
            authority="decision_expiry",
        )

    def scenario_preview(self, case_id, body, context):
        from cpdi_app_state.scenario_work import ScenarioWork

        return ScenarioWork(self).comparison(case_id, body, context)

    def scenario_comparison(self, case_id, body, context):
        from cpdi_app_state.scenario_work import ScenarioWork

        return ScenarioWork(self).comparison(case_id, body, context, retained=True)

    @_atomic
    def revise_scenario(self, case_id, body, context):
        from cpdi_app_state.scenario_work import ScenarioWork

        return ScenarioWork(self).revise(
            case_id, body, context, _digest(f"scenario:{case_id}", body)
        )

    @_atomic
    def assess_commercial(
        self, case_id: str, body: RecordCommercialAssessment, context: MutationContext
    ) -> WorkRevision:
        from cpdi_app_state.commercial_assessments import CommercialEvidence

        self._scope(context, "case:write")
        request_hash = _digest(f"commercial-assessment:{case_id}", body)
        replay = self.operation(context.idempotency_key, request_hash, context)
        if replay is not None:
            return replay
        prior = self.get(case_id, context)
        ensure_version(prior.revision, body.expected_revision, "Workflow")
        assessment = CommercialEvidence(self._r).prepare(prior, body, context)
        content = prior.content.model_copy(deep=True)
        content.commercial_assessments = [
            item
            for item in content.commercial_assessments
            if item.assessment_id != body.assessment_id
        ] + [assessment]
        if len(content.commercial_assessments) > 20:
            raise ContractViolation(
                "At most twenty current commercial assessments are supported.",
                code="COMMERCIAL_ASSESSMENT_LIMIT",
            )
        content.decision = WorkDecision()
        if content.qualification and content.qualification.status in {"qualified", "pursuing"}:
            content.qualification = content.qualification.model_copy(
                update={
                    "status": "needs_information",
                    "rationale": "Cambió la evaluación citada; requiere revisar la calificación.",
                }
            )
        return self._append(
            case_id,
            prior.kind,
            prior.title,
            content,
            prior.evidence,
            request_hash,
            context,
            prior,
            "COMMERCIAL_ASSESSMENT_CHANGED",
        )

    def record_relationship(self, case_id, body, context):
        from cpdi_app_state.workflow_relationships import RelationshipRepository

        return RelationshipRepository(self._r).record(case_id, body, context)

    def review_relationship(self, case_id, assertion_id, body, context, *, withdraw=False):
        from cpdi_app_state.workflow_relationships import RelationshipRepository

        return RelationshipRepository(self._r).review(
            case_id, assertion_id, body, context, withdraw=withdraw
        )

    def relationship_assertions(self, case_id, context, revision):
        from cpdi_app_state.workflow_relationships import RelationshipRepository

        return RelationshipRepository(self._r).view(self.get(case_id, context, revision), context)

    def relationship_gaps(self, work, context):
        if not work.content.relationship_assertions:
            return []
        from cpdi_app_state.workflow_relationships import RelationshipRepository

        return RelationshipRepository(self._r).gaps(work, context)

    def commercial_assessments(self, case_id, context, revision):
        from cpdi_app_state.commercial_assessments import CommercialEvidence

        work = self.get(case_id, context, revision)
        return CommercialEvidence(self._r).view(work, context)

    def renewal_identity(self, case_id, body, context):
        from cpdi_app_state.renewal_reviews import RenewalReviews

        return RenewalReviews(self).basis(case_id, body, context)[1]

    def renewal_preview(self, case_id, body, proof, context):
        from cpdi_app_state.renewal_reviews import RenewalReviews

        return RenewalReviews(self).preview(case_id, body, proof, context)

    @_atomic
    def review_renewal(self, case_id, body, proof, context):
        from cpdi_app_state.renewal_reviews import RenewalReviews

        self._scope(context, "case:write")
        return RenewalReviews(self).save(
            case_id, body, proof, context, _digest(f"renewal-review:{case_id}", body)
        )

    @_atomic
    def apply_policy(
        self, case_id: str, body: ApplyPolicyRequest, context: MutationContext
    ) -> WorkRevision:
        from cpdi_app_state.policies import PolicyRepository

        self._scope(context, "case:write")
        request_hash = _digest(f"policy:{case_id}", body)
        replay = self.operation(context.idempotency_key, request_hash, context)
        if replay is not None:
            return replay
        prior = self.get(case_id, context)
        ensure_version(prior.revision, body.expected_revision, "Workflow")
        policy = PolicyRepository(self._r).published(
            body.policy_id, body.policy_revision, context, body.policy_sha256
        )
        if prior.kind != "relationship" or policy.content.subject_type != "legal_entity":
            raise ContractViolation(
                "This workflow supports review of the selected legal-entity observation.",
                code="WORK_POLICY_SUBJECT_UNSUPPORTED",
            )
        if prior.content.scope.jurisdiction != policy.content.jurisdiction:
            raise ContractViolation(
                "Policy jurisdiction must match the case scope.",
                code="WORK_POLICY_JURISDICTION_MISMATCH",
            )
        content = prior.content.model_copy(deep=True)
        content.scope.policy_name = policy.content.name
        content.scope.policy_version = policy_binding(policy)
        content.scope.jurisdiction = policy.content.jurisdiction
        content.decision = WorkDecision()
        # Applying a policy reopens review. It never carries a prior approval or
        # invents a completed check, even if an older policy used the same ID.
        content.checks = [
            ReviewCheck(
                check_id=rule.check_id,
                label=rule.label,
                required=rule.requirement == "required",
                outcome="not_applicable" if rule.requirement == "not_applicable" else "not_checked",
                rationale=rule.rationale,
            )
            for rule in policy.content.checks
        ]
        payload = policy.model_dump(mode="json")
        evidence = [item for item in prior.evidence if item.kind != "policy"] + [
            WorkEvidence(
                evidence_id="policy-" + policy.sha256,
                kind="policy",
                source_identity=policy.policy_id,
                source_revision=str(policy.revision),
                observed_at=policy.updated_at,
                complete=True,
                payload=payload,
                sha256=canonical_json_hash(payload),
            )
        ]
        return self._append(
            case_id,
            prior.kind,
            prior.title,
            content,
            evidence,
            request_hash,
            context,
            prior,
            "PUBLISHED_POLICY_APPLIED",
        )

    @_atomic
    def capture_screening(
        self,
        case_id: str,
        body: RefreshWorkRequest,
        evidence: list[WorkEvidence],
        context: MutationContext,
    ) -> WorkRevision:
        self._scope(context, "case:write")
        request_hash = _digest(f"screening:{case_id}", body)
        replay = self.operation(context.idempotency_key, request_hash, context)
        if replay is not None:
            return replay
        prior = self.get(case_id, context)
        ensure_version(prior.revision, body.expected_revision, "Workflow")
        content, current_evidence, reopened = self.compose_screening(prior, evidence)
        return self._append(
            case_id,
            prior.kind,
            prior.title,
            content,
            current_evidence,
            request_hash,
            context,
            prior,
            reopened,
        )

    def compose_screening(self, prior, evidence):
        """Prepare checks and evidence; the caller owns the atomic append."""
        if (
            prior.kind != "relationship"
            or not evidence
            or any(e.kind != "screening" for e in evidence)
        ):
            raise ContractViolation(
                "Screening needs a selected relationship subject.",
                code="WORK_SCREENING_SCOPE_INVALID",
            )
        content = prior.content.model_copy(deep=True)
        previous = {e.evidence_id: e for e in prior.evidence}
        policy = pinned_policy(prior.evidence)
        rules = {rule.check_id: rule for rule in policy.content.checks} if policy else {}
        changed = False
        for observed in evidence:
            check = observed.payload["check"]
            check_id = "source-" + check["source_id"]
            rule = rules.get(check_id)
            if policy and (rule is None or rule.requirement == "not_applicable"):
                continue
            old = previous.get(observed.evidence_id)
            old_check = next((c for c in content.checks if c.check_id == check_id), None)
            meaningful = old is None or [
                old.source_revision,
                old.payload["check"]["status"],
                old.payload["check"]["candidates"],
            ] != [observed.source_revision, check["status"], check["candidates"]]
            changed |= meaningful
            status = check["status"]
            review = ReviewCheck(
                check_id=check_id,
                label=rule.label if rule else check["source_id"],
                required=old_check.required if old_check else False,
                execution="succeeded"
                if status in {"matched", "no_name_candidate"}
                else "partial"
                if status == "partial"
                else "failed",
                outcome="no_match_within_scope"
                if status == "no_name_candidate"
                else "candidate_finding"
                if status in {"matched", "partial"}
                else "unavailable",
                provenance="official_publication" if check["evidence"] else "customer_record",
                processing="deterministic_calculation",
                evidence_ids=[observed.evidence_id],
            )
            if old_check and not meaningful and old_check.evidence_ids == [observed.evidence_id]:
                review = old_check
            content.checks = [c for c in content.checks if c.check_id != check_id] + [review]
            if meaningful and old is not None:
                task_id = (
                    "change-"
                    + canonical_json_hash(
                        [
                            observed.evidence_id,
                            old.source_revision,
                            observed.source_revision,
                            status,
                        ]
                    )[:32]
                )
                if not any(t.task_id == task_id for t in content.tasks):
                    content.tasks.append(
                        WorkTask(
                            task_id=task_id,
                            title=f"Revisar cambio en {check['source_id']}",
                            owner=content.owner,
                            evidence_ids=[observed.evidence_id],
                        )
                    )
        if changed:
            content.decision = WorkDecision()
        incoming = {e.evidence_id for e in evidence}
        current_evidence = [e for e in prior.evidence if e.evidence_id not in incoming] + evidence
        return content, current_evidence, "SOURCE_EVIDENCE_CHANGED" if changed else None

    def list(
        self,
        context: ReadContext,
        *,
        limit: int = 20,
        cursor: str | None = None,
        query: str = "",
        kind: str = "",
        case_id: str | None = None,
        candidate_id: str = "",
    ) -> WorkPage:
        works, next_cursor = self._revisions(
            context, limit, cursor, query, kind, case_id, candidate_id=candidate_id
        )
        return WorkPage(items=[self._summary(work) for work in works], next_cursor=next_cursor)

    def history(
        self, case_id: str, context: ReadContext, *, limit: int = 20, cursor: str | None = None
    ) -> WorkHistoryPage:
        """Descending retained revisions, each with its routing diff to the one before."""
        works, next_cursor = self._revisions(context, limit, cursor, "", "", case_id)
        loaded = {work.revision: work for work in works}
        items = []
        for work in works:
            previous = None
            if work.revision > 1:
                previous = loaded.get(work.revision - 1) or self._load(
                    work.tenant_id, case_id, work.revision - 1
                )
            items.append(
                WorkHistoryItem(
                    **self._summary(work).model_dump(),
                    reopened_reason=work.reopened_reason,
                    owner_changes=owner_changes(
                        previous.content if previous else None, work.content
                    ),
                )
            )
        return WorkHistoryPage(items=items, next_cursor=next_cursor)

    @staticmethod
    def _summary(work: WorkRevision) -> WorkSummary:
        content = work.content
        status = (
            content.qualification.status
            if content.qualification
            else content.shortlist.status
            if content.shortlist
            else content.decision.disposition
        )
        return WorkSummary(
            case_id=work.case_id,
            kind=work.kind,
            title=work.title,
            revision=work.revision,
            owner=content.owner,
            status=status,
            updated_at=work.updated_at,
            updated_by=work.updated_by,
        )

    def _revisions(
        self,
        context: ReadContext,
        limit: int,
        cursor: str | None,
        query: str,
        kind: str,
        case_id: str | None,
        *,
        candidate_id: str = "",
    ) -> tuple[list[WorkRevision], str | None]:
        tenant = self._scope(context)
        if (
            not 1 <= limit <= 50
            or len(query) > 120
            or kind not in {"", "opportunity", "shortlist", "relationship", "market"}
            or (
                candidate_id
                and re.fullmatch(r"company-candidate-[a-f0-9]{64}", candidate_id) is None
            )
        ):
            raise ContractViolation("Invalid workflow query.", code="WORK_QUERY_INVALID")
        # Existing cursors keep their scope; a candidate filter is its own scope.
        filters = [query, kind, case_id, *([candidate_id] if candidate_id else [])]
        scope = f"work:{tenant}:{canonical_json_hash(filters)}"
        anchor = cursor_decode(cursor, scope)
        clauses = [
            "w.tenant_id = ?",
            "NOT EXISTS (SELECT 1 FROM cases_active_quarantine q "
            "WHERE q.tenant_id = w.tenant_id AND q.case_id = w.case_id)",
            "EXISTS (SELECT 1 FROM identity_tenant t WHERE t.tenant_id=w.tenant_id "
            "AND t.status='active')",
            "NOT EXISTS (SELECT 1 FROM lifecycle_case l WHERE l.tenant_id=w.tenant_id "
            "AND l.case_id=w.case_id AND (l.access='restricted' OR "
            "cpdi_utc_deadline(l.retain_until)<=cpdi_utc_deadline(?)))",
        ]
        args: list = [tenant, utc_text(self._r._guard.now())]
        if case_id:
            self._r._visible_case_row(tenant, case_id)
            clauses.append("w.case_id = ?")
            args.append(case_id)
        else:
            clauses.append(
                "w.revision = (SELECT MAX(v.revision) FROM work_revision v "
                "WHERE v.tenant_id = w.tenant_id AND v.case_id = w.case_id)"
            )
        if query:
            clauses.append("instr(lower(c.title), lower(?)) > 0")
            args.append(query)
        if kind:
            clauses.append("w.kind = ?")
            args.append(kind)
        if candidate_id:
            # Exact selected directory observation of the revision; never a name match.
            clauses.append(
                "EXISTS (SELECT 1 FROM json_each(w.payload_json, '$.evidence') e "
                "WHERE json_extract(e.value, '$.kind') = 'directory' "
                "AND json_extract(e.value, '$.source_identity') = ?)"
            )
            args.append(candidate_id)
        if anchor:
            if len(anchor) != 3:
                raise ContractViolation("Invalid workflow cursor.", code="CURSOR_INVALID")
            clauses.append("(w.updated_at, w.case_id, w.revision) < (?, ?, ?)")
            args.extend([anchor[0], anchor[1], int(anchor[2])])
        rows = self._r._db.execute(
            "SELECT w.case_id, w.revision, w.updated_at FROM work_revision w "  # noqa: S608
            "JOIN cases_case c ON c.case_id = w.case_id "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY w.updated_at DESC, w.case_id DESC, w.revision DESC LIMIT ?",
            (*args, limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > limit:
            row = rows[limit - 1]
            next_cursor = cursor_encode(
                scope, [row["updated_at"], row["case_id"], str(row["revision"])]
            )
        return [
            self.get(row["case_id"], context, row["revision"]) for row in rows[:limit]
        ], next_cursor

    def members(self, context: ReadContext) -> list[dict]:
        tenant = self._scope(context)
        return [
            dict(row)
            for row in self._r._db.execute(
                "SELECT principal_id, principal_type FROM identity_principal "
                "WHERE tenant_id = ? AND active = 1 ORDER BY principal_id LIMIT 100",
                (tenant,),
            )
        ]

    @_atomic
    def request_report(self, case_id: str, body: IssueWorkReport, context: MutationContext):
        tenant = self._scope(context)
        self._r._require("report:create", "case", case_id, tenant)
        work = self.get(case_id, context, body.expected_revision)
        if work.content.decision.disposition == "pending":
            raise ContractViolation(
                "Record a scoped outcome before issuing a report.", code="REPORT_DECISION_REQUIRED"
            )
        report_id = (
            "report_"
            + canonical_json_hash([tenant, context.principal_id, context.idempotency_key])[:32]
        )
        request = ReportRequest(
            report_id=report_id,
            template_code="case_workflow_v1",
            template_version=1,
            tenant_id=tenant,
            requested_by=context.principal_id,
            locale="es-CO",
            parameters={"case_id": case_id, "revision": work.revision, "sha256": work.sha256},
            idempotency_key=context.idempotency_key,
        )
        state = self._r.create_report(request, context)
        exists = self._r._db.execute(
            "SELECT 1 FROM work_report WHERE report_id = ?", (report_id,)
        ).fetchone()
        if exists is None:
            self._r._db.execute(
                "INSERT INTO work_report VALUES (?, ?, ?, ?, ?)",
                (tenant, case_id, work.revision, report_id, utc_text(self._r._guard.now())),
            )
            self._audit(
                case_id,
                "case.workflow.report_requested",
                {"report_id": report_id, "revision": work.revision, "sha256": work.sha256},
                context,
            )
        return state

    def reports(self, case_id: str, context: ReadContext) -> list:
        tenant = self._scope(context)
        self.get(case_id, context)
        rows = self._r._db.execute(
            "SELECT report_id, revision FROM work_report WHERE tenant_id = ? AND case_id = ? "
            "AND NOT EXISTS (SELECT 1 FROM report_removal_member m "
            "WHERE m.report_id=work_report.report_id) "
            "ORDER BY requested_at DESC LIMIT 50",
            (tenant, case_id),
        )
        return [
            {"revision": r["revision"], "state": self._r.get_report(r["report_id"], context)}
            for r in rows
        ]

    def report_access(
        self, report_id: str, context: ReadContext, *, audit_access: bool = False
    ) -> None:
        from cpdi_app_state.report_retention import ReportRetentionRepository

        tenant = self._r._tenant_context(context)
        row = self._r._db.execute(
            "SELECT case_id, revision FROM work_report WHERE tenant_id = ? AND report_id = ?",
            (tenant, report_id),
        ).fetchone()
        if row is not None:
            self.get(row["case_id"], context, row["revision"])
            ReportRetentionRepository(self._r).assert_available(report_id)
            if audit_access:
                self._audit(
                    row["case_id"],
                    "case.workflow.report_accessed",
                    {"report_id": report_id, "revision": row["revision"]},
                    context,
                )

    def report(self, case_id, report_id, context):
        """Exact case/report binding, including requests outside the recent list page."""
        from cpdi_contracts.unfinished_work import CaseReportRun

        tenant = self._scope(context)
        row = self._r._db.execute(
            "SELECT revision FROM work_report WHERE tenant_id=? AND case_id=? AND report_id=?",
            (tenant, case_id, report_id),
        ).fetchone()
        if row is None:
            raise NotFound("Case report not found.", code="WORK_REPORT_NOT_FOUND")
        work = self.get(case_id, context, row["revision"])
        return CaseReportRun(
            tenant_id=tenant,
            case_id=case_id,
            revision=work.revision,
            work_sha256=work.sha256,
            state=self._r.get_report(report_id, context),
        )

    def claim_report(self, report_id: str, execution_token: str, context: MutationContext) -> bool:
        db = self._r._write()
        tenant = self._scope(context)
        self._r._require("report:create", "report", report_id, tenant)
        self.report_access(report_id, context)
        now = self._r._guard.now()
        row = db.execute(
            "SELECT expires_at FROM work_report_lease WHERE report_id = ?", (report_id,)
        ).fetchone()
        if row is not None and row["expires_at"] > utc_text(now):
            return False
        db.execute(
            "INSERT INTO work_report_lease VALUES (?, ?, ?, ?) ON CONFLICT(report_id) "
            "DO UPDATE SET execution_token = excluded.execution_token, "
            "expires_at = excluded.expires_at",
            (report_id, tenant, execution_token, utc_text(now + timedelta(minutes=2))),
        )
        return True

    def release_report(
        self, report_id: str, execution_token: str, context: MutationContext
    ) -> None:
        tenant = self._scope(context)
        self._r._write().execute(
            "DELETE FROM work_report_lease "
            "WHERE report_id = ? AND tenant_id = ? AND execution_token = ?",
            (report_id, tenant, execution_token),
        )
