from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from cpdi_contracts import ContractViolation
from cpdi_reports import PdfRenderer, RenderedHtml


def _html(content: bytes) -> RenderedHtml:
    return RenderedHtml(content=content, sha256=hashlib.sha256(content).hexdigest())


def test_pdf_renderer_removes_output_scratch_after_success(tmp_path: Path) -> None:
    workspace = tmp_path / "pdf"

    rendered = PdfRenderer(timeout_seconds=30).render(
        _html(b"<!doctype html><html><body><p>ready</p></body></html>"),
        workspace,
    )

    assert rendered.content.startswith(b"%PDF-")
    assert list(workspace.iterdir()) == []


def test_pdf_renderer_removes_output_scratch_after_worker_failure(tmp_path: Path) -> None:
    workspace = tmp_path / "failed-pdf"

    with pytest.raises(ContractViolation) as caught:
        PdfRenderer(timeout_seconds=30).render(_html(b"\xff"), workspace)

    assert caught.value.to_error_detail().code == "REPORT_PDF_RENDER_FAILED"
    assert list(workspace.iterdir()) == []
