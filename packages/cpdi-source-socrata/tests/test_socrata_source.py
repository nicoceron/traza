from __future__ import annotations

import ast
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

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
from cpdi_source_socrata import (
    HOST_POLICY_REQUIREMENTS,
    SOCRATA_SOURCE_DESCRIPTOR,
    SOCRATA_SOURCE_SYSTEM_ID,
    SOCRATA_TABLE_CONTRACTS,
    SocrataDiscoverer,
    SocrataExtractionPolicy,
    SocrataFilter,
    SocrataInterpreter,
    SocrataPaginationStrategy,
    SocrataSnapshotPlanner,
    classify_catalog_record,
    external_identity,
    is_socrata_id,
    split_external_identity,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "sources" / "socrata"


class FixtureClock:
    def now_utc(self) -> datetime:
        return datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class FixtureIds:
    def new_uuid(self) -> str:
        return "00000000-0000-0000-0000-000000000001"


def dependencies() -> SourcePureDependencies:
    return SourcePureDependencies(
        clock=FixtureClock(),
        id_factory=FixtureIds(),
        canonicalize_url=lambda value: value.split("#", 1)[0],
    )


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def asset(
    *,
    resource_kind: str = "native_dataset",
    metadata: dict[str, Any] | None = None,
) -> SourceAsset:
    return SourceAsset(
        asset_id="asset-socrata-cb9c-h8sn",
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        external_id="www.datos.gov.co:cb9c-h8sn",
        canonical_url="https://www.datos.gov.co/d/cb9c-h8sn",
        resource_kind=resource_kind,
        title="Fixture",
        access_class="PUBLIC",
        materialization_tier=1,
        source_metadata=metadata or load_fixture("dataset-schema.json"),
    )


def previous(
    *,
    checkpoint: dict[str, Any] | None = None,
    schema_hash: HashRef | None = None,
) -> SourceRevisionSummary:
    return SourceRevisionSummary(
        revision_id="revision-before",
        asset_id="asset-socrata-cb9c-h8sn",
        body_hash=HashRef(hex_digest="1" * 64),
        retrieved_at=datetime(2026, 8, 26, tzinfo=UTC),
        source_updated_at=datetime.fromtimestamp(1787000000, UTC),
        status="created",
        schema_hash=schema_hash,
        source_row_count=1000,
        parsed_row_count=1000,
        checkpoint=checkpoint,
    )


def manifest(*, request_url: str, content_type: str) -> RawArtifactManifest:
    body = ObjectRef(
        bucket="raw",
        key=ObjectKey("socrata/body.json"),
        sha256=HashRef(hex_digest="2" * 64),
        size_bytes=42,
        content_type=content_type,
    )
    return RawArtifactManifest(
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        asset_id="asset-socrata-cb9c-h8sn",
        revision_id="revision-current",
        external_id="www.datos.gov.co:cb9c-h8sn",
        canonical_url="https://www.datos.gov.co/d/cb9c-h8sn",
        access_class="PUBLIC",
        retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
        source_updated_at=datetime(2026, 8, 26, tzinfo=UTC),
        http=HttpObservation(
            request_url=request_url,
            final_url=request_url,
            status_code=200,
            retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
            duration_ms=100,
            selected_headers={},
            redirect_chain=[],
            content_signature=None,
        ),
        body=body,
        source_metadata=None,
        software={"cpdi-ingest": "0.1.0"},
        scan_run_id="scan-fixture",
        pipeline_run_id="pipeline-fixture",
    )


def test_descriptor_contracts_and_host_requirements_are_frozen() -> None:
    assert SOCRATA_SOURCE_DESCRIPTOR.source_system_id == SOCRATA_SOURCE_SYSTEM_ID
    assert len(SOCRATA_TABLE_CONTRACTS) == 2
    assert {requirement.host_pattern for requirement in HOST_POLICY_REQUIREMENTS} == {
        "api.us.socrata.com",
        "www.datos.gov.co",
    }
    datos_policy = next(
        requirement
        for requirement in HOST_POLICY_REQUIREMENTS
        if requirement.host_pattern == "www.datos.gov.co"
    )
    assert datos_policy.required_secret_names == ["socrata_app_token"]


@pytest.mark.parametrize("value", ["cb9c-h8sn", "AAAA-0001", "1234-abcd"])
def test_four_by_four_identity(value: str) -> None:
    assert is_socrata_id(value)
    identity = external_identity("www.datos.gov.co", value)
    assert split_external_identity(identity) == ("www.datos.gov.co", value.lower())


@pytest.mark.parametrize("value", ["", "abcd", "abcd_efgh", "abcd-efg!", "abcd-efghi"])
def test_invalid_four_by_four_identity(value: str) -> None:
    assert not is_socrata_id(value)


def test_classification_matrix_covers_recorded_asset_types() -> None:
    fixture = load_fixture("catalog-page.json")
    observed = [classify_catalog_record(record) for record in fixture["results"]]
    assert observed == [
        "native_dataset",
        "derived_view",
        "file",
        "story",
        "map",
        "derived_view",
        "external_link",
    ]


def test_discovery_preserves_literal_metadata_parentage_and_fingerprint() -> None:
    fixture = load_fixture("catalog-page.json")

    async def loader(_domain: str, offset: int, limit: int) -> dict[str, Any]:
        return {
            "resultSetSize": fixture["resultSetSize"],
            "results": fixture["results"][offset : offset + limit],
        }

    discoverer = SocrataDiscoverer(dependencies(), loader, page_size=3)
    request = DiscoveryRequest(
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        seed="https://www.datos.gov.co/browse",
        scan_run_id="scan-fixture",
        max_items=20,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    batches = asyncio.run(collect())
    items = [item for batch in batches for item in batch.items]
    assert len(items) == 7
    assert batches[-1].terminal is True
    assert items[0].source_metadata == fixture["results"][0]
    assert items[0].external_id == "www.datos.gov.co:aaaa-0001"
    assert items[1].parent_external_id == "www.datos.gov.co:aaaa-0001"
    assert items[1].relation_type == "derived_from"
    assert items[-1].external_id is None
    assert len(items[0].fingerprint.hex_digest) == 64


def test_discovery_cursor_is_resumable_and_integrity_checked() -> None:
    fixture = load_fixture("catalog-page.json")

    def loader(_domain: str, offset: int, limit: int) -> dict[str, Any]:
        return {"results": fixture["results"][offset : offset + limit]}

    discoverer = SocrataDiscoverer(dependencies(), loader, page_size=2)
    first_request = DiscoveryRequest(
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        seed="www.datos.gov.co",
        scan_run_id="scan-one",
        max_items=2,
    )

    async def one(request: DiscoveryRequest):
        return [batch async for batch in discoverer.discover(request)]

    first = asyncio.run(one(first_request))
    assert first[-1].terminal is False
    cursor = first[-1].next_cursor
    assert cursor is not None
    resumed = first_request.model_copy(
        update={"scan_run_id": "scan-two", "cursor": cursor, "max_items": 2}
    )
    second = asyncio.run(one(resumed))
    assert second[0].items[0].external_id == "www.datos.gov.co:cccc-0003"
    tampered = resumed.model_copy(update={"cursor": cursor.model_copy(update={"token": "0" * 64})})
    with pytest.raises(ContractViolation, match="integrity"):
        asyncio.run(one(tampered))


def test_discovery_deep_scroll_resumes_from_last_resource_id() -> None:
    records = [
        {
            "resource": {"id": dataset_id, "type": "dataset", "name": dataset_id},
            "permalink": f"https://www.datos.gov.co/d/{dataset_id}",
        }
        for dataset_id in (
            "aaaa-0001",
            "bbbb-0002",
            "cccc-0003",
            "dddd-0004",
            "eeee-0005",
        )
    ]
    calls: list[str] = []

    def scroll_loader(_domain: str, scroll_id: str, limit: int) -> dict[str, Any]:
        calls.append(scroll_id)
        start = 0
        if scroll_id != "0":
            start = (
                next(
                    index
                    for index, record in enumerate(records)
                    if record["resource"]["id"] == scroll_id
                )
                + 1
            )
        return {"resultSetSize": len(records), "results": records[start : start + limit]}

    discoverer = SocrataDiscoverer(dependencies(), scroll_page_loader=scroll_loader, page_size=2)
    request = DiscoveryRequest(
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        seed="www.datos.gov.co",
        scan_run_id="deep-scroll-one",
        max_items=2,
    )

    async def collect(value: DiscoveryRequest):
        return [batch async for batch in discoverer.discover(value)]

    first = asyncio.run(collect(request))
    assert [item.external_id for item in first[0].items] == [
        "www.datos.gov.co:aaaa-0001",
        "www.datos.gov.co:bbbb-0002",
    ]
    cursor = first[-1].next_cursor
    assert cursor is not None
    assert cursor.state == {
        "domain": "www.datos.gov.co",
        "pagination": "resource_id_deep_scroll",
        "scroll_id": "bbbb-0002",
    }
    resumed = request.model_copy(
        update={"cursor": cursor, "scan_run_id": "deep-scroll-two", "max_items": 10}
    )
    remaining = asyncio.run(collect(resumed))
    assert [item.external_id for batch in remaining for item in batch.items] == [
        "www.datos.gov.co:cccc-0003",
        "www.datos.gov.co:dddd-0004",
        "www.datos.gov.co:eeee-0005",
    ]
    assert remaining[-1].terminal is True
    assert calls == ["0", "bbbb-0002", "dddd-0004"]


def test_discovery_deep_scroll_rejects_non_advancing_order() -> None:
    record = {
        "resource": {"id": "aaaa-0001", "type": "dataset", "name": "A"},
        "permalink": "https://www.datos.gov.co/d/aaaa-0001",
    }

    def loader(_domain: str, _scroll_id: str, _limit: int) -> dict[str, Any]:
        return {"resultSetSize": 2, "results": [record, record]}

    discoverer = SocrataDiscoverer(dependencies(), scroll_page_loader=loader, page_size=2)
    request = DiscoveryRequest(
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        seed="www.datos.gov.co",
        scan_run_id="deep-scroll-duplicate",
        max_items=2,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    with pytest.raises(ContractViolation, match="repeated or reordered"):
        asyncio.run(collect())


def test_discovery_requires_managed_inventory_provider() -> None:
    discoverer = SocrataDiscoverer(dependencies())
    request = DiscoveryRequest(
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        seed="www.datos.gov.co",
        scan_run_id="scan-fixture",
        max_items=1,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    with pytest.raises(ContractViolation, match="must be injected"):
        asyncio.run(collect())


def test_discovery_rejects_duplicate_assets_across_pages() -> None:
    record = load_fixture("catalog-page.json")["results"][0]

    def loader(_domain: str, _offset: int, _limit: int) -> dict[str, Any]:
        return {"results": [record]}

    discoverer = SocrataDiscoverer(dependencies(), loader, page_size=1)
    request = DiscoveryRequest(
        source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
        seed="www.datos.gov.co",
        scan_run_id="scan-fixture",
        max_items=2,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    with pytest.raises(ContractViolation, match="repeated"):
        asyncio.run(collect())


def test_soda3_page_plan_has_total_order_and_system_fields() -> None:
    strategy = SocrataPaginationStrategy(page_size=50_000)
    pages = strategy.plan_pages(
        domain="www.datos.gov.co",
        socrata_id="cb9c-h8sn",
        row_count=100_001,
        api_version="soda3",
    )
    assert len(pages) == 3
    assert pages[0].ordering == ":id ASC"
    assert ("query", "SELECT :*, * ORDER BY :id ASC") in pages[0].query
    assert ("includeSystem", "true") in pages[0].query
    assert ("pageNumber", "3") in pages[2].query


def test_soda2_fallback_uses_ordered_bounded_offsets() -> None:
    strategy = SocrataPaginationStrategy(page_size=10)
    pages = strategy.plan_pages(
        domain="www.datos.gov.co",
        socrata_id="cb9c-h8sn",
        row_count=21,
        api_version="soda2",
    )
    assert len(pages) == 3
    assert ("$select", ":*, *") in pages[0].query
    assert ("$order", ":id ASC") in pages[0].query
    assert ("$offset", "20") in pages[2].query
    count_url, count_query = strategy.reconciliation_query(
        domain="www.datos.gov.co",
        socrata_id="cb9c-h8sn",
        api_version="soda2",
    )
    assert count_url.endswith("/resource/cb9c-h8sn.json")
    assert ("$select", "count(*) AS count") in count_query


def test_fixture_secop_policy_uses_projection_partitions_and_matching_counts() -> None:
    fixture = load_fixture("extraction-policies.json")
    metadata = load_fixture("dataset-schema.json")
    metadata["extraction_policy"] = fixture["policies"]["secop"]["extraction_policy"]
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(asset(metadata=metadata), None)

    assert plan.mode == "full_snapshot"
    assert "SOCRATA_FULL_EXPORT_DISABLED_BY_POLICY" in plan.warnings
    assert not any(part.part_id == "data-export" for part in plan.parts)
    count_parts = [part for part in plan.parts if part.part_id.startswith("reconciliation-count")]
    page_parts = [part for part in plan.parts if part.part_id.startswith("data-page")]
    assert [part.part_id for part in count_parts] == [
        "reconciliation-count-p000001",
        "reconciliation-count-p000002",
    ]
    assert len(page_parts) == 3
    assert all("SELECT *" not in dict(part.request.query).get("query", "") for part in page_parts)
    assert all(
        "ORDER BY :id ASC" in dict(part.request.query).get("query", "") for part in page_parts
    )
    assert all(
        "estado_del_proceso = 'Publicado'" in dict(part.request.query).get("query", "")
        for part in count_parts
    )
    assert (
        dict(count_parts[0].request.query)["query"].split(" WHERE ", 1)[1]
        == dict(page_parts[0].request.query)["query"]
        .split(" WHERE ", 1)[1]
        .rsplit(" ORDER BY ", 1)[0]
    )
    assert (
        dict(count_parts[1].request.query)["query"].split(" WHERE ", 1)[1]
        == dict(page_parts[-1].request.query)["query"]
        .split(" WHERE ", 1)[1]
        .rsplit(" ORDER BY ", 1)[0]
    )
    assert dict(page_parts[0].request.query)["query"].startswith(
        "SELECT fecha_de_publicacion_del, estado_del_proceso, valor_del_contrato, :id, :version, "
        ":created_at, :updated_at"
    )


def test_fixture_supersoc_policy_supports_soda2_with_shared_schema_fields() -> None:
    fixture = load_fixture("extraction-policies.json")
    metadata = load_fixture("dataset-schema.json")
    metadata.update({"soda3_query": False, "soda3_export": False, "soda2": True})
    metadata["extraction_policy"] = fixture["policies"]["supersoc"]["extraction_policy"]
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(asset(metadata=metadata), None)

    count = next(part for part in plan.parts if part.part_id.startswith("reconciliation-count"))
    page = next(part for part in plan.parts if part.part_id.startswith("data-page"))
    select = dict(page.request.query)["$select"]
    assert select.startswith("fecha_corte, codigo_instancia, nit, numero_radicado")
    assert all(
        field in select
        for field in ["id_punto_entrada", "taxonomia", "concepto", "periodo", "valor"]
    )
    assert ":id" in select and ":updated_at" in select
    assert dict(count.request.query)["$where"] == dict(page.request.query)["$where"]
    assert dict(page.request.query)["$order"] == ":id ASC"


def test_policy_can_be_supplied_at_source_metadata_level() -> None:
    fixture = load_fixture("extraction-policies.json")
    resource = load_fixture("dataset-schema.json")
    source_metadata = {
        "resource": resource,
        "extraction_policy": fixture["policies"]["supersoc"]["extraction_policy"],
    }
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(
        asset(metadata=source_metadata), None
    )
    assert not any(part.part_id == "data-export" for part in plan.parts)
    assert any(part.part_id.startswith("data-page") for part in plan.parts)


def test_nested_source_policy_cannot_override_governed_top_level_policy() -> None:
    fixture = load_fixture("extraction-policies.json")
    governed = fixture["policies"]["supersoc"]["extraction_policy"]
    resource = load_fixture("dataset-schema.json")
    resource["extraction_policy"] = {
        "columns": ["correo"],
        "disable_full_export": True,
    }
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(
        asset(metadata={"resource": resource, "extraction_policy": governed}), None
    )

    page = next(part for part in plan.parts if part.part_id.startswith("data-page"))
    request_query = dict(page.request.query)
    select = request_query.get("$select") or request_query["query"].split(" ORDER BY ", 1)[0]
    assert "fecha_corte" in select
    assert "correo" not in select


def test_unknown_row_count_fails_closed_instead_of_planning_one_page() -> None:
    metadata = load_fixture("dataset-schema.json")
    metadata.pop("row_count", None)
    metadata.update(
        {
            "soda3_export": False,
            "extraction_policy": {
                "columns": ["fecha_corte", "valor"],
                "disable_full_export": True,
            },
        }
    )

    with pytest.raises(ContractViolation) as caught:
        SocrataSnapshotPlanner(dependencies()).plan_snapshot(asset(metadata=metadata), None)

    assert caught.value.to_error_detail().code == "SOCRATA_ROW_COUNT_REQUIRED"


def test_zero_row_page_plan_emits_no_synthetic_data_request() -> None:
    pages = SocrataPaginationStrategy(page_size=10).plan_pages(
        domain="www.datos.gov.co",
        socrata_id="cb9c-h8sn",
        row_count=0,
        api_version="soda2",
    )

    assert pages == ()


@pytest.mark.parametrize("column", load_fixture("extraction-policies.json")["blocked_columns"])
def test_fixture_policy_rejects_protected_columns(column: str) -> None:
    with pytest.raises(ContractViolation, match="not extractable"):
        SocrataExtractionPolicy.from_mapping({"columns": [column], "disable_full_export": True})


@pytest.mark.parametrize(
    "column",
    [
        "nombre_entidad",
        "nombre_proveedor",
        "nombre_contratista",
        "nit",
        "codigo_instancia",
        "codigo_proveedor",
        "numero_de_contrato",
        "numero_de_documento_contractual",
        "documento_proceso",
    ],
)
def test_policy_allows_organization_resolution_and_document_metadata(column: str) -> None:
    policy = SocrataExtractionPolicy.from_mapping(
        {"columns": [column], "disable_full_export": True}
    )
    assert column in policy.effective_columns


def test_policy_rejects_invalid_identifiers_filters_and_partition_overlap() -> None:
    with pytest.raises(ContractViolation, match="identifier"):
        SocrataExtractionPolicy.from_mapping(
            {"columns": ["valor); DROP TABLE datos"], "disable_full_export": True}
        )
    with pytest.raises(ContractViolation, match="operator"):
        SocrataExtractionPolicy.from_mapping(
            {
                "filters": [{"column": "estado", "operator": "OR", "value": "x"}],
                "disable_full_export": True,
            }
        )
    with pytest.raises(ContractViolation, match="bounds"):
        SocrataExtractionPolicy.from_mapping(
            {
                "filters": [
                    {"column": "periodo", "operator": "between", "value": ["2025", "2024"]}
                ],
                "disable_full_export": True,
            }
        )
    with pytest.raises(ContractViolation, match="non-overlapping"):
        SocrataExtractionPolicy.from_mapping(
            {
                "partition_column": "fecha_corte",
                "partition_windows": [
                    {"start": "2024-01-01", "end": "2024-03-01", "row_count": 1},
                    {"start": "2024-02-01", "end": "2024-04-01", "row_count": 1},
                ],
                "disable_full_export": True,
            }
        )


@pytest.mark.parametrize("malformed_bound", ["2024-01-01garbage", "2024-02-01T00:00:00garbage"])
def test_policy_rejects_malformed_partition_date_suffix(malformed_bound: str) -> None:
    with pytest.raises(ContractViolation) as captured:
        SocrataExtractionPolicy.from_mapping(
            {
                "partition_column": "fecha_corte",
                "partition_windows": [
                    {"start": "2024-01-01", "end": malformed_bound, "row_count": 1}
                ],
                "disable_full_export": True,
            }
        )

    assert captured.value.to_error_detail().code == "SOCRATA_PARTITION_INVALID"


def test_raw_legacy_filter_is_fail_closed_and_typed_values_are_escaped() -> None:
    strategy = SocrataPaginationStrategy(page_size=10)
    with pytest.raises(ContractViolation, match="Raw Socrata filters"):
        strategy.plan_pages(
            domain="www.datos.gov.co",
            socrata_id="cb9c-h8sn",
            row_count=1,
            api_version="soda3",
            where="estado = 'x' OR 1=1",
        )
    predicate = SocrataFilter.from_mapping(
        {"column": "estado", "operator": "=", "value": "O'Reilly"}
    )
    assert predicate.to_soql() == "estado = 'O''Reilly'"


def test_normalized_digits_filter_renders_a_typed_normalization_expression() -> None:
    predicate = SocrataFilter.from_mapping(
        {
            "column": "nit",
            "operator": "normalized_digits_eq",
            "value": "900123456",
        }
    )

    assert predicate.to_soql() == (
        "replace(replace(replace(nit, '.', ''), '-', ''), ' ', '') = '900123456'"
    )


@pytest.mark.parametrize(
    "value",
    [
        "",
        "900.123.456",
        "900-123-456",
        "900 123 456",
        "900' OR 1=1",
        "900); DROP TABLE datos",
        "\uff19\uff10\uff10\uff11\uff12\uff13\uff14\uff15\uff16",
        900123456,
        True,
        None,
    ],
)
def test_normalized_digits_filter_rejects_injection_and_invalid_values(value: object) -> None:
    with pytest.raises(ContractViolation, match="digits-only"):
        SocrataFilter.from_mapping(
            {"column": "numero_de_contrato", "operator": "normalized_digits_eq", "value": value}
        )
    with pytest.raises(ContractViolation, match="digits-only"):
        SocrataFilter("numero_de_contrato", "normalized_digits_eq", (value,))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "column",
    [
        "replace(numero_de_contrato, '.', '')",
        "numero_de_contrato OR 1=1",
        "numero_de_contrato; DROP TABLE datos",
    ],
)
def test_normalized_digits_filter_rejects_raw_column_expressions(column: str) -> None:
    with pytest.raises(ContractViolation, match="identifier"):
        SocrataFilter.from_mapping(
            {"column": column, "operator": "normalized_digits_eq", "value": "900123456"}
        )
    with pytest.raises(ContractViolation, match="identifier"):
        SocrataFilter(column, "normalized_digits_eq", ("900123456",))


def test_policy_requires_explicit_full_export_disable_and_page_plan_is_deterministic() -> None:
    mapping = {
        "columns": ["valor"],
        "partition_column": "fecha_corte",
        "partition_windows": [{"start": "2024-01-01", "end": "2024-02-01", "row_count": 1}],
    }
    with pytest.raises(ContractViolation, match="disablement"):
        SocrataExtractionPolicy.from_mapping(mapping)
    policy = SocrataExtractionPolicy.from_mapping({**mapping, "disable_full_export": True})
    strategy = SocrataPaginationStrategy(page_size=1)
    first = strategy.plan_pages(
        domain="www.datos.gov.co",
        socrata_id="cb9c-h8sn",
        row_count=1,
        api_version="soda3",
        filters=policy.where_for(policy.partition_windows[0]),
        select_columns=policy.effective_columns,
    )
    second = strategy.plan_pages(
        domain="www.datos.gov.co",
        socrata_id="cb9c-h8sn",
        row_count=1,
        api_version="soda3",
        filters=policy.where_for(policy.partition_windows[0]),
        select_columns=policy.effective_columns,
    )
    assert first == second


def test_identity_reconciliation_detects_duplicates_order_and_gaps() -> None:
    fixture = load_fixture("pagination-adversarial.json")
    strategy = SocrataPaginationStrategy()
    stable = strategy.verify_identities(
        fixture["stable"],
        expected_count=4,
        expected_identities=fixture["expected_identities"],
    )
    assert stable.valid
    duplicate = strategy.verify_identities(fixture["duplicate_boundary"], expected_count=4)
    assert "SOCRATA_DUPLICATE_ROW_IDENTITY" in duplicate.warning_codes
    non_monotonic = strategy.verify_identities(fixture["non_monotonic"])
    assert "SOCRATA_NON_MONOTONIC_PAGE_ORDER" in non_monotonic.warning_codes
    missing = strategy.verify_identities(
        fixture["missing_identity"],
        expected_count=4,
        expected_identities=fixture["expected_identities"],
    )
    assert "SOCRATA_MISSING_EXPECTED_IDENTITY" in missing.warning_codes


def test_first_snapshot_prefers_soda3_total_order_export_with_count() -> None:
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(asset(), None)
    assert plan.mode == "full_snapshot"
    assert [part.part_id for part in plan.parts] == [
        "metadata",
        "reconciliation-count",
        "data-export",
    ]
    export = plan.parts[-1]
    assert export.request.url.path.endswith("/export.csv")
    assert ("query", "SELECT :*, * ORDER BY :id ASC") in export.request.query
    assert plan.checkpoint_candidate is not None
    assert plan.checkpoint_candidate.kind == "socrata.updated_at"
    assert "SOCRATA_APP_TOKEN_INJECTED_BY_P07" in plan.warnings
    assert all("token" not in key.lower() for key in export.request.headers)


def test_soda2_fallback_snapshot_plans_all_pages() -> None:
    metadata = load_fixture("dataset-schema.json")
    metadata.update({"soda3_query": False, "soda3_export": False, "soda2": True})
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(asset(metadata=metadata), None)
    page_parts = [part for part in plan.parts if part.part_id.startswith("data-page")]
    assert len(page_parts) == 3
    assert ("$offset", "100000") in page_parts[-1].request.query
    assert page_parts[-1].expected_record_count == 1


def test_incremental_plan_uses_overlap_window_and_stable_identity() -> None:
    metadata = load_fixture("dataset-schema.json")
    metadata["soda3_export"] = False
    prior = previous(checkpoint={"rows_updated_at": 1787000000})
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(asset(metadata=metadata), prior)
    assert plan.mode == "incremental"
    assert plan.replacement_suspected is False
    first_page = next(part for part in plan.parts if part.part_id == "data-page-000001")
    query = dict(first_page.request.query)["query"]
    assert ":updated_at >=" in query
    assert "ORDER BY :id ASC" in query
    assert plan.checkpoint_candidate is not None
    assert plan.checkpoint_candidate.overlap_value == 1786996400


def test_deletion_is_not_mislabeled_as_full_replacement() -> None:
    fixture = load_fixture("deletion.json")
    metadata = dict(fixture["current"])
    metadata.update({"soda3_query": True, "soda3_export": False, "soda2": True})
    prior = previous(checkpoint=fixture["previous"])
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(asset(metadata=metadata), prior)
    assert plan.replacement_suspected is fixture["expected_replacement_suspected"]
    assert plan.mode == "incremental"


def test_full_replacement_forces_new_snapshot_and_preserves_signal() -> None:
    fixture = load_fixture("replacement.json")
    metadata = dict(fixture["current"])
    metadata.update({"soda3_query": True, "soda3_export": True, "soda2": True})
    prior = previous(
        checkpoint=fixture["previous"],
        schema_hash=HashRef(hex_digest=fixture["previous"]["schema_sha256"]),
    )
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(asset(metadata=metadata), prior)
    assert plan.replacement_suspected is True
    assert plan.mode == "full_snapshot"
    assert "SOCRATA_FULL_REPLACEMENT_SUSPECTED" in plan.warnings
    assert prior.revision_id == "revision-before"


@pytest.mark.parametrize("kind", ["story", "map", "external_link", "unknown_asset"])
def test_non_tabular_assets_are_metadata_only(kind: str) -> None:
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(asset(resource_kind=kind), None)
    assert plan.mode == "metadata_only"
    assert [part.role for part in plan.parts] == ["metadata"]


def test_file_asset_uses_explicit_distribution_only() -> None:
    metadata = {"download_url": "https://www.datos.gov.co/api/views/cccc-0003/files/a.csv"}
    file_asset = asset(resource_kind="file", metadata=metadata).model_copy(
        update={"external_id": "www.datos.gov.co:cccc-0003"}
    )
    plan = SocrataSnapshotPlanner(dependencies()).plan_snapshot(file_asset, None)
    assert plan.mode == "full_snapshot"
    assert [part.part_id for part in plan.parts] == ["metadata", "file"]


def test_interpreter_distinguishes_metadata_and_data_bodies() -> None:
    interpreter = SocrataInterpreter(dependencies())
    metadata_result = interpreter.interpret(
        manifest(
            request_url="https://www.datos.gov.co/api/views/cb9c-h8sn",
            content_type="application/json",
        )
    )
    assert metadata_result.distributions[0].role == "metadata"
    assert metadata_result.parser_contract_ids == []
    data_result = interpreter.interpret(
        manifest(
            request_url="https://www.datos.gov.co/api/v3/views/cb9c-h8sn/export.csv",
            content_type="text/csv",
        )
    )
    assert data_result.distributions[0].role == "data"
    assert data_result.parser_contract_ids == ["cpdi.socrata.row-envelope.v1"]
    assert len(data_result.assertions) == 5


def test_recorded_operational_fixtures_assign_network_behavior_to_p07() -> None:
    fixture = load_fixture("rate-limit.json")
    assert fixture["status_code"] == 429
    assert fixture["expected_owner"] == "P07"
    assert fixture["headers"]["Retry-After"] == "2"


def test_source_package_has_no_network_or_wall_clock_imports() -> None:
    source_root = ROOT / "packages" / "cpdi-source-socrata" / "src"
    forbidden = {"httpx", "requests", "urllib.request", "aiohttp", "socket"}
    for path in source_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        assert not (imported & forbidden), path
        text = path.read_text(encoding="utf-8")
        assert "datetime.now(" not in text
        assert "datetime.utcnow(" not in text
