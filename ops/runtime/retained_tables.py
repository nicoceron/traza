"""Operator refresh of retained source tables into the data node's store.

    python -m ops.runtime.retained_tables tables
    python -m ops.runtime.retained_tables check-schema (--all | --table TABLE_ID ...)
    python -m ops.runtime.retained_tables refresh --root ROOT (--all | --table ID ...) [--full]
    python -m ops.runtime.retained_tables status --root ROOT [--verify]
    python -m ops.runtime.retained_tables reconcile --root ROOT --table TABLE_ID --run-id RUN_ID
    python -m ops.runtime.retained_tables rollback --root ROOT --table TABLE_ID --revision REVISION
    python -m ops.runtime.retained_tables record-fixture --table TABLE_ID --rows 50 --out DIR

A refresh binds the reviewed definition to the live Socrata metadata, counts
the source rows per calendar-year window with one grouped query, pages every
in-scope row by ``:id`` as CSV with an explicit ``$select`` (excluded personal
fields are never requested), builds the revision in DuckDB and publishes it
atomically. ``X-SODA2-Truth-Last-Modified`` must be identical on every count
and page response; if the source changes during a snapshot the snapshot is
retried once, otherwise the previous revision keeps serving. Incremental tables
merge rows changed since the last revision and reconcile fully every few days;
a merge that does not match the source count falls back to a full fetch.

Tables run one at a time under the store lock and the node-wide heavy-job lock.
This path deliberately bypasses SnapshotRunner, RawPreservationService, the
DuckLake runtime and catalogue commits, the dlt bridge, Dagster and the public
read cache (docs/RETAINED_TABLES.md).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    HostPolicy,
    IntegrityFailure,
    RateLimited,
    RunContext,
)
from cpdi_contracts.retained_tables import RetainedTableManifest
from cpdi_geography import load_divipola_reference
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_lakehouse import (
    DivipolaReference,
    Incremental,
    RetainedTableJournal,
    RetainedTableStore,
    TableBuilder,
    TableBuildPlan,
    TableBuildResult,
    TableBuildRuntime,
    TableDefinition,
    TableStager,
    build_manifest,
    revision_ref,
    servable,
    write_manifest,
)
from cpdi_source_socrata import (
    SchemaBinding,
    SocrataSource,
    bind_table_schema,
    parse_table_window_counts,
    table_definition,
    table_definitions,
    table_header,
    table_page_query,
    table_scope,
    table_updated_since,
    table_window_count_query,
)
from ops.runtime.heavy_lock import configured_lock, configured_wait, heavy_job_lock

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
POLICY_ID = "retained-tables-socrata"
SOURCE_SYSTEM_ID = "socrata-retained-tables"
USER_AGENT = "Traza-RetainedTables/1 (+https://github.com/nicoceron/traza)"
PAGE_BYTES = 768 * 1024 * 1024
METADATA_BYTES = 4 * 1024 * 1024
COUNT_BYTES = 1024 * 1024
TRUTH_HEADER = "x-soda2-truth-last-modified"
APP_TOKEN_FILE = "CPDI_SOCRATA_APP_TOKEN_FILE"  # noqa: S105 - an environment variable name
BOGOTA = timezone(timedelta(hours=-5), "America/Bogota")
MAX_RATE_WAITS = 3


class Clock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


def host_policy(host: str = "www.datos.gov.co") -> HostPolicy:
    """datos.gov.co for bulk table loads: one request at a time, one every two seconds.

    Grouped counts on the larger datasets take 100-560 s on the server before
    the first byte (2026-10-03), so the read timeout is 600 s; a 408 from
    Socrata's own query timeout is retried like a gateway error.
    """

    return HostPolicy(
        host_policy_id=POLICY_ID,
        allowed_schemes={"https"},
        allowed_hosts={host},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        max_concurrency=1,
        requests_per_second=0.5,
        burst=1,
        connect_timeout_seconds=15,
        read_timeout_seconds=600,
        max_response_bytes=PAGE_BYTES,
        retryable_status_codes={408, 429, 500, 502, 503, 504},
        max_attempts=4,
        user_agent=USER_AGENT,
    )


def app_token() -> str | None:
    """The optional Socrata app token, read from a mounted secret file (never logged)."""

    path = os.environ.get(APP_TOKEN_FILE)
    if not path:
        return None
    try:
        value = Path(path).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    if not value or len(value) > 200 or not value.isascii() or any(c.isspace() for c in value):
        raise ContractViolation("Socrata app token is malformed.", code="TABLE_APP_TOKEN_INVALID")
    return value


def require(condition: bool, code: str, message: str = "Retained table refresh failed.") -> None:
    if not condition:
        raise IntegrityFailure(message, code=code)


class SourceChanged(IntegrityFailure):
    def __init__(self) -> None:
        super().__init__(
            "The source changed during the snapshot.", code="TABLE_SOURCE_CHANGED_DURING_SNAPSHOT"
        )


class SocrataTableAcquirer:
    """Reads one Socrata dataset for one definition through the managed HTTP client."""

    def __init__(
        self,
        definition: TableDefinition,
        http: Any,
        run_id: str,
        deadline: float,
        *,
        token: str | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not isinstance(definition.source, SocrataSource):
            raise ContractViolation("Not a Socrata table.", code="TABLE_DEFINITION_INVALID")
        self.definition = definition
        self.source: SocrataSource = definition.source
        self.http = http
        self.deadline = deadline
        self.token = token
        self.sleep = sleep
        self.monotonic = monotonic
        self.context = RunContext(
            trace_id=run_id,
            pipeline_run_id=run_id,
            package_id="P22",
            idempotency_key=run_id,
            requested_by="retained-tables-refresh",
        )
        self.requests = 0
        self.pages = 0
        self.truth: str | None = None
        self.receipts = hashlib.sha256()

    def reset(self) -> None:
        """Start a new snapshot attempt: a new truth baseline and page receipts."""

        self.truth = None
        self.pages = 0
        self.receipts = hashlib.sha256()

    async def _fetch(self, url: str, query: list[tuple[str, str]], *, csv: bool, bound: int):
        for wait in range(MAX_RATE_WAITS + 1):
            require(self.monotonic() < self.deadline, "TABLE_REFRESH_DEADLINE")
            self.requests += 1
            headers = {"Accept-Encoding": "identity"}
            if self.token:
                headers["X-App-Token"] = self.token
            request = FetchRequest(
                source_system_id=SOURCE_SYSTEM_ID,
                asset_id=self.definition.table_id,
                url=url,
                query=query,
                headers=headers,
                host_policy_id=POLICY_ID,
                expected_content_types=["text/csv"] if csv else ["application/json"],
                max_response_bytes=bound,
                idempotency_key=f"{self.context.idempotency_key}-{self.requests}",
            )
            try:
                return await self.http.fetch(request, self.context)
            except RateLimited as error:
                delay = error.to_error_detail().details.get("retry_after_seconds")
                if (
                    wait == MAX_RATE_WAITS
                    or not isinstance(delay, int | float)
                    or self.monotonic() + delay >= self.deadline
                ):
                    raise
                await self.sleep(float(delay))
        raise AssertionError("unreachable")  # pragma: no cover

    def _accept(self, fetched: Any, *, truth: bool) -> None:
        if fetched.observation.status_code != 200 or fetched.classification != "expected_data":
            raise IntegrityFailure(
                "Source returned an unusable response.",
                code="TABLE_SOURCE_HTTP_INVALID",
                details={"status_code": fetched.observation.status_code},
            )
        if truth:
            value = fetched.observation.selected_headers.get(TRUTH_HEADER)
            require(bool(value), "TABLE_SOURCE_TRUTH_MISSING")
            if self.truth is None:
                self.truth = value
            elif value != self.truth:
                raise SourceChanged
        self.receipts.update(fetched.sha256.hex_digest.encode())

    async def _json(self, url: str, query: list[tuple[str, str]], bound: int, *, truth: bool):
        fetched = await self._fetch(url, query, csv=False, bound=bound)
        try:
            self._accept(fetched, truth=truth)
            body = fetched.local_spool_path.read_bytes()
        finally:
            fetched.local_spool_path.unlink(missing_ok=True)
        require(
            len(body) == fetched.size_bytes
            and hashlib.sha256(body).hexdigest() == fetched.sha256.hex_digest,
            "TABLE_SOURCE_BODY_INVALID",
        )
        try:
            return json.loads(body)
        except ValueError:
            raise IntegrityFailure(
                "Source returned invalid JSON.", code="TABLE_SOURCE_JSON"
            ) from None

    async def metadata(self) -> tuple[SchemaBinding, dict[str, Any]]:
        payload = await self._json(self.source.metadata_url, [], METADATA_BYTES, truth=False)
        return bind_table_schema(self.definition, payload), payload

    async def window_counts(self, current_year: int) -> dict[str, int]:
        payload = await self._json(
            self.source.json_url,
            table_window_count_query(self.definition),
            COUNT_BYTES,
            truth=True,
        )
        return parse_table_window_counts(self.definition, payload, current_year)

    async def page(self, where: str | None, after: str | None, limit: int):
        """One CSV page; the caller stages and then removes the spooled body."""

        fetched = await self._fetch(
            self.source.csv_url,
            table_page_query(self.definition, where=where, after=after, limit=limit),
            csv=True,
            bound=PAGE_BYTES,
        )
        try:
            self._accept(fetched, truth=True)
        except BaseException:
            fetched.local_spool_path.unlink(missing_ok=True)
            raise
        self.pages += 1
        return fetched

    async def stage(self, stager: TableStager, where: str | None, limit: int) -> int:
        """Page every row of ``where`` in ``:id`` order into the stager."""

        after = None
        while True:
            fetched = await self.page(where, after, limit)
            try:
                staged = stager.add_csv(fetched.local_spool_path)
            finally:
                fetched.local_spool_path.unlink(missing_ok=True)
            if staged.rows == 0:
                return stager.rows
            require(staged.rows <= limit, "TABLE_SOURCE_PAGE_OVERSIZED")
            after = staged.last_row_id
            if staged.rows < limit:
                return stager.rows


# --- one table ---------------------------------------------------------------------


@dataclass
class RefreshOptions:
    deadline: float
    memory_mb: int = 1_536
    threads: int = 2
    full: bool = False
    token: str | None = None
    page_rows: int | None = None
    divipola: DivipolaReference | None = None
    http_factory: Callable[[Path], Any] | None = None
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))


def _http(spool: Path) -> ManagedHttpClient:
    return ManagedHttpClient(
        HostPolicyRegistry([host_policy()]), spool, clock=Clock(), max_redirects=0
    )


def _code(failure: BaseException) -> str:
    if isinstance(failure, ContractViolation):
        return failure.to_error_detail().code
    if isinstance(failure, asyncio.CancelledError | KeyboardInterrupt):
        return "TABLE_REFRESH_INTERRUPTED"
    return "TABLE_REFRESH_UNEXPECTED"


def _detail(failure: BaseException) -> dict[str, Any]:
    if not isinstance(failure, ContractViolation):
        return {}
    detail = failure.to_error_detail().details
    return {
        key: value
        for key, value in list(detail.items())[:8]
        if isinstance(value, int) or (isinstance(value, str) and len(value) <= 200)
    }


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def refresh_table(
    journal: RetainedTableJournal, definition: TableDefinition, options: RefreshOptions
) -> dict[str, Any]:
    """Refresh one table; on failure the previous revision keeps serving and the reason is kept."""

    store = journal.store
    divipola = options.divipola or load_divipola_reference(REPOSITORY_ROOT)
    journal.clear_scratch()
    admission = journal.admit(definition.table_id, definition.definition_sha256)
    run_id = admission.run_id
    staging = store.staging_dir() / run_id
    spool = store.spool_dir() / run_id
    try:
        http = (options.http_factory or _http)(spool)
        try:
            return await _refresh(journal, definition, options, divipola, admission, http, staging)
        finally:
            await http.close()
    except BaseException as failure:
        # Settle the attempt only when the published pointer is still the prior one.
        try:
            journal.fail(admission, _code(failure), _detail(failure))
        except (ContractViolation, OSError, ValueError):
            pass
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(spool, ignore_errors=True)


async def _refresh(journal, definition, options, divipola, admission, http, staging):
    store = journal.store
    table_id = definition.table_id
    acquirer = SocrataTableAcquirer(
        definition, http, admission.run_id, options.deadline, token=options.token
    )
    binding, _ = await acquirer.metadata()
    if binding.status == "broken":
        raise IntegrityFailure(
            "Source schema no longer binds.", code=binding.code or "TABLE_SOURCE_SCHEMA_CHANGED"
        )
    current = store.current(table_id)
    usable = servable(current, definition, divipola)
    if usable:
        try:
            store.identity(current, store.revision_dir(table_id, current.revision_id))
        except IntegrityFailure:
            usable = False
    now = options.now()
    refresh = definition.refresh
    reconcile_due = isinstance(refresh, Incremental) and (
        not usable
        or current.acquisition.last_full_at + timedelta(days=refresh.reconcile_days) <= now
    )
    skip = getattr(refresh, "skip_if_unchanged", True)
    if (
        usable
        and skip
        and not options.full
        and not reconcile_due
        and binding.rows_updated_at == current.source.rows_updated_at
    ):
        record = journal.unchanged(
            admission,
            {"revision_id": current.revision_id, "rows_updated_at": binding.rows_updated_at},
        )
        return {
            "status": "unchanged",
            "table_id": table_id,
            "run_id": record.run_id,
            "revision_id": current.revision_id,
            "rows_updated_at": binding.rows_updated_at,
        }
    incremental = (
        isinstance(refresh, Incremental)
        and usable
        and not reconcile_due
        and not options.full
        and current.acquisition.high_water_mark is not None
    )
    mode = "incremental" if incremental else "full"
    built = await _acquire_and_build(
        store, definition, options, divipola, acquirer, binding, current, mode, staging
    )
    result, acquisition, final_binding = built
    manifest = _manifest(
        definition, divipola, result, acquisition, final_binding, acquirer, current, options.now()
    )
    work = staging / "revision"
    write_manifest(manifest, work)
    prepared = journal.prepare(admission, manifest, work)
    store.publish(manifest, work, on_published=lambda: journal.published(prepared))
    return {
        "status": "published",
        "table_id": table_id,
        "run_id": admission.run_id,
        "revision_id": manifest.revision_id,
        "mode": manifest.acquisition.mode,
        "source_rows": manifest.quality.source_rows,
        "rows": manifest.quality.rows,
        "superseded": manifest.quality.superseded,
        "rejected": manifest.quality.rejected,
        "pages": manifest.acquisition.pages,
        "changes": manifest.changes.model_dump(mode="json"),
        "bytes": {name: item.bytes for name, item in manifest.files.items()},
        "seconds": round((manifest.built_at - manifest.acquisition.retrieved_from).total_seconds()),
    }


async def _acquire_and_build(
    store, definition, options, divipola, acquirer, binding, current, mode, staging
):
    previous_rows = merge_base = None
    if current is not None:
        directory = store.revision_dir(current.table_id, current.revision_id)
        previous_rows, merge_base = directory / "rows.parquet", directory / "raw.parquet"
    limit = options.page_rows or definition.source.page_rows
    attempt = 0
    while True:
        attempt += 1
        root = staging / f"attempt-{attempt}"
        runtime = TableBuildRuntime(
            root / "duckdb", memory_limit_mb=options.memory_mb, threads=options.threads
        )
        header = table_header(definition)
        stager = TableStager(runtime, root / "parts", header)
        acquirer.reset()
        retrieved_from = options.now()
        current_year = retrieved_from.astimezone(BOGOTA).year
        try:
            counts = await acquirer.window_counts(current_year)
            if mode == "incremental":
                since = current.acquisition.high_water_mark - timedelta(
                    minutes=definition.refresh.overlap_minutes
                )
                where = table_updated_since(since)
            else:
                since = None
                where = table_scope(definition)
            await acquirer.stage(stager, where, limit)
            final, _ = await acquirer.metadata()
            require(
                final.status != "broken" and final.schema_sha256 == binding.schema_sha256,
                "TABLE_SOURCE_SCHEMA_CHANGED",
            )
            retrieved_to = options.now()
            require(acquirer.monotonic() < options.deadline, "TABLE_REFRESH_DEADLINE")
            work = staging / "revision"
            shutil.rmtree(work, ignore_errors=True)
            plan = TableBuildPlan(
                definition=definition,
                header=header,
                parts=tuple(stager.parts),
                source_windows=counts,
                current_year=current_year,
                divipola=divipola,
                work=work,
                previous_rows=previous_rows,
                merge_into=merge_base if mode == "incremental" else None,
            )
            result = TableBuilder(runtime, plan).build()
        except SourceChanged:
            if attempt >= 2:
                raise
            shutil.rmtree(root, ignore_errors=True)
            continue
        except IntegrityFailure as error:
            if (
                mode != "incremental"
                or attempt >= 2
                or error.to_error_detail().code != "TABLE_ROWS_UNRECONCILED"
            ):
                raise
            # Rows were deleted or re-identified at the source: reconcile fully now.
            mode = "full"
            shutil.rmtree(root, ignore_errors=True)
            continue
        shutil.rmtree(root / "parts", ignore_errors=True)
        last_full = retrieved_from if mode == "full" else current.acquisition.last_full_at
        acquisition = {
            "mode": mode,
            "scope": table_scope(definition),
            "updated_since": since,
            "pages": acquirer.pages,
            "rows_fetched": result.fetched_rows,
            "page_receipts_sha256": acquirer.receipts.hexdigest(),
            "high_water_mark": _parse_time(result.high_water_mark),
            "last_full_at": last_full,
            "retrieved_from": retrieved_from,
            "retrieved_to": retrieved_to,
            "attempts": attempt,
        }
        return result, acquisition, final


def _manifest(
    definition: TableDefinition,
    divipola: DivipolaReference,
    result: TableBuildResult,
    acquisition: dict[str, Any],
    binding: SchemaBinding,
    acquirer: SocrataTableAcquirer,
    previous: RetainedTableManifest | None,
    built_at: datetime,
) -> RetainedTableManifest:
    source = definition.source
    assert isinstance(source, SocrataSource)  # noqa: S101 - checked by the acquirer
    return build_manifest(
        definition,
        result,
        source={
            "kind": "socrata",
            "dataset_id": source.dataset_id,
            "host": source.host,
            "title": source.title,
            "publisher": source.publisher,
            "licence": source.licence,
            "licence_id": source.licence_id,
            "landing_page": source.landing_page,
            "rows_updated_at": binding.rows_updated_at,
            "view_last_modified": binding.view_last_modified,
            "truth_last_modified": acquirer.truth,
            "schema_sha256": binding.schema_sha256,
            "unclassified_fields": list(binding.unclassified),
        },
        acquisition=acquisition,
        divipola=divipola,
        previous_revision_id=None if previous is None else previous.revision_id,
        built_at=built_at,
    )


# --- commands ---------------------------------------------------------------------


async def refresh(
    root: Path, table_ids: Sequence[str], options: RefreshOptions
) -> list[dict[str, Any]]:
    """Refresh tables one at a time; a failed table never stops the next one."""

    receipts = []
    with RetainedTableJournal(root).locked() as journal:
        for table_id in table_ids:
            definition = table_definition(table_id)
            try:
                receipt = await refresh_table(journal, definition, options)
            except Exception as error:
                receipt = {"status": "failed", "table_id": table_id, "code": _code(error)}
                if detail := _detail(error):
                    receipt["detail"] = detail
            print(json.dumps(receipt, sort_keys=True, default=str), flush=True)
            receipts.append(receipt)
    return receipts


async def check_schema(
    table_ids: Sequence[str], *, token: str | None = None, http=None
) -> list[dict]:
    """Bind each definition to live metadata; only light metadata requests are made."""

    receipts = []
    spool = Path(os.environ.get("TMPDIR", "/tmp")) / f"cpdi-check-schema-{os.getpid()}"  # noqa: S108 - private per-process directory for metadata bodies
    client = http or _http(spool)
    try:
        for table_id in table_ids:
            definition = table_definition(table_id)
            acquirer = SocrataTableAcquirer(
                definition, client, f"check-{os.getpid()}", time.monotonic() + 600, token=token
            )
            try:
                binding, _ = await acquirer.metadata()
                receipts.append(binding.receipt())
            except ContractViolation as error:
                receipts.append(
                    {"table_id": table_id, "status": "unreachable", "code": _code(error)}
                )
    finally:
        await client.close()
        shutil.rmtree(spool, ignore_errors=True)
    return receipts


def status(root: Path, *, verify: bool = False) -> dict[str, Any]:
    store = RetainedTableStore(root)
    journal = RetainedTableJournal(root)
    divipola = load_divipola_reference(REPOSITORY_ROOT)
    tables = {}
    for definition in table_definitions():
        table_id = definition.table_id
        entry: dict[str, Any] = {"revisions": [], "current": None}
        try:
            manifest = store.current(table_id)
            entry["revisions"] = store.revisions(table_id)
            if manifest is not None:
                directory = store.revision_dir(table_id, manifest.revision_id)
                store.identity(manifest, directory)
                entry["current"] = {
                    "revision_id": manifest.revision_id,
                    "servable": servable(manifest, definition, divipola),
                    "rows": manifest.quality.rows,
                    "source_rows": manifest.quality.source_rows,
                    "rows_updated_at": manifest.source.rows_updated_at,
                    "retrieved_to": manifest.acquisition.retrieved_to.isoformat(),
                    "built_at": manifest.built_at.isoformat(),
                    "bytes": sum(item.bytes for item in manifest.files.values()),
                }
                if verify:
                    store.verify(manifest, directory)
                    entry["current"]["verified"] = True
            attempts = journal.attempts(table_id, limit=60)
        except ContractViolation as error:
            entry["integrity_error"] = _code(error)
            attempts = []
        if attempts:
            latest = attempts[0]
            entry["last_attempt"] = {
                "run_id": latest.run_id,
                "phase": latest.phase,
                "code": latest.code,
                "started_at": latest.started_at.isoformat(),
                "recorded_at": latest.recorded_at.isoformat(),
            }
            failures = []
            for attempt in attempts:
                if attempt.phase != "failed":
                    break
                failures.append(attempt)
            entry["stale_since"] = failures[-1].started_at.isoformat() if failures else None
            entry["stale_reason"] = failures[0].code if failures else None
        tables[table_id] = entry
    return {"root": str(root), "tables": tables}


async def record_fixture(table_id: str, rows: int, out: Path, *, year: int | None = None) -> dict:
    """Record a small live sample through the same $select: metadata plus ``rows`` CSV rows."""

    definition = table_definition(table_id)
    source = definition.source
    assert isinstance(source, SocrataSource)  # noqa: S101 - every registered table is Socrata
    out.mkdir(parents=True, exist_ok=True)
    spool = out / ".spool"
    client = _http(spool)
    try:
        acquirer = SocrataTableAcquirer(
            definition, client, f"fixture-{os.getpid()}", time.monotonic() + 900, token=app_token()
        )
        binding, payload = await acquirer.metadata()
        require(binding.status != "broken", binding.code or "TABLE_SOURCE_SCHEMA_CHANGED")
        windows = definition.windows
        where = table_scope(definition)
        if windows is not None:
            chosen = year or datetime.now(BOGOTA).year - 1
            if definition.source_schema()[windows.field] == "number":
                where = f"{windows.field} = {chosen}"
            else:
                where = (
                    f"{windows.field} >= '{chosen:04d}-01-01T00:00:00' AND "
                    f"{windows.field} < '{chosen + 1:04d}-01-01T00:00:00'"
                )
        fetched = await acquirer.page(where, None, rows)
        try:
            body = fetched.local_spool_path.read_bytes()
        finally:
            fetched.local_spool_path.unlink(missing_ok=True)
        (out / "rows.csv").write_bytes(body)
        trimmed = {
            key: payload.get(key)
            for key in ("id", "name", "rowsUpdatedAt", "viewLastModified", "licenseId")
        }
        trimmed["columns"] = [
            {key: column.get(key) for key in ("fieldName", "dataTypeName", "name")}
            for column in payload["columns"]
        ]
        (out / "metadata.json").write_text(
            json.dumps(trimmed, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    finally:
        await client.close()
        shutil.rmtree(spool, ignore_errors=True)
    return {"table_id": table_id, "rows_csv_bytes": len(body), "where": where, "out": str(out)}


def _tables(arguments: argparse.Namespace, parser: argparse.ArgumentParser) -> list[str]:
    if arguments.all == bool(arguments.table):
        parser.error("give --all or at least one --table")
    known = [definition.table_id for definition in table_definitions()]
    selected = known if arguments.all else list(dict.fromkeys(arguments.table))
    unknown = set(selected) - set(known)
    if unknown:
        parser.error(f"unknown table: {sorted(unknown)[0]}")
    return selected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.runtime.retained_tables")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("tables")
    check = commands.add_parser("check-schema")
    check.add_argument("--all", action="store_true")
    check.add_argument("--table", action="append", default=[])
    run = commands.add_parser("refresh")
    run.add_argument("--root", type=Path, required=True)
    run.add_argument("--all", action="store_true")
    run.add_argument("--table", action="append", default=[])
    run.add_argument("--full", action="store_true", help="ignore incremental state and skips")
    run.add_argument("--deadline-seconds", type=int, default=4 * 3600 - 600)
    run.add_argument("--memory-mb", type=int, default=1536)
    show = commands.add_parser("status")
    show.add_argument("--root", type=Path, required=True)
    show.add_argument("--verify", action="store_true", help="re-hash every current file")
    settle = commands.add_parser("reconcile")
    settle.add_argument("--root", type=Path, required=True)
    settle.add_argument("--table", required=True)
    settle.add_argument("--run-id", required=True)
    back = commands.add_parser("rollback")
    back.add_argument("--root", type=Path, required=True)
    back.add_argument("--table", required=True)
    back.add_argument("--revision", required=True)
    fixture = commands.add_parser("record-fixture")
    fixture.add_argument("--table", required=True)
    fixture.add_argument("--rows", type=int, default=50)
    fixture.add_argument("--year", type=int)
    fixture.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args(argv)

    if arguments.command == "tables":
        print(json.dumps([item.table_id for item in table_definitions()]))
        return 0
    if arguments.command == "check-schema":
        receipts = asyncio.run(check_schema(_tables(arguments, parser), token=app_token()))
        print(json.dumps({"tables": receipts}, sort_keys=True))
        return 0 if all(item["status"] == "bound" for item in receipts) else 1
    if arguments.command == "record-fixture":
        if not 1 <= arguments.rows <= 1000:
            parser.error("--rows must be between 1 and 1000")
        receipt = asyncio.run(
            record_fixture(arguments.table, arguments.rows, arguments.out, year=arguments.year)
        )
        print(json.dumps(receipt, sort_keys=True))
        return 0
    root = arguments.root
    if not root.is_absolute():
        parser.error("--root must be absolute")
    if arguments.command == "status":
        print(json.dumps(status(root, verify=arguments.verify), sort_keys=True))
        return 0
    try:
        if arguments.command == "refresh":
            selected = _tables(arguments, parser)
            if (
                not 600 <= arguments.deadline_seconds <= 6 * 3600
                or not 256 <= arguments.memory_mb <= 4096
            ):
                parser.error("deadline or memory outside the reviewed bounds")
            options = RefreshOptions(
                deadline=time.monotonic() + arguments.deadline_seconds,
                memory_mb=arguments.memory_mb,
                full=arguments.full,
                token=app_token(),
                divipola=load_divipola_reference(REPOSITORY_ROOT),
            )
            with heavy_job_lock(configured_lock(), wait_seconds=configured_wait(3600)):
                receipts = asyncio.run(refresh(root, selected, options))
            print(json.dumps({"status": "done", "tables": receipts}, sort_keys=True, default=str))
            return 0 if all(item["status"] != "failed" for item in receipts) else 1
        with RetainedTableJournal(root).locked() as journal:
            table_definition(arguments.table)
            if arguments.command == "reconcile":
                receipt = journal.reconcile(arguments.table, arguments.run_id).model_dump(
                    mode="json"
                )
            else:
                manifest = journal.store.rollback(arguments.table, arguments.revision)
                receipt = {
                    "status": "rolled_back",
                    **revision_ref(manifest).model_dump(mode="json"),
                }
    except ContractViolation as error:
        code = _code(error)
        busy = code in {"TABLE_REFRESH_RUNNING", "HEAVY_JOB_BUSY"}
        print(json.dumps({"status": "rejected" if busy else "failed", "code": code}), flush=True)
        return 2 if busy else 1
    except Exception:
        print(json.dumps({"status": "failed", "code": "TABLE_REFRESH_UNEXPECTED"}), flush=True)
        raise
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
