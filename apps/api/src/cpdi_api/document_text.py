"""Bounded text-layer extraction for scanner-clean PDFs.

Parsing untrusted PDFs runs in a separate, isolated Python process with CPU and
memory limits and a wall-clock timeout, so a hostile file cannot stall or exhaust
the API. Extracted text is returned as data for human review only; it is never
interpreted, rendered as markup or passed to an agent tool.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from pydantic import ValidationError

from cpdi_api import pdf_text_child
from cpdi_api.pdf_text_child import normalize_text
from cpdi_contracts.documents import MAX_PAGE_CHARS, MAX_PAGES, ExtractionOutcome

MAX_OUTPUT_BYTES = 24 * 1024 * 1024
_CHILD = Path(pdf_text_child.__file__).resolve()


def extract_pages(path: Path) -> dict:
    """In-process extraction with the contract's limits (the child runs the same code)."""
    return pdf_text_child.extract_pages(path, MAX_PAGES, MAX_PAGE_CHARS)


class PdfTextExtractor:
    def __init__(self, *, timeout_seconds: float = 90.0, python: str | None = None) -> None:
        self._timeout = timeout_seconds
        self._python = python or sys.executable

    def extract(self, path: Path) -> ExtractionOutcome:
        try:
            completed = subprocess.run(  # noqa: S603 - fixed interpreter and module, no shell
                # By path, not ``-m``: the package import alone exceeds the child's cap.
                [self._python, "-I", str(_CHILD), str(path), str(MAX_PAGES), str(MAX_PAGE_CHARS)],
                capture_output=True,
                timeout=self._timeout,
                check=False,
                env={"PATH": os.environ.get("PATH", ""), "LC_ALL": "C.UTF-8"},
            )
        except subprocess.TimeoutExpired:
            return ExtractionOutcome(status="failed", reason_code="EXTRACTION_TIMEOUT")
        except OSError:
            return ExtractionOutcome(status="failed", reason_code="EXTRACTION_PROCESS_FAILED")
        if completed.returncode != 0:
            return ExtractionOutcome(status="failed", reason_code="EXTRACTION_PROCESS_FAILED")
        if len(completed.stdout) > MAX_OUTPUT_BYTES:
            return ExtractionOutcome(status="failed", reason_code="EXTRACTION_OUTPUT_LIMIT")
        try:
            return ExtractionOutcome.model_validate(json.loads(completed.stdout))
        except (ValueError, ValidationError):
            return ExtractionOutcome(status="failed", reason_code="EXTRACTION_OUTPUT_INVALID")


__all__ = ["PdfTextExtractor", "extract_pages", "normalize_text"]
