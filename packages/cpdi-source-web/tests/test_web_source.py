from __future__ import annotations

import ast
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from cpdi_contracts import (
    ContractViolation,
    DiscoveryRequest,
    HashRef,
    HttpObservation,
    ObjectKey,
    ObjectRef,
    RawArtifactManifest,
    SourceAsset,
    SourcePureDependencies,
    SourceRevisionSummary,
)
from cpdi_source_web import (
    WEB_SOURCE_DESCRIPTOR,
    WEB_SOURCE_SYSTEM_ID,
    WEB_TABLE_CONTRACTS,
    DaneWebDiscoverer,
    FederatedResourceClassifier,
    WebInterpreter,
    WebPageDocument,
    WebSnapshotPlanner,
    canonicalize_web_url,
    parse_web_page,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "sources" / "web"
SEED = "https://www.dane.gov.co/index.php/estadisticas-por-tema/salud/calidad-de-vida-ecv/ecv-2025"
HISTORY = (
    "https://www.dane.gov.co/index.php/estadisticas-por-tema/"
    "salud/calidad-de-vida-ecv/ecv-historicos"
)


class FixtureClock:
    def now_utc(self) -> datetime:
        return datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class FixtureIds:
    def new_uuid(self) -> str:
        return "00000000-0000-0000-0000-000000000012"


def deps() -> SourcePureDependencies:
    return SourcePureDependencies(
        clock=FixtureClock(), id_factory=FixtureIds(), canonicalize_url=lambda value: value
    )


def text_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def json_fixture(name: str) -> dict[str, Any]:
    return json.loads(text_fixture(name))


def document(url: str, fixture_name: str, *, final_url: str | None = None, status: int = 200):
    return WebPageDocument(
        request_url=url,
        final_url=final_url or url,
        status_code=status,
        content_type="text/html",
        html=text_fixture(fixture_name),
        selected_headers=(("content-type", "text/html; charset=utf-8"),),
    )


def web_asset(
    *,
    url: str,
    kind: str,
    normalized: dict[str, Any] | None = None,
    access_class: str = "PUBLIC",
) -> SourceAsset:
    return SourceAsset(
        asset_id="asset-web",
        source_system_id=WEB_SOURCE_SYSTEM_ID,
        external_id="www.dane.gov.co:web:fixture",
        canonical_url=url,
        resource_kind=kind,
        title="Fixture",
        access_class=access_class,
        materialization_tier=1,
        source_metadata={"normalized": normalized or {}},
    )


def raw_manifest(url: str, media_type: str, status: int = 200) -> RawArtifactManifest:
    body = ObjectRef(
        bucket="raw",
        key=ObjectKey("web/body"),
        sha256=HashRef(hex_digest="5" * 64),
        size_bytes=100,
        content_type=media_type,
    )
    return RawArtifactManifest(
        source_system_id=WEB_SOURCE_SYSTEM_ID,
        asset_id="asset-web",
        revision_id="revision-web",
        external_id="www.dane.gov.co:web:fixture",
        canonical_url=url,
        access_class="PUBLIC",
        retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
        source_updated_at=None,
        http=HttpObservation(
            request_url=url,
            final_url=url,
            status_code=status,
            retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
            duration_ms=10,
            selected_headers={},
            redirect_chain=[],
            content_signature=None,
        ),
        body=body,
        source_metadata=None,
        software={"cpdi-ingest": "0.1.0"},
        scan_run_id="scan",
        pipeline_run_id="pipeline",
    )


def test_descriptor_and_contracts_cover_pages_resources_and_attachments() -> None:
    assert WEB_SOURCE_DESCRIPTOR.source_system_id == WEB_SOURCE_SYSTEM_ID
    assert [contract.contract_id for contract in WEB_TABLE_CONTRACTS] == [
        "cpdi.web.page.v1",
        "cpdi.web.resource.v1",
        "cpdi.web.attachment.v1",
    ]


def test_url_canonicalization_resolves_relative_dedupes_tracking_and_sorts_query() -> None:
    value = canonicalize_web_url(
        "/files/data%20set.xlsx?utm_source=x&b=2&a=1#fragment", base_url=SEED
    )
    assert value == "https://www.dane.gov.co/files/data%20set.xlsx?a=1&b=2"
    assert canonicalize_web_url("http://dane.gov.co/index.php/estadisticas-por-tema") == (
        "https://www.dane.gov.co/index.php/estadisticas-por-tema"
    )


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://127.0.0.1/private",
        "https://169.254.169.254/latest/meta-data",
        "https://user:secret@example.org/data",
        "http://external.example/data",
    ],
)
def test_url_canonicalization_rejects_active_private_credentialed_and_insecure_targets(
    url: str,
) -> None:
    with pytest.raises(ContractViolation):
        canonicalize_web_url(url, base_url=SEED)


