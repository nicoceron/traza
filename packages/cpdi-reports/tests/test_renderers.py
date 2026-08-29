from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import executable_report_registry, query_evidence, read_context

from cpdi_contracts import ContractViolation, HashRef
from cpdi_reports import (
    DECISION_BRIEF_V1,
    ClaimVerifier,
    InMemoryEvidenceResolver,
    JinjaReportRenderer,
    PdfRenderer,
    ReportTemplateDefinition,
    ReportTemplateRegistry,
)


def code(error: ContractViolation) -> str:
    return error.to_error_detail().code


def verified(report_input):
    result = ClaimVerifier(InMemoryEvidenceResolver([query_evidence()])).verify(
        report_input, read_context()
    )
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


def local_definition(tmp_path: Path, source: str) -> ReportTemplateDefinition:
    template = tmp_path / "template.html"
    stylesheet = tmp_path / "style.css"
    template.write_text(source, encoding="utf-8")
    stylesheet.write_text("body { color: black; }", encoding="utf-8")
    return replace(
        DECISION_BRIEF_V1,
        template_code="test-template",
        template_path=template,
        template_sha256=hashlib.sha256(template.read_bytes()).hexdigest(),
        stylesheet_path=stylesheet,
        stylesheet_sha256=hashlib.sha256(stylesheet.read_bytes()).hexdigest(),
    )


def test_html_renderer_is_deterministic_and_escapes_values(built_input) -> None:
    report = verified(built_input)
    malicious = report.model_copy(
        update={
            "claims": [report.claims[0].model_copy(update={"text": "<script>alert(1)</script>"})]
        }
    )
    renderer = JinjaReportRenderer()
    template = executable_report_registry().get("decision-brief", 1)
    first = renderer.render(malicious, template)
    second = renderer.render(malicious, template)
    assert first == second
    assert b"&lt;script&gt;alert(1)&lt;/script&gt;" in first.content
    assert b"<script>alert(1)</script>" not in first.content


@pytest.mark.parametrize(
    "source",
    [
        "<!doctype html><style>/*__CPDI_PINNED_STYLESHEET__*/</style><img src='file:///etc/passwd'>",
        "<!doctype html><style>/*__CPDI_PINNED_STYLESHEET__*/</style>{{ range(10) }}",
        "<!doctype html><style>/*__CPDI_PINNED_STYLESHEET__*/</style>{% include 'secret' %}",
        "<!doctype html><style>/*__CPDI_PINNED_STYLESHEET__*/</style><script>x</script>",
    ],
)
def test_malicious_templates_are_rejected(tmp_path: Path, built_input, source: str) -> None:
    definition = local_definition(tmp_path, source)
    template = ReportTemplateRegistry([definition]).get("test-template", 1)
    report = built_input.model_copy(
        update={
            "template_code": "test-template",
            "template_hash": HashRef(hex_digest=template.composite_hash),
        }
    )
    with pytest.raises(ContractViolation):
        JinjaReportRenderer().render(report, template)


def test_strict_undefined_fails_closed(tmp_path: Path, built_input) -> None:
    definition = local_definition(
        tmp_path,
        "<!doctype html><style>/*__CPDI_PINNED_STYLESHEET__*/</style>{{ missing }}",
    )
    template = ReportTemplateRegistry([definition]).get("test-template", 1)
    report = built_input.model_copy(
        update={
            "template_code": "test-template",
            "template_hash": HashRef(hex_digest=template.composite_hash),
        }
    )
    with pytest.raises(ContractViolation) as caught:
        JinjaReportRenderer().render(report, template)
    assert code(caught.value) == "REPORT_TEMPLATE_RENDER_FAILED"


def test_pdf_renderer_produces_valid_deterministic_pdf(tmp_path: Path, built_input) -> None:
    html = JinjaReportRenderer().render(
        verified(built_input), executable_report_registry().get("decision-brief", 1)
    )
    renderer = PdfRenderer(timeout_seconds=30)
    first = renderer.render(html, tmp_path / "first")
    second = renderer.render(html, tmp_path / "second")
    assert first.content.startswith(b"%PDF-")
    assert first.page_count >= 1
    assert first.sha256 == hashlib.sha256(first.content).hexdigest()
    assert first.sha256 == second.sha256


def test_pdf_renderer_timeout_is_bounded(tmp_path: Path, built_input) -> None:
    html = JinjaReportRenderer().render(
        verified(built_input), executable_report_registry().get("decision-brief", 1)
    )
    with pytest.raises(ContractViolation) as caught:
        PdfRenderer(timeout_seconds=0.0001).render(html, tmp_path / "timeout")
    assert code(caught.value) == "REPORT_PDF_TIMEOUT"
