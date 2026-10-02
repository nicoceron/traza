"""Evidence-gated report construction, immutable finalization, and P05 integration."""

from __future__ import annotations

import hashlib
import tempfile
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, ClassVar

from cpdi_contracts import (
    ClaimVerificationFailure,
    ClaimVerificationResult,
    ContractViolation,
    HashRef,
    IntegrityFailure,
    JsonValue,
    MutationContext,
    ObjectMetadata,
    PolicyRejected,
    ReadContext,
    ReportArtifact,
    ReportClaim,
    ReportDraftRequest,
    ReportDraftResult,
    ReportInput,
    ReportRequest,
    ReportRequestState,
    ReportResult,
    RunContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_object_store import ObjectStore, report_artifact_key
from cpdi_reports.defaults import APPROVED_QUERY_VIEWS, report_journey_registry
from cpdi_reports.models import (
    ApprovedQueryPort,
    EvidenceResolver,
    RenderedHtml,
    RenderedPdf,
    ReportStatePort,
)
from cpdi_reports.renderer import JinjaReportRenderer, PdfRenderer
from cpdi_reports.templates import ReportTemplateRegistry


def _now(clock: Any) -> datetime:
    value = clock.now_utc() if hasattr(clock, "now_utc") else clock()
    if value.tzinfo is None:
        raise ValueError("REPORT_CLOCK_MUST_BE_TIMEZONE_AWARE")
    return value.astimezone(UTC)


def _safe_identifier(id_factory: Any, seed: dict[str, JsonValue]) -> str:
    if id_factory is None:
        return f"report-{canonical_json_hash(seed)[:40]}"
    if callable(id_factory):
        value = id_factory()
    elif hasattr(id_factory, "new_uuid"):
        value = id_factory.new_uuid()
    elif hasattr(id_factory, "new"):
        value = id_factory.new("report")
    else:
        raise TypeError("id_factory must be callable or expose new_uuid()/new()")
    return f"report-{value}"


def _response_values(response: Any, column_name: str) -> list[Any]:
    names = [item.name for item in response.columns]
    try:
        index = names.index(column_name)
    except ValueError:
        return []
    return [row[index] for row in response.rows if len(row) > index]


def _response_source_revisions(response: Any) -> set[str]:
    """Read source revisions from the approved query result columns.

    P17's generic query evidence identifies the durable query execution, while
    report-facing gold queries carry their source lineage in result columns.
    Keeping this extraction here lets P18 bind the two without trusting a
    display label or inventing lineage when the result omits it.
    """

    revisions: set[str] = set()
    names = [item.name for item in response.columns]
    for name in ("source_revision_id", "source_revision_ids"):
        if name not in names:
            continue
        for value in _response_values(response, name):
            values = value if name == "source_revision_ids" and isinstance(value, list) else [value]
            revisions.update(str(item) for item in values if item is not None and str(item))
    return revisions


def _observed_status(response: Any) -> tuple[str, str]:
    statuses = {str(item).casefold() for item in _response_values(response, "estimate_status")}
    if "suppressed" in statuses:
        observation_status = "suppressed"
    elif "provisional" in statuses:
        observation_status = "provisional"
    elif response.row_count == 0:
        observation_status = "not_available"
    else:
        observation_status = "available"
    quality = {str(item).casefold() for item in _response_values(response, "quality_status")}
    if response.warnings or "warning" in quality:
        source_status = "warning"
    elif response.row_count == 0:
        source_status = "not_available"
    else:
        source_status = "available"
    return source_status, observation_status


def _unresolved_joins(response: Any) -> list[str]:
    names = [item.name for item in response.columns]
    join_columns = [
        name
        for name in names
        if any(token in name.casefold() for token in ("join", "resolution", "candidate"))
    ]
    unresolved = {"unresolved", "ambiguous", "review_required", "multiple", "failed"}
    results: list[str] = []
    for name in join_columns:
        for value in _response_values(response, name):
            if str(value).casefold() in unresolved:
                results.append(f"{name}={value}")
    return sorted(set(results))


def _section_annotations(
    response: Any,
    query: Any,
    approved_view_name: str,
    source_revision_ids: set[str] | None = None,
) -> dict[str, JsonValue]:
    source_status, observation_status = _observed_status(response)
    evidence_ids = sorted(str(item.evidence_id) for item in response.evidence)
    observed_revisions = source_revision_ids or {
        str(item.source_revision_id) for item in response.evidence if item.source_revision_id
    }
    source_revision_values = sorted(observed_revisions)
    classification = {
        "source_fact": "source_fact",
        "metric": "computed_metric",
        "inference": "inference",
    }[query.claim_type]
    return {
        "claim_id": query.claim_id,
        "classification": classification,
        "approved_view_name": approved_view_name,
        "source_status": source_status,
        "observation_status": observation_status,
        "source_revision_ids": source_revision_values,
        "evidence_ids": evidence_ids,
        "unresolved_joins": _unresolved_joins(response),
        "source_errors": sorted(set(str(item) for item in response.warnings)),
        "analyst_note": "Sin nota analítica aportada; requiere revisión humana.",
        "legal_compliance_conclusion": "No emitida automáticamente; requiere revisión autorizada.",
        "investment_recommendation": "No emitida automáticamente.",
    }


class ReportInputBuilder:
    def __init__(
        self,
        registry: ReportTemplateRegistry,
        approved_queries: ApprovedQueryPort,
        *,
        clock: Any,
    ) -> None:
        self._registry = registry
        self._queries = approved_queries
        self._clock = clock

    def build(self, request: ReportRequest, context: ReadContext) -> ReportInput:
        if context.principal_id != request.requested_by or context.tenant_id != request.tenant_id:
            raise PolicyRejected(
                "Report request does not match the read context.", code="REPORT_CONTEXT_MISMATCH"
            )
        template = self._registry.get(request.template_code, request.template_version)
        if request.locale != template.definition.locale:
            raise PolicyRejected(
                "Report locale is not supported by this template.", code="REPORT_LOCALE_MISMATCH"
            )
        parameters = self._registry.validate_parameters(template, request.parameters)
        sections: list[dict[str, JsonValue]] = []
        claims: list[ReportClaim] = []
        caveats: list[str] = []
        source_revisions: set[str] = set()
        journey = report_journey_registry().get(request.template_code)
        for query in template.definition.queries:
            query_parameters: dict[str, JsonValue] = {}
            for query_name, report_name in query.parameter_bindings:
                if report_name not in parameters:
                    raise PolicyRejected(
                        "A report query binding is missing.", code="REPORT_QUERY_BINDING_MISSING"
                    )
                query_parameters[query_name] = parameters[report_name]
            response = self._queries.execute_by_id(
                query.approved_query_id, query_parameters, context
            )
            approved_view_name = APPROVED_QUERY_VIEWS.get(query.approved_query_id)
            if approved_view_name is None:
                raise PolicyRejected(
                    "Report query is not backed by an approved gold view.",
                    code="REPORT_QUERY_VIEW_UNAVAILABLE",
                )
            requested_revision = query_parameters.get("source_revision_id")
            result_revisions = _response_source_revisions(response)
            evidence_revisions = {
                str(item.source_revision_id)
                for item in response.evidence
                if item.source_revision_id
            }
            response_revisions = result_revisions | evidence_revisions
            if requested_revision is not None:
                if response_revisions and response_revisions != {str(requested_revision)}:
                    raise PolicyRejected(
                        "Query evidence does not match the pinned source revision.",
                        code="REPORT_QUERY_SOURCE_REVISION_MISMATCH",
                    )
                if not response_revisions and not response.row_count:
                    # An empty result is still a valid, auditable observation
                    # of the requested pinned revision. This is not used to
                    # fill missing lineage on a non-empty result.
                    response_revisions = {str(requested_revision)}
            evidence = sorted(response.evidence, key=lambda item: str(item.evidence_id))
            if len(response_revisions) == 1:
                revision_id = next(iter(response_revisions))
                evidence = [
                    item.model_copy(update={"source_revision_id": revision_id})
                    if item.source_revision_id is None
                    else item
                    for item in evidence
                ]
            source_revisions.update(response_revisions)
            section: dict[str, JsonValue] = {
                "section_key": query.section_key,
                "title": query.section_title,
                "approved_query_id": query.approved_query_id,
                "query_execution_id": str(response.query_execution_id),
                "query_hash": response.query_hash.hex_digest,
                "result_hash": response.result_hash.hex_digest,
                "columns": [item.model_dump(mode="json") for item in response.columns],
                "rows": response.rows,
                "row_count": response.row_count,
                "truncated": response.truncated,
            }
            section.update(
                _section_annotations(
                    response,
                    query,
                    approved_view_name,
                    response_revisions,
                )
            )
            sections.append(section)
            if response.truncated:
                caveats.append(f"{query.section_key}:RESULT_TRUNCATED")
            claims.append(
                ReportClaim(
                    claim_id=query.claim_id,
                    claim_type=query.claim_type,
                    text=(
                        f"{query.claim_label}: {response.row_count} registros verificables "
                        f"en la ejecución {response.query_execution_id}."
                    ),
                    evidence=evidence,
                    query_execution_id=response.query_execution_id,
                    verified=False,
                    verification_codes=["PENDING_EVIDENCE_VERIFICATION"],
                )
            )
        return ReportInput(
            report_id=request.report_id,
            template_code=request.template_code,
            template_version=request.template_version,
            template_hash=self._registry.hash_ref(template),
            generated_for={
                "tenant_id": request.tenant_id,
                "locale": request.locale,
                "parameters": parameters,
                "input_schema_version": template.definition.input_schema_version,
                "journey_code": journey.code if journey else "generic-decision-brief",
                "journey_label": journey.label if journey else "Informe de decisión",
                "coverage": [
                    {"label": label, "status": status, "note": note}
                    for label, status, note in (journey.coverage if journey else ())
                ],
                "approved_gold_views": list(journey.approved_gold_views) if journey else [],
            },
            claims=claims,
            sections=sections,
            caveats=sorted(set(caveats)),
            source_revision_ids=sorted(source_revisions),
            author=request.requested_by,
            reviewer=None,
            generated_at=_now(self._clock),
        )


class ClaimVerifier:
    MATERIAL_TYPES = frozenset({"source_fact", "metric", "inference"})
    SECTION_MATERIAL_TYPES = frozenset({"source_fact", "computed_metric", "inference"})
    TYPE_EVIDENCE: ClassVar[dict[str, frozenset[str]]] = {
        "source_fact": frozenset(
            {
                "source_revision",
                "source_manifest",
                "query_execution",
                "document_chunk",
                "review_decision",
            }
        ),
        "metric": frozenset({"metric_observation", "query_execution", "source_revision"}),
        "inference": frozenset(
            {
                "query_execution",
                "metric_observation",
                "source_revision",
                "document_chunk",
                "review_decision",
            }
        ),
        "limitation": frozenset(),
    }

    def __init__(self, resolver: EvidenceResolver) -> None:
        self._resolver = resolver

    def verify(self, report_input: ReportInput, context: ReadContext) -> ClaimVerificationResult:
        failures: list[ClaimVerificationFailure] = []
        verified: list[str] = []
        seen: set[str] = set()
        evidence_ledger: list[dict[str, JsonValue]] = []
        for section in report_input.sections:
            claim_id = str(section.get("claim_id", ""))
            classification = str(section.get("classification", ""))
            if not claim_id or classification not in self.SECTION_MATERIAL_TYPES:
                continue
            if not section.get("source_revision_ids"):
                failures.append(
                    ClaimVerificationFailure(
                        claim_id=claim_id,
                        code="SECTION_SOURCE_REVISION_MISSING",
                        safe_message="Factual report sections require pinned source revisions.",
                    )
                )
            if not section.get("evidence_ids"):
                failures.append(
                    ClaimVerificationFailure(
                        claim_id=claim_id,
                        code="SECTION_EVIDENCE_MISSING",
                        safe_message="Factual report sections require evidence identifiers.",
                    )
                )
            if str(section.get("approved_view_name", "")) not in set(APPROVED_QUERY_VIEWS.values()):
                failures.append(
                    ClaimVerificationFailure(
                        claim_id=claim_id,
                        code="SECTION_GOLD_VIEW_UNAPPROVED",
                        safe_message="Report sections must use a producer-approved gold view.",
                    )
                )
        for claim in report_input.claims:
            claim_id = claim.claim_id
            if not claim_id or claim_id in seen:
                failures.append(
                    ClaimVerificationFailure(
                        claim_id=claim_id or "<empty>",
                        code="CLAIM_ID_INVALID",
                        safe_message="Claim identifier is empty or duplicated.",
                    )
                )
                continue
            seen.add(claim_id)
            codes: list[str] = []
            evidence_ids: set[str] = set()
            if claim.claim_type in self.MATERIAL_TYPES and not claim.evidence:
                codes.append("MATERIAL_CLAIM_EVIDENCE_MISSING")
            allowed_types = self.TYPE_EVIDENCE[claim.claim_type]
            has_query_match = claim.query_execution_id is None
            for evidence in claim.evidence:
                identity = str(evidence.evidence_id)
                if identity in evidence_ids:
                    codes.append("CLAIM_EVIDENCE_DUPLICATE")
                    continue
                evidence_ids.add(identity)
                resolved = self._resolver.resolve(evidence, context)
                if not resolved:
                    codes.append("CLAIM_EVIDENCE_UNRESOLVED")
                if evidence.evidence_type not in allowed_types:
                    codes.append("CLAIM_EVIDENCE_TYPE_INVALID")
                if (
                    evidence.evidence_type == "query_execution"
                    and claim.query_execution_id is not None
                    and evidence.object_id == str(claim.query_execution_id)
                ):
                    has_query_match = True
                evidence_ledger.append(
                    {
                        "claim_id": claim_id,
                        "evidence_id": identity,
                        "evidence_type": evidence.evidence_type,
                        "object_id": evidence.object_id,
                        "source_revision_id": evidence.source_revision_id,
                        "resolved": resolved,
                    }
                )
            if not has_query_match:
                codes.append("CLAIM_QUERY_EVIDENCE_MISMATCH")
            if not claim.text.strip():
                codes.append("CLAIM_TEXT_EMPTY")
            if codes:
                for code in sorted(set(codes)):
                    failures.append(
                        ClaimVerificationFailure(
                            claim_id=claim_id,
                            code=code,
                            safe_message="Claim did not satisfy the evidence policy.",
                        )
                    )
            else:
                verified.append(claim_id)
        evidence_hash = HashRef(
            hex_digest=canonical_json_hash(
                {
                    "report_id": report_input.report_id,
                    "evidence": sorted(
                        evidence_ledger,
                        key=lambda item: (str(item["claim_id"]), str(item["evidence_id"])),
                    ),
                    "failures": [item.model_dump(mode="json") for item in failures],
                }
            )
        )
        return ClaimVerificationResult(
            report_id=report_input.report_id,
            passed=not failures,
            verified_claim_ids=sorted(verified),
            failures=failures,
            evidence_hash=evidence_hash,
        )


class ReportArtifactService:
    def __init__(
        self,
        object_store: ObjectStore,
        verifier: ClaimVerifier,
        *,
        clock: Any,
        workspace: Path,
        publication=None,
    ) -> None:
        self.publication = publication
        self._store = object_store
        self._verifier = verifier
        self._clock = clock
        self._workspace = Path(workspace)

    def _put(self, report_id: str, kind: str, content: bytes, content_type: str) -> ReportArtifact:
        digest = hashlib.sha256(content).hexdigest()
        key = report_artifact_key(report_id, kind, digest)
        self._workspace.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=f".{report_id}-{kind}-", dir=self._workspace, delete=False
        ) as writer:
            path = Path(writer.name)
            writer.write(content)
            writer.flush()
        try:
            ref = self._store.put_file(
                path,
                key,
                ObjectMetadata(
                    content_type=content_type,
                    cache_control="private, immutable",
                    custom={"sha256": digest, "report_id": report_id, "kind": kind},
                ),
            )
        finally:
            path.unlink(missing_ok=True)
        if ref.sha256.hex_digest != digest or ref.size_bytes != len(content):
            raise IntegrityFailure(
                "Report artifact store receipt is invalid.", code="REPORT_ARTIFACT_RECEIPT_INVALID"
            )
        with self._store.open_reader(ref) as reader:
            readback = hashlib.sha256()
            size = 0
            while chunk := reader.read(1024 * 1024):
                readback.update(chunk)
                size += len(chunk)
        if readback.hexdigest() != digest or size != len(content):
            raise IntegrityFailure(
                "Report artifact readback failed.", code="REPORT_ARTIFACT_READBACK_FAILED"
            )
        return ReportArtifact(kind=kind, object=ref, artifact_hash=HashRef(hex_digest=digest))

    def finalize(self, request, report_input, html, pdf, context):
        boundary = self.publication.publish(request, context) if self.publication else nullcontext()
        with boundary:
            return self._finalize(request, report_input, html, pdf, context)

    def _finalize(
        self,
        request: ReportRequest,
        report_input: ReportInput,
        html: RenderedHtml,
        pdf: RenderedPdf,
        context: RunContext,
    ) -> ReportResult:
        if context.dry_run:
            raise PolicyRejected(
                "Dry runs cannot finalize report artifacts.",
                code="REPORT_DRY_RUN_FINALIZE_FORBIDDEN",
            )
        if (
            report_input.report_id != request.report_id
            or request.requested_by != context.requested_by
            or hashlib.sha256(html.content).hexdigest() != html.sha256
            or hashlib.sha256(pdf.content).hexdigest() != pdf.sha256
        ):
            raise IntegrityFailure(
                "Report finalization inputs do not match.", code="REPORT_FINALIZATION_MISMATCH"
            )
        read_context = ReadContext(
            trace_id=context.trace_id,
            principal_id=request.requested_by,
            tenant_id=request.tenant_id,
            purpose_code="report_generation",
            as_of=report_input.generated_at,
        )
        verification = self._verifier.verify(report_input, read_context)
        material_claims = {
            item.claim_id
            for item in report_input.claims
            if item.claim_type in ClaimVerifier.MATERIAL_TYPES
        }
        if not verification.passed or not material_claims.issubset(
            set(verification.verified_claim_ids)
        ):
            raise PolicyRejected(
                "Report contains an unsupported material claim.",
                code="REPORT_MATERIAL_CLAIM_UNSUPPORTED",
            )
        input_bytes = canonical_json_dumps(report_input).encode("utf-8")
        evidence_payload = {
            "contract_version": "1.0",
            "report_id": report_input.report_id,
            "verification": verification.model_dump(mode="json"),
            "claims": [
                {
                    "claim_id": claim.claim_id,
                    "claim_type": claim.claim_type,
                    "query_execution_id": claim.query_execution_id,
                    "evidence": [item.model_dump(mode="json") for item in claim.evidence],
                }
                for claim in report_input.claims
            ],
        }
        evidence_bytes = canonical_json_dumps(evidence_payload).encode("utf-8")
        artifacts = [
            self._put(str(request.report_id), "input_json", input_bytes, "application/json"),
            self._put(str(request.report_id), "evidence_json", evidence_bytes, "application/json"),
            self._put(str(request.report_id), "html", html.content, "text/html; charset=utf-8"),
            self._put(str(request.report_id), "pdf", pdf.content, "application/pdf"),
        ]
        return ReportResult(
            report_id=request.report_id,
            status="ready_for_review",
            input_hash=HashRef(hex_digest=hashlib.sha256(input_bytes).hexdigest()),
            artifacts=artifacts,
            warnings=list(report_input.caveats),
            completed_at=_now(self._clock),
        )

    def draft_result(self, result: ReportResult) -> ReportDraftResult:
        inputs = [item for item in result.artifacts if item.kind == "input_json"]
        if len(inputs) != 1:
            raise IntegrityFailure(
                "Report input artifact is missing.", code="REPORT_INPUT_ARTIFACT_INVALID"
            )
        with self._store.open_reader(inputs[0].object) as reader:
            content = reader.read(2_000_001)
        if len(content) > 2_000_000 or hashlib.sha256(content).hexdigest() != (
            inputs[0].artifact_hash.hex_digest
        ):
            raise IntegrityFailure(
                "Report input artifact failed verification.",
                code="REPORT_INPUT_ARTIFACT_INVALID",
            )
        try:
            report_input = ReportInput.model_validate_json(content)
        except Exception:
            raise IntegrityFailure(
                "Report input artifact is not valid.", code="REPORT_INPUT_ARTIFACT_INVALID"
            ) from None
        evidence_by_id = {
            str(item.evidence_id): item for claim in report_input.claims for item in claim.evidence
        }
        return ReportDraftResult(
            report_id=result.report_id,
            status=result.status,
            claim_count=len(report_input.claims),
            unverified_material_claim_count=sum(
                1
                for claim in report_input.claims
                if claim.claim_type in ClaimVerifier.MATERIAL_TYPES and not claim.verified
            ),
            evidence=[evidence_by_id[key] for key in sorted(evidence_by_id)],
            warnings=result.warnings,
        )


