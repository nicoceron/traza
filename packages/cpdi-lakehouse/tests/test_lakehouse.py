from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cpdi_contracts import (
    ApprovedView,
    BatchLineage,
    ColumnContract,
    ContractViolation,
    HashRef,
    LakeCommitRequest,
    ParsedBatch,
    ReadContext,
    RunContext,
    SpatialTransformPlan,
    TableContract,
)
from cpdi_lakehouse import DuckLakeRuntime, schema_hash

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = ROOT / "migrations" / "ducklake"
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


def table_contract(write_mode: str = "replace_snapshot") -> TableContract:
    return TableContract(
        contract_id=f"employment-{write_mode}",
        contract_version="1.0",
        zone="bronze",
        table_name=f"bronze.employment_{write_mode}",
        owner_package_id="P09",
        columns=[
            ColumnContract(name="id", logical_type="int64", nullable=False, description="Row ID"),
            ColumnContract(
                name="department",
                logical_type="string",
                nullable=False,
                description="Department code",
            ),
        ],
        key_columns=["id"],
        partition_columns=[],
        write_mode=write_mode,
        source_dependencies=[],
        quality_rule_ids=[],
    )


def approved_view(contract: TableContract) -> ApprovedView:
    return ApprovedView(
        view_name="gold.employment",
        owner_package_id="P15",
        contract_version="1.0",
        allowed_roles=["analyst", "viewer"],
        columns=contract.columns,
        max_default_rows=1000,
        evidence_columns=["id"],
    )


def runtime(
    tmp_path: Path,
    contract: TableContract,
    *,
    migrations_dir: Path | None = None,
) -> DuckLakeRuntime:
    return DuckLakeRuntime(
        tmp_path / "ducklake_catalog.sqlite",
        tmp_path / "lake-data",
        table_contracts=[contract],
        approved_views=[approved_view(contract)],
        clock=FixedClock(),
        id_factory=SequentialIds(),
        migrations_dir=migrations_dir,
        memory_limit_mb=256,
        threads=1,
        temporary_directory=tmp_path / "tmp",
    )


def run_context(pipeline: str = "pipeline-1") -> RunContext:
    return RunContext(
        trace_id="trace-1",
        pipeline_run_id=pipeline,
        package_id="P06",
        idempotency_key=f"context-{pipeline}",
        requested_by="test",
    )


def batch(
    contract: TableContract,
    rows: list[tuple[int, str]],
    *,
    revision: str = "revision-1",
    pipeline: str = "pipeline-1",
) -> ParsedBatch:
    arrow = pa.record_batch(
        [
            pa.array([row[0] for row in rows], type=pa.int64()),
            pa.array([row[1] for row in rows], type=pa.string()),
        ],
        names=["id", "department"],
    )
    return ParsedBatch(
        contract=contract,
        batch=arrow,
        lineage=BatchLineage(
            source_asset_id="asset-1",
            source_revision_id=revision,
            source_file_key="raw/source/body",
            source_row_start=0,
            source_row_end=len(rows),
            parser_id="csv",
            parser_version="1.0",
            pipeline_run_id=pipeline,
        ),
    )


def request(
    contract: TableContract,
    parsed: ParsedBatch,
    *,
    key: str = "commit-idempotency-1",
) -> LakeCommitRequest:
    return LakeCommitRequest(
        idempotency_key=key,
        table_contract_id=contract.contract_id,
        table_contract_version=contract.contract_version,
        target_table=contract.table_name,
        write_mode=contract.write_mode,
        source_revision_ids=[parsed.lineage.source_revision_id],
        partition_values={},
        expected_schema_hash=schema_hash(parsed.batch.schema),
        pipeline_run_id=parsed.lineage.pipeline_run_id,
    )


def test_ducklake_migrations_are_idempotent_and_checksum_verified(tmp_path: Path) -> None:
    contract = table_contract()
    lake = runtime(tmp_path, contract)
    first = lake.initialize(run_context())
    second = lake.initialize(run_context())
    assert first[0].applied
    assert not second[0].applied
    assert lake.migration_runner.integrity_check().status == "pass"


