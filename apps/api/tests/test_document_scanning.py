"""ClamAV adapter, bounded PDF extraction and untrusted-content boundaries."""

from __future__ import annotations

import io
import os
import socket

import pytest
from document_support import EICAR, ClamdTestServer, pdf_bytes

from cpdi_api.document_scanner import ClamdScanner, ClamdSettings, load_document_scanner
from cpdi_api.document_text import PdfTextExtractor, extract_pages, normalize_text


def scan(scanner, data: bytes):
    return scanner.scan(io.BytesIO(data), len(data))


def test_instream_protocol_outcomes_are_explicit():
    with ClamdTestServer() as clamd:
        scanner = ClamdScanner(ClamdSettings(host="127.0.0.1", port=clamd.port, chunk_bytes=1024))
        assert scanner.ping() is True
        clean = scan(scanner, b"%PDF-1.4 " + b"a" * 5000)
        assert (clean.outcome, clean.engine) == ("clean", "ClamAV 1.4.3/27777")
        # The daemon received every byte through several length-prefixed chunks.
        assert clamd.streams[-1] == b"%PDF-1.4 " + b"a" * 5000
        infected = scan(scanner, b"%PDF-1.4\n" + EICAR)
        assert (infected.outcome, infected.signature) == ("infected", "Eicar-Test-Signature")
    with ClamdTestServer(mode="error") as clamd:
        limited = scan(ClamdScanner(ClamdSettings(host="127.0.0.1", port=clamd.port)), b"x")
        assert (limited.outcome, limited.reason_code, limited.retryable) == (
            "unavailable",
            "SCAN_LIMIT_EXCEEDED",
            False,
        )
    with ClamdTestServer(mode="hang") as clamd:
        slow = ClamdScanner(ClamdSettings(host="127.0.0.1", port=clamd.port, read_timeout=0.5))
        timeout = scan(slow, b"x")
        assert (timeout.outcome, timeout.reason_code, timeout.retryable) == (
            "unavailable",
            "SCANNER_TIMEOUT",
            True,
        )
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    unreachable = scan(ClamdScanner(ClamdSettings(host="127.0.0.1", port=port)), b"x")
    assert unreachable.reason_code == "SCANNER_UNREACHABLE"
    too_big = ClamdScanner(ClamdSettings(host="127.0.0.1", port=port, max_stream_bytes=4))
    assert scan(too_big, b"12345").reason_code == "SCAN_LIMIT_EXCEEDED"


def test_scanner_configuration_is_explicit_and_validated():
    assert load_document_scanner({}) is None
    with pytest.raises(ValueError, match="INCOMPLETE"):
        load_document_scanner({"CPDI_CLAMD_HOST": "clamd"})
    with pytest.raises(ValueError, match="HOST"):
        load_document_scanner({"CPDI_CLAMD_HOST": "http://clamd", "CPDI_CLAMD_PORT": "3310"})
    with pytest.raises(ValueError, match="PORT"):
        load_document_scanner({"CPDI_CLAMD_HOST": "clamd", "CPDI_CLAMD_PORT": "70000"})
    scanner = load_document_scanner(
        {"CPDI_CLAMD_HOST": "clamd.cpdi.svc", "CPDI_CLAMD_PORT": "3310"}
    )
    assert (scanner.settings.host, scanner.settings.port) == ("clamd.cpdi.svc", 3310)


@pytest.mark.skipif(
    not os.environ.get("CPDI_TEST_CLAMD_PORT"), reason="Real clamd acceptance is operator-run"
)
def test_real_clamd_detects_eicar_and_passes_clean_pdf():
    scanner = ClamdScanner(
        ClamdSettings(
            host=os.environ.get("CPDI_TEST_CLAMD_HOST", "127.0.0.1"),
            port=int(os.environ["CPDI_TEST_CLAMD_PORT"]),
        )
    )
    assert scanner.ping()
    assert scan(scanner, pdf_bytes(["Certificado de prueba"])).outcome == "clean"
    detected = scan(scanner, EICAR)
    assert detected.outcome == "infected" and "Eicar" in detected.signature


