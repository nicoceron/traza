from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pyarrow as pa
import pytest

from cpdi_catalog_state import SQLiteCatalogState
from cpdi_contracts import (
    BatchLineage,
    CheckpointCandidate,
    ContractViolation,
    CursorPageRequest,
    DiscoveredResource,
    DiscoveryBatch,
    DiscoveryRequest,
    DltExtractionPlan,
    FetchRequest,
    HashRef,
    HostPolicy,
    HttpObservation,
    IntegrityFailure,
    ObjectKey,
    ObjectMetadata,
    OrphanRawObject,
    ParsedBatch,
    RawArtifactManifest,
    ReadContext,
    RunContext,
    SnapshotPlan,
    SourceAsset,
    SourceDescriptor,
    SourceInterpretation,
    TableContract,
    UnsupportedResource,
)
from cpdi_ingest import (
    DiscoveryRunner,
    DltAdapter,
    FetchedResponse,
    FetchReconciler,
    HostPolicyRegistry,
    ManagedHttpClient,
    RawPreservationService,
    SnapshotRunner,
)
from cpdi_ingest.runners import (
    _count_observation,
    _json_array_record_count,
    _snapshot_metadata,
    _validate_snapshot_execution_shape,
)
from cpdi_object_store import LocalFilesystemObjectStore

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


def run_context(key: str = "ingest-run-0001") -> RunContext:
    return RunContext(
        trace_id="trace-test",
        pipeline_run_id="pipeline-test",
        package_id="P07",
        idempotency_key=key,
        requested_by="pytest",
    )


def read_context() -> ReadContext:
    return ReadContext(trace_id="trace-test", principal_id="reader")


def source() -> SourceDescriptor:
    return SourceDescriptor(
        source_system_id="source-test",
        code="test",
        display_name="Test source",
        source_kind="web",
        base_urls=["https://data.example.test/"],
        authoritative_scope="public test fixtures",
        default_access_class="public",
        connector_version="1.0.0",
        supported_resource_kinds=["dataset"],
    )


def resource(external_id: str = "dataset-1") -> DiscoveredResource:
    digest = hashlib.sha256(external_id.encode()).hexdigest()
    return DiscoveredResource(
        source_system_id="source-test",
        external_id=external_id,
        canonical_url=f"https://data.example.test/{external_id}",
        resource_kind="dataset",
        title=f"Dataset {external_id}",
        parent_external_id=None,
        relation_type=None,
        source_metadata={"publisher": "fixture"},
        access_hint="public",
        fingerprint=HashRef(hex_digest=digest),
    )


def asset() -> SourceAsset:
    return SourceAsset(
        asset_id="asset-test",
        source_system_id="source-test",
        external_id="dataset-1",
        canonical_url="https://data.example.test/dataset-1",
        resource_kind="dataset",
        title="Dataset 1",
        access_class="public",
        materialization_tier=1,
        source_metadata={"publisher": "fixture"},
    )


def fetched(tmp_path: Path, body: bytes = b"id\n1\n") -> FetchedResponse:
    path = tmp_path / "fetch.part"
    path.write_bytes(body)
    request = FetchRequest(
        source_system_id="source-test",
        asset_id="asset-test",
        url="https://data.example.test/dataset-1.csv",
        host_policy_id="source-policy",
        expected_content_types=["text/csv"],
        idempotency_key="fetch-test-0001",
    )
    return FetchedResponse(
        request=request,
        observation=HttpObservation(
            request_url=request.url,
            final_url=request.url,
            status_code=200,
            retrieved_at=NOW,
            duration_ms=1,
            selected_headers={"content-type": "text/csv"},
            redirect_chain=[],
            content_signature=body[:32].hex(),
        ),
        local_spool_path=path,
        sha256=HashRef(hex_digest=hashlib.sha256(body).hexdigest()),
        size_bytes=len(body),
        detected_content_type="text/csv",
        classification="expected_data",
        warning_codes=[],
    )


