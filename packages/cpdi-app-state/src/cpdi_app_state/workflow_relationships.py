"""Finite private assertions inside the ordinary immutable workflow transaction."""

from pydantic import ValidationError

from cpdi_app_state.document_citations import resolve_document_citation
from cpdi_app_state.source_operations import SourceOperationRepository
from cpdi_app_state.sqlite import utc_text
from cpdi_app_state.workflows import WorkflowRepository, _atomic, _digest
from cpdi_contracts import Conflict, ContractViolation, Forbidden, NotFound, canonical_json_hash
from cpdi_contracts.identity_mapping import ObservationPointer, RetainedIdentityObservation
from cpdi_contracts.relationship_assertions import (
    BoundEndpoint,
    RelationshipAssertion,
    RelationshipInterpretation,
    RelationshipView,
)
from cpdi_contracts.workflows import WorkDecision


def scope_hash(work):
    return canonical_json_hash(work.content.scope.model_dump(mode="json"))


def guard_relationships(prior, content):
    before = prior.content.relationship_assertions if prior else []
    if content.relationship_assertions != before:
        raise ContractViolation(
            "Use the dedicated relationship command.", code="RELATIONSHIP_COMMAND_REQUIRED"
        )


def basis_changed(prior, content, evidence):
    if prior is None or not content.relationship_assertions:
        return False
    if content.scope != prior.content.scope:
        return True
    selected = {
        endpoint.selection.evidence_id
        for item in content.relationship_assertions
        if item.review not in {"rejected", "withdrawn"}
        for endpoint in (item.source, item.target)
        if endpoint.selection.kind == "directory"
    }
    old = {item.evidence_id: item for item in prior.evidence if item.evidence_id in selected}
    new = {item.evidence_id: item for item in evidence if item.evidence_id in selected}
    return old != new


