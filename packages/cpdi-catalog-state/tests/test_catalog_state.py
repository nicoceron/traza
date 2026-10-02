from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cpdi_catalog_state import SQLiteCatalogQueryService, SQLiteCatalogState
from cpdi_contracts import (
    AssetAssertionCandidate,
    CatalogAssetDetailOptions,
    CatalogSearchRequest,
    CheckpointCandidate,
    Conflict,
    ContractViolation,
    CoverageBucket,
    CoverageQuery,
    CursorPageRequest,
    DiscoveredResource,
    HashRef,
    IntegrityFailure,
    MaterializationBeginRequest,
    MutationContext,
    RawArtifactManifest,
    ReadContext,
    ReviewAssertionRequest,
    SearchIndexManifest,
    SourceDescriptor,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "contracts" / "valid"
MIGRATIONS = ROOT / "migrations" / "catalog"
NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class FixedClock:
    def __init__(self) -> None:
        self.value = NOW

    def now_utc(self) -> datetime:
        value = self.value
        self.value += timedelta(microseconds=1)
        return value


class SequentialIds:
    def __init__(self) -> None:
        self.value = 0

    def new_uuid(self) -> str:
        self.value += 1
        return f"{self.value:08d}"


def fixture(model: type, name: str):
    return model.model_validate_json((FIXTURES / f"{name}.json").read_text())


def read_context() -> ReadContext:
    return ReadContext(trace_id="trace-test", principal_id="reader")


def mutation_context(key: str = "mutation-0001") -> MutationContext:
    return MutationContext(
        trace_id="trace-test",
        principal_id="operator",
        purpose_code="catalog-maintenance",
        idempotency_key=key,
    )


def source() -> SourceDescriptor:
    return SourceDescriptor(
        source_system_id="source-test",
        code="test",
        display_name="Test source",
        source_kind="socrata",
        base_urls=["https://example.com/"],
        authoritative_scope="public test data",
        default_access_class="public",
        connector_version="1.0.0",
        supported_resource_kinds=["dataset"],
    )


def resource() -> DiscoveredResource:
    return DiscoveredResource(
        source_system_id="source-test",
        external_id="abcd-1234",
        canonical_url="https://example.com/d/abcd-1234",
        resource_kind="dataset",
        title="Employment by department",
        parent_external_id=None,
        relation_type=None,
        source_metadata={"publisher": "DANE"},
        access_hint="public",
        fingerprint=HashRef(hex_digest="1" * 64),
    )


def make_state(tmp_path: Path, *, migration_dir: Path | None = None) -> SQLiteCatalogState:
    return SQLiteCatalogState(
        tmp_path / "catalog.sqlite",
        clock=FixedClock(),
        id_factory=SequentialIds(),
        artifact_validator=lambda _manifest: True,
        migrations_dir=migration_dir,
    )


def seed_asset(state: SQLiteCatalogState):
    with state.write(mutation_context("seed-source-0001")) as session:
        session.source_systems.upsert_descriptor(source())
        scan = session.scans.begin_scan("source-test", "1.0.0", NOW)
        session.scans.record_observation(scan.scan_run_id, resource())
        asset = session.assets.upsert_discovered(resource(), scan.scan_run_id)
    return scan, asset


def manifest_for(asset_id: str, revision_id: str = "rev-test") -> RawArtifactManifest:
    base = fixture(RawArtifactManifest, "RawArtifactManifest")
    body = base.body.model_copy(update={"sha256": HashRef(hex_digest="2" * 64), "size_bytes": 20})
    return base.model_copy(
        update={
            "source_system_id": "source-test",
            "asset_id": asset_id,
            "revision_id": revision_id,
            "external_id": "abcd-1234",
            "canonical_url": base.canonical_url,
            "retrieved_at": NOW,
            "source_updated_at": NOW,
            "body": body,
            "scan_run_id": "scan-test",
            "pipeline_run_id": "pipeline-test",
        }
    )


def test_migrations_from_empty_are_idempotent_and_integrity_passes(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    first = state.initialize()
    second = state.initialize()

    assert first.database == "catalog"
    assert [item.migration_id for item in first.applied] == ["p04_0001", "p04_0002", "p04_0003"]
    assert second.applied == []
    assert second.prior_version == "p04_0003"
    assert state.integrity_check().status == "pass"

    with sqlite3.connect(tmp_path / "catalog.sqlite") as connection:
        assert (
            connection.execute("PRAGMA foreign_keys = ON")
            .execute("PRAGMA foreign_keys")
            .fetchone()[0]
            == 1
        )


def test_migration_checksum_drift_is_a_hard_failure(tmp_path: Path) -> None:
    migration_dir = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, migration_dir)
    state = make_state(tmp_path, migration_dir=migration_dir)
    state.initialize()
    path = migration_dir / "p04_0001__catalog_state.sql"
    path.write_text(path.read_text() + "\n-- drift\n")

    with pytest.raises(IntegrityFailure) as error:
        state.initialize()
    assert error.value.to_error_detail().code == "MIGRATION_CHECKSUM_DRIFT"


def test_catalog_round_trip_search_coverage_and_session_expiry(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.initialize()
    scan, asset = seed_asset(state)

    with state.write(mutation_context("finish-scan-0001")) as session:
        completed = session.scans.finish_scan(
            scan.scan_run_id,
            CoverageBucket(dimensions={}, discovered=1, classified=1, inaccessible=0, unresolved=0),
            NOW + timedelta(minutes=1),
        )
        assert completed.status == "completed"

    query = SQLiteCatalogQueryService(state, clock=FixedClock())
    result = query.search_assets(CatalogSearchRequest(query="employment", limit=10), read_context())
    assert [item.asset_id for item in result.items] == [asset.asset_id]
    assert query.coverage(CoverageQuery(), read_context()).totals.discovered == 1
    assert (
        query.get_asset(asset.asset_id, CatalogAssetDetailOptions(), read_context()).asset == asset
    )

    with state.read(read_context()) as session:
        retained = session.assets
        assert retained.get(asset.asset_id) == asset
        with pytest.raises(ContractViolation) as mutation_error:
            retained.mark_missing(asset.asset_id, scan.scan_run_id)
        assert mutation_error.value.to_error_detail().code == "READ_SESSION_MUTATION"
    with pytest.raises(ContractViolation) as closed_error:
        retained.get(asset.asset_id)
    assert closed_error.value.to_error_detail().code == "SESSION_CLOSED"


def test_coverage_does_not_add_repeated_scans_or_hide_new_incomplete_attempts(
    tmp_path: Path,
) -> None:
    state = make_state(tmp_path)
    state.initialize()
    first, _asset = seed_asset(state)
    counts = CoverageBucket(dimensions={}, discovered=1, classified=1, inaccessible=0, unresolved=0)
    with state.write(mutation_context("coverage-second-scan")) as session:
        session.scans.finish_scan(first.scan_run_id, counts, NOW + timedelta(minutes=1))
        second = session.scans.begin_scan("source-test", "2.0.0", NOW + timedelta(minutes=2))
        session.scans.record_observation(second.scan_run_id, resource())
        session.scans.finish_scan(second.scan_run_id, counts, NOW + timedelta(minutes=3))
    query = SQLiteCatalogQueryService(state, clock=FixedClock())
    result = query.coverage(CoverageQuery(), read_context())
    assert result.scan_run_ids == [second.scan_run_id]
    assert result.totals.discovered == 1
    assert result.buckets[0].dimensions["scanner_version"] == "2.0.0"
    assert result.buckets[0].dimensions["status"] == "completed"
    assert result.warnings == ["COVERAGE_SCAN_COUNTS_NOT_UNIQUE_RESOURCES"]
    historical = query.coverage(CoverageQuery(scan_run_id=first.scan_run_id), read_context())
    assert historical.scan_run_ids == [first.scan_run_id]
    assert historical.buckets[0].dimensions["scanner_version"] == "1.0.0"
    with state.write(mutation_context("coverage-incomplete")) as session:
        latest = session.scans.begin_scan("source-test", "3.0.0", NOW + timedelta(minutes=4))
        session.scans.record_observation(latest.scan_run_id, resource())
    current = query.coverage(CoverageQuery(), read_context())
    assert current.scan_run_ids == [latest.scan_run_id]
    assert current.buckets[0].dimensions["status"] == "running"
    assert "COVERAGE_INCOMPLETE_SCAN" in current.warnings
    assert "COVERAGE_COUNTS_UNFINALIZED" in current.warnings
    assert current.totals.dimensions["finalized_scans"] == "0"
    assert current.totals.dimensions["unfinalized_scans"] == "1"
    assert current.buckets[0].dimensions["counters_finalized"] == "false"
    assert current.buckets[0].dimensions["terminal_exceptions"] == ""


@pytest.mark.parametrize(
    "dimension", ["publisher_ids", "resource_kinds", "statuses", "access_classes"]
)
def test_coverage_never_silently_ignores_unavailable_dimensions(
    tmp_path: Path, dimension: str
) -> None:
    state = make_state(tmp_path)
    state.initialize()
    seed_asset(state)
    query = SQLiteCatalogQueryService(state, clock=FixedClock())
    with pytest.raises(ContractViolation) as error:
        query.coverage(
            CoverageQuery.model_validate({dimension: ["requested-filter"]}), read_context()
        )
    assert error.value.to_error_detail().code == "COVERAGE_FILTER_UNSUPPORTED"


def test_exact_canonical_aliases_are_superseded_without_deleting_unique_assets(
    tmp_path: Path,
) -> None:
    state = make_state(tmp_path)
    state.initialize()
    _scan, canonical = seed_asset(state)
    legacy_source = source().model_copy(
        update={
            "source_system_id": "source-legacy",
            "code": "legacy",
            "display_name": "Legacy catalog",
        }
    )
    duplicate = resource().model_copy(
        update={"source_system_id": "source-legacy", "external_id": "legacy-duplicate"}
    )
    unique = duplicate.model_copy(
        update={
            "external_id": "legacy-unique",
            "canonical_url": "https://example.com/d/legacy-unique",
            "title": "Unique legacy map",
            "resource_kind": "map",
        }
    )
    stale = duplicate.model_copy(
        update={
            "external_id": "legacy-stale",
            "canonical_url": "https://example.com/d/legacy-stale",
            "title": "Withdrawn legacy dataset",
        }
    )
    with state.write(mutation_context("seed-legacy-0001")) as session:
        session.source_systems.upsert_descriptor(legacy_source)
        scan = session.scans.begin_scan("source-legacy", "legacy-v1", NOW)
        for item in (duplicate, unique, stale):
            session.scans.record_observation(scan.scan_run_id, item)
            session.assets.upsert_discovered(item, scan.scan_run_id)
        assert session.assets.reconcile_canonical_assets(
            "source-legacy",
            "source-test",
            "EXACT_CANONICAL_URL_ALIAS",
            ["dataset"],
        ) == {"superseded": 1, "missing": 1}
        assert session.assets.reconcile_canonical_assets(
            "source-legacy",
            "source-test",
            "EXACT_CANONICAL_URL_ALIAS",
            ["dataset"],
        ) == {"superseded": 0, "missing": 0}

    query = SQLiteCatalogQueryService(state, clock=FixedClock())
    default = query.search_assets(CatalogSearchRequest(query="employment"), read_context())
    assert [item.asset_id for item in default.items] == [canonical.asset_id]
    superseded = query.search_assets(
        CatalogSearchRequest(
            query="employment",
            source_system_ids=["source-legacy"],
            statuses=["superseded"],
        ),
        read_context(),
    )
    assert len(superseded.items) == 1
    assert superseded.items[0].status == "superseded"
    missing = query.search_assets(
        CatalogSearchRequest(
            query="withdrawn legacy dataset",
            source_system_ids=["source-legacy"],
            statuses=["missing"],
        ),
        read_context(),
    )
    assert len(missing.items) == 1
    assert missing.items[0].status == "missing"
    unique_result = query.search_assets(
        CatalogSearchRequest(query="unique legacy map"), read_context()
    )
    assert len(unique_result.items) == 1
    assert unique_result.items[0].source_system_id == "source-legacy"


def test_optimistic_lock_and_single_writer_rollback(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.initialize()
    _scan, asset = seed_asset(state)

    with state.write(mutation_context("tier-00000001")) as session:
        changed = session.assets.set_materialization_tier(asset.asset_id, 2, "high value", 0)
        assert changed.materialization_tier == 2
    with state.write(mutation_context("tier-00000002")) as session:
        with pytest.raises(Conflict) as error:
            session.assets.set_materialization_tier(asset.asset_id, 3, "stale", 0)
        assert error.value.to_error_detail().code == "VERSION_CONFLICT"

    with pytest.raises(RuntimeError):
        with state.write(mutation_context("rollback-00001")) as session:
            session.revisions.register_raw_revision(manifest_for(asset.asset_id))
            session.checkpoints.compare_and_set(
                "source-test",
                asset.asset_id,
                "updated_at",
                None,
                CheckpointCandidate(kind="updated_at", value="2026-08-27"),
                "rev-test",
            )
            raise RuntimeError("force rollback")
    with state.read(read_context()) as session:
        assert session.revisions.get_current(asset.asset_id) is None
        assert session.checkpoints.get("source-test", asset.asset_id, "updated_at") is None


def test_revision_checkpoint_assertion_and_event_lineage(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.initialize()
    _scan, asset = seed_asset(state)
    with state.write(mutation_context("lineage-00001")) as session:
        revision = session.revisions.register_raw_revision(manifest_for(asset.asset_id))
        checkpoint = session.checkpoints.compare_and_set(
            "source-test",
            asset.asset_id,
            "updated_at",
            None,
            CheckpointCandidate(kind="updated_at", value="2026-08-27", overlap_value=None),
            revision.revision_id,
        )
        assertion = session.assertions.append(
            AssetAssertionCandidate(
                field_path="title",
                value="Employment",
                assertion_type="SOURCE",
                confidence=1,
                evidence=[],
            ),
            revision.revision_id,
        )
        review = session.assertions.record_review(
            assertion.assertion_id,
            ReviewAssertionRequest(decision="approve", reason="Source verified", evidence=[]),
            [],
        )
        event = session.events.append("verified", "asset", str(asset.asset_id), {"ok": True})

    assert checkpoint.version == 0
    assert review.reviewer_id == "operator"
    assert event.payload_hash.hex_digest
    with state.read(read_context()) as session:
        assert session.revisions.get_current(asset.asset_id) == revision
        assert session.assertions.list_for_asset(asset.asset_id) == [assertion]
        assert session.events.list_for_object(
            "asset", str(asset.asset_id), CursorPageRequest(limit=10)
        ).items == [event]


def test_materialization_and_search_pointer_idempotency(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.initialize()
    request = MaterializationBeginRequest(
        table_contract_id="table-test",
        table_contract_version="1.0",
        partition_values={"department": "11"},
        source_revision_ids=["rev-test"],
        pipeline_run_id="pipeline-test",
        idempotency_key="materialization-0001",
    )
    build = SearchIndexManifest(
        index_name="documents",
        index_version="v1",
        source_table_snapshot_id="snapshot-1",
        source_row_count=10,
        indexed_row_count=10,
        fts_columns=["text"],
        vector_column=None,
        embedding_model=None,
        embedding_dimensions=None,
        object_prefix="search/documents/v1/",
        manifest_hash=HashRef(hex_digest="3" * 64),
        built_at=NOW,
    )
    with state.write(mutation_context("projection-0001")) as session:
        first = session.materializations.begin(request)
        replay = session.materializations.begin(request)
        assert replay.materialization_id == first.materialization_id
        session.search_indexes.register_build(build)
        promoted = session.search_indexes.promote("documents", "v1", None)
        assert promoted.status == "current"
    with state.read(read_context()) as session:
        assert session.search_indexes.current("documents") == promoted


def test_concurrent_reader_observes_committed_snapshot_during_writer(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.initialize()
    _scan, asset = seed_asset(state)
    with state.read(read_context()) as reader:
        assert reader.assets.get(asset.asset_id).materialization_tier == 0
        with state.write(mutation_context("concurrent-0001")) as writer:
            writer.assets.set_materialization_tier(asset.asset_id, 1, "promote", 0)
        # The existing read transaction is a stable WAL snapshot.
        assert reader.assets.get(asset.asset_id).materialization_tier == 0
    with state.read(read_context()) as reader:
        assert reader.assets.get(asset.asset_id).materialization_tier == 1


def test_failed_artifact_validation_prevents_revision_write(tmp_path: Path) -> None:
    state = SQLiteCatalogState(
        tmp_path / "catalog.sqlite",
        clock=FixedClock(),
        id_factory=SequentialIds(),
        artifact_validator=lambda _manifest: False,
    )
    state.initialize()
    _scan, asset = seed_asset(state)
    with state.write(mutation_context("invalid-raw-0001")) as session:
        with pytest.raises(IntegrityFailure) as error:
            session.revisions.register_raw_revision(manifest_for(asset.asset_id))
        assert error.value.to_error_detail().code == "RAW_ARTIFACT_INTEGRITY_FAILED"


def test_migration_file_header_is_exact() -> None:
    first_lines = (MIGRATIONS / "p04_0001__catalog_state.sql").read_text().splitlines()[:5]
    assert first_lines == [
        "-- database: catalog",
        "-- package: P04",
        "-- migration: p04_0001",
        "-- depends-on: none",
        "-- reversible: no",
    ]
    second_lines = (
        (MIGRATIONS / "p04_0002__canonical_asset_reconciliation.sql").read_text().splitlines()[:5]
    )
    assert second_lines == [
        "-- database: catalog",
        "-- package: P04",
        "-- migration: p04_0002",
        "-- depends-on: p04_0001",
        "-- reversible: no",
    ]
    assert json.loads((FIXTURES / "CatalogScan.json").read_text())
