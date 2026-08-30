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
)
from cpdi_source_web import (
    OFFICIAL_ENDPOINT_PROFILES,
    OFFICIAL_HOST_POLICY_IDS,
    OFFICIAL_HOST_POLICY_REQUIREMENTS,
    OFFICIAL_TABLE_CONTRACTS,
    OfficialPaginationTemplate,
    OfficialQueryTemplate,
    build_official_connector,
    build_official_discoverer,
    build_official_snapshot_planner,
    official_profile,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "sources" / "web"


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


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def asset(profile_id: str, url: str, *, metadata: dict[str, Any] | None = None) -> SourceAsset:
    profile = official_profile(profile_id)
    return SourceAsset(
        asset_id=f"asset-{profile_id}",
        source_system_id=profile.source_system_id,
        external_id=f"{profile_id}:fixture",
        canonical_url=url,
        resource_kind=profile.resource_kind,
        title=profile.display_name,
        access_class="PUBLIC",
        materialization_tier=1,
        source_metadata={"normalized": metadata or {}},
    )


def manifest(profile_id: str, url: str, content_type: str) -> RawArtifactManifest:
    profile = official_profile(profile_id)
    body = ObjectRef(
        bucket="raw",
        key=ObjectKey(f"official/{profile_id}/body"),
        sha256=HashRef(hex_digest="a" * 64),
        size_bytes=10,
        content_type=content_type,
    )
    return RawArtifactManifest(
        source_system_id=profile.source_system_id,
        asset_id=f"asset-{profile_id}",
        revision_id=f"revision-{profile_id}",
        external_id=f"{profile_id}:fixture",
        canonical_url=url,
        access_class="PUBLIC",
        retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
        source_updated_at=None,
        http=HttpObservation(
            request_url=url,
            final_url=url,
            status_code=200,
            retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
            duration_ms=1,
            selected_headers={"content-type": content_type},
            redirect_chain=[],
            content_signature=None,
        ),
        body=body,
        source_metadata=None,
        software={"fixture": "1"},
        scan_run_id="scan-official",
        pipeline_run_id="pipeline-official",
    )


def test_profiles_cover_required_official_families_and_all_formats() -> None:
    assert {profile.profile_id for profile in OFFICIAL_ENDPOINT_PROFILES} == {
        "dane-departmental-gdp",
        "dane-cenu-public-rest",
        "dane-sipsa-rest",
        "banrep-sdmx",
        "supersociedades-open-data",
        "dian-trade-attachments",
        "dane-siep-sdmx",
        "dane-population-projections",
        "dnp-terridata",
        "rues-public-lookup",
        "contraloria-fiscal-bulletins",
        "procuraduria-certificate-lookup",
        "rama-judicial-process-lookup",
        "ofac-sanctions-list-service",
        "world-bank-colombia-indicators",
    }
    assert {profile.format for profile in OFFICIAL_ENDPOINT_PROFILES} >= {
        "json",
        "sdmx",
        "xlsx",
        "zip",
        "html",
    }
    fixture_formats = {
        record["format"]
        for name in (
            "dane-departmental-gdp.json",
            "dane-cenu-public-rest.json",
            "dane-sipsa-rest.json",
            "banrep-sdmx.json",
            "supersociedades-open-data.json",
            "dian-trade-attachments.json",
            "ofac-sanctions-list-service.json",
        )
        for record in fixture(name).get("endpoints", [])
        if record.get("format") in {"csv", "xml"}
    }
    assert {"csv", "xml"} <= fixture_formats
    assert len(OFFICIAL_HOST_POLICY_IDS) == len(OFFICIAL_ENDPOINT_PROFILES)
    assert len(OFFICIAL_HOST_POLICY_REQUIREMENTS) == len(OFFICIAL_ENDPOINT_PROFILES) + 1
    ofac_hosts = {
        requirement.host_pattern
        for requirement in OFFICIAL_HOST_POLICY_REQUIREMENTS
        if str(requirement.source_system_id) == "ofac-sanctions-list-service"
    }
    assert ofac_hosts == {
        "sanctionslistservice.ofac.treas.gov",
        "wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com",
    }
    assert len(OFFICIAL_TABLE_CONTRACTS) == len(OFFICIAL_ENDPOINT_PROFILES)
    gdp_urls = {record["url"] for record in fixture("dane-departmental-gdp.json")["endpoints"]}
    assert all("2025pr" in url or "2011-2024p" in url for url in gdp_urls)
    assert "https://www.datos.gov.co/d/y9ug-aa8r" in {
        record["url"] for record in fixture("dian-trade-attachments.json")["endpoints"]
    }


def test_new_profiles_use_exact_verified_p22_host_policy_ids() -> None:
    expected = {
        "dane-siep-sdmx": "dane-siep-sdmx-v1",
        "dane-population-projections": "dane-web-publications-v1",
        "dnp-terridata": "terridata-v1",
        "rues-public-lookup": "rues-lookup-v1",
        "contraloria-fiscal-bulletins": "contraloria-v1",
        "procuraduria-certificate-lookup": "procuraduria-lookup-v1",
        "rama-judicial-process-lookup": "rama-judicial-lookup-v1",
        "ofac-sanctions-list-service": "ofac-v1",
        "world-bank-colombia-indicators": "world-bank-v1",
    }
    actual = {
        profile.source_system_id: profile.host_policy_id for profile in OFFICIAL_ENDPOINT_PROFILES
    }
    assert {source_id: actual[source_id] for source_id in expected} == expected

    p22_policies = json.loads(
        (ROOT / "ops" / "source" / "host-policies.json").read_text(encoding="utf-8")
    )["policies"]
    p22_by_source = {
        source_id: policy["host_policy_id"]
        for policy in p22_policies
        for source_id in policy["source_system_ids"]
    }
    assert {source_id: p22_by_source[source_id] for source_id in expected} == expected


@pytest.mark.parametrize(
    ("profile_id", "fixture_name"),
    [
        ("dane-siep-sdmx", "dane-siep-sdmx.json"),
        ("dane-population-projections", "dane-population-projections.json"),
        ("dnp-terridata", "dnp-terridata.json"),
        ("rues-public-lookup", "rues-public-lookup.json"),
        ("contraloria-fiscal-bulletins", "contraloria-fiscal-bulletins.json"),
        ("procuraduria-certificate-lookup", "procuraduria-certificate-lookup.json"),
        ("rama-judicial-process-lookup", "rama-judicial-process-lookup.json"),
        ("ofac-sanctions-list-service", "ofac-sanctions-list-service.json"),
        ("world-bank-colombia-indicators", "world-bank-colombia-indicators.json"),
    ],
)
def test_additional_profiles_discover_fixture_records_without_row_retention(
    profile_id: str, fixture_name: str
) -> None:
    profile = official_profile(profile_id)
    document = fixture(fixture_name)
    request = DiscoveryRequest(
        source_system_id=profile.source_system_id,
        seed=profile.discovery_url,
        scan_run_id="scan-additional-official",
        max_items=100,
    )
    batches = asyncio.run(
        _collect(
            build_official_discoverer(profile_id, deps(), lambda _url: document),
            request,
        )
    )
    assert len(batches) == 1
    assert batches[0].observations["raw_rows_retained"] is False
    assert batches[0].observations["raw_pii_retained"] is False
    assert batches[0].items
    assert all(
        profile.host == urlsplit(str(item.canonical_url)).hostname for item in batches[0].items
    )


def test_siep_preserves_dataflow_identity_and_lookup_profiles_never_plan_bulk_fetches() -> None:
    profile = official_profile("dane-siep-sdmx")
    request = DiscoveryRequest(
        source_system_id=profile.source_system_id,
        seed=profile.discovery_url,
        scan_run_id="scan-siep",
        max_items=100,
    )
    batch = asyncio.run(
        _collect(
            build_official_discoverer(
                profile.profile_id, deps(), lambda _url: fixture("dane-siep-sdmx.json")
            ),
            request,
        )
    )[0]
    flow = next(item for item in batch.items if item.source_metadata["normalized"].get("flow_id"))
    normalized = flow.source_metadata["normalized"]
    assert normalized["agency_id"] == "DANE"
    assert normalized["flow_id"] == "M_DEUE_EA_TS_SEX"
    assert normalized["version"] == "1.0"

    for lookup_profile in (
        "rues-public-lookup",
        "procuraduria-certificate-lookup",
        "rama-judicial-process-lookup",
        "contraloria-fiscal-bulletins",
    ):
        lookup = official_profile(lookup_profile)
        lookup_asset = asset(lookup_profile, lookup.discovery_url, metadata={"requestable": True})
        plan = build_official_snapshot_planner(lookup_profile, deps()).plan_snapshot(
            lookup_asset, None
        )
        assert plan.mode == "metadata_only"
        assert plan.parts == []
        assert any("LOOKUP" in warning or "DEGRADED" in warning for warning in plan.warnings)


@pytest.mark.parametrize(
    ("profile_id", "fixture_name"),
    [
        ("dane-departmental-gdp", "dane-departmental-gdp.json"),
        ("dane-cenu-public-rest", "dane-cenu-public-rest.json"),
        ("dane-sipsa-rest", "dane-sipsa-rest.json"),
        ("banrep-sdmx", "banrep-sdmx.json"),
        ("supersociedades-open-data", "supersociedades-open-data.json"),
        ("dian-trade-attachments", "dian-trade-attachments.json"),
    ],
)
def test_discovery_is_fixture_driven_sorted_and_does_not_retain_rows(
    profile_id: str, fixture_name: str
) -> None:
    profile = official_profile(profile_id)
    document = fixture(fixture_name)
    calls: list[str] = []

    def loader(url: str) -> dict[str, Any]:
        calls.append(url)
        return document

    request = DiscoveryRequest(
        source_system_id=profile.source_system_id,
        seed=profile.discovery_url,
        scan_run_id="scan-official",
        max_items=100,
    )
    discoverer = build_official_discoverer(profile_id, deps(), loader)
    batches = asyncio.run(_collect(discoverer, request))
    assert len(batches) == 1
    batch = batches[0]
    assert batch.terminal
    assert calls == [profile.discovery_url]
    assert [str(item.canonical_url) for item in batch.items] == sorted(
        str(item.canonical_url) for item in batch.items
    )
    assert batch.observations["raw_rows_retained"] is False
    assert batch.observations["raw_pii_retained"] is False
    serialized = json.dumps(
        [item.model_dump(mode="json") for item in batch.items], ensure_ascii=False
    )
    assert "MUST NOT BE RETAINED" not in serialized
    assert "nit" not in serialized


async def _collect(discoverer: Any, request: DiscoveryRequest) -> list[Any]:
    return [batch async for batch in discoverer.discover(request)]


def test_openapi_discovery_is_deterministic_and_paginates_opaque_cursor() -> None:
    profile = official_profile("dane-cenu-public-rest")

    def loader(_url: str) -> dict[str, Any]:
        return fixture("dane-cenu-public-rest.json")

    request = DiscoveryRequest(
        source_system_id=profile.source_system_id,
        seed=profile.discovery_url,
        scan_run_id="scan-official",
        max_items=1,
    )
    discoverer = build_official_discoverer(profile.profile_id, deps(), loader)
    first = asyncio.run(_collect(discoverer, request))[0]
    assert first.next_cursor is not None
    second_request = request.model_copy(update={"cursor": first.next_cursor, "max_items": 10})
    second = asyncio.run(_collect(discoverer, second_request))[0]
    assert second.terminal
    assert len(first.items) + len(second.items) == 2
    assert str(first.items[0].canonical_url) < str(second.items[0].canonical_url)
    structural = next(
        item
        for item in [*first.items, *second.items]
        if str(item.canonical_url).endswith("/structural/general")
    )
    normalized = structural.source_metadata["normalized"]
    assert normalized["method"] == "POST"
    assert normalized["body_fields"] == ["granularity", "module", "variables"]


def test_blocked_sources_are_catalogued_without_download_claims() -> None:
    for profile_id, fixture_name in (
        ("supersociedades-open-data", "supersociedades-open-data.json"),
        ("dian-trade-attachments", "dian-trade-attachments.json"),
    ):
        profile = official_profile(profile_id)
        document = fixture(fixture_name)

        def loader(_url: str, document: dict[str, Any] = document) -> dict[str, Any]:
            return document

        request = DiscoveryRequest(
            source_system_id=profile.source_system_id,
            seed=profile.discovery_url,
            scan_run_id="scan-official",
            max_items=10,
        )
        batch = asyncio.run(
            _collect(build_official_discoverer(profile_id, deps(), loader), request)
        )[0]
        assert all(
            item.source_metadata["normalized"]["requestable"] is False for item in batch.items
        )
        assert all("zip" not in str(item.canonical_url).casefold() for item in batch.items)
        if profile_id == "dian-trade-attachments":
            fallback = next(item for item in batch.items if "y9ug-aa8r" in str(item.canonical_url))
            assert fallback.source_metadata["normalized"]["next_source_family"] == "socrata"


def test_planner_emits_host_policy_and_preserves_source_request_shapes() -> None:
    planner = build_official_snapshot_planner("dane-sipsa-rest", deps())
    profile = official_profile("dane-sipsa-rest")
    sip = asset(
        profile.profile_id,
        "https://sen.dane.gov.co/variacionPrecioMayoristaSipsa_ws/rest/SipsaServices/selectAllInfoProduct/",
        metadata={
            "method": "POST",
            "query_values": {
                "depcod": "05",
                "codmun": "001",
                "codart": "001",
                "archivoCsv": "001001",
                "fechaIni": "20240101",
                "fechaFin": "20241231",
                "tipoReporte": "day",
            },
            "request_body_fields": [
                "depcod",
                "codmun",
                "codart",
                "archivoCsv",
                "fechaIni",
                "fechaFin",
                "tipoReporte",
            ],
        },
    )
    plan = planner.plan_snapshot(sip, None)
    assert plan.mode == "on_demand"
    assert len(plan.parts) == 1
    post_request = plan.parts[0].request
    assert post_request.method == "POST"
    assert post_request.query == []
    assert post_request.headers["Content-Type"] == "application/json"
    assert post_request.json_body == {
        "depcod": "05",
        "codmun": "001",
        "codart": "001",
        "archivoCsv": "001001",
        "fechaIni": "20240101",
        "fechaFin": "20241231",
        "tipoReporte": "day",
    }
    assert post_request.json_body_sha256 is not None
    assert post_request.json_body_size_bytes is not None
    assert "precios" not in str(post_request.url)

    dimension = asset(
        profile.profile_id,
        "https://sen.dane.gov.co/variacionPrecioMayoristaSipsa_ws/rest/SipsaServices/getMunicipios/05/",
        metadata={"method": "GET", "path_parameters": ["depcod"]},
    )
    dimension_plan = planner.plan_snapshot(dimension, None)
    assert dimension_plan.parts[0].request.host_policy_id == "dane-sipsa-rest-v1"
    assert dimension_plan.parts[0].request.query == []

    cenu = asset(
        "dane-cenu-public-rest",
        "https://censoeconomiconacionalurbano.dane.gov.co/backend/api/v1/structural/general",
        metadata={
            "method": "POST",
            "query_values": {
                "module": "general_distribution",
                "variables": ["class_flag", "unit_type"],
                "granularity": "country",
            },
        },
    )
    cenu_plan = build_official_snapshot_planner("dane-cenu-public-rest", deps()).plan_snapshot(
        cenu, None
    )
    assert cenu_plan.parts[0].request.method == "POST"
    assert cenu_plan.parts[0].request.json_body == {
        "module": "general_distribution",
        "variables": ["class_flag", "unit_type"],
        "granularity": "country",
    }

    supersoc = asset(
        "supersociedades-open-data",
        "https://www.supersociedades.gov.co/siis/financial-table.xlsx",
        metadata={"format": "xlsx"},
    )
    supersoc_plan = build_official_snapshot_planner(
        "supersociedades-open-data", deps()
    ).plan_snapshot(supersoc, None)
    assert supersoc_plan.parts[1].parser_hint == "xlsx"
    assert (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        in supersoc_plan.parts[1].request.expected_content_types
    )

    gdp = official_profile("dane-departmental-gdp")
    gdp_asset = asset(
        gdp.profile_id,
        "https://www.dane.gov.co/files/operaciones/PIB/anex-PIBDep-TotalDep-2025pr.xlsx",
        metadata={"attachment_signature": "etag-1"},
    )
    gdp_plan = build_official_snapshot_planner(gdp.profile_id, deps()).plan_snapshot(
        gdp_asset, None
    )
    assert [part.parser_hint for part in gdp_plan.parts] == [None, "xlsx"]
    assert gdp_plan.parts[1].request.host_policy_id == "dane-official-attachments-v1"


def test_openapi_discovery_resolves_paths_against_declared_server_base() -> None:
    profile = official_profile("dane-cenu-public-rest")
    document = {
        "openapi": "3.1.0",
        "servers": [{"url": "/backend"}],
        "paths": {"/api/v1/structural/modules-universes": {"get": {"summary": "Module universes"}}},
    }
    discoverer = build_official_discoverer(profile.profile_id, deps(), lambda _: document)
    request = DiscoveryRequest(
        source_system_id=profile.source_system_id,
        seed=profile.discovery_url,
        scan_run_id="scan-openapi-server-base",
        max_items=10,
    )

    batch = asyncio.run(_collect(discoverer, request))[0]

    assert len(batch.items) == 1
    assert str(batch.items[0].canonical_url) == (
        "https://censoeconomiconacionalurbano.dane.gov.co/"
        "backend/api/v1/structural/modules-universes"
    )


def test_additional_automatic_profiles_emit_bounded_plans_and_exact_host_policies() -> None:
    population = asset(
        "dane-population-projections",
        "https://www.dane.gov.co/files/censo2018/proyecciones-de-poblacion/Nacional/PPED-AreaNac-2018-2070.xlsx",
    )
    population_plan = build_official_snapshot_planner(
        "dane-population-projections", deps()
    ).plan_snapshot(population, None)
    assert population_plan.mode == "full_snapshot"
    assert [part.request.method for part in population_plan.parts] == ["HEAD", "GET"]
    assert all(
        part.request.host_policy_id == "dane-web-publications-v1" for part in population_plan.parts
    )

    terridata = asset(
        "dnp-terridata",
        "https://terridata.dnp.gov.co/assets/docs/txt/dimensiones/TerriData.txt.zip",
    )
    terridata_plan = build_official_snapshot_planner("dnp-terridata", deps()).plan_snapshot(
        terridata, None
    )
    assert terridata_plan.mode == "full_snapshot"
    assert all(part.request.host_policy_id == "terridata-v1" for part in terridata_plan.parts)
    assert terridata_plan.parts[1].request.max_response_bytes == 1_073_741_824

    ofac_asset = asset(
        "ofac-sanctions-list-service",
        "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV",
        metadata={"method": "GET"},
    )
    ofac_plan = build_official_snapshot_planner(
        "ofac-sanctions-list-service", deps()
    ).plan_snapshot(ofac_asset, None)
    assert ofac_plan.mode == "on_demand"
    assert len(ofac_plan.parts) == 1
    assert ofac_plan.parts[0].request.method == "GET"
    assert ofac_plan.parts[0].request.host_policy_id == "ofac-v1"

    world_bank_asset = asset(
        "world-bank-colombia-indicators",
        "https://api.worldbank.org/v2/country/COL/indicator/NY.GDP.MKTP.CD?format=json&per_page=20000",
        metadata={"method": "GET"},
    )
    world_bank_plan = build_official_snapshot_planner(
        "world-bank-colombia-indicators", deps()
    ).plan_snapshot(world_bank_asset, None)
    assert world_bank_plan.mode == "on_demand"
    assert len(world_bank_plan.parts) == 1
    assert world_bank_plan.parts[0].request.method == "GET"
    assert world_bank_plan.parts[0].request.host_policy_id == "world-bank-v1"


def test_banrep_sdmx_prefers_the_official_xml_representation() -> None:
    banrep_asset = asset(
        "banrep-sdmx",
        ("https://totoro.banrep.gov.co/nsi-jax-ws/rest/data/ESTAT,DF_TRM_DAILY_HIST,1.0/all/ALL/"),
        metadata={
            "method": "GET",
            "format": "sdmx",
            "query_values": {"start_period": "2024", "end_period": "2025"},
        },
    )
    plan = build_official_snapshot_planner("banrep-sdmx", deps()).plan_snapshot(banrep_asset, None)

    request = plan.parts[0].request
    assert request.headers["Accept"] == "application/vnd.sdmx.genericdata+xml;version=2.1"
    assert request.query == [("startPeriod", "2024"), ("endPeriod", "2025")]


def test_query_and_pagination_templates_reject_unbounded_or_incomplete_inputs() -> None:
    template = OfficialQueryTemplate(
        name="period", parameters=("start",), pairs=(("q", "{start}"),)
    )
    with pytest.raises(ContractViolation, match="incomplete"):
        template.render()
    with pytest.raises(ContractViolation, match="exceeds"):
        template.render({"start": "x\n"})
    pages = OfficialPaginationTemplate(kind="page", max_pages=2)
    with pytest.raises(ContractViolation, match="exceeds"):
        pages.query(page_number=3)
    cursor = OfficialPaginationTemplate(kind="cursor", max_pages=2)
    with pytest.raises(ContractViolation, match="requires"):
        cursor.query()
    body = official_profile("dane-cenu-public-rest").query_templates[0]
    assert body.render_json(
        {
            "module": "general_distribution",
            "variables": ["class_flag", "unit_type"],
            "granularity": "country",
        }
    ) == {
        "module": "general_distribution",
        "variables": ["class_flag", "unit_type"],
        "granularity": "country",
    }


@pytest.mark.parametrize(
    ("field", "value", "error_code"),
    [
        ("fechaIni", "2024-01-01", "SIPSA_DATE_INVALID"),
        ("fechaFin", "20241301", "SIPSA_DATE_INVALID"),
        ("depcod", "", "SIPSA_CODE_INVALID"),
        ("tipoReporte", "precios", "SIPSA_REPORT_TYPE_INVALID"),
    ],
)
def test_sipsa_validator_rejects_unproven_body_variants(
    field: str, value: str, error_code: str
) -> None:
    template = official_profile("dane-sipsa-rest").query_templates[0]
    values: dict[str, object] = {
        "depcod": "05",
        "codmun": "05001",
        "codart": "6101",
        "archivoCsv": "050016101",
        "fechaIni": "20240101",
        "fechaFin": "20241231",
        "tipoReporte": "day",
    }
    values[field] = value
    with pytest.raises(ContractViolation) as error:
        template.render_json(values)
    assert error.value.to_error_detail().code == error_code


def test_sipsa_validator_rejects_reversed_and_oversized_ranges() -> None:
    template = official_profile("dane-sipsa-rest").query_templates[0]
    values: dict[str, object] = {
        "depcod": "05",
        "codmun": "05001",
        "codart": "6101",
        "archivoCsv": "050016101",
        "fechaIni": "20241231",
        "fechaFin": "20240101",
        "tipoReporte": "day",
    }
    with pytest.raises(ContractViolation, match="after"):
        template.render_json(values)
    values.update({"fechaIni": "20240101", "fechaFin": "20250102"})
    with pytest.raises(ContractViolation, match="range"):
        template.render_json(values)


def test_cenu_and_sipsa_validators_do_not_cross_accept_each_others_shapes() -> None:
    cenu = official_profile("dane-cenu-public-rest").query_templates[0]
    cenu_values = {
        "module": "general_distribution",
        "variables": ["class_flag", "unit_type"],
        "granularity": "country",
    }
    assert cenu.render_json(cenu_values) == cenu_values

    sipsa = official_profile("dane-sipsa-rest").query_templates[0]
    with pytest.raises(ContractViolation) as error:
        sipsa.render_json(cenu_values)
    assert error.value.to_error_detail().code == "OFFICIAL_QUERY_PARAMETER_MISSING"

    with pytest.raises(ContractViolation) as error:
        cenu.render_json({**cenu_values, "granularity": "municipality"})
    assert error.value.to_error_detail().code == "CENU_GRANULARITY_INVALID"


def test_interpreter_uses_p01_manifest_and_never_reads_response_body() -> None:
    profile_id = "banrep-sdmx"
    url = "https://totoro.banrep.gov.co/nsi-jax-ws/rest/data/ESTAT,DF_TRM_DAILY_HIST,1.0/all/ALL/"
    _, _, interpreter = build_official_connector(profile_id, deps())
    result = interpreter.interpret(manifest(profile_id, url, "text/csv"))
    assert result.parser_contract_ids == [official_profile(profile_id).table_contract_id]
    assert "OFFICIAL_BYTES_PRESERVED" in result.warning_codes
    assert all(
        "MUST NOT" not in json.dumps(assertion.model_dump(mode="json"))
        for assertion in result.assertions
    )


def test_official_package_has_no_network_or_pii_retention_implementation() -> None:
    root = ROOT / "packages" / "cpdi-source-web" / "src" / "cpdi_source_web"
    forbidden = {"httpx", "requests", "urllib.request", "aiohttp", "socket", "playwright"}
    for path in root.glob("official.py"):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        imported.update(
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        )
        assert not imported & forbidden
        assert "datetime.now(" not in source
        assert "response_body" not in source
