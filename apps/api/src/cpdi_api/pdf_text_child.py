"""Child-process body for untrusted PDF text extraction.

The parent runs this file by path (``python -I <file>``), never as part of the
``cpdi_api`` package: it imports only the standard library and pypdf, so the
process fits its 1 GiB address-space cap. Importing the package (FastAPI,
DuckDB, Arrow, pydantic) reserves more than that on Linux before any page is
read. Page limits arrive as arguments from the parent, which owns the contract.
"""

from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

_ALLOWED_CONTROLS = {"\n", "\t"}
ADDRESS_SPACE_BYTES = 1024 * 1024 * 1024
CPU_SECONDS = 60


def normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    return "".join(
        ch for ch in text if ch in _ALLOWED_CONTROLS or unicodedata.category(ch) not in {"Cc", "Cs"}
    )


def extract_pages(path: Path, max_pages: int, max_page_chars: int) -> dict:
    """Return a JSON-ready ExtractionOutcome payload."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            return {"status": "failed", "reason_code": "PDF_ENCRYPTED"}
        count = len(reader.pages)
        if count < 1:
            return {"status": "failed", "reason_code": "PDF_WITHOUT_PAGES"}
        if count > max_pages:
            return {"status": "failed", "reason_code": "PDF_PAGE_LIMIT"}
        pages = []
        for number, page in enumerate(reader.pages, start=1):
            text = normalize_text(page.extract_text() or "")
            truncated = len(text) > max_page_chars
            if not text.strip():
                text = ""
            pages.append(
                {"page_number": number, "text": text[:max_page_chars], "truncated": truncated}
            )
    except (PdfReadError, ValueError, KeyError, TypeError, IndexError, RecursionError):
        return {"status": "failed", "reason_code": "PDF_UNREADABLE"}
    status = "completed" if any(page["text"] for page in pages) else "no_text_layer"
    return {"status": status, "page_count": count, "pages": pages}


def _limit() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
        resource.setrlimit(resource.RLIMIT_AS, (ADDRESS_SPACE_BYTES, ADDRESS_SPACE_BYTES))
    except (ImportError, ValueError, OSError):
        # Some platforms (for example macOS) reject address-space limits; the
        # parent's wall-clock timeout and output bound still apply.
        pass


def main(argv: list[str]) -> int:
    _limit()
    if len(argv) != 4 or not argv[2].isdigit() or not argv[3].isdigit():
        return 2
    payload = extract_pages(Path(argv[1]), int(argv[2]), int(argv[3]))
    sys.stdout.write(json.dumps(payload, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
