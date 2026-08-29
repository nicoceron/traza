from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from conftest import (
    FixedClock,
    FixtureQueryService,
    executable_report_registry,
    full_request,
    query_evidence,
    read_context,
)

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import (
    ContractViolation,
    ReadContext,
    ReportDraftRequest,
    RunContext,
)
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_reports import (
    ClaimVerifier,
    InMemoryEvidenceResolver,
    JinjaReportRenderer,
    P05ReportStateGateway,
    PdfRenderer,
    RenderedHtml,
    ReportArtifactService,
    ReportDraftService,
    ReportInputBuilder,
    ReportReadService,
)


class SequentialIds:
    def __init__(self) -> None:
        self.value = 0

    def new_uuid(self) -> str:
        self.value += 1
        return f"{self.value:08d}"


def code(error: ContractViolation) -> str:
    return error.to_error_detail().code


def verified(report_input):
    verifier = ClaimVerifier(InMemoryEvidenceResolver([query_evidence()]))
    result = verifier.verify(report_input, read_context())
    ids = set(result.verified_claim_ids)
    return report_input.model_copy(
        update={
            "claims": [
                claim.model_copy(
                    update={
                        "verified": claim.claim_id in ids,
                        "verification_codes": ["VERIFIED"],
                    }
                )
                for claim in report_input.claims
            ]
        }
    )


def run_context(*, dry_run: bool = False) -> RunContext:
    return RunContext(
        trace_id="trace-report",
        pipeline_run_id="pipeline-report-001",
        package_id="P18",
        idempotency_key="finalize-report-001",
        requested_by="analyst-a",
        dry_run=dry_run,
    )


def make_app_state(tmp_path: Path) -> SQLiteApplicationState:
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    state = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        clock=FixedClock(),
        id_factory=SequentialIds(),
        pepper_file=pepper,
    )
    state.initialize()
    state.bootstrap_tenant("tenant-a", "analyst-a")
    state.bootstrap_tenant("tenant-b", "analyst-b")
    state.register_internal_service("report-callback")
    return state


def test_artifacts_are_four_content_addressed_objects_with_readback(
    tmp_path: Path, built_input
) -> None:
    report_input = verified(built_input)
    template = executable_report_registry().get("decision-brief", 1)
    html = JinjaReportRenderer().render(report_input, template)
    pdf = PdfRenderer(timeout_seconds=30).render(html, tmp_path / "pdf")
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    verifier = ClaimVerifier(InMemoryEvidenceResolver([query_evidence()]))
    service = ReportArtifactService(
        store, verifier, clock=FixedClock(), workspace=tmp_path / "artifacts"
    )
    first = service.finalize(full_request(), report_input, html, pdf, run_context())
    second = service.finalize(full_request(), report_input, html, pdf, run_context())
    assert first == second
    assert [item.kind for item in first.artifacts] == [
        "input_json",
        "evidence_json",
        "html",
        "pdf",
    ]
    assert len({item.object.key.root for item in first.artifacts}) == 4
    for artifact in first.artifacts:
        with store.open_reader(artifact.object) as reader:
            content = reader.read()
        assert hashlib.sha256(content).hexdigest() == artifact.artifact_hash.hex_digest
        assert artifact.object.key.root.endswith(artifact.artifact_hash.hex_digest)
    summary = service.draft_result(first)
    assert summary.claim_count == 1
    assert summary.unverified_material_claim_count == 0
    assert summary.evidence == [query_evidence()]


def test_finalizer_blocks_unsupported_claims_mismatch_and_dry_run(
    tmp_path: Path, built_input
) -> None:
    template = executable_report_registry().get("decision-brief", 1)
    html = JinjaReportRenderer().render(built_input, template)
    pdf = PdfRenderer(timeout_seconds=30).render(html, tmp_path / "pdf")
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    service = ReportArtifactService(
        store,
        ClaimVerifier(InMemoryEvidenceResolver([])),
        clock=FixedClock(),
        workspace=tmp_path / "artifacts",
    )
    with pytest.raises(ContractViolation) as unsupported:
        service.finalize(full_request(), built_input, html, pdf, run_context())
    assert code(unsupported.value) == "REPORT_MATERIAL_CLAIM_UNSUPPORTED"

    valid_service = ReportArtifactService(
        store,
        ClaimVerifier(InMemoryEvidenceResolver([query_evidence()])),
        clock=FixedClock(),
        workspace=tmp_path / "artifacts",
    )
    bad_html = RenderedHtml(content=html.content + b"x", sha256=html.sha256)
    with pytest.raises(ContractViolation) as mismatch:
        valid_service.finalize(full_request(), verified(built_input), bad_html, pdf, run_context())
    assert code(mismatch.value) == "REPORT_FINALIZATION_MISMATCH"
    with pytest.raises(ContractViolation) as dry:
        valid_service.finalize(
            full_request(), verified(built_input), html, pdf, run_context(dry_run=True)
        )
    assert code(dry.value) == "REPORT_DRY_RUN_FINALIZE_FORBIDDEN"