def test_raw_preservation_is_immutable_deterministic_and_spool_safe(tmp_path: Path) -> None:
    store = LocalFilesystemObjectStore(tmp_path / "objects", clock=lambda: NOW)
    service = RawPreservationService(store, lambda _asset_id: asset(), tmp_path / "work")
    first_fetch = fetched(tmp_path)
    result = service.preserve(
        first_fetch.request,
        first_fetch,
        b'{"publisher":"fixture"}',
        run_context(),
    )

    assert not first_fetch.local_spool_path.exists()
    with store.open_reader(result.body) as reader:
        assert reader.read() == b"id\n1\n"
    with store.open_reader(result.manifest_ref) as reader:
        manifest_bytes = reader.read()
    persisted = RawArtifactManifest.model_validate_json(manifest_bytes)
    assert persisted == result.manifest
    assert result.manifest.body == result.body
    assert "authorization" not in manifest_bytes.decode().lower()

    second_fetch = fetched(tmp_path)
    replay = service.preserve(
        second_fetch.request,
        second_fetch,
        b'{"publisher":"fixture"}',
        run_context(),
    )
    assert replay == result

    changed = fetched(tmp_path)
    changed.local_spool_path.write_bytes(b"tampered")
    with pytest.raises(IntegrityFailure, match="spool artifact changed"):
        service.preserve(changed.request, changed, None, run_context())


class FixtureDiscoverer:
    descriptor = source()

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.received_scan_id: str | None = None

    async def discover(self, request: DiscoveryRequest):
        self.received_scan_id = str(request.scan_run_id)
        if self.fail:
            raise RuntimeError("fixture failure")
        yield DiscoveryBatch(
            items=[resource()],
            next_cursor=None,
            terminal=True,
            observations={"page": 1},
        )


def catalog(tmp_path: Path, store: LocalFilesystemObjectStore) -> SQLiteCatalogState:
    def validate(manifest: RawArtifactManifest) -> bool:
        try:
            store.open_reader(manifest.body).close()
            if manifest.source_metadata is not None:
                store.open_reader(manifest.source_metadata).close()
            return True
        except Exception:
            return False

    state = SQLiteCatalogState(
        tmp_path / "catalog.sqlite",
        clock=FixedClock(),
        id_factory=SequentialIds(),
        artifact_validator=validate,
    )
    state.initialize()
    with state.write(run_context("bootstrap-0001")) as session:
        session.source_systems.upsert_descriptor(source())
    return state


def test_discovery_runner_records_assets_and_terminal_failures(tmp_path: Path) -> None:
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    state = catalog(tmp_path, store)
    runner = DiscoveryRunner(state, clock=FixedClock())
    discoverer = FixtureDiscoverer()
    request = DiscoveryRequest(
        source_system_id="source-test",
        seed="fixture",
        scan_run_id="caller-id-is-replaced",
        max_items=10,
    )
    result = asyncio.run(runner.run(discoverer, request, run_context()))

    assert result.scan.status == "completed"
    assert result.discovered_count == 1
    assert result.terminal is True
    assert discoverer.received_scan_id == str(result.scan.scan_run_id)
    with state.read(read_context()) as session:
        discovered = session.assets.get_by_external_identity("source-test", "dataset-1")
        assert discovered is not None

    failed = asyncio.run(
        runner.run(
            FixtureDiscoverer(fail=True),
            request.model_copy(update={"scan_run_id": "another-id"}),
            run_context("discovery-fail-0001"),
        )
    )
    assert failed.scan.terminal_exception_count == 1
    assert failed.terminal is False
    assert failed.warnings == ["RUNTIMEERROR"]


def http_policy() -> HostPolicy:
    return HostPolicy(
        host_policy_id="source-policy",
        allowed_schemes={"https"},
        allowed_hosts={"data.example.test"},
        allowed_redirect_hosts=set(),
        max_concurrency=1,
        requests_per_second=100,
        burst=100,
        connect_timeout_seconds=1,
        read_timeout_seconds=1,
        max_response_bytes=1024,
        retryable_status_codes={429, 500},
        max_attempts=1,
        user_agent="cpdi-test/1.0",
    )


async def public_resolver(_host: str) -> list[str]:
    return ["93.184.216.34"]


