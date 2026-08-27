from __future__ import annotations

import ast
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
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
from cpdi_lakehouse import SpatialRuntime
from cpdi_source_arcgis import (
    ARCGIS_SOURCE_DESCRIPTOR,
    ARCGIS_SOURCE_SYSTEM_ID,
    ARCGIS_TABLE_CONTRACTS,
    ArcGisDiscoverer,
    ArcGisInterpreter,
    ArcGisPaginationStrategy,
    ArcGisSnapshotPlanner,
    arcgis_external_identity,
    normalize_arcgis_seed,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "sources" / "arcgis"
SERVICES = "https://geoportal.dane.gov.co/mparcgis/rest/services"
SERVICE = f"{SERVICES}/Divipola/Serv_DIVIPOLA_MGN_2025/FeatureServer"
LAYER = f"{SERVICE}/0"
TABLE = f"{SERVICE}/2"


class FixtureClock:
    def now_utc(self) -> datetime:
        return datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class FixtureIds:
    def new_uuid(self) -> str:
        return "00000000-0000-0000-0000-000000000011"


def deps() -> SourcePureDependencies:
    return SourcePureDependencies(
        clock=FixtureClock(), id_factory=FixtureIds(), canonicalize_url=lambda value: value
    )


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def layer_asset(
    metadata_name: str = "layer-municipio.json",
    *,
    normalized: dict[str, Any] | None = None,
) -> SourceAsset:
    metadata = fixture(metadata_name)
    layer_id = metadata["id"]
    resource_kind = "arcgis_table" if metadata.get("type") == "Table" else "arcgis_feature_layer"
    url = TABLE if layer_id == 2 else f"{SERVICE}/{layer_id}"
    return SourceAsset(
        asset_id=f"asset-arcgis-{layer_id}",
        source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
        external_id=arcgis_external_identity(
            "geoportal.dane.gov.co",
            "table" if resource_kind == "arcgis_table" else "feature_layer",
            "Divipola/Serv_DIVIPOLA_MGN_2025",
            server_type="FeatureServer",
            layer_id=layer_id,
        ),
        canonical_url=url,
        resource_kind=resource_kind,
        title=str(metadata.get("name")),
        access_class="PUBLIC",
        materialization_tier=1,
        source_metadata={"literal": metadata, "normalized": normalized or {}},
    )


def raw_manifest(url: str, media_type: str, status: int = 200) -> RawArtifactManifest:
    body = ObjectRef(
        bucket="raw",
        key=ObjectKey("arcgis/body"),
        sha256=HashRef(hex_digest="4" * 64),
        size_bytes=100,
        content_type=media_type,
    )
    return RawArtifactManifest(
        source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
        asset_id="asset-arcgis",
        revision_id="revision-arcgis",
        external_id="geoportal.dane.gov.co:arcgis:feature_layer:fixture/FeatureServer:0",
        canonical_url=LAYER,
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


def test_descriptor_and_contracts_cover_service_layer_and_raw_features() -> None:
    assert ARCGIS_SOURCE_DESCRIPTOR.source_system_id == ARCGIS_SOURCE_SYSTEM_ID
    assert [contract.contract_id for contract in ARCGIS_TABLE_CONTRACTS] == [
        "cpdi.arcgis.service.v1",
        "cpdi.arcgis.layer.v1",
        "cpdi.arcgis.feature.raw.v1",
    ]
    raw = ARCGIS_TABLE_CONTRACTS[2]
    assert "raw_feature_json" in {column.name for column in raw.columns}
    assert raw.write_mode == "replace_snapshot"


def test_seed_and_external_identity_are_path_based_not_title_based() -> None:
    assert normalize_arcgis_seed(SERVICES) == ("geoportal.dane.gov.co", SERVICES)
    identity = arcgis_external_identity(
        "geoportal.dane.gov.co",
        "feature_layer",
        "Divipola/Service",
        server_type="FeatureServer",
        layer_id=3,
    )
    assert identity.endswith(":feature_layer:Divipola/Service/FeatureServer:3")


@pytest.mark.parametrize(
    "seed",
    [
        "http://geoportal.dane.gov.co/mparcgis/rest/services",
        "https://evil.example/mparcgis/rest/services",
        "https://geoportal.dane.gov.co/other/rest/services",
        "https://user:password@geoportal.dane.gov.co/mparcgis/rest/services",
    ],
)
def test_seed_rejects_unapproved_transport_host_path_and_userinfo(seed: str) -> None:
    with pytest.raises(ContractViolation, match="approved DANE"):
        normalize_arcgis_seed(seed)


def _discovery_documents() -> dict[str, dict[str, Any]]:
    return {
        SERVICES: fixture("recursive-root.json"),
        f"{SERVICES}/Divipola": fixture("recursive-folder.json"),
        SERVICE: fixture("recursive-service.json"),
        LAYER: fixture("layer-municipio.json"),
        TABLE: fixture("table-codigos.json"),
    }


def test_recursive_discovery_enumerates_every_node_and_avoids_duplicate_cycle() -> None:
    documents = _discovery_documents()
    discoverer = ArcGisDiscoverer(deps(), lambda url: documents[url])
    request = DiscoveryRequest(
        source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
        seed=SERVICES,
        scan_run_id="scan",
        max_items=100,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    batch = asyncio.run(collect())[0]
    assert batch.terminal
    assert [item.resource_kind for item in batch.items] == [
        "arcgis_folder",
        "arcgis_folder",
        "arcgis_service",
        "arcgis_feature_layer",
        "arcgis_table",
    ]
    assert batch.observations["cycles_avoided"] == 1
    layer = batch.items[3]
    assert layer.source_metadata["literal"] == fixture("layer-municipio.json")
    assert layer.source_metadata["normalized"]["object_id_field"] == "objectid"
    service = batch.items[2]
    assert {item["kind"] for item in service.source_metadata["normalized"]["ogc_endpoints"]} == {
        "WFS",
        "WMS",
    }


def test_recursive_discovery_cursor_resumes_without_refetching_visited_nodes() -> None:
    documents = _discovery_documents()
    calls: list[str] = []

    def loader(url: str):
        calls.append(url)
        return documents[url]

    first = ArcGisDiscoverer(deps(), loader)
    request = DiscoveryRequest(
        source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
        seed=SERVICES,
        scan_run_id="scan",
        max_items=2,
    )

    async def one(discoverer: ArcGisDiscoverer, discovery_request: DiscoveryRequest):
        return [batch async for batch in discoverer.discover(discovery_request)]

    first_batch = asyncio.run(one(first, request))[0]
    assert not first_batch.terminal
    resumed = request.model_copy(update={"cursor": first_batch.next_cursor, "max_items": 100})
    second_batch = asyncio.run(one(ArcGisDiscoverer(deps(), loader), resumed))[0]
    assert second_batch.terminal
    assert SERVICES not in calls[2:]
    assert len(first_batch.items) + len(second_batch.items) == 5


def test_recursive_discovery_preserves_explicit_service_error() -> None:
    discoverer = ArcGisDiscoverer(deps(), lambda _url: fixture("service-error.json"))
    request = DiscoveryRequest(
        source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
        seed=SERVICES,
        scan_run_id="scan",
        max_items=10,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    with pytest.raises(ContractViolation, match="error object"):
        asyncio.run(collect())


def test_layer_profile_captures_oid_limits_capabilities_fields_and_crs_alias() -> None:
    profile = ArcGisPaginationStrategy.profile(fixture("layer-municipio.json"), service_url=SERVICE)
    assert profile.object_id_field == "objectid"
    assert profile.max_record_count == 2000
    assert profile.supports_pagination and profile.supports_order_by
    assert profile.source_crs == "EPSG:3857"
    assert profile.crs_warning_codes == ()
    assert [field.name for field in profile.fields] == ["objectid", "mpio_ccnct"]


def test_layer_profile_exposes_crs_contradiction_instead_of_selecting_one() -> None:
    profile = ArcGisPaginationStrategy.profile(fixture("crs-contradiction.json"))
    assert profile.source_crs is None
    assert "ARCGIS_CRS_CONTRADICTION" in profile.crs_warning_codes


def test_ogc_endpoints_exist_only_when_service_advertises_them() -> None:
    advertised = fixture("recursive-service.json")
    profile = ArcGisPaginationStrategy.profile(advertised, service_url=SERVICE)
    assert {kind for kind, _url in profile.ogc_endpoints} == {"WFS", "WMS"}
    silent = dict(advertised)
    silent.pop("supportedExtensions")
    assert ArcGisPaginationStrategy.profile(silent, service_url=SERVICE).ogc_endpoints == ()


def test_pagination_strategy_selection_is_conservative() -> None:
    strategy = ArcGisPaginationStrategy()
    assert strategy.choose(strategy.profile(fixture("layer-municipio.json"))) == "object_id_batches"
    assert (
        strategy.choose(strategy.profile(fixture("stable-offset-no-oid.json"))) == "stable_offset"
    )
    assert strategy.choose(strategy.profile(fixture("no-object-id.json"))) == "unsupported"


def test_object_id_pages_are_deduplicated_sorted_bounded_and_keep_source_crs() -> None:
    strategy = ArcGisPaginationStrategy(batch_size=2, minimum_batch_size=1)
    profile = strategy.profile(fixture("layer-municipio.json"))
    pages = strategy.object_id_pages(profile, [4, 2, 2, 1, 3])
    assert [page.expected_object_ids for page in pages] == [("1", "2"), ("3", "4")]
    assert all(page.limit <= 2 for page in pages)
    assert all("outSR" not in dict(page.query) for page in pages)
    assert dict(pages[0].query)["orderByFields"] == "objectid ASC"


def test_offset_pages_require_explicit_safe_capabilities_and_stable_order() -> None:
    strategy = ArcGisPaginationStrategy(batch_size=10, minimum_batch_size=1)
    stable = strategy.profile(fixture("stable-offset-no-oid.json"))
    pages = strategy.offset_pages(stable, expected_count=5)
    assert [page.offset for page in pages] == [0, 2, 4]
    assert [page.limit for page in pages] == [2, 2, 1]
    assert dict(pages[0].query)["orderByFields"] == "stable_code ASC"
    with pytest.raises(ContractViolation, match="requires explicit"):
        strategy.offset_pages(strategy.profile(fixture("no-object-id.json")), expected_count=5)


def test_reconciliation_proves_complete_oid_stream() -> None:
    proof = ArcGisPaginationStrategy().reconcile(
        [[1, 2], [3, 4]],
        mode="object_id_batches",
        expected_count=4,
        expected_object_ids=[1, 2, 3, 4],
    )
    assert proof.valid
    assert proof.unique_observed_count == 4
    assert proof.warning_codes == ()


def test_reconciliation_detects_duplicate_omitted_and_count_mismatch() -> None:
    case = fixture("duplicate-omitted-ids.json")
    proof = ArcGisPaginationStrategy().reconcile(
        case["pages"],
        mode="object_id_batches",
        expected_count=case["expected_count"],
        expected_object_ids=case["expected_object_ids"],
        exceeded_transfer_limits=case["exceeded_transfer_limits"],
    )
    assert not proof.valid
    assert proof.duplicate_object_ids == ("3",)
    assert proof.missing_object_ids == ("4",)
    assert "ARCGIS_COUNT_MISMATCH" not in proof.warning_codes


def test_reconciliation_detects_unstable_boundaries_and_transfer_limit() -> None:
    proof = ArcGisPaginationStrategy().reconcile(
        [[1, 3], [2, 4]],
        mode="stable_offset",
        expected_count=4,
        exceeded_transfer_limits=[False, True],
    )
    assert not proof.valid
    assert proof.non_monotonic_boundaries == (("3", "2"),)
    assert "ARCGIS_TRANSFER_LIMIT_EXCEEDED" in proof.warning_codes


@pytest.mark.parametrize("status", [413, 429, 500, 503])
def test_adaptive_batch_reduction_halves_on_limit_or_transient_failures(status: int) -> None:
    decision = ArcGisPaginationStrategy(batch_size=1000).adaptive_reduction(
        1000, status_code=status
    )
    assert decision.retry
    assert decision.next_batch_size == 500
    assert decision.warning_code == "ARCGIS_BATCH_REDUCED"


def test_adaptive_batch_reduction_does_not_change_successful_requests() -> None:
    decision = ArcGisPaginationStrategy().adaptive_reduction(1000, status_code=200)
    assert not decision.retry
    assert decision.next_batch_size == 1000


def test_layer_snapshot_starts_with_metadata_count_and_oid_evidence() -> None:
    plan = ArcGisSnapshotPlanner(deps()).plan_snapshot(layer_asset(), None)
    assert [part.part_id for part in plan.parts] == ["metadata", "count", "object-ids"]
    assert plan.mode == "full_snapshot"
    assert "ARCGIS_TWO_PHASE_FANOUT_REQUIRED" in plan.warnings
    assert all(part.request.url.host == "geoportal.dane.gov.co" for part in plan.parts)


def test_layer_snapshot_fans_out_known_oids_without_offset_or_outsr() -> None:
    asset = layer_asset(normalized={"object_ids": [3, 1, 2]})
    plan = ArcGisSnapshotPlanner(
        deps(), pagination=ArcGisPaginationStrategy(batch_size=2, minimum_batch_size=1)
    ).plan_snapshot(asset, None)
    feature_parts = [part for part in plan.parts if part.part_id.startswith("features-oid")]
    assert len(feature_parts) == 2
    assert dict(feature_parts[0].request.query)["objectIds"] == "1,2"
    assert all("outSR" not in dict(part.request.query) for part in feature_parts)
    assert "ARCGIS_TWO_PHASE_FANOUT_REQUIRED" not in plan.warnings


def test_unsupported_layer_never_fabricates_a_complete_feature_plan() -> None:
    plan = ArcGisSnapshotPlanner(deps()).plan_snapshot(layer_asset("no-object-id.json"), None)
    assert not any(part.part_id.startswith("features-") for part in plan.parts)
    assert "ARCGIS_COMPLETE_PAGINATION_UNSUPPORTED" in plan.warnings


def test_service_plan_adds_only_advertised_ogc_capabilities() -> None:
    metadata = fixture("recursive-service.json")
    service = SourceAsset(
        asset_id="asset-service",
        source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
        external_id="geoportal.dane.gov.co:arcgis:service:Divipola/Serv/FeatureServer",
        canonical_url=SERVICE,
        resource_kind="arcgis_service",
        title="Service",
        access_class="PUBLIC",
        materialization_tier=0,
        source_metadata={"literal": metadata},
    )
    plan = ArcGisSnapshotPlanner(deps()).plan_snapshot(service, None)
    assert [part.part_id for part in plan.parts] == [
        "metadata",
        "ogc-wfs-capabilities",
        "ogc-wms-capabilities",
    ]
    assert all(part.required is False for part in plan.parts[1:])


def test_interpreter_marks_raw_feature_payload_before_geometry_validation() -> None:
    interpretation = ArcGisInterpreter(deps()).interpret(
        raw_manifest(f"{LAYER}/query", "application/geo+json")
    )
    assert interpretation.distributions[0].role == "geometry"
    assert interpretation.parser_contract_ids == ["cpdi.arcgis.feature.raw.v1"]
    assert "ARCGIS_RAW_FEATURE_PAYLOAD_PRESERVED" in interpretation.warning_codes
    assert interpretation.assertions[1].value == "4" * 64


def test_interpreter_preserves_non_200_error_receipt() -> None:
    interpretation = ArcGisInterpreter(deps()).interpret(
        raw_manifest(LAYER, "application/json", status=500)
    )
    assert "ARCGIS_RESPONSE_ERROR_PRESERVED" in interpretation.warning_codes


def _epsg4326_profile():
    metadata = fixture("layer-municipio.json")
    metadata["extent"]["spatialReference"] = {"wkid": 4326}
    return ArcGisPaginationStrategy.profile(metadata)


def test_geometry_assessment_distinguishes_empty_and_structurally_invalid() -> None:
    assessment = ArcGisInterpreter(deps()).assess_feature_payload(
        fixture("geometry-features.json"), _epsg4326_profile()
    )
    assert assessment.feature_count == 4
    assert assessment.empty_geometry_count == 1
    assert assessment.structurally_invalid_count == 1
    assert assessment.quarantined_ordinals == (2, 3)


def test_geometry_normalization_quarantines_invalid_and_round_trips_geoparquet(
    tmp_path: Path,
) -> None:
    interpreter = ArcGisInterpreter(deps())
    normalized = interpreter.normalize_features(
        fixture("geometry-features.json"),
        _epsg4326_profile(),
        SpatialRuntime(tmp_path),
    )
    assert normalized.result.table.num_rows == 1
    assert normalized.result.rejected_count == 3
    assert len(normalized.quarantine) == 3
    assert {item.reason_code for item in normalized.quarantine} == {
        "ARCGIS_EMPTY_GEOMETRY",
        "ARCGIS_STRUCTURALLY_INVALID_GEOMETRY",
        "ARCGIS_INVALID_GEOMETRY",
    }
    assert len(normalized.raw_payload_sha256) == 64
    artifact = SpatialRuntime(tmp_path).write_geoparquet(
        normalized.result, tmp_path / "arcgis.geo.parquet"
    )
    metadata = pq.read_schema(artifact.local_path).metadata
    assert metadata is not None and b"geo" in metadata
    assert normalized.result.table.column("__cpdi_raw_feature_json").to_pylist()[0]


def test_geometry_normalization_blocks_missing_or_contradictory_crs(tmp_path: Path) -> None:
    interpreter = ArcGisInterpreter(deps())
    payload = fixture("geometry-features.json")
    missing = ArcGisPaginationStrategy.profile(fixture("table-codigos.json"))
    with pytest.raises(ContractViolation, match="source CRS"):
        interpreter.normalize_features(payload, missing, SpatialRuntime(tmp_path))
    contradiction = ArcGisPaginationStrategy.profile(fixture("crs-contradiction.json"))
    with pytest.raises(ContractViolation, match="Contradictory"):
        interpreter.normalize_features(payload, contradiction, SpatialRuntime(tmp_path))


def test_package_imports_no_network_clients_or_wall_clock() -> None:
    root = ROOT / "packages" / "cpdi-source-arcgis" / "src"
    forbidden = {"httpx", "requests", "urllib.request", "aiohttp", "socket"}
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
