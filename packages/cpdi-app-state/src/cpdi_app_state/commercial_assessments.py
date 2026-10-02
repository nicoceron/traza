"""Resolve commercial citations using P05's existing authorized immutable owners."""

from cpdi_app_state.documents import DocumentRepository
from cpdi_app_state.sqlite import utc_text
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    IntegrityFailure,
    NotFound,
    canonical_json_hash,
)
from cpdi_contracts.commercial_assessments import (
    AssessmentInterpretation,
    BoundCitation,
    CommercialAssessment,
    CommercialAssessmentView,
)
from cpdi_contracts.opportunities import OpportunityCaseEvidence


def scope_hash(work, candidate_id):
    candidate = next((item for item in work.evidence if item.evidence_id == candidate_id), None)
    assessment = (
        next(
            (
                item
                for item in work.content.shortlist.candidates
                if item.evidence_id == candidate_id
            ),
            None,
        )
        if work.content.shortlist
        else None
    )
    return canonical_json_hash(
        {
            "scope": work.content.scope.model_dump(mode="json"),
            "candidate": candidate.model_dump(mode="json") if candidate else None,
            "operating_site": assessment.operating_site if assessment else None,
        }
    )


def _invalid(code="COMMERCIAL_CITATION_INVALID"):
    raise ContractViolation(
        "Reopen the exact evidence and its scope before assessing it.", code=code
    )