class Planner:
    def __init__(self, asset_value: SourceAsset) -> None:
        self.asset = asset_value

    def plan_snapshot(self, asset_value: SourceAsset, previous):
        del previous
        return SnapshotPlan(
            asset_id=asset_value.asset_id,
            mode="full_snapshot",
            parts=[
                {
                    "part_id": "data",
                    "role": "data",
                    "request": {
                        "source_system_id": asset_value.source_system_id,
                        "asset_id": asset_value.asset_id,
                        "url": "https://data.example.test/data.csv",
                        "host_policy_id": "source-policy",
                        "expected_content_types": ["text/csv"],
                        "idempotency_key": "snapshot-fetch-0001",
                    },
                }
            ],
            checkpoint_candidate=CheckpointCandidate(kind="offset", value=1),
            replacement_suspected=False,
            access_class="public",
        )


class Interpreter:
    def interpret(self, manifest: RawArtifactManifest) -> SourceInterpretation:
        return SourceInterpretation(asset_id=manifest.asset_id, revision_id=manifest.revision_id)


def test_snapshot_execution_shape_fails_closed_before_partial_or_unreconciled_fetches() -> None:
    request = {
        "source_system_id": "source-test",
        "asset_id": "asset-test",
        "url": "https://data.example.test/data.json",
        "host_policy_id": "source-policy",
        "expected_content_types": ["application/json"],
        "idempotency_key": "snapshot-shape-test",
    }
    base = {
        "asset_id": "asset-test",
        "mode": "full_snapshot",
        "access_class": "PUBLIC",
    }

    with pytest.raises(ContractViolation) as zero:
        _validate_snapshot_execution_shape(SnapshotPlan(**base, parts=[]))
    assert zero.value.to_error_detail().code == "SNAPSHOT_ZERO_ROW_RECONCILIATION_REQUIRED"

    with pytest.raises(ContractViolation) as multipart:
        _validate_snapshot_execution_shape(
            SnapshotPlan(
                **base,
                parts=[
                    {"part_id": "data-1", "role": "data", "request": request},
                    {
                        "part_id": "data-2",
                        "role": "data",
                        "request": {**request, "idempotency_key": "snapshot-shape-test-2"},
                    },
                ],
            )
        )
    assert multipart.value.to_error_detail().code == "SNAPSHOT_MULTIPART_DATA_UNSUPPORTED"

    with pytest.raises(ContractViolation) as count:
        _validate_snapshot_execution_shape(
            SnapshotPlan(
                **base,
                parts=[
                    {
                        "part_id": "data",
                        "role": "data",
                        "request": request,
                        "expected_record_count": 1,
                    }
                ],
            )
        )
    assert count.value.to_error_detail().code == "SNAPSHOT_COUNT_RECONCILIATION_REQUIRED"

    _validate_snapshot_execution_shape(
        SnapshotPlan(
            **base,
            parts=[
                {
                    "part_id": "reconciliation-count",
                    "role": "metadata",
                    "parser_hint": "json",
                    "request": {
                        **request,
                        "idempotency_key": "snapshot-count-observation",
                    },
                },
                {
                    "part_id": "data",
                    "role": "data",
                    "parser_hint": "json",
                    "expected_record_count": 1,
                    "request": request,
                },
            ],
        )
    )

    _validate_snapshot_execution_shape(
        SnapshotPlan(
            **base,
            parts=[{"part_id": "data", "role": "data", "request": request}],
        )
    )


def test_count_observations_are_strict_and_json_array_count_is_incremental(
    tmp_path: Path,
) -> None:
    count_path = tmp_path / "count.json"
    count_path.write_text('[{"count":"2"}]', encoding="utf-8")
    data_path = tmp_path / "data.json"
    data_path.write_text(
        '[{"text":"comma, bracket ] and escape \\""}, {"nested":[1,2,3]}]',
        encoding="utf-8",
    )
    assert _count_observation(count_path) == 2
    assert _json_array_record_count(data_path) == 2

    count_path.write_text('[{"count":true}]', encoding="utf-8")
    with pytest.raises(ContractViolation) as invalid_count:
        _count_observation(count_path)
    assert invalid_count.value.to_error_detail().code == "SNAPSHOT_COUNT_OBSERVATION_INVALID"

    data_path.write_text('[{"id":1},]', encoding="utf-8")
    with pytest.raises(ContractViolation) as invalid_data:
        _json_array_record_count(data_path)
    assert invalid_data.value.to_error_detail().code == "SNAPSHOT_DATA_COUNT_INVALID"