def test_migration_checksum_drift_fails(tmp_path: Path) -> None:
    migration_dir = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, migration_dir)
    lake = runtime(tmp_path, table_contract(), migrations_dir=migration_dir)
    lake.initialize(run_context())
    migration = migration_dir / "p06_0001__bootstrap.sql"
    migration.write_text(migration.read_text() + "\n-- drift\n")
    assert lake.migration_runner.integrity_check().status == "fail"


def test_commit_read_fresh_process_and_idempotent_replay(tmp_path: Path) -> None:
    contract = table_contract()
    lake = runtime(tmp_path, contract)
    lake.initialize(run_context())
    parsed = batch(contract, [(1, "11"), (2, "05")])
    commit_request = request(contract, parsed)
    first = lake.commit_service.commit(commit_request, [parsed], run_context())
    replay = lake.commit_service.commit(commit_request, [], run_context())
    assert replay == first

    fresh = runtime(tmp_path, contract)
    with fresh.reader_factory.open(ReadContext(trace_id="read-1"), purpose="query") as reader:
        rows = reader.execute_arrow(
            f"SELECT * FROM lake.{contract.table_name} ORDER BY id"  # noqa: S608
        ).to_pylist()
        snapshot = reader.current_snapshot(contract.table_name)
        assert rows == [{"id": 1, "department": "11"}, {"id": 2, "department": "05"}]
        assert snapshot.row_count == 2
        assert reader.describe_view("gold.employment").owner_package_id == "P15"


def test_schema_mismatch_and_failed_commit_leave_previous_snapshot(tmp_path: Path) -> None:
    contract = table_contract()
    lake = runtime(tmp_path, contract)
    lake.initialize(run_context())
    original = batch(contract, [(1, "11")])
    lake.commit_service.commit(request(contract, original), [original], run_context())

    wrong_arrow = pa.record_batch(
        [pa.array([2], type=pa.int64()), pa.array([5], type=pa.int64())],
        names=["id", "department"],
    )
    wrong = ParsedBatch(contract=contract, batch=wrong_arrow, lineage=original.lineage)
    bad_request = request(contract, original, key="commit-idempotency-2")
    with pytest.raises(ContractViolation):
        lake.commit_service.commit(bad_request, [original, wrong], run_context())

    with lake.reader_factory.open(ReadContext(trace_id="read-2"), purpose="query") as reader:
        assert reader.execute_arrow(
            f"SELECT * FROM lake.{contract.table_name}"  # noqa: S608
        ).to_pylist() == [{"id": 1, "department": "11"}]


def test_atomic_multi_partition_commit_rolls_back_every_partition_on_failure(
    tmp_path: Path,
) -> None:
    contract = table_contract("replace_partition").model_copy(
        update={"partition_columns": ["department"]}
    )
    lake = runtime(tmp_path, contract)
    lake.initialize(run_context())
    first = batch(contract, [(1, "11")], revision="revision-11")
    second = batch(contract, [(2, "05")], revision="revision-05")
    first_request = request(contract, first, key="atomic-partition-11").model_copy(
        update={"partition_values": {"department": "11"}}
    )
    second_request = request(contract, second, key="atomic-partition-05").model_copy(
        update={"partition_values": {"department": "05"}}
    )

    results = lake.commit_service.commit_many(
        ((first_request, (first,)), (second_request, (second,))), run_context()
    )
    assert [result.rows_written for result in results] == [1, 1]

    replacement = batch(contract, [(3, "11")], revision="revision-11-new")
    replacement_request = request(contract, replacement, key="atomic-partition-11-new").model_copy(
        update={"partition_values": {"department": "11"}}
    )
    wrong_arrow = pa.record_batch(
        [pa.array([4], type=pa.int64()), pa.array([5], type=pa.int64())],
        names=["id", "department"],
    )
    wrong = ParsedBatch(contract=contract, batch=wrong_arrow, lineage=second.lineage)
    wrong_request = request(contract, second, key="atomic-partition-05-bad").model_copy(
        update={"partition_values": {"department": "05"}}
    )

    with pytest.raises(ContractViolation):
        lake.commit_service.commit_many(
            ((replacement_request, (replacement,)), (wrong_request, (wrong,))),
            run_context(),
        )

    with lake.reader_factory.open(ReadContext(trace_id="read-atomic"), purpose="query") as reader:
        assert reader.execute_arrow(
            f"SELECT * FROM lake.{contract.table_name} ORDER BY id"  # noqa: S608
        ).to_pylist() == [
            {"id": 1, "department": "11"},
            {"id": 2, "department": "05"},
        ]


