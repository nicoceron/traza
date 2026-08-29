"""Bounded DuckDB/DuckLake runtime with serialized commits and migrations."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from cpdi_contracts import (
    ApprovedView,
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    HashRef,
    IntegrityCheckResult,
    IntegrityFailure,
    LakeCommitRequest,
    LakeCommitResult,
    LakeMigration,
    LakeMigrationResult,
    LakeSnapshotRef,
    ParsedBatch,
    ReadContext,
    ResourceLimitExceeded,
    RunContext,
    SpatialInspection,
    SpatialTransformPlan,
    TableContract,
    canonical_json_dumps,
)

_TARGET = re.compile(r"^(bronze|silver|quality|gold|report)\.[a-z][a-z0-9_]{0,62}$")
_ARROW_NAME = re.compile(r"^cpdi_arrow_[a-f0-9]{16}$")
_READ_ONLY_SQL = re.compile(r"^\s*(SELECT|WITH|DESCRIBE|SHOW|EXPLAIN)\b", re.IGNORECASE)
_EXTERNAL_DATASET_ID = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}$")


def _escape_literal(value: str) -> str:
    return value.replace("'", "''")


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _qualified(value: str, *, catalog: str = "lake") -> str:
    if not _TARGET.fullmatch(value):
        raise ContractViolation("The lake table name is not approved.", code="TABLE_NAME_INVALID")
    schema, table = value.split(".", 1)
    return f"{_quote_identifier(catalog)}.{_quote_identifier(schema)}.{_quote_identifier(table)}"


def schema_hash(schema: pa.Schema) -> HashRef:
    payload = {
        "fields": [
            {
                "name": field.name,
                "type": str(field.type),
                "nullable": bool(field.nullable),
            }
            for field in schema
        ]
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return HashRef(hex_digest=hashlib.sha256(canonical).hexdigest())


@dataclass(frozen=True)
class SpatialTransformResult:
    table: pa.Table
    inspection_before: SpatialInspection
    inspection_after: SpatialInspection
    transformed_count: int
    repaired_count: int
    rejected_count: int
    transformation_hash: HashRef


@dataclass(frozen=True)
class GeoParquetArtifact:
    local_path: Path
    size_bytes: int
    sha256: HashRef
    row_count: int
    schema_hash: HashRef
    geometry_column: str
    crs: str


@dataclass(frozen=True)
class SpatialAreaMeasurement:
    """Area reconciliation measured in Colombia's national projected CRS."""

    area_m2: float
    valid_geometry_count: int
    skipped_geometry_count: int
    measurement_crs: str = "EPSG:9377"


@dataclass(frozen=True)
class ExternalParquetDataset:
    """One verified external-bronze Parquet dataset to register locally."""

    dataset_id: str
    selection_rank: int
    rows: int
    parquet_bytes: int
    target_use_cases_json: str
    sensitivity_signal_present: bool
    parts: tuple[Path, ...]


@dataclass(frozen=True)
class ExternalParquetCatalogReceipt:
    """Receipt for a review-gated analyst-local external-bronze catalog."""

    database_path: Path
    dataset_count: int
    registry_sha256: str
    schema: str = "bronze_external"
    public_api_exposed: bool = False


@dataclass(frozen=True)
class ExternalParquetInspection:
    """Bounded inspection of one registered external-bronze dataset."""

    row_count: int
    auto_queryable: bool
    review_required: bool


def install_external_parquet_views(
    database_path: Path,
    datasets: Sequence[ExternalParquetDataset],
    *,
    registry_sha256: str,
) -> ExternalParquetCatalogReceipt:
    """Create local DuckDB views without promoting them into an approved surface."""

    if not re.fullmatch(r"[0-9a-f]{64}", registry_sha256):
        raise ContractViolation(
            "The corpus registry hash is invalid.", code="REGISTRY_HASH_INVALID"
        )
    database_path = Path(database_path).resolve(strict=False)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(database_path))
    try:
        connection.execute("CREATE SCHEMA IF NOT EXISTS bronze_external")
        connection.execute("DROP TABLE IF EXISTS bronze_external.dataset_registry")
        connection.execute(
            """
            CREATE TABLE bronze_external.dataset_registry (
                dataset_id VARCHAR PRIMARY KEY,
                selection_rank INTEGER NOT NULL,
                rows BIGINT NOT NULL,
                parquet_bytes BIGINT NOT NULL,
                target_use_cases_json VARCHAR NOT NULL,
                sensitivity_signal_present BOOLEAN NOT NULL,
                auto_queryable BOOLEAN NOT NULL,
                review_required BOOLEAN NOT NULL,
                registry_sha256 VARCHAR NOT NULL
            )
            """
        )
        seen: set[str] = set()
        for dataset in datasets:
            if not _EXTERNAL_DATASET_ID.fullmatch(dataset.dataset_id):
                raise ContractViolation(
                    "The external dataset ID is invalid.", code="EXTERNAL_DATASET_ID_INVALID"
                )
            if dataset.dataset_id in seen:
                raise Conflict("The external dataset ID is duplicated.")
            seen.add(dataset.dataset_id)
            if not dataset.parts:
                raise ContractViolation(
                    "External Parquet parts are required.", code="EXTERNAL_PARTS_REQUIRED"
                )
            paths = tuple(Path(path).resolve(strict=True) for path in dataset.parts)
            view_name = "socrata_" + dataset.dataset_id.replace("-", "_")
            path_list = ", ".join(f"'{_escape_literal(str(path))}'" for path in paths)
            connection.execute(f'DROP VIEW IF EXISTS bronze_external."{view_name}"')
            connection.execute(
                f'CREATE VIEW bronze_external."{view_name}" AS '  # noqa: S608
                f"SELECT * FROM read_parquet([{path_list}], union_by_name=false)"
            )
            connection.execute(
                "INSERT INTO bronze_external.dataset_registry VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    dataset.dataset_id,
                    dataset.selection_rank,
                    dataset.rows,
                    dataset.parquet_bytes,
                    dataset.target_use_cases_json,
                    dataset.sensitivity_signal_present,
                    False,
                    True,
                    registry_sha256,
                ],
            )
        connection.execute("CHECKPOINT")
    finally:
        connection.close()
    return ExternalParquetCatalogReceipt(
        database_path=database_path,
        dataset_count=len(datasets),
        registry_sha256=registry_sha256,
    )