@pytest.mark.parametrize(
    ("url", "kind", "parser_hint"),
    [
        ("/files/a.csv", "web_attachment", "delimited-text"),
        ("/files/a.xlsx", "web_attachment", "spreadsheet"),
        ("/files/a.zip", "web_attachment", "archive"),
        ("/files/a.json", "web_attachment", "json"),
        ("/files/a.xml", "web_attachment", "xml-ddi"),
        ("/files/a.pdf", "web_attachment", "pdf-metadata-only"),
    ],
)
def test_classifier_routes_supported_dane_attachments(
    url: str, kind: str, parser_hint: str
) -> None:
    decision = FederatedResourceClassifier().classify(url, base_url=SEED)
    assert decision.resource_kind == kind
    assert decision.parser_hint == parser_hint
    assert decision.authoritative_host == "www.dane.gov.co"


@pytest.mark.parametrize(
    ("url", "family"),
    [
        ("https://microdatos.dane.gov.co/index.php/catalog/776", "nada"),
        ("https://www.datos.gov.co/d/abcd-1234", "socrata"),
        (
            "https://geoportal.dane.gov.co/mparcgis/rest/services/Divipola/X/MapServer",
            "arcgis",
        ),
        ("https://example.org/authority/data.csv", "external"),
    ],
)
def test_classifier_preserves_external_authority_and_adapter_handoff(url: str, family: str) -> None:
    decision = FederatedResourceClassifier().classify(url, base_url=SEED)
    assert decision.resource_kind == "federated_resource"
    assert decision.next_source_family == family
    assert decision.authoritative_host == urlsplit(url).hostname
    assert not decision.follow_in_web_crawl


def test_classifier_marks_dashboard_as_javascript_only_without_following() -> None:
    decision = FederatedResourceClassifier().classify(
        "https://app.powerbi.com/view?r=fixture", base_url=SEED, element="iframe"
    )
    assert decision.resource_kind == "web_dashboard"
    assert decision.interactive_status == "javascript_only"
    assert "WEB_JAVASCRIPT_ONLY" in decision.reason_codes


def test_html_parser_captures_canonical_alternate_anchors_iframe_and_page_evidence() -> None:
    parsed = parse_web_page(text_fixture("publication-page.html"))
    assert parsed.title == "Encuesta Nacional de Calidad de Vida 2025"
    assert parsed.canonical_url is not None
    assert any("alternate" in link.rel for link in parsed.links)
    assert any(link.element == "iframe" for link in parsed.links)
    assert parsed.visible_text_chars > 100


def test_html_parser_marks_javascript_only_page_without_running_scripts() -> None:
    parsed = parse_web_page(text_fixture("javascript-only.html"))
    assert parsed.script_count == 1
    assert "WEB_JAVASCRIPT_ONLY" in parsed.warning_codes


def _documents() -> dict[str, WebPageDocument]:
    return {
        SEED: document(SEED, "publication-page.html"),
        HISTORY: document(HISTORY, "historical-page.html"),
    }