def test_isolated_pdf_extraction_bounds_failures(tmp_path):
    source = tmp_path / "text.pdf"
    source.write_bytes(pdf_bytes(["Uno\x00 con control", "Dos"]))
    outcome = PdfTextExtractor().extract(source)
    assert outcome.status == "completed" and outcome.page_count == 2
    assert "\x00" not in outcome.pages[0].text
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(pdf_bytes([""]))
    assert extract_pages(blank)["status"] == "no_text_layer"
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4\nthis is not a real document")
    assert PdfTextExtractor().extract(broken).reason_code in {
        "PDF_UNREADABLE",
        "PDF_WITHOUT_PAGES",
        "EXTRACTION_PROCESS_FAILED",
    }
    slow = PdfTextExtractor(timeout_seconds=0.001)
    assert slow.extract(source).reason_code == "EXTRACTION_TIMEOUT"
    assert normalize_text("a\r\nb\x07c​") == "a\nbc​"


def test_uploaded_content_never_reaches_agent_tools():
    """Document text is data for human review; no agent tool or agent code can read it."""
    import ast
    import inspect
    from pathlib import Path

    import cpdi_agent
    from cpdi_agent import TOOL_NAMES, ToolServices

    assert TOOL_NAMES == (
        "catalog_search",
        "catalog_get_asset",
        "document_search",
        "metric_run",
        "analytics_query",
        "report_prepare_draft",
    )
    # Tool services are the public catalog/search/metric/query/report facades only.
    assert list(inspect.signature(ToolServices).parameters) == [
        "catalog",
        "documents",
        "metrics",
        "queries",
        "reports",
    ]
    forbidden_attributes = {"kyb", "ownership", "extractions", "record_extraction", "page"}
    for path in Path(cpdi_agent.__file__).parent.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "document_content" not in text and "kyb_" not in text, path
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
                # session.documents.* / session.kyb.* would reach tenant document state.
                assert not (
                    node.value.attr in {"documents", "kyb", "ownership"}
                    and isinstance(node.value.value, ast.Name)
                    and node.value.value.id == "session"
                ), path
            if isinstance(node, ast.Attribute):
                assert node.attr not in forbidden_attributes, (path, node.attr)


def test_portal_origin_requires_https_except_loopback_development():
    from cpdi_api.document_processing import load_counterparty_portal

    assert load_counterparty_portal({}) is None
    assert load_counterparty_portal(
        {"CPDI_COUNTERPARTY_PORTAL_ORIGIN": "https://portal.example.test"}
    ).public_origin == ("https://portal.example.test")
    for origin in ("http://portal.example.test", "https://portal.example.test/submit", "ftp://x"):
        with pytest.raises(ValueError, match="PORTAL_ORIGIN_INVALID"):
            load_counterparty_portal(
                {"CPDI_COUNTERPARTY_PORTAL_ORIGIN": origin, "CPDI_ENVIRONMENT": "development"}
            )
    with pytest.raises(ValueError, match="PORTAL_ORIGIN_INVALID"):
        load_counterparty_portal({"CPDI_COUNTERPARTY_PORTAL_ORIGIN": "http://localhost:3000"})
    local = load_counterparty_portal(
        {"CPDI_COUNTERPARTY_PORTAL_ORIGIN": "http://localhost:3000", "CPDI_ENVIRONMENT": "test"}
    )
    assert local.public_origin == "http://localhost:3000"


def test_pdf_child_imports_only_the_standard_library_and_pypdf():
    """The child's 1 GiB address-space cap only holds if it never loads the package."""
    import ast
    import sys as interpreter
    from pathlib import Path

    from cpdi_api import pdf_text_child

    tree = ast.parse(Path(pdf_text_child.__file__).read_text(encoding="utf-8"))
    imported = {
        (node.module if isinstance(node, ast.ImportFrom) else alias.name).split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    assert imported - set(interpreter.stdlib_module_names) == {"pypdf"}