class ReportExecutionService:
    """Execute one already-created report request without mutating P05.

    P21 owns the request lifecycle callbacks. P18 owns this typed,
    evidence-gated build/render/finalize sequence so a worker cannot skip
    query verification or persist a report assembled from in-memory claims.
    """

    def __init__(
        self,
        *,
        registry: ReportTemplateRegistry,
        input_builder: ReportInputBuilder,
        verifier: ClaimVerifier,
        html_renderer: JinjaReportRenderer,
        pdf_renderer: PdfRenderer,
        artifacts: ReportArtifactService,
        workspace: Path,
    ) -> None:
        self._registry = registry
        self._builder = input_builder
        self._verifier = verifier
        self._html = html_renderer
        self._pdf = pdf_renderer
        self._artifacts = artifacts
        self._workspace = Path(workspace)

    @property
    def artifacts(self) -> ReportArtifactService:
        """Expose the same P18 finalizer for the P21 asset adapter."""

        return self._artifacts

    def execute(
        self,
        request: ReportRequest,
        context: ReadContext,
        run_context: RunContext,
    ) -> ReportResult:
        report_input = self._builder.build(request, context)
        verification = self._verifier.verify(report_input, context)
        verified_ids = set(verification.verified_claim_ids)
        failures_by_claim: dict[str, list[str]] = {}
        for failure in verification.failures:
            failures_by_claim.setdefault(failure.claim_id, []).append(failure.code)
        report_input = report_input.model_copy(
            update={
                "claims": [
                    claim.model_copy(
                        update={
                            "verified": claim.claim_id in verified_ids,
                            "verification_codes": (
                                ["VERIFIED"]
                                if claim.claim_id in verified_ids
                                else sorted(set(failures_by_claim.get(claim.claim_id, [])))
                            ),
                        }
                    )
                    for claim in report_input.claims
                ]
            }
        )
        if not verification.passed:
            raise PolicyRejected(
                "Report evidence did not satisfy the material-claim policy.",
                code="REPORT_MATERIAL_CLAIM_UNSUPPORTED",
            )
        template = self._registry.get(request.template_code, request.template_version)
        html = self._html.render(report_input, template)
        pdf = self._pdf.render(
            html,
            self._workspace / canonical_json_hash(str(request.report_id)),
        )
        return self._artifacts.finalize(request, report_input, html, pdf, run_context)


