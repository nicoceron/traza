"""Retained source tables: the reviewed definitions against the live sources.

    python -m ops.runtime.retained_tables tables
    python -m ops.runtime.retained_tables check-schema (--all | --table TABLE_ID ...)
    python -m ops.runtime.retained_tables record-fixture --table TABLE_ID --rows 50 --out DIR

``check-schema`` binds every definition to the live Socrata view metadata with
light metadata requests only and exits 0 when every table binds. ``record-fixture``
records a small live sample through the definition's own explicit ``$select``,
so excluded personal fields are never requested.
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
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_lakehouse import TableDefinition
from cpdi_source_socrata import (
    SchemaBinding,
    SocrataSource,
    bind_table_schema,
    parse_table_window_counts,
    table_definition,
    table_definitions,
    table_page_query,
    table_scope,
    table_window_count_query,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
POLICY_ID = "retained-tables-socrata"
SOURCE_SYSTEM_ID = "socrata-retained-tables"
USER_AGENT = "CPDI-RetainedTables/1 (+https://github.com/nicoceron/col-data-engine)"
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


# --- commands ---------------------------------------------------------------------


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
    if not 1 <= arguments.rows <= 1000:
        parser.error("--rows must be between 1 and 1000")
    receipt = asyncio.run(
        record_fixture(arguments.table, arguments.rows, arguments.out, year=arguments.year)
    )
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