def inspect_external_parquet_dataset(
    database_path: Path,
    dataset_id: str,
) -> ExternalParquetInspection:
    """Inspect row count and release gates without exposing a general SQL escape hatch."""

    if not _EXTERNAL_DATASET_ID.fullmatch(dataset_id):
        raise ContractViolation(
            "The external dataset ID is invalid.", code="EXTERNAL_DATASET_ID_INVALID"
        )
    view_name = "socrata_" + dataset_id.replace("-", "_")
    connection = duckdb.connect(str(Path(database_path).resolve(strict=True)), read_only=True)
    try:
        row = connection.execute(
            "SELECT auto_queryable, review_required "
            "FROM bronze_external.dataset_registry WHERE dataset_id = ?",
            [dataset_id],
        ).fetchone()
        if row is None:
            from cpdi_contracts import NotFound

            raise NotFound("External dataset was not found.")
        count = connection.execute(
            f'SELECT count(*) FROM bronze_external."{view_name}"'  # noqa: S608
        ).fetchone()
        return ExternalParquetInspection(
            row_count=int(count[0]),
            auto_queryable=bool(row[0]),
            review_required=bool(row[1]),
        )
    finally:
        connection.close()


class ApprovedViewRegistry:
    """Immutable allowlist of queryable gold/report views."""

    def __init__(self, views: Sequence[ApprovedView]) -> None:
        by_name: dict[str, ApprovedView] = {}
        for view in views:
            if not re.fullmatch(r"^(gold|report)\.[a-z][a-z0-9_]{0,62}$", view.view_name):
                raise ContractViolation(
                    "Approved views must belong to gold or report.",
                    code="APPROVED_VIEW_NAME_INVALID",
                )
            if view.view_name in by_name:
                raise Conflict("Approved view name is duplicated.")
            by_name[view.view_name] = view
        self._views = dict(sorted(by_name.items()))

    def get(self, view_name: str) -> ApprovedView:
        try:
            return self._views[view_name]
        except KeyError:
            from cpdi_contracts import NotFound

            raise NotFound("Approved view was not found.") from None

    def list_for_roles(self, roles: Sequence[str]) -> tuple[ApprovedView, ...]:
        role_set = set(roles)
        return tuple(
            view for view in self._views.values() if role_set.intersection(view.allowed_roles)
        )

    def registry_hash(self) -> HashRef:
        payload = [view.model_dump(mode="json") for view in self._views.values()]
        return HashRef(
            hex_digest=hashlib.sha256(canonical_json_dumps(payload).encode()).hexdigest()
        )