class P05ReportStateGateway:
    """The only P18 adapter allowed to mutate report state, through P05 sessions."""

    def __init__(self, state: Any, *, callback_principal: str = "report-callback") -> None:
        self._state = state
        self._callback_principal = callback_principal

    @staticmethod
    def _create_context(request: ReportRequest, context: ReadContext) -> MutationContext:
        if context.principal_id is None or context.tenant_id is None:
            raise PolicyRejected(
                "Authenticated tenant context is required.", code="REPORT_CONTEXT_REQUIRED"
            )
        return MutationContext(
            trace_id=context.trace_id,
            principal_id=context.principal_id,
            tenant_id=context.tenant_id,
            purpose_code=context.purpose_code or "report_generation",
            idempotency_key=request.idempotency_key,
        )

    def _callback_context(
        self, report_id: str, action: str, dagster_run_id: str, context: ReadContext
    ) -> MutationContext:
        key_hash = canonical_json_hash([report_id, dagster_run_id])[:32]
        return MutationContext(
            trace_id=context.trace_id,
            principal_id=self._callback_principal,
            tenant_id=context.tenant_id,
            purpose_code="report_generation",
            idempotency_key=f"report-{action}-{key_hash}",
        )

    def create(self, request: ReportRequest, context: ReadContext) -> ReportRequestState:
        mutation = self._create_context(request, context)
        with self._state.write(mutation) as session:
            return session.reports.create(request, mutation)

    def get(self, report_id: str, context: ReadContext) -> ReportRequestState:
        with self._state.read(context) as session:
            return session.reports.get(report_id, context)

    def mark_running(
        self, report_id: str, dagster_run_id: str, context: ReadContext
    ) -> ReportRequestState:
        mutation = self._callback_context(report_id, "running", dagster_run_id, context)
        with self._state.write(mutation) as session:
            return session.reports.mark_running(report_id, dagster_run_id, mutation)

    def complete(
        self, result: ReportResult, dagster_run_id: str, context: ReadContext
    ) -> ReportRequestState:
        mutation = self._callback_context(
            str(result.report_id), "complete", dagster_run_id, context
        )
        with self._state.write(mutation) as session:
            return session.reports.complete(result, mutation)

    def fail(
        self, report_id: str, safe_code: str, dagster_run_id: str, context: ReadContext
    ) -> ReportRequestState:
        mutation = self._callback_context(report_id, "fail", dagster_run_id, context)
        with self._state.write(mutation) as session:
            return session.reports.fail(report_id, safe_code, mutation)