class CountedJsonPlanner:
    def plan_snapshot(self, asset_value: SourceAsset, previous):
        del previous
        request = {
            "source_system_id": asset_value.source_system_id,
            "asset_id": asset_value.asset_id,
            "host_policy_id": "source-policy",
            "expected_content_types": ["application/json"],
        }
        return SnapshotPlan(
            asset_id=asset_value.asset_id,
            mode="full_snapshot",
            parts=[
                {
                    "part_id": "reconciliation-count",
                    "role": "metadata",
                    "parser_hint": "json",
                    "request": {
                        **request,
                        "url": "https://data.example.test/count.json",
                        "idempotency_key": "snapshot-count-fetch-0001",
                    },
                },
                {
                    "part_id": "data-page-000001",
                    "role": "data",
                    "parser_hint": "json",
                    "expected_record_count": 2,
                    "request": {
                        **request,
                        "url": "https://data.example.test/data.json",
                        "idempotency_key": "snapshot-data-fetch-0001",
                    },
                },
            ],
            checkpoint_candidate=CheckpointCandidate(kind="offset", value=2),
            replacement_suspected=False,
            access_class="public",
        )


@pytest.mark.parametrize(
    ("count_body", "data_body", "expected_code"),
    [
        (b'[{"count":"3"}]', b'[{"id":1},{"id":2}]', "SNAPSHOT_COUNT_MISMATCH"),
        (b'[{"count":true}]', b'[{"id":1},{"id":2}]', "SNAPSHOT_COUNT_OBSERVATION_INVALID"),
        (b'[{"count":"2"}]', b'[{"id":1},]', "SNAPSHOT_DATA_COUNT_INVALID"),
    ],
)
def test_count_reconciled_snapshot_preserves_evidence_and_never_checkpoints_failure(
    tmp_path: Path,
    count_body: bytes,
    data_body: bytes,
    expected_code: str,
) -> None:
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    state = catalog(tmp_path, store)
    with state.write(run_context("discover-counted-asset")) as session:
        scan = session.scans.begin_scan("source-test", "1.0.0", NOW)
        catalog_asset = session.assets.upsert_discovered(resource(), scan.scan_run_id)

    def load_asset(asset_id: str) -> SourceAsset:
        with state.read(read_context()) as session:
            return session.assets.get(asset_id)

    def response(request: httpx.Request) -> httpx.Response:
        body = count_body if request.url.path.endswith("count.json") else data_body
        return httpx.Response(200, headers={"Content-Type": "application/json"}, content=body)

    runner = SnapshotRunner(
        ManagedHttpClient(
            HostPolicyRegistry([http_policy()]),
            tmp_path / "spool",
            clock=FixedClock(),
            client=httpx.AsyncClient(transport=httpx.MockTransport(response)),
            resolver=public_resolver,
        ),
        RawPreservationService(store, load_asset, tmp_path / "work"),
        state,
    )
    with pytest.raises(ContractViolation) as failure:
        asyncio.run(
            runner.run(
                CountedJsonPlanner(),
                Interpreter(),
                catalog_asset,
                None,
                run_context("counted-snapshot-failure"),
            )
        )
    assert failure.value.to_error_detail().code == expected_code
    with state.read(read_context()) as session:
        checkpoint = session.checkpoints.get("source-test", catalog_asset.asset_id, "offset")
        revisions = session.assets.list_revisions(
            catalog_asset.asset_id, CursorPageRequest(limit=10)
        )
    assert checkpoint is None
    expected_revisions = 1 if expected_code == "SNAPSHOT_COUNT_OBSERVATION_INVALID" else 2
    assert len(revisions.items) == expected_revisions


