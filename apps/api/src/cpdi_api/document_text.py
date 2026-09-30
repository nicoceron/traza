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
import unicodedata
from pathlib import Path

from pydantic import ValidationError

from cpdi_contracts.documents import MAX_PAGE_CHARS, MAX_PAGES, ExtractionOutcome

MAX_OUTPUT_BYTES = 24 * 1024 * 1024
_ALLOWED_CONTROLS = {"\n", "\t"}


def normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    return "".join(
        ch for ch in text if ch in _ALLOWED_CONTROLS or unicodedata.category(ch) not in {"Cc", "Cs"}
    )


def extract_pages(path: Path) -> dict:
    """Child-process body: return a JSON-ready ExtractionOutcome payload."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            return {"status": "failed", "reason_code": "PDF_ENCRYPTED"}
        count = len(reader.pages)
        if count < 1:
            return {"status": "failed", "reason_code": "PDF_WITHOUT_PAGES"}
        if count > MAX_PAGES:
            return {"status": "failed", "reason_code": "PDF_PAGE_LIMIT"}
        pages = []
        for number, page in enumerate(reader.pages, start=1):
            text = normalize_text(page.extract_text() or "")
            truncated = len(text) > MAX_PAGE_CHARS
            if not text.strip():
                text = ""
            pages.append(
                {"page_number": number, "text": text[:MAX_PAGE_CHARS], "truncated": truncated}
            )
    except (PdfReadError, ValueError, KeyError, TypeError, IndexError, RecursionError):
        return {"status": "failed", "reason_code": "PDF_UNREADABLE"}
    status = "completed" if any(page["text"] for page in pages) else "no_text_layer"
    return {"status": status, "page_count": count, "pages": pages}


def _limit_child() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
        resource.setrlimit(resource.RLIMIT_AS, (1024 * 1024 * 1024, 1024 * 1024 * 1024))
    except (ImportError, ValueError, OSError):
        # Some platforms (for example macOS) reject address-space limits; the
        # parent's wall-clock timeout and output bound still apply.
        pass


class PdfTextExtractor:
    def __init__(self, *, timeout_seconds: float = 90.0, python: str | None = None) -> None:
        self._timeout = timeout_seconds
        self._python = python or sys.executable

    def extract(self, path: Path) -> ExtractionOutcome:
        try:
            completed = subprocess.run(  # noqa: S603 - fixed interpreter and module, no shell
                [self._python, "-I", "-m", "cpdi_api.document_text", str(path)],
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


def main(argv: list[str]) -> int:
    _limit_child()
    if len(argv) != 2:
        return 2
    sys.stdout.write(json.dumps(extract_pages(Path(argv[1])), ensure_ascii=True))
    return 0


__all__ = ["PdfTextExtractor", "extract_pages", "normalize_text"]

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