class ReportReadService:
    def __init__(self, state: ReportStatePort, object_store: ObjectStore) -> None:
        self._state = state
        self._store = object_store

    def get(self, report_id: str, context: ReadContext) -> ReportRequestState:
        return self._state.get(report_id, context)

    def get_artifact(self, report_id: str, kind: str, context: ReadContext) -> ReportArtifact:
        state = self.get(report_id, context)
        if state.result is None:
            raise PolicyRejected(
                "Report artifacts are not ready.", code="REPORT_ARTIFACT_NOT_READY"
            )
        matches = [item for item in state.result.artifacts if item.kind == kind]
        if len(matches) != 1:
            raise PolicyRejected(
                "Report artifact is unavailable.", code="REPORT_ARTIFACT_UNAVAILABLE"
            )
        return matches[0]

    def open_artifact(self, report_id: str, kind: str, context: ReadContext) -> BinaryIO:
        return self._store.open_reader(self.get_artifact(report_id, kind, context).object)


class ReportDraftService:
    def __init__(
        self,
        *,
        registry: ReportTemplateRegistry,
        input_builder: ReportInputBuilder,
        verifier: ClaimVerifier,
        html_renderer: JinjaReportRenderer,
        pdf_renderer: PdfRenderer,
        artifacts: ReportArtifactService,
        state: ReportStatePort,
        workspace: Path,
        id_factory: Any = None,
    ) -> None:
        self._registry = registry
        self._builder = input_builder
        self._verifier = verifier
        self._html = html_renderer
        self._pdf = pdf_renderer
        self._artifacts = artifacts
        self._state = state
        self._workspace = Path(workspace)
        self._id_factory = id_factory

    def prepare(self, request: ReportDraftRequest, context: ReadContext) -> ReportDraftResult:
        if context.principal_id is None or context.tenant_id is None:
            raise PolicyRejected(
                "Authenticated tenant context is required.", code="REPORT_CONTEXT_REQUIRED"
            )
        report_id = _safe_identifier(
            self._id_factory,
            {
                "tenant_id": context.tenant_id,
                "principal_id": context.principal_id,
                "template_code": request.template_code,
                "template_version": request.template_version,
                "locale": request.locale,
                "parameters": request.parameters,
                "idempotency_key_hash": canonical_json_hash(request.idempotency_key),
            },
        )
        full_request = ReportRequest(
            report_id=report_id,
            template_code=request.template_code,
            template_version=request.template_version,
            tenant_id=context.tenant_id,
            requested_by=context.principal_id,
            locale=request.locale,
            parameters=request.parameters,
            idempotency_key=request.idempotency_key,
        )
        state = self._state.create(full_request, context)
        if state.result is not None:
            return self._artifacts.draft_result(state.result)
        dagster_run_id = f"report-local-{canonical_json_hash(report_id)[:32]}"
        if state.status == "pending":
            self._state.mark_running(report_id, dagster_run_id, context)
        try:
            report_input = self._builder.build(full_request, context)
            verification = self._verifier.verify(report_input, context)
            verified_ids = set(verification.verified_claim_ids)
            failures_by_claim: dict[str, list[str]] = {}
            for failure in verification.failures:
                failures_by_claim.setdefault(failure.claim_id, []).append(failure.code)
            report_input = report_input.model_copy(
                update={
                    "claims": [
                        claim.model_copy(
                            update={
                                "verified": claim.claim_id in verified_ids,
                                "verification_codes": (
                                    ["VERIFIED"]
                                    if claim.claim_id in verified_ids
                                    else sorted(set(failures_by_claim.get(claim.claim_id, [])))
                                ),
                            }
                        )
                        for claim in report_input.claims
                    ]
                }
            )
            if not verification.passed:
                self._state.fail(
                    report_id, "REPORT_MATERIAL_CLAIM_UNSUPPORTED", dagster_run_id, context
                )
                return ReportDraftResult(
                    report_id=report_id,
                    status="failed",
                    claim_count=len(report_input.claims),
                    unverified_material_claim_count=sum(
                        1
                        for claim in report_input.claims
                        if claim.claim_type in ClaimVerifier.MATERIAL_TYPES and not claim.verified
                    ),
                    evidence=[
                        evidence for claim in report_input.claims for evidence in claim.evidence
                    ],
                    warnings=["REPORT_MATERIAL_CLAIM_UNSUPPORTED"],
                )
            template = self._registry.get(request.template_code, request.template_version)
            html = self._html.render(report_input, template)
            pdf = self._pdf.render(html, self._workspace / report_id)
            run_context = RunContext(
                trace_id=context.trace_id,
                pipeline_run_id=dagster_run_id,
                package_id="P18",
                idempotency_key=f"finalize-{canonical_json_hash(report_id)[:32]}",
                requested_by=context.principal_id,
            )
            result = self._artifacts.finalize(full_request, report_input, html, pdf, run_context)
            self._state.complete(result, dagster_run_id, context)
            return self._artifacts.draft_result(result)
        except ContractViolation as error:
            code = error.to_error_detail().code
            current = self._state.get(report_id, context)
            if current.status not in {"failed", "ready_for_review", "released"}:
                self._state.fail(report_id, code, dagster_run_id, context)
            raise


__all__ = [
    "ClaimVerifier",
    "P05ReportStateGateway",
    "ReportArtifactService",
    "ReportDraftService",
    "ReportExecutionService",
    "ReportInputBuilder",
    "ReportReadService",
]