def test_count_reconciled_snapshot_checkpoints_only_after_exact_match(tmp_path: Path) -> None:
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    state = catalog(tmp_path, store)
    with state.write(run_context("discover-counted-success")) as session:
        scan = session.scans.begin_scan("source-test", "1.0.0", NOW)
        catalog_asset = session.assets.upsert_discovered(resource(), scan.scan_run_id)

    def load_asset(asset_id: str) -> SourceAsset:
        with state.read(read_context()) as session:
            return session.assets.get(asset_id)

    def response(request: httpx.Request) -> httpx.Response:
        body = (
            b'[{"count":"2"}]'
            if request.url.path.endswith("count.json")
            else b'[{"id":1},{"id":2}]'
        )
        return httpx.Response(200, headers={"Content-Type": "application/json"}, content=body)

    runner = SnapshotRunner(
        ManagedHttpClient(
            HostPolicyRegistry([http_policy()]),
            tmp_path / "spool",
            clock=FixedClock(),
            client=httpx.AsyncClient(transport=httpx.MockTransport(response)),
            resolver=public_resolver,
        ),
        RawPreservationService(store, load_asset, tmp_path / "work"),
        state,
    )
    result = asyncio.run(
        runner.run(
            CountedJsonPlanner(),
            Interpreter(),
            catalog_asset,
            None,
            run_context("counted-snapshot-success"),
        )
    )
    assert result.checkpoint is not None
    assert result.warnings[-1] == "SNAPSHOT_COUNT_RECONCILED"
    assert len(result.evidence) == 2


def test_snapshot_orders_raw_catalog_interpretation_then_checkpoint_and_stops_on_failure(
    tmp_path: Path,
) -> None:
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    state = catalog(tmp_path, store)
    with state.write(run_context("discover-asset-0001")) as session:
        scan = session.scans.begin_scan("source-test", "1.0.0", NOW)
        catalog_asset = session.assets.upsert_discovered(resource(), scan.scan_run_id)

    def load_asset(asset_id: str) -> SourceAsset:
        with state.read(read_context()) as session:
            return session.assets.get(asset_id)

    raw = RawPreservationService(store, load_asset, tmp_path / "work")

    def success(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "text/csv"}, content=b"id\n1\n")

    http = ManagedHttpClient(
        HostPolicyRegistry([http_policy()]),
        tmp_path / "spool",
        clock=FixedClock(),
        client=httpx.AsyncClient(transport=httpx.MockTransport(success)),
        resolver=public_resolver,
    )
    runner = SnapshotRunner(http, raw, state)
    result = asyncio.run(
        runner.run(Planner(catalog_asset), Interpreter(), catalog_asset, None, run_context())
    )
    assert result.status == "created"
    assert result.checkpoint is not None
    assert result.checkpoint.committed_revision_id == result.revision.revision_id
    assert len(result.evidence) == 1

    def maintenance(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            content=b"Maintenance in progress",
        )

    failed_http = ManagedHttpClient(
        HostPolicyRegistry([http_policy()]),
        tmp_path / "spool-failed",
        clock=FixedClock(),
        client=httpx.AsyncClient(transport=httpx.MockTransport(maintenance)),
        resolver=public_resolver,
    )
    failed_runner = SnapshotRunner(failed_http, raw, state)
    with pytest.raises(ContractViolation, match="required snapshot part"):
        asyncio.run(
            failed_runner.run(
                Planner(catalog_asset),
                Interpreter(),
                catalog_asset,
                result.revision,
                run_context("snapshot-failure-0001"),
            )
        )
    with state.read(read_context()) as session:
        checkpoint = session.checkpoints.get("source-test", catalog_asset.asset_id, "offset")
        assert checkpoint is not None
        assert checkpoint.version == 0


def test_snapshot_metadata_does_not_persist_endpoint_json_values() -> None:
    request_values = {"token_like_value": "MUST NOT BE SNAPSHOTTED"}
    value = asset().model_copy(
        update={
            "source_metadata": {
                "publisher": "fixture",
                "normalized": {
                    "query_values": request_values,
                    "json_body": request_values,
                },
            }
        }
    )
    safe = _snapshot_metadata(value).decode("utf-8")
    assert "publisher" in safe
    assert "MUST NOT BE SNAPSHOTTED" not in safe
    assert "query_values" not in safe
    assert "json_body" not in safe