class CommercialEvidence:
    def __init__(self, repository):
        self._r = repository
        self.documents = DocumentRepository(repository)

    def _source_blocks(self, work, context):
        from cpdi_app_state.source_operations import SourceOperationRepository

        impact = SourceOperationRepository(self._r).workflow_impact(
            work.case_id, context, revision=work.revision
        )
        return {
            key
            for capability in impact.capabilities
            if capability.serving_state != "active"
            for key in capability.evidence_ids
        }

    def resolve(self, work, selection, context, blocked):
        if selection.kind == "source_text":
            evidence = next(
                (item for item in work.evidence if item.evidence_id == selection.evidence_id), None
            )
            if (
                evidence is None
                or evidence.kind != "procurement"
                or evidence.sha256 != selection.evidence_sha256
            ):
                _invalid()
            if evidence.evidence_id in blocked:
                raise Conflict(
                    "The cited source is currently unavailable.",
                    code="COMMERCIAL_EVIDENCE_UNAVAILABLE",
                )
            try:
                packet = OpportunityCaseEvidence.model_validate(evidence.payload)
            except ValueError:
                raise IntegrityFailure(
                    "Retained procurement evidence failed verification.",
                    code="COMMERCIAL_EVIDENCE_INTEGRITY",
                ) from None
            if (
                packet.tenant_id != work.tenant_id
                or selection.observation_id not in packet.intent.observation_ids
            ):
                _invalid()
            row = next(
                (
                    item
                    for item in packet.snapshot.rows
                    if item.observation_id == selection.observation_id
                ),
                None,
            )
            if row is None or selection.end > len(row.description):
                _invalid()
            quote = row.description[selection.start : selection.end]
            if canonical_json_hash(quote) != selection.quote_sha256:
                _invalid()
            return BoundCitation(
                selection=selection,
                provenance="official_publication",
                processing="original_observation",
                source_identity=evidence.source_identity,
                source_revision=evidence.source_revision,
                artifact_sha256=evidence.sha256,
                quote_sha256=selection.quote_sha256,
            ), quote
        current = self.documents.released(selection.document_id, context)
        document = self.documents.get(selection.document_id, context, selection.document_revision)
        extraction = self.documents.get_extraction(
            selection.extraction_id, context, selection.extraction_revision
        )
        latest = self.documents.get_extraction(selection.extraction_id, context)
        item = extraction.extraction
        if (
            document.document.case_id != work.case_id
            or item.case_id != work.case_id
            or item.document_id != selection.document_id
            or document.document.sha256 != selection.document_sha256
            or item.sha256 != selection.extraction_sha256
            or item.locator.object_sha256 != document.document.object.sha256
            or not document.document.releasable
            or not document.content_available
            or extraction.quote is None
            or extraction.value is None
        ):
            _invalid()
        if current.sha256 != document.document.sha256 or latest.extraction.sha256 != item.sha256:
            raise Conflict(
                "Document review changed; reopen the cited revision.",
                code="COMMERCIAL_EVIDENCE_CHANGED",
            )
        if item.review in {"rejected", "needs_information"}:
            raise Conflict(
                "The cited extraction is not usable as supporting evidence.",
                code="COMMERCIAL_EVIDENCE_UNAVAILABLE",
            )
        if item.locator.method == "text_layer_span":
            page = self.documents.page(item.document_id, item.locator.page_number, context)
            if (
                page.text is None
                or page.text_sha256 != item.locator.page_text_sha256
                or page.object_sha256 != item.locator.object_sha256
                or page.text[item.locator.start : item.locator.end] != extraction.quote
            ):
                _invalid()
        return BoundCitation(
            selection=selection,
            provenance=item.provenance,
            processing=item.processing,
            source_identity=item.document_id,
            source_revision=str(document.document.revision),
            artifact_sha256=document.document.object.sha256,
            locator=item.locator,
            extraction_review=item.review,
            quote_sha256=item.locator.quote_sha256,
        ), extraction.quote

    def prepare(self, work, body, context):
        if body.kind == "specification_fit":
            if work.kind != "opportunity" or body.candidate_evidence_id is not None:
                _invalid("COMMERCIAL_KIND_SCOPE_INVALID")
        else:
            candidate = (
                next(
                    (
                        item
                        for item in work.content.shortlist.candidates
                        if item.evidence_id == body.candidate_evidence_id
                    ),
                    None,
                )
                if work.content.shortlist
                else None
            )
            source = next(
                (
                    item
                    for item in work.evidence
                    if item.evidence_id == body.candidate_evidence_id and item.kind == "directory"
                ),
                None,
            )
            if work.kind != "shortlist" or candidate is None or source is None:
                _invalid("COMMERCIAL_KIND_SCOPE_INVALID")
            if body.conclusion == "supported":
                targets = {
                    "holder": source.payload.get("name"),
                    "activity": work.content.scope.activity,
                    "site": candidate.operating_site,
                    "product": work.content.scope.specification,
                }
                if any(
                    not value or getattr(body.certificate, key).target != value
                    for key, value in targets.items()
                ):
                    _invalid("CERTIFICATE_TARGET_SCOPE_MISMATCH")
                # Literal source-name agreement is still an analyst assertion,
                # never canonical identity resolution or publisher authentication.
                if body.certificate.holder.observed != source.payload.get("name"):
                    _invalid("CERTIFICATE_HOLDER_MISMATCH")
                now = self._r._guard.now().date()
                if not body.certificate.valid_from <= now <= body.certificate.valid_until:
                    _invalid("CERTIFICATE_NOT_CURRENT")
        if body.conclusion == "supported" and not work.content.scope.specification:
            _invalid("COMMERCIAL_SPECIFICATION_REQUIRED")
        blocked = self._source_blocks(work, context)
        resolved = [self.resolve(work, selected, context, blocked) for selected in body.citations]
        citations = [item[0] for item in resolved]
        if body.certificate and body.conclusion == "supported":
            quotes = [item[1] for item in resolved]
            certificate = body.certificate
            dimensions = [
                getattr(certificate, key) for key in ("holder", "activity", "site", "product")
            ]
            if (
                any(
                    not any(
                        dimension.observed in quotes[index] for index in dimension.citation_indexes
                    )
                    for dimension in dimensions
                )
                or not any(certificate.issuer in quote for quote in quotes)
                or not any(certificate.valid_from.isoformat() in quote for quote in quotes)
                or not any(certificate.valid_until.isoformat() in quote for quote in quotes)
            ):
                _invalid("CERTIFICATE_TEXT_SUPPORT_REQUIRED")
        raw = {
            "schema_version": "commercial-assessment/1",
            "assessment_id": body.assessment_id,
            "kind": body.kind,
            "candidate_evidence_id": body.candidate_evidence_id,
            "scope_sha256": scope_hash(work, body.candidate_evidence_id),
            "requirement": body.requirement,
            "conclusion": body.conclusion,
            "rationale": body.rationale,
            "citations": [item.model_dump(mode="json") for item in citations],
            "certificate": body.certificate.model_dump(mode="json") if body.certificate else None,
            "assessed_by": context.principal_id,
            "assessed_at": utc_text(self._r._guard.now()),
        }
        return CommercialAssessment.model_validate({**raw, "sha256": canonical_json_hash(raw)})

    def view(self, work, context):
        from cpdi_app_state.workflows import WorkflowRepository

        head = WorkflowRepository(self._r).get(work.case_id, context)
        blocked = self._source_blocks(head, context)
        results = []
        now = self._r._guard.now()
        for assessment in work.content.commercial_assessments:
            status, quotes = "current_human_assessment", []
            if assessment.scope_sha256 != scope_hash(head, assessment.candidate_evidence_id):
                status = "scope_changed"
            else:
                for bound in assessment.citations:
                    try:
                        verified, quote = self.resolve(head, bound.selection, context, blocked)
                        if verified != bound:
                            status = "evidence_changed"
                            break
                        quotes.append(quote)
                    except NotFound:
                        status = "evidence_unavailable"
                        break
                    except Conflict as error:
                        status = (
                            "evidence_changed"
                            if error.to_error_detail().code == "COMMERCIAL_EVIDENCE_CHANGED"
                            else "evidence_unavailable"
                        )
                        break
                    except ContractViolation as error:
                        if type(error) is not ContractViolation:
                            raise
                        status = "evidence_changed"
                        break
            if status == "current_human_assessment":
                certificate = assessment.certificate
                if certificate and certificate.document_kind == "issuer_accreditation":
                    status = "issuer_only"
                elif (
                    certificate and certificate.valid_until and certificate.valid_until < now.date()
                ):
                    status = "expired"
                elif certificate and certificate.valid_from and certificate.valid_from > now.date():
                    status = "not_yet_valid"
                elif assessment.conclusion == "unknown":
                    status = "unknown"
                elif assessment.conclusion == "contradicted":
                    status = "contradicted"
            if status in {"scope_changed", "evidence_changed", "evidence_unavailable"}:
                quotes = []
            results.append(
                AssessmentInterpretation(
                    assessment_id=assessment.assessment_id,
                    assessment_sha256=assessment.sha256,
                    status=status,
                    quotes=quotes,
                )
            )
        return CommercialAssessmentView(
            tenant_id=work.tenant_id,
            case_id=work.case_id,
            revision=work.revision,
            work_sha256=work.sha256,
            checked_at=now,
            items=results,
        )