def test_discovery_finds_attachments_history_federation_and_dashboard_without_external_fetch() -> (
    None
):
    documents = _documents()
    calls: list[str] = []

    def loader(url: str):
        calls.append(url)
        return documents[url]

    discoverer = DaneWebDiscoverer(deps(), loader)
    request = DiscoveryRequest(
        source_system_id=WEB_SOURCE_SYSTEM_ID,
        seed=SEED,
        scan_run_id="scan",
        max_items=100,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    batch = asyncio.run(collect())[0]
    assert batch.terminal
    assert calls == [SEED, HISTORY]
    by_url = {str(item.canonical_url): item for item in batch.items}
    assert "https://www.dane.gov.co/files/operaciones/ECV/anex-ECV-2025.xlsx" in by_url
    assert (
        by_url["https://www.dane.gov.co/files/operaciones/ECV/anex-ECV-2024.xlsx"].relation_type
        == "historical_annex"
    )
    assert (
        by_url["https://microdatos.dane.gov.co/index.php/catalog/776"].source_metadata[
            "normalized"
        ]["next_source_family"]
        == "nada"
    )
    assert by_url["https://app.powerbi.com/view?r=fixture"].resource_kind == "web_dashboard"
    assert batch.observations["duplicate_links"] >= 3
    assert batch.observations["unsafe_links"] == 1


def test_discovery_cursor_preserves_pending_resources_without_refetching_page() -> None:
    documents = _documents()
    calls: list[str] = []

    def loader(url: str):
        calls.append(url)
        return documents[url]

    request = DiscoveryRequest(
        source_system_id=WEB_SOURCE_SYSTEM_ID,
        seed=SEED,
        scan_run_id="scan",
        max_items=3,
    )

    async def one(discoverer: DaneWebDiscoverer, discovery_request: DiscoveryRequest):
        return [batch async for batch in discoverer.discover(discovery_request)]

    first = asyncio.run(one(DaneWebDiscoverer(deps(), loader), request))[0]
    assert first.next_cursor is not None
    second_request = request.model_copy(update={"cursor": first.next_cursor, "max_items": 100})
    second = asyncio.run(one(DaneWebDiscoverer(deps(), loader), second_request))[0]
    assert second.terminal
    assert calls.count(SEED) == 1
    assert len({str(item.canonical_url) for item in [*first.items, *second.items]}) == (
        len(first.items) + len(second.items)
    )


def test_discovery_rejects_seed_and_redirect_scope_escape() -> None:
    bad_request = DiscoveryRequest(
        source_system_id=WEB_SOURCE_SYSTEM_ID,
        seed="https://www.dane.gov.co/index.php/servicios-al-ciudadano",
        scan_run_id="scan",
        max_items=10,
    )

    async def bad_seed():
        return [
            batch
            async for batch in DaneWebDiscoverer(deps(), lambda _url: {}).discover(bad_request)
        ]

    with pytest.raises(ContractViolation, match="escaped"):
        asyncio.run(bad_seed())

    redirecting = DaneWebDiscoverer(
        deps(),
        lambda url: document(
            url,
            "publication-page.html",
            final_url="https://evil.example/index.php/estadisticas-por-tema",
        ),
    )
    approved = bad_request.model_copy(update={"seed": SEED})

    async def bad_redirect():
        return [batch async for batch in redirecting.discover(approved)]

    with pytest.raises(ContractViolation, match="redirect escaped"):
        asyncio.run(bad_redirect())


def test_discovery_request_budget_stops_bounded_crawl_explicitly() -> None:
    discoverer = DaneWebDiscoverer(deps(), lambda url: _documents()[url], max_requests=1)
    request = DiscoveryRequest(
        source_system_id=WEB_SOURCE_SYSTEM_ID,
        seed=SEED,
        scan_run_id="scan",
        max_items=100,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    batch = asyncio.run(collect())[0]
    assert batch.terminal
    assert batch.observations["budget_exhausted"] is True
    assert batch.observations["request_count"] == 1


def test_broken_page_is_cataloged_with_status_and_no_link_expansion() -> None:
    broken = json_fixture("broken-page.json")
    discoverer = DaneWebDiscoverer(deps(), lambda _url: broken)
    request = DiscoveryRequest(
        source_system_id=WEB_SOURCE_SYSTEM_ID,
        seed=broken["request_url"],
        scan_run_id="scan",
        max_items=10,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    batch = asyncio.run(collect())[0]
    assert len(batch.items) == 1
    assert "WEB_BROKEN_PAGE" in batch.items[0].source_metadata["normalized"]["warning_codes"]


def test_page_and_attachment_plans_are_bounded_and_parser_specific() -> None:
    planner = WebSnapshotPlanner(deps())
    page = planner.plan_snapshot(web_asset(url=SEED, kind="web_page"), None)
    assert page.parts[0].request.method == "GET"
    assert page.parts[0].parser_hint == "html-text"
    attachment = web_asset(
        url="https://www.dane.gov.co/files/a.xlsx",
        kind="web_attachment",
        normalized={
            "authoritative_host": "www.dane.gov.co",
            "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "parser_hint": "xlsx",
        },
    )
    plan = planner.plan_snapshot(attachment, None)
    assert [part.request.method for part in plan.parts] == ["HEAD", "GET"]
    assert plan.parts[1].parser_hint == "spreadsheet"
    assert all(part.request.max_response_bytes is not None for part in plan.parts)


def test_changed_attachment_creates_replacement_checkpoint() -> None:
    case = json_fixture("changed-attachment.json")
    asset = web_asset(
        url=case["url"],
        kind="web_attachment",
        normalized={
            "authoritative_host": "www.dane.gov.co",
            "attachment_signature": case["new_signature"],
            "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "parser_hint": "xlsx",
        },
    )
    previous = SourceRevisionSummary(
        revision_id="old-revision",
        asset_id=asset.asset_id,
        body_hash=HashRef(hex_digest="1" * 64),
        retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
        source_updated_at=None,
        status="success",
        checkpoint={"attachment_signature": case["old_signature"]},
    )
    plan = WebSnapshotPlanner(deps()).plan_snapshot(asset, previous)
    assert plan.replacement_suspected
    assert plan.checkpoint_candidate is not None
    assert "WEB_ATTACHMENT_CHANGED" in plan.warnings


def test_federated_and_dashboard_plans_never_fetch_external_url() -> None:
    for url, kind, family in [
        ("https://microdatos.dane.gov.co/index.php/catalog/776", "federated_resource", "nada"),
        ("https://app.powerbi.com/view?r=fixture", "web_dashboard", "external"),
    ]:
        plan = WebSnapshotPlanner(deps()).plan_snapshot(
            web_asset(
                url=url,
                kind=kind,
                normalized={
                    "authoritative_host": url.split("/", 3)[2],
                    "next_source_family": family,
                },
            ),
            None,
        )
        assert plan.parts == []
        assert "WEB_FEDERATED_HANDOFF_REQUIRED" in plan.warnings


def test_interpreter_routes_html_pdf_structured_and_broken_receipts() -> None:
    interpreter = WebInterpreter(deps())
    html = interpreter.interpret(raw_manifest(SEED, "text/html"))
    assert html.parser_contract_ids == ["cpdi.web.page.v1"]
    pdf_url = "https://www.dane.gov.co/files/report.pdf"
    pdf = interpreter.interpret(raw_manifest(pdf_url, "application/pdf"))
    assert len(pdf.documents) == 1
    xlsx = interpreter.interpret(
        raw_manifest("https://www.dane.gov.co/files/data.xlsx", "application/octet-stream")
    )
    assert xlsx.distributions[0].role == "data"
    assert "WEB_ATTACHMENT_BYTES_PRESERVED" in xlsx.warning_codes
    broken = interpreter.interpret(raw_manifest(pdf_url, "application/pdf", status=404))
    assert "WEB_BROKEN_LINK_PRESERVED" in broken.warning_codes


def test_package_imports_no_network_clients_browser_automation_or_wall_clock() -> None:
    root = ROOT / "packages" / "cpdi-source-web" / "src"
    forbidden = {
        "httpx",
        "requests",
        "urllib.request",
        "aiohttp",
        "socket",
        "selenium",
        "playwright",
    }
    for path in root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        assert not imported & forbidden
        assert "datetime.now(" not in source