class DuckLakeRuntime:
    """Construct bounded reader/writer sessions for one DuckLake catalog."""

    def __init__(
        self,
        catalog_path: Path,
        data_path: Path,
        *,
        table_contracts: Sequence[TableContract],
        approved_views: Sequence[ApprovedView],
        clock: Any,
        id_factory: Any,
        migrations_dir: Path | None = None,
        memory_limit_mb: int = 1024,
        threads: int = 2,
        temporary_directory: Path | None = None,
    ) -> None:
        self.catalog_path = Path(catalog_path).resolve(strict=False)
        self.data_path = Path(data_path).resolve(strict=False)
        self.migrations_dir = (
            Path(migrations_dir).resolve() if migrations_dir else self._default_migrations_dir()
        )
        self.memory_limit_mb = memory_limit_mb
        self.threads = threads
        self.temporary_directory = (
            Path(temporary_directory).resolve(strict=False)
            if temporary_directory
            else self.catalog_path.parent / "duckdb-tmp"
        )
        self.clock = clock
        self.id_factory = id_factory
        self.contracts = {str(contract.contract_id): contract for contract in table_contracts}
        if len(self.contracts) != len(table_contracts):
            raise Conflict("Table contract IDs must be unique.")
        self.approved_views = ApprovedViewRegistry(approved_views)
        self.reader_factory = LakeReaderFactory(self)
        self.writer_factory = LakeWriterFactory(self)
        self.commit_service = LakeCommitService(self.writer_factory)
        self.migration_runner = LakeMigrationRunner(self)
        self.arrow_registration = ArrowRegistration(self.id_factory)
        self.spatial = SpatialRuntime(self.temporary_directory)

    @staticmethod
    def _default_migrations_dir() -> Path:
        here = Path(__file__).resolve()
        for parent in here.parents:
            candidate = parent / "migrations" / "ducklake"
            if candidate.is_dir():
                return candidate
        raise IntegrityFailure(
            "DuckLake migrations are unavailable.", code="MIGRATIONS_UNAVAILABLE"
        )

    @contextmanager
    def writer_lock(self) -> Iterator[None]:
        self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.catalog_path.with_suffix(self.catalog_path.suffix + ".writer.lock")
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def connect(self, *, read_only: bool) -> duckdb.DuckDBPyConnection:
        self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
        self.data_path.mkdir(parents=True, exist_ok=True)
        self.temporary_directory.mkdir(parents=True, exist_ok=True)
        connection = duckdb.connect()
        try:
            connection.execute("LOAD ducklake")
            connection.execute("LOAD sqlite")
        except duckdb.Error:
            connection.close()
            raise DependencyUnavailable(
                "Pinned DuckLake and SQLite extensions are not installed.",
                code="DUCKLAKE_EXTENSION_UNAVAILABLE",
            ) from None
        connection.execute(f"SET threads = {int(self.threads)}")
        connection.execute(f"SET memory_limit = '{int(self.memory_limit_mb)}MB'")
        connection.execute(
            f"SET temp_directory = '{_escape_literal(str(self.temporary_directory))}'"
        )
        catalog = _escape_literal(str(self.catalog_path))
        if read_only:
            connection.execute(f"ATTACH 'ducklake:sqlite:{catalog}' AS lake (READ_ONLY)")
        else:
            data = _escape_literal(str(self.data_path))
            connection.execute(f"ATTACH 'ducklake:sqlite:{catalog}' AS lake (DATA_PATH '{data}')")
        connection.execute("USE lake")
        if read_only:
            allowed_directories = [
                str(self.data_path),
                str(self.temporary_directory),
                str(self.catalog_path.parent),
            ]
            directory_sql = ", ".join(
                f"'{_escape_literal(value)}'" for value in allowed_directories
            )
            connection.execute("SET autoinstall_known_extensions = false")
            connection.execute("SET autoload_known_extensions = false")
            connection.execute("SET allow_community_extensions = false")
            connection.execute(f"SET allowed_directories = [{directory_sql}]")
            connection.execute(f"SET allowed_paths = ['{_escape_literal(str(self.catalog_path))}']")
            connection.execute("SET enable_external_access = false")
            connection.execute("SET lock_configuration = true")
        return connection

    def initialize(self, context: RunContext) -> tuple[LakeMigrationResult, ...]:
        return self.migration_runner.apply(self.migration_runner.plan(), context)


class LakeReaderFactory:
    def __init__(self, runtime: DuckLakeRuntime) -> None:
        self.runtime = runtime

    @contextmanager
    def open(
        self,
        context: ReadContext,
        *,
        purpose: Literal["query", "metric", "search", "quality", "report"],
    ) -> Iterator[LakeReader]:
        del context, purpose
        connection = self.runtime.connect(read_only=True)
        reader = LakeReader(connection, self.runtime.approved_views, self.runtime.clock)
        try:
            yield reader
        finally:
            reader.close()


class LakeWriterFactory:
    def __init__(self, runtime: DuckLakeRuntime) -> None:
        self.runtime = runtime

    @contextmanager
    def open(self, context: RunContext) -> Iterator[LakeWriter]:
        if not context.idempotency_key:
            raise ContractViolation("Lake writes require an idempotency key.")
        with self.runtime.writer_lock():
            connection = self.runtime.connect(read_only=False)
            writer = LakeWriter(
                connection,
                contracts=self.runtime.contracts,
                clock=self.runtime.clock,
                id_factory=self.runtime.id_factory,
            )
            try:
                yield writer
            finally:
                writer.close()


class LakeReader:
    def __init__(
        self,
        connection: duckdb.DuckDBPyConnection,
        views: ApprovedViewRegistry,
        clock: Any,
    ) -> None:
        self._connection = connection
        self._views = views
        self._clock = clock
        self._active = True

    def _check(self) -> None:
        if not self._active:
            raise ContractViolation("The lake reader is closed.", code="SESSION_CLOSED")

    def execute_arrow(self, sql: str, parameters: Sequence[object] = ()) -> pa.Table:
        self._check()
        if not _READ_ONLY_SQL.match(sql) or ";" in sql.rstrip().rstrip(";"):
            raise ContractViolation(
                "Lake reader SQL must be one read-only statement.", code="READ_ONLY_SQL_REQUIRED"
            )
        return self._connection.execute(sql, list(parameters)).to_arrow_table()

    def execute_arrow_bounded(
        self,
        sql: str,
        parameters: Sequence[object] = (),
        *,
        timeout_seconds: int,
    ) -> pa.Table:
        """Execute read-only SQL with a real DuckDB interrupt deadline."""

        self._check()
        if timeout_seconds < 1 or timeout_seconds > 60:
            raise ContractViolation("Query timeout is invalid.", code="QUERY_TIMEOUT_INVALID")
        timed_out = threading.Event()

        def interrupt() -> None:
            timed_out.set()
            self._connection.interrupt()

        timer = threading.Timer(timeout_seconds, interrupt)
        timer.daemon = True
        timer.start()
        try:
            return self.execute_arrow(sql, parameters)
        except duckdb.Error:
            if timed_out.is_set():
                raise ResourceLimitExceeded(
                    "Analytical query exceeded its execution deadline.",
                    code="QUERY_TIMEOUT",
                ) from None
            raise
        finally:
            timer.cancel()

    def describe_view(self, view_name: str) -> ApprovedView:
        self._check()
        return self._views.get(view_name)

    def current_snapshot(self, table_name: str) -> LakeSnapshotRef:
        self._check()
        _qualified(table_name)
        row = self._connection.execute(
            "SELECT snapshot_id, schema_hash, row_count, committed_at "
            "FROM lake.main.cpdi_commit_log WHERE target_table = ? "
            "ORDER BY committed_at DESC, commit_id DESC LIMIT 1",
            [table_name],
        ).fetchone()
        if row is None:
            from cpdi_contracts import NotFound

            raise NotFound("Lake table snapshot was not found.")
        return LakeSnapshotRef(
            table_name=table_name,
            snapshot_id=str(row[0]),
            schema_hash=HashRef(hex_digest=row[1]),
            row_count=row[2],
            committed_at=row[3],
        )

    def close(self) -> None:
        if self._active:
            self._active = False
            self._connection.close()