class RelationshipRepository:
    def __init__(self, repository):
        self._r = repository
        self._work = WorkflowRepository(repository)

    def _blocked(self, work, context):
        impact = SourceOperationRepository(self._r).workflow_impact(
            work.case_id, context, revision=work.revision
        )
        return set(impact.unassessed_evidence_ids) | {
            key
            for capability in impact.capabilities
            if capability.serving_state != "active"
            for key in capability.evidence_ids
        }

    def _endpoint(self, work, selected, context, blocked):
        if selected.kind == "document":
            citation, quote, label = resolve_document_citation(
                self._r, work, selected.citation, context
            )
            if not label.strip() or label not in quote:
                raise ContractViolation(
                    "Select a literal endpoint value in its quoted support.",
                    code="RELATIONSHIP_ENDPOINT_TEXT_REQUIRED",
                )
            return BoundEndpoint(
                selection=selected, label_sha256=canonical_json_hash(label), citation=citation
            ), label
        evidence = next(
            (item for item in work.evidence if item.evidence_id == selected.evidence_id), None
        )
        if evidence is None or evidence.sha256 != selected.evidence_sha256:
            raise Conflict("Selected company changed.", code="RELATIONSHIP_EVIDENCE_CHANGED")
        if evidence.evidence_id in blocked:
            raise Conflict(
                "Company source is unavailable.", code="RELATIONSHIP_EVIDENCE_UNAVAILABLE"
            )
        # This is an existing source-observation contract, not a canonical identity claim.
        try:
            RetainedIdentityObservation(
                pointer=ObservationPointer(
                    case_id=work.case_id,
                    work_revision=work.revision,
                    work_sha256=work.sha256,
                    evidence_id=evidence.evidence_id,
                    evidence_sha256=evidence.sha256,
                ),
                evidence=evidence,
            )
        except ValidationError as error:
            raise ContractViolation(
                "Use a complete retained directory observation.",
                code="RELATIONSHIP_ENDPOINT_INVALID",
            ) from error
        if not evidence.complete:
            raise ContractViolation(
                "Incomplete observations cannot support a relationship endpoint.",
                code="RELATIONSHIP_ENDPOINT_INVALID",
            )
        label = evidence.payload["name"]
        return BoundEndpoint(selection=selected, label_sha256=canonical_json_hash(label)), label

    def _support(self, work, item, context):
        blocked = self._blocked(work, context)
        source, source_label = self._endpoint(work, item.terms.source, context, blocked)
        target, target_label = self._endpoint(work, item.terms.target, context, blocked)
        citations, quotes = [], []
        for selected in item.citations:
            selection = selected.selection if hasattr(selected, "selection") else selected
            bound, quote, _ = resolve_document_citation(self._r, work, selection, context)
            citations.append(bound)
            quotes.append(quote)
        return source, target, citations, source_label, target_label, quotes

    def _expected(self, case_id, body, context):
        work = self._work.get(case_id, context)
        if work.kind not in {"relationship", "shortlist"}:
            raise ContractViolation(
                "Unsupported workflow kind.", code="RELATIONSHIP_WORK_KIND_INVALID"
            )
        if (work.revision, work.sha256) != (body.expected_revision, body.expected_sha256):
            raise Conflict("Workflow changed; reopen it.", code="RELATIONSHIP_WORK_CHANGED")
        return work

    def _start(self, action, case_id, body, context):
        self._work._scope(context, "case:write")
        digest = _digest(action, body)
        replay = self._work.operation(context.idempotency_key, digest, context)
        return replay, digest

    def _append(self, work, raw, digest, context):
        item = RelationshipAssertion.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        content = work.content.model_copy(deep=True)
        content.relationship_assertions = [
            previous
            for previous in content.relationship_assertions
            if previous.assertion_id != item.assertion_id
        ] + [item]
        if len(content.relationship_assertions) > 20:
            raise ContractViolation("At most twenty relationships.", code="RELATIONSHIP_LIMIT")
        content.decision = WorkDecision()
        return self._work._append(
            work.case_id,
            work.kind,
            work.title,
            content,
            work.evidence,
            digest,
            context,
            work,
            "RELATIONSHIP_ASSERTION_CHANGED",
            relationship_command=True,
        )

    @_atomic
    def record(self, case_id, body, context):
        replay, digest = self._start(f"relationship-record:{case_id}", case_id, body, context)
        if replay is not None:
            return replay
        work = self._expected(case_id, body, context)
        old = next(
            (
                item
                for item in work.content.relationship_assertions
                if item.assertion_id == body.assertion_id
            ),
            None,
        )
        if (old.sha256 if old else None) != body.prior_sha256:
            raise Conflict("Assertion changed.", code="RELATIONSHIP_ASSERTION_CHANGED")
        source, target, citations, *_ = self._support(work, body, context)
        authors = sorted(set(old.material_authors if old else []) | {context.principal_id})
        if len(authors) > 100:
            raise ContractViolation("Material-author history is full.", code="RELATIONSHIP_LIMIT")
        raw = dict(
            schema_version="private-relationship/1",
            assertion_id=body.assertion_id,
            version=old.version + 1 if old else 1,
            terms=body.terms.model_dump(mode="json"),
            source=source.model_dump(mode="json"),
            target=target.model_dump(mode="json"),
            citations=[value.model_dump(mode="json") for value in citations],
            scope_sha256=scope_hash(work),
            rationale=body.rationale,
            material_authors=authors,
            review="proposed",
            review_reason="",
            reviewed_by=None,
            reviewed_at=None,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=old.sha256 if old else None,
        )
        return self._append(work, raw, digest, context)

    @_atomic
    def review(self, case_id, assertion_id, body, context, *, withdraw=False):
        action = "withdraw" if withdraw else "review"
        replay, digest = self._start(
            f"relationship-{action}:{case_id}:{assertion_id}", case_id, body, context
        )
        if replay is not None:
            return replay
        if not withdraw:
            self._r._require("case:review", "case", case_id, context.tenant_id)
        work = self._expected(case_id, body, context)
        old = next(
            (
                item
                for item in work.content.relationship_assertions
                if item.assertion_id == assertion_id
            ),
            None,
        )
        if old is None or old.sha256 != body.assertion_sha256:
            raise Conflict("Assertion changed.", code="RELATIONSHIP_ASSERTION_CHANGED")
        review = "withdrawn" if withdraw else body.review
        if old.review == "withdrawn" or old.review == review:
            raise ContractViolation(
                "Replace the withdrawn assertion or choose a different review.",
                code="RELATIONSHIP_REVIEW_UNCHANGED",
            )
        if review == "accepted":
            if context.principal_id in old.material_authors:
                raise Forbidden(
                    "A separate reviewer must accept this assertion.",
                    code="INDEPENDENT_REVIEW_REQUIRED",
                )
            if old.scope_sha256 != scope_hash(work):
                raise Conflict("Relationship scope changed.", code="RELATIONSHIP_EVIDENCE_CHANGED")
            source, target, citations, *_ = self._support(work, old, context)
            if (source, target, citations) != (old.source, old.target, old.citations):
                raise Conflict(
                    "Relationship evidence changed.", code="RELATIONSHIP_EVIDENCE_CHANGED"
                )
            documents = [
                *citations,
                *(endpoint.citation for endpoint in (source, target) if endpoint.citation),
            ]
            if any(item.extraction_review != "accepted" for item in documents):
                raise ContractViolation(
                    "Review the exact document extractions first.",
                    code="RELATIONSHIP_EXTRACTION_REVIEW_REQUIRED",
                )
        raw = old.model_dump(mode="json", exclude={"sha256"})
        raw.update(
            version=old.version + 1,
            previous_sha256=old.sha256,
            review=review,
            review_reason=body.rationale,
            reviewed_by=context.principal_id,
            reviewed_at=utc_text(self._r._guard.now()),
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
        )
        return self._append(work, raw, digest, context)

    def view(self, work, context):
        head = self._work.get(work.case_id, context)
        now = self._r._guard.now()
        items = []
        current_assertions = {
            item.assertion_id: item.sha256 for item in head.content.relationship_assertions
        }
        for item in work.content.relationship_assertions:
            state, labels, quotes = "current", (None, None), []
            if current_assertions.get(item.assertion_id) != item.sha256:
                state = "assertion_changed"
            elif item.review == "withdrawn":
                state = "withdrawn"
            elif item.scope_sha256 != scope_hash(head):
                state = "scope_changed"
            else:
                try:
                    source, target, citations, left, right, resolved = self._support(
                        head, item, context
                    )
                    if (source, target, citations) != (item.source, item.target, item.citations):
                        state = "evidence_changed"
                    else:
                        labels, quotes = (left, right), resolved
                except NotFound:
                    state = "evidence_unavailable"
                except Conflict as error:
                    if error.to_error_detail().code not in {
                        "COMMERCIAL_EVIDENCE_CHANGED",
                        "COMMERCIAL_EVIDENCE_UNAVAILABLE",
                        "RELATIONSHIP_EVIDENCE_CHANGED",
                        "RELATIONSHIP_EVIDENCE_UNAVAILABLE",
                        "DOCUMENT_NOT_RELEASED",
                    }:
                        raise
                    state = (
                        "evidence_changed"
                        if error.to_error_detail().code.endswith("CHANGED")
                        else "evidence_unavailable"
                    )
                except ContractViolation as error:
                    if type(error) is not ContractViolation:
                        raise
                    state = "evidence_changed"
            start, end = item.terms.valid_from, item.terms.valid_to
            coverage = "unknown"
            if (start and now.date() < start) or (end and now.date() > end):
                coverage = "outside_declared_interval"
            elif start and end:
                coverage = "within_declared_interval"
            items.append(
                RelationshipInterpretation(
                    assertion_id=item.assertion_id,
                    assertion_sha256=item.sha256,
                    evidence_state=state,
                    date_coverage=coverage,
                    source_label=labels[0],
                    target_label=labels[1],
                    quotes=quotes,
                )
            )
        return RelationshipView(
            tenant_id=work.tenant_id,
            case_id=work.case_id,
            revision=work.revision,
            work_sha256=work.sha256,
            checked_at=now,
            items=items,
        )

    def gaps(self, work, context):
        states = {item.assertion_id: item for item in self.view(work, context).items}
        return [
            "RELATIONSHIP_REVIEW_REQUIRED:" + item.assertion_id
            for item in work.content.relationship_assertions
            if item.review not in {"rejected", "withdrawn"}
            and (item.review != "accepted" or states[item.assertion_id].evidence_state != "current")
        ]
