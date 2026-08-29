from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CrosswalkRequest,
    CursorPageRequest,
    GeographyResolutionRequest,
    GeographySearchRequest,
    GeographyVersionFilters,
    GeometryValidationRequest,
    HashRef,
    ObjectRef,
    ReadContext,
    RunContext,
)
from cpdi_geography import (
    GEOGRAPHY_APPROVED_VIEWS,
    GEOGRAPHY_TABLE_CONTRACTS,
    BoundarySource,
    CanonicalGeographyBackboneBuilder,
    CrosswalkEdge,
    DivipolaReferenceLoader,
    GeographyCrosswalkService,
    GeographyReferenceService,
    GeographyResolver,
    GeometryRevisionRecord,
    GeometryService,
    PopulationObservation,
    normalize_geography_text,
)
from cpdi_lakehouse import SpatialRuntime

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "geography"


def read_context() -> ReadContext:
    return ReadContext(trace_id="trace-geography")


def run_context(*, dry_run: bool = False) -> RunContext:
    return RunContext(
        trace_id="trace-geography",
        pipeline_run_id="pipeline-geography",
        package_id="P14",
        idempotency_key="geography-run-0001",
        requested_by="pytest",
        dry_run=dry_run,
    )


def bundles():
    loader = DivipolaReferenceLoader()
    return (
        loader.load_json(FIXTURES / "divipola-2020.json"),
        loader.load_json(FIXTURES / "divipola-2025.json"),
    )


def references() -> GeographyReferenceService:
    history, current = bundles()
    return GeographyReferenceService(
        [history.version, current.version],
        [*history.units, *current.units],
        identifiers=[*history.identifiers, *current.identifiers],
        cursor_secret=b"fixture-geography-cursor-secret",
        boundary_fingerprints={
            **history.boundary_fingerprints,
            **current.boundary_fingerprints,
        },
    )


def crosswalk_edges() -> list[CrosswalkEdge]:
    records = json.loads((FIXTURES / "crosswalks.json").read_text())["edges"]
    return [CrosswalkEdge(**record) for record in records]