class LakeWriter:
    def __init__(
        self,
        connection: duckdb.DuckDBPyConnection,
        *,
        contracts: dict[str, TableContract],
        clock: Any,
        id_factory: Any,
    ) -> None:
        self._connection = connection
        self._contracts = contracts
        self._clock = clock
        self._id_factory = id_factory
        self._active = True

    def _check(self) -> None:
        if not self._active:
            raise ContractViolation("The lake writer is closed.", code="SESSION_CLOSED")

    def close(self) -> None:
        if self._active:
            self._active = False
            self._connection.close()

    def _contract(self, request: LakeCommitRequest) -> TableContract:
        try:
            contract = self._contracts[str(request.table_contract_id)]
        except KeyError:
            raise ContractViolation(
                "Table contract is not registered.", code="TABLE_CONTRACT_UNKNOWN"
            ) from None
        if (
            contract.contract_version != request.table_contract_version
            or contract.table_name != request.target_table
            or contract.write_mode != request.write_mode
        ):
            raise ContractViolation(
                "Lake request does not match its table contract.", code="TABLE_CONTRACT_MISMATCH"
            )
        _qualified(request.target_table)
        return contract

    def _validate_batch(
        self,
        request: LakeCommitRequest,
        contract: TableContract,
        parsed: ParsedBatch,
        expected_schema: pa.Schema | None,
    ) -> pa.Schema:
        if parsed.contract != contract:
            raise ContractViolation(
                "Parsed batch contract does not match the commit.", code="BATCH_CONTRACT_MISMATCH"
            )
        if parsed.lineage.pipeline_run_id != request.pipeline_run_id:
            raise ContractViolation(
                "Parsed batch pipeline lineage does not match.", code="BATCH_LINEAGE_MISMATCH"
            )
        if parsed.lineage.source_revision_id not in request.source_revision_ids:
            raise ContractViolation(
                "Parsed batch revision lineage is not declared.", code="BATCH_LINEAGE_MISMATCH"
            )
        batch_schema = parsed.batch.schema
        actual_hash = schema_hash(batch_schema)
        if actual_hash != request.expected_schema_hash:
            raise ContractViolation(
                "Arrow schema hash does not match the commit request.", code="SCHEMA_HASH_MISMATCH"
            )
        if expected_schema is not None and not batch_schema.equals(
            expected_schema, check_metadata=False
        ):
            raise ContractViolation("Arrow batch schemas differ.", code="SCHEMA_MISMATCH")
        return batch_schema

    def _table_exists(self, table_name: str) -> bool:
        schema, table = table_name.split(".", 1)
        return bool(
            self._connection.execute(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_catalog = 'lake' AND table_schema = ? AND table_name = ?",
                [schema, table],
            ).fetchone()
        )

    def commit_batches(
        self,
        request: LakeCommitRequest,
        batches: Iterable[ParsedBatch],
    ) -> LakeCommitResult:
        self._check()
        self._connection.execute("BEGIN TRANSACTION")
        try:
            result = self._commit_batches_in_transaction(request, batches)
            self._connection.execute("COMMIT")
            return result
        except Exception:
            self._connection.execute("ROLLBACK")
            raise

    def commit_many(
        self,
        operations: Sequence[tuple[LakeCommitRequest, Iterable[ParsedBatch]]],
    ) -> tuple[LakeCommitResult, ...]:
        """Commit several exact partitions in one database transaction."""

        self._check()
        if not operations:
            raise ContractViolation(
                "An atomic lake commit requires at least one operation.",
                code="EMPTY_COMMIT_GROUP",
            )
        idempotency_keys = [request.idempotency_key for request, _ in operations]
        if len(idempotency_keys) != len(set(idempotency_keys)):
            raise ContractViolation(
                "Atomic lake operations require distinct idempotency keys.",
                code="DUPLICATE_COMMIT_IDEMPOTENCY_KEY",
            )
        self._connection.execute("BEGIN TRANSACTION")
        try:
            results = tuple(
                self._commit_batches_in_transaction(request, batches)
                for request, batches in operations
            )
            self._connection.execute("COMMIT")
            return results
        except Exception:
            self._connection.execute("ROLLBACK")
            raise

    def _commit_batches_in_transaction(
        self,
        request: LakeCommitRequest,
        batches: Iterable[ParsedBatch],
    ) -> LakeCommitResult:
        self._check()
        contract = self._contract(request)
        idempotency_hash = hashlib.sha256(request.idempotency_key.encode()).hexdigest()
        request_hash = hashlib.sha256(canonical_json_dumps(request).encode()).hexdigest()
        replay = self._connection.execute(
            "SELECT request_hash, result_json FROM lake.main.cpdi_commit_log "
            "WHERE idempotency_hash = ?",
            [idempotency_hash],
        ).fetchone()
        if replay:
            if replay[0] != request_hash:
                raise Conflict("Lake idempotency key was reused for a different request.")
            return LakeCommitResult.model_validate_json(replay[1])

        commit_id = f"commit_{self._id_factory.new_uuid()}"
        stage_digest = hashlib.sha256(commit_id.encode()).hexdigest()[:16]
        stage_name = f"{request.target_table.split('.', 1)[0]}.cpdi_stage_{stage_digest}"
        stage = _qualified(stage_name)
        target = _qualified(request.target_table)
        expected_schema: pa.Schema | None = None
        rows_written = 0
        files_written = 0
        seen_revisions: set[str] = set()
        registered: list[str] = []
        try:
            for ordinal, parsed in enumerate(batches):
                expected_schema = self._validate_batch(request, contract, parsed, expected_schema)
                seen_revisions.add(str(parsed.lineage.source_revision_id))
                name_digest = hashlib.sha256(f"{commit_id}:{ordinal}".encode()).hexdigest()[:16]
                name = f"cpdi_arrow_{name_digest}"
                registered.append(name)
                self._connection.register(name, pa.Table.from_batches([parsed.batch]))
                source = _quote_identifier(name)
                if ordinal == 0:
                    self._connection.execute(
                        f"CREATE TABLE {stage} AS SELECT * FROM {source} WITH NO DATA"  # noqa: S608
                    )
                self._connection.execute(
                    f"INSERT INTO {stage} SELECT * FROM {source}"  # noqa: S608
                )
                rows_written += parsed.batch.num_rows
            if expected_schema is None:
                raise ContractViolation(
                    "A lake commit requires at least one batch.", code="EMPTY_BATCH_STREAM"
                )
            if seen_revisions != {str(value) for value in request.source_revision_ids}:
                raise ContractViolation(
                    "Batch revision coverage is incomplete.", code="BATCH_LINEAGE_INCOMPLETE"
                )
            exists = self._table_exists(request.target_table)
            if request.write_mode == "replace_snapshot" or not exists:
                self._connection.execute(
                    f"CREATE OR REPLACE TABLE {target} AS SELECT * FROM {stage}"  # noqa: S608
                )
            elif request.write_mode == "append":
                self._connection.execute(
                    f"INSERT INTO {target} SELECT * FROM {stage}"  # noqa: S608
                )
            elif request.write_mode == "replace_partition":
                if set(request.partition_values) != set(contract.partition_columns):
                    raise ContractViolation(
                        "Partition values do not match the contract.",
                        code="PARTITION_VALUES_MISMATCH",
                    )
                predicates = " AND ".join(
                    f"{_quote_identifier(column)} = ?" for column in contract.partition_columns
                )
                self._connection.execute(
                    f"DELETE FROM {target} WHERE {predicates}",  # noqa: S608
                    [request.partition_values[column] for column in contract.partition_columns],
                )
                self._connection.execute(
                    f"INSERT INTO {target} SELECT * FROM {stage}"  # noqa: S608
                )
            else:
                if not contract.key_columns:
                    raise ContractViolation(
                        "Merge requires key columns.", code="MERGE_KEYS_REQUIRED"
                    )
                predicate = " AND ".join(
                    f"t.{_quote_identifier(column)} = s.{_quote_identifier(column)}"
                    for column in contract.key_columns
                )
                self._connection.execute(
                    f"DELETE FROM {target} t USING {stage} s WHERE {predicate}"  # noqa: S608
                )
                self._connection.execute(
                    f"INSERT INTO {target} SELECT * FROM {stage}"  # noqa: S608
                )
            self._connection.execute(f"DROP TABLE {stage}")
            snapshot_id = str(
                self._connection.execute(
                    "SELECT COALESCE(max(snapshot_id), 0) + 1 FROM ducklake_snapshots('lake')"
                ).fetchone()[0]
            )
            committed_at = self._clock.now_utc()
            files_written = 1 if rows_written else 0
            result = LakeCommitResult(
                commit_id=commit_id,
                target_table=request.target_table,
                snapshot_id=snapshot_id,
                rows_written=rows_written,
                files_written=files_written,
                schema_hash=request.expected_schema_hash,
                source_revision_ids=request.source_revision_ids,
                committed_at=committed_at,
            )
            self._connection.execute(
                "INSERT INTO lake.main.cpdi_commit_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    commit_id,
                    idempotency_hash,
                    request_hash,
                    str(request.table_contract_id),
                    request.table_contract_version,
                    request.target_table,
                    snapshot_id,
                    request.expected_schema_hash.hex_digest,
                    rows_written,
                    committed_at,
                    canonical_json_dumps(result),
                ],
            )
            return result
        finally:
            for name in registered:
                self._connection.unregister(name)

    def execute_migration(self, migration: LakeMigration) -> LakeMigrationResult:
        self._check()
        actual = hashlib.sha256(migration.sql.encode()).hexdigest()
        if actual != migration.sha256.hex_digest:
            raise IntegrityFailure(
                "Lake migration checksum is invalid.", code="MIGRATION_CHECKSUM_INVALID"
            )
        upper = migration.sql.upper()
        if any(token in upper for token in ("DROP SCHEMA", "DROP TABLE", "TRUNCATE ")):
            raise ContractViolation(
                "Destructive DuckLake migration is forbidden in R1.",
                code="DESTRUCTIVE_MIGRATION_FORBIDDEN",
            )
        try:
            row = self._connection.execute(
                "SELECT sha256 FROM lake.main.cpdi_schema_migration WHERE migration_id = ?",
                [migration.migration_id],
            ).fetchone()
        except duckdb.Error:
            row = None
        if row:
            if row[0] != migration.sha256.hex_digest:
                raise IntegrityFailure(
                    "Applied lake migration checksum changed.", code="MIGRATION_CHECKSUM_DRIFT"
                )
            return LakeMigrationResult(
                migration_id=migration.migration_id,
                applied=False,
                catalog_version=migration.migration_id,
                applied_at=self._clock.now_utc(),
            )
        applied_at = self._clock.now_utc()
        self._connection.execute("BEGIN TRANSACTION")
        try:
            self._connection.execute(migration.sql)
            self._connection.execute(
                "INSERT INTO lake.main.cpdi_schema_migration VALUES (?, ?, ?, ?)",
                [
                    migration.migration_id,
                    migration.package_id,
                    migration.sha256.hex_digest,
                    applied_at,
                ],
            )
            self._connection.execute("COMMIT")
        except Exception:
            self._connection.execute("ROLLBACK")
            raise
        return LakeMigrationResult(
            migration_id=migration.migration_id,
            applied=True,
            catalog_version=migration.migration_id,
            applied_at=applied_at,
        )