def test_reader_rejects_mutation_and_expires(tmp_path: Path) -> None:
    contract = table_contract()
    lake = runtime(tmp_path, contract)
    lake.initialize(run_context())
    with lake.reader_factory.open(ReadContext(trace_id="read-3"), purpose="query") as reader:
        retained = reader
        with pytest.raises(ContractViolation):
            reader.execute_arrow("DROP TABLE lake.bronze.anything")
    with pytest.raises(ContractViolation) as error:
        retained.execute_arrow("SELECT 1")
    assert error.value.to_error_detail().code == "SESSION_CLOSED"


def test_two_writers_are_serialized_without_corruption(tmp_path: Path) -> None:
    contract = table_contract("append")
    lake = runtime(tmp_path, contract)
    lake.initialize(run_context())

    def commit_one(index: int):
        revision = f"revision-{index}"
        pipeline = f"pipeline-{index}"
        parsed = batch(
            contract,
            [(index, f"{index:02d}")],
            revision=revision,
            pipeline=pipeline,
        )
        return lake.commit_service.commit(
            request(contract, parsed, key=f"writer-commit-{index}"),
            [parsed],
            run_context(pipeline),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(commit_one, [1, 2]))
    assert len({result.commit_id for result in results}) == 2
    with lake.reader_factory.open(ReadContext(trace_id="read-4"), purpose="query") as reader:
        assert reader.execute_arrow(
            f"SELECT count(*) AS count FROM lake.{contract.table_name}"  # noqa: S608
        ).column("count").to_pylist() == [2]


def test_spatial_validity_normalization_and_geoparquet_round_trip(tmp_path: Path) -> None:
    contract = table_contract()
    lake = runtime(tmp_path, contract)
    source = pa.table(
        {
            "id": [1, 2, 3],
            "geometry": [
                "POINT (1 2)",
                "POLYGON ((0 0, 2 2, 0 2, 2 0, 0 0))",
                "not geometry",
            ],
        }
    )
    inspected = lake.spatial.inspect(source, "geometry", "EPSG:4326")
    assert inspected.row_count == 3
    assert inspected.null_geometry_count == 1
    assert inspected.invalid_geometry_count == 1

    transformed = lake.spatial.normalize_to_epsg4326(
        source,
        SpatialTransformPlan(
            geometry_column="geometry",
            source_crs="EPSG:4326",
            repair_mode="reject_invalid",
        ),
    )
    assert transformed.table.num_rows == 1
    assert transformed.rejected_count == 2
    artifact = lake.spatial.write_geoparquet(transformed, tmp_path / "exchange.parquet")
    assert artifact.row_count == 1
    metadata = pq.read_schema(artifact.local_path).metadata
    assert metadata is not None
    geo = metadata[b"geo"].decode()
    assert '"version":"1.1.0"' in geo
    assert '"authority":"OGC"' in geo


def test_approved_view_registry_is_role_scoped_and_hashed(tmp_path: Path) -> None:
    contract = table_contract()
    lake = runtime(tmp_path, contract)
    assert lake.approved_views.list_for_roles(["viewer"])[0].view_name == "gold.employment"
    assert lake.approved_views.list_for_roles(["unknown"]) == ()
    assert lake.approved_views.registry_hash().hex_digest != "0" * 64
    with pytest.raises(ContractViolation):
        DuckLakeRuntime(
            tmp_path / "bad.sqlite",
            tmp_path / "bad-data",
            table_contracts=[contract],
            approved_views=[
                approved_view(contract).model_copy(update={"view_name": "bronze.private"})
            ],
            clock=FixedClock(),
            id_factory=SequentialIds(),
        )


def test_schema_hash_is_stable() -> None:
    schema = pa.schema([pa.field("id", pa.int64(), nullable=False)])
    assert schema_hash(schema) == schema_hash(schema)
    assert schema_hash(schema) != HashRef(hex_digest="0" * 64)
