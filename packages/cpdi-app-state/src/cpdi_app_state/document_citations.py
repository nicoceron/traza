"""One authorized resolver for exact document citations; never retain private quote copies."""

from cpdi_app_state.documents import DocumentRepository
from cpdi_contracts import Conflict, ContractViolation
from cpdi_contracts.commercial_assessments import BoundCitation


def _invalid():
    raise ContractViolation(
        "Reopen the exact evidence and its scope before assessing it.",
        code="COMMERCIAL_CITATION_INVALID",
    )


def resolve_document_citation(repository, work, selection, context):
    documents = DocumentRepository(repository)
    current = documents.released(selection.document_id, context)
    document = documents.get(selection.document_id, context, selection.document_revision)
    extraction = documents.get_extraction(
        selection.extraction_id, context, selection.extraction_revision
    )
    latest = documents.get_extraction(selection.extraction_id, context)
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
        page = documents.page(item.document_id, item.locator.page_number, context)
        if (
            page.text is None
            or page.text_sha256 != item.locator.page_text_sha256
            or page.object_sha256 != item.locator.object_sha256
            or page.text[item.locator.start : item.locator.end] != extraction.quote
        ):
            _invalid()
    return (
        BoundCitation(
            selection=selection,
            provenance=item.provenance,
            processing=item.processing,
            source_identity=item.document_id,
            source_revision=str(document.document.revision),
            artifact_sha256=document.document.object.sha256,
            locator=item.locator,
            extraction_review=item.review,
            quote_sha256=item.locator.quote_sha256,
        ),
        extraction.quote,
        extraction.value,
    )