class LakeCommitService:
    def __init__(self, writer_factory: LakeWriterFactory) -> None:
        self._writer_factory = writer_factory

    def commit(
        self,
        request: LakeCommitRequest,
        batches: Iterable[ParsedBatch],
        context: RunContext,
    ) -> LakeCommitResult:
        with self._writer_factory.open(context) as writer:
            return writer.commit_batches(request, batches)

    def commit_many(
        self,
        operations: Sequence[tuple[LakeCommitRequest, Iterable[ParsedBatch]]],
        context: RunContext,
    ) -> tuple[LakeCommitResult, ...]:
        with self._writer_factory.open(context) as writer:
            return writer.commit_many(operations)


class LakeMigrationRunner:
    def __init__(self, runtime: DuckLakeRuntime) -> None:
        self._runtime = runtime

    def plan(self, target_version: str | None = None) -> tuple[LakeMigration, ...]:
        migrations = []
        for path in sorted(self._runtime.migrations_dir.glob("p06_*.sql")):
            migration_id = path.name.split("__", 1)[0]
            if target_version is not None and migration_id > target_version:
                continue
            sql = path.read_text(encoding="utf-8")
            migrations.append(
                LakeMigration(
                    migration_id=migration_id,
                    package_id="P06",
                    sql=sql,
                    sha256=HashRef(hex_digest=hashlib.sha256(sql.encode()).hexdigest()),
                )
            )
        if not migrations:
            raise IntegrityFailure(
                "No DuckLake migrations were found.", code="MIGRATIONS_UNAVAILABLE"
            )
        return tuple(migrations)

    def apply(
        self,
        migrations: Sequence[LakeMigration],
        context: RunContext,
    ) -> tuple[LakeMigrationResult, ...]:
        with self._runtime.writer_factory.open(context) as writer:
            return tuple(writer.execute_migration(migration) for migration in migrations)

    def integrity_check(self) -> IntegrityCheckResult:
        checks: dict[str, Literal["pass", "fail", "skipped"]] = {}
        safe_codes: list[str] = []
        try:
            connection = self._runtime.connect(read_only=True)
            try:
                connection.execute("SELECT 1 FROM lake.main.cpdi_schema_migration LIMIT 1")
                checks["catalog_attach"] = "pass"
                stored = {
                    row[0]: row[1]
                    for row in connection.execute(
                        "SELECT migration_id, sha256 FROM lake.main.cpdi_schema_migration"
                    ).fetchall()
                }
                checks["migration_checksums"] = "pass"
                for migration in self.plan():
                    if stored.get(migration.migration_id) != migration.sha256.hex_digest:
                        checks["migration_checksums"] = "fail"
                        safe_codes.append("MIGRATION_CHECKSUM_DRIFT")
            finally:
                connection.close()
        except Exception:
            checks.setdefault("catalog_attach", "fail")
            safe_codes.append("DUCKLAKE_INTEGRITY_CHECK_FAILED")
        return IntegrityCheckResult(
            store="ducklake",
            status="pass"
            if checks and all(value == "pass" for value in checks.values())
            else "fail",
            checked_at=self._runtime.clock.now_utc(),
            checks=checks,
            safe_codes=safe_codes,
        )