def test_p05_gateway_and_full_draft_flow_are_idempotent(tmp_path: Path) -> None:
    app_state = make_app_state(tmp_path)
    gateway = P05ReportStateGateway(app_state)
    query = FixtureQueryService()
    resolver = InMemoryEvidenceResolver([query_evidence()])
    verifier = ClaimVerifier(resolver)
    registry = executable_report_registry()
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    artifacts = ReportArtifactService(
        store, verifier, clock=FixedClock(), workspace=tmp_path / "artifact-work"
    )
    service = ReportDraftService(
        registry=registry,
        input_builder=ReportInputBuilder(registry, query, clock=FixedClock()),
        verifier=verifier,
        html_renderer=JinjaReportRenderer(),
        pdf_renderer=PdfRenderer(timeout_seconds=30),
        artifacts=artifacts,
        state=gateway,
        workspace=tmp_path / "pdf-work",
    )
    request = ReportDraftRequest(
        template_code="decision-brief",
        template_version=1,
        locale="es-CO",
        parameters={"department_code": "11"},
        idempotency_key="draft-idempotency-001",
    )
    first = service.prepare(request, read_context())
    replay = service.prepare(request, read_context())
    assert first == replay
    assert first.status == "ready_for_review"
    assert first.claim_count == 1
    assert first.unverified_material_claim_count == 0
    assert len(query.calls) == 1

    read_service = ReportReadService(gateway, store)
    state = read_service.get(str(first.report_id), read_context())
    assert state.status == "ready_for_review"
    with read_service.open_artifact(str(first.report_id), "pdf", read_context()) as reader:
        assert reader.read(5) == b"%PDF-"
    wrong_tenant = ReadContext(
        trace_id="trace-other",
        principal_id="analyst-b",
        tenant_id="tenant-b",
        purpose_code="decision_support",
    )
    with pytest.raises(ContractViolation):
        read_service.get(str(first.report_id), wrong_tenant)


def test_missing_evidence_fails_state_without_rendering(tmp_path: Path) -> None:
    app_state = make_app_state(tmp_path)
    gateway = P05ReportStateGateway(app_state)
    query = FixtureQueryService(evidence=[])
    verifier = ClaimVerifier(InMemoryEvidenceResolver([]))
    registry = executable_report_registry()
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    artifacts = ReportArtifactService(
        store, verifier, clock=FixedClock(), workspace=tmp_path / "artifact-work"
    )
    service = ReportDraftService(
        registry=registry,
        input_builder=ReportInputBuilder(registry, query, clock=FixedClock()),
        verifier=verifier,
        html_renderer=JinjaReportRenderer(),
        pdf_renderer=PdfRenderer(timeout_seconds=30),
        artifacts=artifacts,
        state=gateway,
        workspace=tmp_path / "pdf-work",
    )
    result = service.prepare(
        ReportDraftRequest(
            template_code="decision-brief",
            template_version=1,
            parameters={"department_code": "11"},
            idempotency_key="missing-evidence-001",
        ),
        read_context(),
    )
    assert result.status == "failed"
    assert result.unverified_material_claim_count == 1
    state = gateway.get(str(result.report_id), read_context())
    assert state.status == "failed"
    assert state.safe_error_code == "REPORT_MATERIAL_CLAIM_UNSUPPORTED"
    assert list(store.list_prefix("reports/", limit=100)) == []


def test_correction_uses_new_report_id_and_preserves_prior_objects(tmp_path: Path) -> None:
    app_state = make_app_state(tmp_path)
    gateway = P05ReportStateGateway(app_state)
    query = FixtureQueryService()
    verifier = ClaimVerifier(InMemoryEvidenceResolver([query_evidence()]))
    registry = executable_report_registry()
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    artifacts = ReportArtifactService(
        store, verifier, clock=FixedClock(), workspace=tmp_path / "artifact-work"
    )
    ids = SequentialIds()
    service = ReportDraftService(
        registry=registry,
        input_builder=ReportInputBuilder(registry, query, clock=FixedClock()),
        verifier=verifier,
        html_renderer=JinjaReportRenderer(),
        pdf_renderer=PdfRenderer(timeout_seconds=30),
        artifacts=artifacts,
        state=gateway,
        workspace=tmp_path / "pdf-work",
        id_factory=ids,
    )
    first = service.prepare(
        ReportDraftRequest(
            template_code="decision-brief",
            template_version=1,
            parameters={"department_code": "11"},
            idempotency_key="correction-original-001",
        ),
        read_context(),
    )
    first_keys = {item.key.root for item in store.list_prefix("reports/", limit=100)}
    second = service.prepare(
        ReportDraftRequest(
            template_code="decision-brief",
            template_version=1,
            parameters={"department_code": "05"},
            idempotency_key="correction-revised-002",
        ),
        read_context(),
    )
    all_keys = {item.key.root for item in store.list_prefix("reports/", limit=100)}
    assert first.report_id != second.report_id
    assert first_keys.issubset(all_keys)
    assert len(first_keys) == 4
    assert len(all_keys) == 8