class FakePublisher:
    def __init__(self) -> None:
        self.paths: list[Path] = []

    def __call__(self, path: Path, content_type: str) -> ObjectRef:
        self.paths.append(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return ObjectRef(
            bucket="fixture",
            key=f"geography/{path.name}",
            sha256=HashRef(hex_digest=digest),
            size_bytes=path.stat().st_size,
            content_type=content_type,
        )


def geometry_rows(name: str) -> pa.Table:
    payload = json.loads((FIXTURES / "geometries.json").read_text())[name]
    return pa.Table.from_pylist(payload)


def geometry_service(
    tmp_path: Path,
    table: pa.Table,
    *,
    expected_area_m2: float | None = None,
    source_crs: str | None = "EPSG:4326",
    publisher: FakePublisher | None = None,
) -> tuple[GeometryService, FakePublisher, SpatialRuntime]:
    spatial = SpatialRuntime(tmp_path / "spatial")
    sink = publisher or FakePublisher()
    service = GeometryService(
        references(),
        spatial,
        [
            GeometryRevisionRecord(
                geometry_revision_id="geometry-fixture",
                source_revision_id="revision-geometry",
                geography_version_id="divipola-2025",
                table=table,
                geometry_column="geometry",
                source_crs=source_crs,
                source_record_id_column="source_id",
                expected_area_m2=expected_area_m2,
                area_relative_tolerance=0.001,
            )
        ],
        artifact_directory=tmp_path / "artifacts",
        publisher=sink,
    )
    return service, sink, spatial


def validation_request(
    *, source_crs: str | None = "EPSG:4326", repair_mode: str = "none"
) -> GeometryValidationRequest:
    return GeometryValidationRequest(
        geometry_revision_id="geometry-fixture",
        source_revision_id="revision-geometry",
        source_crs=source_crs,
        repair_mode=repair_mode,
    )


def test_contracts_and_approved_views_have_stable_p14_ownership() -> None:
    assert len(GEOGRAPHY_TABLE_CONTRACTS) == 5
    assert {item.owner_package_id for item in GEOGRAPHY_TABLE_CONTRACTS} == {"P14"}
    assert {item.view_name for item in GEOGRAPHY_APPROVED_VIEWS} == {
        "gold.geography_current",
        "gold.geography_crosswalks",
        "gold.geography_history",
    }
    assert all(item.evidence_columns for item in GEOGRAPHY_APPROVED_VIEWS)


def test_loader_preserves_literal_leading_zero_codes() -> None:
    history, _ = bundles()
    municipality = next(item for item in history.units if item.code == "05400")
    assert municipality.code == "05400"
    assert next(item for item in history.units if item.code == "05").level == "department"


def test_loader_rejects_numeric_arrow_codes_before_zeroes_can_be_lost() -> None:
    loader = DivipolaReferenceLoader()
    version = json.loads((FIXTURES / "divipola-2020.json").read_text())["version"]
    table = pa.Table.from_pylist(
        [{"geography_id": "bad", "code": 5001, "name": "Bad", "level": "municipality"}]
    )
    with pytest.raises(ContractViolation, match="leading zeroes"):
        loader.load_arrow(version, table)


def test_loader_rejects_invalid_divipola_code_width() -> None:
    loader = DivipolaReferenceLoader()
    payload = json.loads((FIXTURES / "divipola-2020.json").read_text())
    payload["units"][0]["code"] = "5"
    with pytest.raises(ContractViolation, match="exactly 2 digits"):
        loader.load_records(payload["version"], payload["units"])


def test_reference_service_lists_effective_versions() -> None:
    service = references()
    old = service.list_versions(GeographyVersionFilters(reference_date=date(2020, 6, 1)))
    new = service.list_versions(GeographyVersionFilters(reference_date=date(2025, 6, 1)))
    assert [item.geography_version_id for item in old] == ["divipola-2020"]
    assert [item.geography_version_id for item in new] == ["divipola-2025"]


def test_exact_code_and_date_select_historical_or_current_owner() -> None:
    service = references()
    assert service.get_unit("DIVIPOLA", "05400", date(2020, 6, 1)).geography_id == (
        "geo-la-union-antioquia"
    )
    assert service.get_unit("DIVIPOLA", "05400", date(2025, 6, 1)).geography_id == (
        "geo-villa-nueva"
    )


def test_reused_code_without_date_is_not_silently_resolved() -> None:
    with pytest.raises(Conflict, match="reused"):
        references().get_unit("DIVIPOLA", "05400", None)


def test_search_is_stable_and_cursor_paginated() -> None:
    service = references()
    request = GeographySearchRequest(schemes=["DIVIPOLA"])
    first = service.search(request, CursorPageRequest(limit=3), read_context())
    second = service.search(
        request, CursorPageRequest(limit=3, cursor=first.next_cursor), read_context()
    )
    assert len(first.items) == len(second.items) == 3
    assert {item.geography_version_id for item in first.items}.union(
        item.geography_version_id for item in second.items
    )


def test_search_cursor_tampering_is_rejected() -> None:
    service = references()
    request = GeographySearchRequest()
    first = service.search(request, CursorPageRequest(limit=1), read_context())
    assert first.next_cursor
    with pytest.raises(ContractViolation, match="integrity"):
        service.search(
            request,
            CursorPageRequest(limit=1, cursor=first.next_cursor[:-2] + "aa"),
            read_context(),
        )


def test_search_cursor_cannot_be_reused_for_another_query() -> None:
    service = references()
    first = service.search(
        GeographySearchRequest(query="la"), CursorPageRequest(limit=1), read_context()
    )
    assert first.next_cursor
    with pytest.raises(ContractViolation, match="does not belong"):
        service.search(
            GeographySearchRequest(query="distrito"),
            CursorPageRequest(limit=1, cursor=first.next_cursor),
            read_context(),
        )


def test_resolver_prefers_exact_code_and_effective_date() -> None:
    result = GeographyResolver(references()).resolve(
        GeographyResolutionRequest(
            value="La Unión",
            code="05400",
            scheme="DIVIPOLA",
            reference_date=date(2020, 6, 1),
        ),
        read_context(),
    )
    assert result.status == "resolved"
    assert result.selected and result.selected.code == "05400"
    assert result.selected.evidence[0].label == "EXACT_CODE_EFFECTIVE_DATE"


def test_name_only_is_always_review_required_even_with_one_parent_candidate() -> None:
    result = GeographyResolver(references()).resolve(
        GeographyResolutionRequest(
            value="La Union",
            scheme="DIVIPOLA",
            reference_date=date(2025, 1, 1),
            parent_code="05",
        ),
        read_context(),
    )
    assert result.status == "ambiguous"
    assert result.selected is None
    assert len(result.candidates) == 1
    assert result.candidates[0].code == "05401"


def test_same_municipality_name_in_two_departments_remains_ambiguous() -> None:
    result = GeographyResolver(references()).resolve(
        GeographyResolutionRequest(
            value="LA UNION", scheme="DIVIPOLA", reference_date=date(2025, 1, 1)
        ),
        read_context(),
    )
    assert result.status == "ambiguous"
    assert {item.code for item in result.candidates[:2]} == {"05401", "52399"}


def test_name_normalization_handles_accents_punctuation_and_case() -> None:
    assert normalize_geography_text("  LA—UNIÓN!! ") == "la union"


def test_invalid_blank_resolution_is_explicit() -> None:
    result = GeographyResolver(references()).resolve(
        GeographyResolutionRequest(value="   "), read_context()
    )
    assert result.status == "invalid"
    assert not result.candidates


def test_batch_resolution_is_bounded() -> None:
    resolver = GeographyResolver(references(), max_batch_size=1)
    with pytest.raises(Exception, match="batch exceeds"):
        resolver.resolve_batch(
            [GeographyResolutionRequest(value="05"), GeographyResolutionRequest(value="52")],
            run_context(),
        )


def test_stable_identity_crosswalk_resolves_without_name_matching() -> None:
    service = GeographyCrosswalkService(references(), crosswalk_edges())
    result = service.map(
        CrosswalkRequest(
            source_geography_id="geo-la-union-antioquia",
            target_version_id="divipola-2025",
        ),
        read_context(),
    )
    assert result.status == "resolved"
    assert result.candidates[0].relation == "same"


def test_reviewed_split_crosswalk_returns_all_weighted_candidates() -> None:
    service = GeographyCrosswalkService(references(), crosswalk_edges())
    result = service.map(
        CrosswalkRequest(
            source_geography_id="geo-old-district",
            target_version_id="divipola-2025",
            reference_date=date(2020, 6, 1),
        ),
        read_context(),
    )
    assert result.status == "ambiguous"
    assert sum(item.weight or 0 for item in result.candidates) == 1
    assert {item.relation for item in result.candidates} == {"split"}


def test_proposed_crosswalk_is_never_used() -> None:
    proposed = CrosswalkEdge(
        crosswalk_id="proposed-only",
        source_geography_id="geo-old-district",
        target_version_id="divipola-2025",
        target_geography_id="geo-villa-nueva",
        relation="unknown",
        weight=None,
        method="name",
        review_status="proposed",
    )
    result = GeographyCrosswalkService(references(), [proposed]).map(
        CrosswalkRequest(
            source_geography_id="geo-old-district",
            target_version_id="divipola-2025",
            reference_date=date(2020, 1, 1),
        ),
        read_context(),
    )
    assert result.status == "unresolved"


def test_approved_split_weights_must_close_exactly() -> None:
    bad = [
        item if item.crosswalk_id != "crosswalk-old-south" else replace(item, weight=0.3)
        for item in crosswalk_edges()[:2]
    ]
    with pytest.raises(ContractViolation, match="sum to one"):
        GeographyCrosswalkService(references(), bad)


def test_version_comparison_exposes_code_geometry_add_remove_impacts() -> None:
    changes = {
        item.geography_id: item
        for item in references().compare_versions("divipola-2020", "divipola-2025")
    }
    assert {"code", "geometry"}.issubset(changes["geo-la-union-antioquia"].change_types)
    assert "removed" in changes["geo-old-district"].change_types
    assert "added" in changes["geo-villa-nueva"].change_types
    assert not changes["geo-la-union-antioquia"].comparable


def test_geometry_area_measurement_uses_projected_square_metres(tmp_path: Path) -> None:
    table = geometry_rows("valid")
    measurement = SpatialRuntime(tmp_path).measure_area_m2(table, "geometry", "EPSG:4326")
    assert measurement.area_m2 > 1_000_000
    assert measurement.valid_geometry_count == 1
    assert measurement.skipped_geometry_count == 0
    assert measurement.measurement_crs == "EPSG:9377"


def test_valid_geometry_publishes_normalized_geoparquet(tmp_path: Path) -> None:
    table = geometry_rows("valid")
    spatial = SpatialRuntime(tmp_path / "measure")
    expected = spatial.measure_area_m2(table, "geometry", "EPSG:4326").area_m2
    service, publisher, _ = geometry_service(tmp_path, table, expected_area_m2=expected)
    result = service.validate_revision(validation_request(), run_context())
    assert result.status == "valid"
    assert result.normalized_artifact is not None
    assert result.rejected_artifact is None
    assert len(publisher.paths) == 1


def test_missing_or_contradictory_crs_fails_without_publication(tmp_path: Path) -> None:
    missing, missing_publisher, _ = geometry_service(
        tmp_path / "missing", geometry_rows("valid"), source_crs=None
    )
    missing_result = missing.validate_revision(validation_request(source_crs=None), run_context())
    assert missing_result.status == "failed"
    assert "SOURCE_CRS_MISSING" in missing_result.inspection.warnings
    assert not missing_publisher.paths

    service, publisher, _ = geometry_service(tmp_path / "wrong", geometry_rows("valid"))
    wrong_result = service.validate_revision(
        validation_request(source_crs="EPSG:3857"), run_context()
    )
    assert wrong_result.status == "failed"
    assert "SOURCE_CRS_CONTRADICTION" in wrong_result.inspection.warnings
    assert not publisher.paths


def test_reject_invalid_reconciles_normalized_and_quarantined_rows(tmp_path: Path) -> None:
    table = geometry_rows("mixed")
    service, publisher, _ = geometry_service(tmp_path, table)
    result = service.validate_revision(
        validation_request(repair_mode="reject_invalid"), run_context()
    )
    assert result.status == "valid_with_repairs"
    assert result.inspection.row_count == 1
    assert result.normalized_artifact is not None
    assert result.rejected_artifact is not None
    assert len(publisher.paths) == 2
    rejected = pq.read_table(next(path for path in publisher.paths if "rejected" in path.name))
    assert rejected.num_rows == 2


def test_make_valid_records_explicit_repair(tmp_path: Path) -> None:
    table = geometry_rows("mixed").slice(1, 1)
    service, _, _ = geometry_service(tmp_path, table)
    result = service.validate_revision(validation_request(repair_mode="make_valid"), run_context())
    assert result.status == "valid_with_repairs"
    assert result.inspection.invalid_geometry_count == 0


def test_area_mismatch_blocks_normalized_promotion_and_quarantines(tmp_path: Path) -> None:
    service, publisher, _ = geometry_service(tmp_path, geometry_rows("valid"), expected_area_m2=1.0)
    result = service.validate_revision(validation_request(), run_context())
    assert result.status == "invalid"
    assert "AREA_MISMATCH" in result.inspection.warnings
    assert result.normalized_artifact is None
    assert result.rejected_artifact is not None
    assert len(publisher.paths) == 1


def test_dry_run_validates_without_writing_or_publishing(tmp_path: Path) -> None:
    service, publisher, _ = geometry_service(tmp_path, geometry_rows("valid"))
    result = service.validate_revision(validation_request(), run_context(dry_run=True))
    assert result.status == "valid"
    assert result.normalized_artifact is None
    assert not publisher.paths
    assert not (tmp_path / "artifacts").exists()


def test_duplicate_source_feature_ids_are_rejected(tmp_path: Path) -> None:
    table = pa.Table.from_pylist(
        [
            {"source_id": "same", "geometry": "POINT(-74 4)"},
            {"source_id": "same", "geometry": "POINT(-73 5)"},
        ]
    )
    with pytest.raises(ContractViolation, match="unique"):
        geometry_service(tmp_path, table)


def test_profile_exposes_version_boundary_and_comparability_caveats(tmp_path: Path) -> None:
    service, _, _ = geometry_service(tmp_path, geometry_rows("valid"))
    profile = service.build_profile("geo-la-union-antioquia", date(2020, 6, 1), read_context())
    assert profile.geography.code == "05400"
    assert profile.boundary_version
    assert profile.boundary_version.geography_version_id == "divipola-2020"
    assert "HISTORICAL_TERRITORIAL_VERSION" in profile.caveats
    assert "CROSS_PERIOD_COMPARABILITY_REQUIRES_VERSION_AWARE_ANALYSIS" in profile.caveats


def backbone_builder() -> CanonicalGeographyBackboneBuilder:
    return CanonicalGeographyBackboneBuilder()


def test_backbone_builds_evidence_linked_boundary_population_and_profile_projections() -> None:
    boundary_fixture = json.loads(
        (FIXTURES / "backbone-boundaries.json").read_text(encoding="utf-8")
    )
    population_fixture = json.loads(
        (FIXTURES / "backbone-population.json").read_text(encoding="utf-8")
    )
    boundaries = [
        BoundarySource(
            geography_version_id="divipola-2025",
            source_revision_id="revision-divipola-2025",
            level="department",
            records=boundary_fixture["departmental"],
        ),
        BoundarySource(
            geography_version_id="divipola-2025",
            source_revision_id="revision-divipola-2025",
            level="municipality",
            records=boundary_fixture["municipal"],
        ),
    ]
    backbone = backbone_builder().build(
        [bundles()[1]],
        boundaries=boundaries,
        population=population_fixture["observations"],
    )
    assert backbone.boundaries.num_rows == 3
    assert backbone.population.num_rows == 3
    assert backbone.profile.num_rows == len(backbone.units)
    assert backbone.profile.schema.field("code").type == pa.string()
    assert backbone.profile.schema.field("source_revision_ids").type == pa.list_(pa.string())
    profile = next(
        row
        for row in backbone.profile.to_pylist()
        if row["code"] == "05401" and row["population_series"] == "projection"
    )
    assert profile["population_value"] == 25000
    assert profile["population_source_revision_id"] == "revision-dane-population-2025"
    assert profile["evidence_ids"]
    assert profile["profile_hash"]


def test_backbone_preserves_historical_dates_and_emits_reused_code_crosswalk_issue() -> None:
    backbone = backbone_builder().build(
        bundles(),
        population=[
            PopulationObservation(
                geography_code="05400",
                geography_level="municipality",
                reference_date=date(2020, 1, 1),
                value=100,
                series="denominator",
                source_revision_id="revision-dane-2020",
            ),
            PopulationObservation(
                geography_code="05400",
                geography_level="municipality",
                reference_date=date(2025, 1, 1),
                value=200,
                series="projection",
                source_revision_id="revision-dane-2025",
            ),
        ],
    )
    rows = backbone.population.to_pylist()
    assert {row["code"] for row in rows} == {"05400"}
    assert {row["reference_date"] for row in rows} == {
        date(2020, 1, 1),
        date(2025, 1, 1),
    }
    issue = next(
        item for item in backbone.issues if item.issue_type == "CODE_REUSED_REQUIRES_CROSSWALK"
    )
    assert issue.details["candidate_geography_ids"] == [
        "geo-la-union-antioquia",
        "geo-villa-nueva",
    ]
    assert issue.evidence
    assert any(
        item.issue_type == "BOUNDARY_CHANGE_REQUIRES_CROSSWALK"
        and item.details["from_version_id"] == "divipola-2020"
        and item.details["to_version_id"] == "divipola-2025"
        for item in backbone.issues
    )


def test_backbone_never_merges_duplicate_boundary_or_population_rows() -> None:
    duplicate_boundaries = BoundarySource(
        geography_version_id="divipola-2025",
        source_revision_id="revision-divipola-2025",
        level="municipality",
        records=[
            {"source_id": "one", "code": "05401", "name": "La Unión"},
            {"source_id": "two", "code": "05401", "name": "La Unión"},
        ],
    )
    duplicate_population = [
        {
            "geography_version_id": "divipola-2025",
            "geography_code": "05401",
            "geography_level": "municipality",
            "reference_date": "2025-01-01",
            "population": 1,
            "series": "projection",
            "source_revision_id": "revision-dane-2025",
        },
        {
            "geography_version_id": "divipola-2025",
            "geography_code": "05401",
            "geography_level": "municipality",
            "reference_date": "2025-01-01",
            "population": 2,
            "series": "projection",
            "source_revision_id": "revision-dane-2025",
        },
    ]
    backbone = backbone_builder().build(
        [bundles()[1]],
        boundaries=[duplicate_boundaries],
        population=duplicate_population,
    )
    assert backbone.boundaries.num_rows == 0
    assert backbone.population.num_rows == 0
    assert {item.issue_type for item in backbone.issues} >= {
        "DUPLICATE_BOUNDARY_CODE",
        "DUPLICATE_POPULATION_OBSERVATION",
    }


def test_backbone_retains_proposed_crosswalks_but_only_marks_them_for_review() -> None:
    backbone = backbone_builder().build(bundles(), crosswalks=crosswalk_edges())
    assert len(backbone.crosswalks) == 3
    assert any(item.issue_type == "CROSSWALK_REVIEW_REQUIRED" for item in backbone.issues)
    assert (
        sum(
            row["review_status"] == "proposed"
            for row in backbone.to_arrow_tables()["geography_crosswalk"].to_pylist()
        )
        == 1
    )


def test_backbone_rejects_numeric_boundary_codes_before_zeroes_are_lost() -> None:
    source = BoundarySource(
        geography_version_id="divipola-2025",
        source_revision_id="revision-divipola-2025",
        level="municipality",
        records=pa.table(
            {"code": pa.array([5401], type=pa.int64()), "name": pa.array(["La Unión"])}
        ),
    )
    with pytest.raises(ContractViolation, match="leading zeroes"):
        backbone_builder().build([bundles()[1]], boundaries=[source])


def test_backbone_is_deterministic_for_input_order_and_exposes_p15_tables() -> None:
    fixture = json.loads((FIXTURES / "backbone-population.json").read_text(encoding="utf-8"))[
        "observations"
    ]
    left = backbone_builder().build([bundles()[1]], population=fixture)
    right = backbone_builder().build([bundles()[1]], population=list(reversed(fixture)))
    assert left.content_hash == right.content_hash
    assert left.profile.to_pylist() == right.profile.to_pylist()
    assert set(left.to_arrow_tables()) == {
        "geography_unit",
        "geography_version",
        "geography_identifier",
        "geography_boundary",
        "geography_population",
        "geography_profile",
        "geography_crosswalk",
        "geography_reconciliation_issue",
    }