class ArrowRegistration:
    def __init__(self, id_factory: Any) -> None:
        self._id_factory = id_factory

    def new_name(self) -> str:
        digest = hashlib.sha256(self._id_factory.new_uuid().encode()).hexdigest()[:16]
        return f"cpdi_arrow_{digest}"

    @contextmanager
    def register_table(
        self,
        reader_or_writer: LakeReader | LakeWriter,
        name: str,
        table: pa.Table,
    ) -> Iterator[None]:
        if not _ARROW_NAME.fullmatch(name):
            raise ContractViolation(
                "Arrow registration name was not generated by P06.", code="ARROW_NAME_INVALID"
            )
        connection = reader_or_writer._connection
        connection.register(name, table)
        try:
            yield
        finally:
            connection.unregister(name)

    @contextmanager
    def register_batches(
        self,
        writer: LakeWriter,
        name: str,
        batches: Iterable[pa.RecordBatch],
    ) -> Iterator[None]:
        table = pa.Table.from_batches(list(batches))
        with self.register_table(writer, name, table):
            yield


class SpatialRuntime:
    def __init__(self, temporary_directory: Path) -> None:
        self._temporary_directory = temporary_directory

    @contextmanager
    def _connection(self) -> Iterator[duckdb.DuckDBPyConnection]:
        connection = duckdb.connect()
        try:
            connection.execute("LOAD spatial")
        except duckdb.Error:
            connection.close()
            raise DependencyUnavailable(
                "The pinned DuckDB spatial extension is unavailable.",
                code="SPATIAL_EXTENSION_UNAVAILABLE",
            ) from None
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _geometry_expression(table: pa.Table, geometry_column: str) -> str:
        if geometry_column not in table.column_names:
            raise ContractViolation(
                "Geometry column was not found.", code="GEOMETRY_COLUMN_MISSING"
            )
        field = table.schema.field(geometry_column)
        column = _quote_identifier(geometry_column)
        if pa.types.is_string(field.type) or pa.types.is_large_string(field.type):
            return f"TRY(ST_GeomFromText({column}))"
        if pa.types.is_binary(field.type) or pa.types.is_large_binary(field.type):
            return f"TRY(ST_GeomFromWKB({column}))"
        raise ContractViolation(
            "Geometry must be WKT text or WKB binary.", code="GEOMETRY_ENCODING_UNSUPPORTED"
        )

    def inspect(
        self,
        table: pa.Table,
        geometry_column: str,
        source_crs: str | None,
    ) -> SpatialInspection:
        expression = self._geometry_expression(table, geometry_column)
        with self._connection() as connection:
            connection.register("cpdi_geometry_input", table)
            row = connection.execute(
                "WITH parsed AS (SELECT "  # noqa: S608
                + expression
                + " AS geom FROM cpdi_geometry_input) "
                "SELECT count(*), count(*) FILTER (WHERE geom IS NULL), "
                "count(*) FILTER (WHERE geom IS NOT NULL AND NOT ST_IsValid(geom)), "
                "min(ST_XMin(geom)), min(ST_YMin(geom)), max(ST_XMax(geom)), max(ST_YMax(geom)) "
                "FROM parsed"
            ).fetchone()
            types = connection.execute(
                "WITH parsed AS (SELECT "  # noqa: S608
                + expression
                + " AS geom FROM cpdi_geometry_input) "
                "SELECT DISTINCT CAST(ST_GeometryType(geom) AS VARCHAR) FROM parsed "
                "WHERE geom IS NOT NULL ORDER BY 1"
            ).fetchall()
            connection.unregister("cpdi_geometry_input")
        bounds = None if row[3] is None else (row[3], row[4], row[5], row[6])
        geometry_type = types[0][0] if len(types) == 1 else ("Mixed" if types else None)
        warnings = []
        if row[1]:
            warnings.append("NULL_OR_UNPARSEABLE_GEOMETRY")
        if row[2]:
            warnings.append("INVALID_GEOMETRY")
        return SpatialInspection(
            geometry_column=geometry_column,
            geometry_type=geometry_type,
            source_crs=source_crs,
            row_count=row[0],
            null_geometry_count=row[1],
            invalid_geometry_count=row[2],
            bounds=bounds,
            warnings=warnings,
        )

    def normalize_to_epsg4326(
        self,
        table: pa.Table,
        plan: SpatialTransformPlan,
    ) -> SpatialTransformResult:
        before = self.inspect(table, plan.geometry_column, plan.source_crs)
        expression = self._geometry_expression(table, plan.geometry_column)
        geometry = expression
        if plan.repair_mode == "make_valid":
            geometry = (
                f"CASE WHEN ST_IsValid({geometry}) THEN {geometry} "
                f"ELSE ST_MakeValid({geometry}) END"
            )
        transform = geometry
        if plan.source_crs != plan.target_crs:
            transform = (
                f"ST_Transform({geometry}, '{_escape_literal(plan.source_crs)}', "
                f"'{plan.target_crs}', always_xy := true)"
            )
        predicate = ""
        if plan.repair_mode == "reject_invalid":
            predicate = f"WHERE {geometry} IS NOT NULL AND ST_IsValid({geometry})"
        source_column = _quote_identifier(plan.geometry_column)
        selected = [
            _quote_identifier(name) for name in table.column_names if name != plan.geometry_column
        ]
        if plan.retain_source_geometry:
            selected.append(
                f"{source_column} AS {_quote_identifier(plan.geometry_column + '__source')}"
            )
        selected.append(f"ST_AsWKB({transform}) AS {source_column}")
        with self._connection() as connection:
            connection.register("cpdi_geometry_input", table)
            output = connection.execute(
                f"SELECT {', '.join(selected)} FROM cpdi_geometry_input {predicate}"  # noqa: S608
            ).to_arrow_table()
            connection.unregister("cpdi_geometry_input")
        after = self.inspect(output, plan.geometry_column, plan.target_crs)
        sink = pa.BufferOutputStream()
        with pa.ipc.new_stream(sink, output.schema) as writer:
            writer.write_table(output)
        digest = hashlib.sha256(sink.getvalue().to_pybytes()).hexdigest()
        repaired = before.invalid_geometry_count if plan.repair_mode == "make_valid" else 0
        rejected = table.num_rows - output.num_rows
        return SpatialTransformResult(
            table=output,
            inspection_before=before,
            inspection_after=after,
            transformed_count=output.num_rows,
            repaired_count=repaired,
            rejected_count=rejected,
            transformation_hash=HashRef(hex_digest=digest),
        )

    def measure_area_m2(
        self,
        table: pa.Table,
        geometry_column: str,
        source_crs: str,
    ) -> SpatialAreaMeasurement:
        """Measure valid geometry area without pretending rejected rows are zero-area."""

        expression = self._geometry_expression(table, geometry_column)
        geometry = expression
        if source_crs != "EPSG:9377":
            geometry = (
                f"ST_Transform({expression}, '{_escape_literal(source_crs)}', "
                "'EPSG:9377', always_xy := true)"
            )
        with self._connection() as connection:
            connection.register("cpdi_geometry_input", table)
            row = connection.execute(
                "WITH parsed AS (SELECT "  # noqa: S608
                + expression
                + " AS source_geom, "
                + geometry
                + " AS area_geom FROM cpdi_geometry_input) "
                "SELECT coalesce(sum(ST_Area(area_geom)) FILTER ("
                "WHERE source_geom IS NOT NULL AND ST_IsValid(source_geom)), 0.0), "
                "count(*) FILTER (WHERE source_geom IS NOT NULL AND ST_IsValid(source_geom)), "
                "count(*) FILTER (WHERE source_geom IS NULL OR NOT ST_IsValid(source_geom)) "
                "FROM parsed"
            ).fetchone()
            connection.unregister("cpdi_geometry_input")
        return SpatialAreaMeasurement(
            area_m2=float(row[0]),
            valid_geometry_count=int(row[1]),
            skipped_geometry_count=int(row[2]),
        )

    def write_geoparquet(
        self,
        result: SpatialTransformResult,
        destination: Path,
    ) -> GeoParquetArtifact:
        destination = Path(destination).resolve(strict=False)
        destination.parent.mkdir(parents=True, exist_ok=True)
        geometry = result.inspection_after.geometry_column
        if result.inspection_after.source_crs != "EPSG:4326":
            raise ContractViolation(
                "GeoParquet output must be EPSG:4326.", code="GEOPARQUET_CRS_INVALID"
            )
        crs84 = {
            "$schema": "https://proj.org/schemas/v0.5/projjson.schema.json",
            "type": "GeographicCRS",
            "name": "WGS 84 longitude-latitude",
            "datum": {
                "type": "GeodeticReferenceFrame",
                "name": "World Geodetic System 1984",
                "ellipsoid": {
                    "name": "WGS 84",
                    "semi_major_axis": 6378137,
                    "inverse_flattening": 298.257223563,
                },
            },
            "coordinate_system": {
                "subtype": "ellipsoidal",
                "axis": [
                    {
                        "name": "Geodetic longitude",
                        "abbreviation": "Lon",
                        "direction": "east",
                        "unit": "degree",
                    },
                    {
                        "name": "Geodetic latitude",
                        "abbreviation": "Lat",
                        "direction": "north",
                        "unit": "degree",
                    },
                ],
            },
            "id": {"authority": "OGC", "code": "CRS84"},
        }
        column_metadata: dict[str, Any] = {
            "encoding": "WKB",
            "geometry_types": (
                []
                if result.inspection_after.geometry_type is None
                else [result.inspection_after.geometry_type]
            ),
            "crs": crs84,
        }
        if result.inspection_after.bounds:
            column_metadata["bbox"] = list(result.inspection_after.bounds)
        geo = {
            "version": "1.1.0",
            "primary_column": geometry,
            "columns": {geometry: column_metadata},
        }
        metadata = dict(result.table.schema.metadata or {})
        metadata[b"geo"] = canonical_json_dumps(geo).encode("utf-8")
        table = result.table.replace_schema_metadata(metadata)
        temporary = destination.with_name(destination.name + ".tmp")
        pq.write_table(table, temporary, compression="zstd", row_group_size=128_000)
        os.replace(temporary, destination)
        digest = hashlib.sha256()
        with destination.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        readback = pq.read_schema(destination)
        if b"geo" not in (readback.metadata or {}):
            raise IntegrityFailure(
                "GeoParquet metadata did not survive write.", code="GEOPARQUET_METADATA_MISSING"
            )
        return GeoParquetArtifact(
            local_path=destination,
            size_bytes=destination.stat().st_size,
            sha256=HashRef(hex_digest=digest.hexdigest()),
            row_count=table.num_rows,
            schema_hash=schema_hash(table.schema.remove_metadata()),
            geometry_column=geometry,
            crs="EPSG:4326",
        )


__all__ = [
    "ApprovedViewRegistry",
    "ArrowRegistration",
    "DuckLakeRuntime",
    "GeoParquetArtifact",
    "LakeCommitService",
    "LakeMigrationRunner",
    "LakeReader",
    "LakeReaderFactory",
    "LakeWriter",
    "LakeWriterFactory",
    "SpatialAreaMeasurement",
    "SpatialRuntime",
    "SpatialTransformResult",
    "schema_hash",
]