def test_reconciler_deletes_only_staging_and_can_register_verified_manifest(tmp_path: Path) -> None:
    store_root = tmp_path / "objects"
    store = LocalFilesystemObjectStore(store_root, clock=lambda: NOW)
    staging_file = tmp_path / "staging.bin"
    staging_file.write_bytes(b"temporary")
    staging_ref = store.put_file(
        staging_file,
        ObjectKey("staging/fetch-1"),
        ObjectMetadata(content_type="application/octet-stream"),
    )
    os.utime(store_root / "local" / "staging" / "fetch-1", (1, 1))

    service = RawPreservationService(store, lambda _asset_id: asset(), tmp_path / "work")
    fetch = fetched(tmp_path)
    preserved = service.preserve(fetch.request, fetch, None, run_context())
    raw_path = store_root / "local" / preserved.body.key.root
    os.utime(raw_path, (NOW.timestamp(), NOW.timestamp()))
    registered: list[str] = []

    def resolver(ref):
        if (
            ref.bucket == preserved.body.bucket
            and ref.key == preserved.body.key
            and ref.sha256 == preserved.body.sha256
            and ref.size_bytes == preserved.body.size_bytes
        ):
            return preserved.manifest_ref.key, preserved.manifest
        return None

    reconciler = FetchReconciler(
        store,
        clock=FixedClock(),
        manifest_resolver=resolver,
        manifest_registrar=lambda manifest, _context: registered.append(str(manifest.revision_id)),
    )
    orphans = reconciler.find_orphans(NOW + timedelta(days=1), 20)
    staging = next(item for item in orphans if item.object_ref.key == staging_ref.key)
    raw = next(item for item in orphans if item.object_ref.key == preserved.body.key)

    assert reconciler.reconcile(staging, run_context()).action == "staging_deleted"
    assert not store.exists(staging_ref.key)
    raw_result = reconciler.reconcile(raw, run_context())
    assert raw_result.action == "catalog_registered"
    assert registered == [str(preserved.manifest.revision_id)]
    assert store.exists(preserved.body.key)

    unknown = OrphanRawObject(
        object_ref=preserved.body,
        expected_manifest_key=None,
        source_system_id=None,
        asset_id=None,
        first_observed_at=NOW,
        classification="unknown",
    )
    assert reconciler.reconcile(unknown, run_context()).action == "retained_for_review"
    assert store.exists(preserved.body.key)


def table_contract() -> TableContract:
    return TableContract(
        contract_id="contract-test",
        contract_version="1.0",
        zone="bronze",
        table_name="test_rows",
        owner_package_id="P07",
        columns=[],
        key_columns=[],
        partition_columns=[],
        write_mode="append",
        source_dependencies=["source-test"],
        quality_rule_ids=[],
    )


def test_dlt_adapter_is_explicit_and_enforces_contract_and_lineage() -> None:
    contract = table_contract()
    plan = DltExtractionPlan(
        source_system_id="source-test",
        asset_id="asset-test",
        source_revision_id="revision-test",
        resource_name="rows",
        table_contract=contract,
        incremental_cursor=None,
        options={},
    )
    lineage = BatchLineage(
        source_asset_id="asset-test",
        source_revision_id="revision-test",
        source_file_key="raw/file",
        source_row_start=0,
        source_row_end=0,
        parser_id="dlt",
        parser_version="1",
        pipeline_run_id="pipeline-test",
    )
    parsed = ParsedBatch(contract=contract, batch=pa.record_batch([]), lineage=lineage)
    adapter = DltAdapter(
        {"source-test": frozenset({"dataset"})},
        executor=lambda _plan, _context: [parsed],
    )
    assert adapter.is_enabled_for("source-test", "dataset")
    assert list(adapter.execute(plan, run_context())) == [parsed]

    disabled = DltAdapter()
    with pytest.raises(UnsupportedResource):
        list(disabled.execute(plan, run_context()))

    bad_lineage = lineage.model_copy(update={"source_revision_id": "wrong"})
    invalid = DltAdapter(
        executor=lambda _plan, _context: [ParsedBatch(contract, parsed.batch, bad_lineage)]
    )
    with pytest.raises(ContractViolation, match="lineage"):
        list(invalid.execute(plan, run_context()))
