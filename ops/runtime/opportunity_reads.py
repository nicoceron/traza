"""P22 bounded buyer discovery and immutable, network-free snapshot resolution.

Public interface: await read(BuyerScope) -> BuyerResult JSON;
resolve(snapshot_id) -> BuyerSnapshot JSON (synchronous, no network).
P09 owns query/schema/normalization, P07 transport, P03 immutable objects and P05
the disposable shared index and persisted fill budget. No tenant inputs belong here.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

import httpx
from pydantic import ValidationError

from cpdi_app_state import PublicReadCache
from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    FetchRequest,
    HostPolicy,
    IntegrityFailure,
    NotFound,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    RateLimited,
    ResourceLimitExceeded,
    RunContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.opportunities import SOURCES, BuyerResult, BuyerScope, BuyerSnapshot
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_source_socrata import (
    BUYER_DISCOVERY_HOST as HOST,
    BUYER_DISCOVERY_VERSION as VERSION,
    buyer_query_parameters as query_parameters,
    buyer_used_schema as used_schema,
    normalize_buyer_snapshot as normalize_snapshot,
    validate_buyer_metadata as validate_metadata,
    validate_buyer_scope as validate_scope,
)

_REAL_MANAGED_HTTP = ManagedHttpClient

TTL = 6 * 3600
MAX_BYTES = 2 * 1024 * 1024
MIN_FREE_BYTES = 2 * 1024**3
# Three requests, <=2 P07 attempts each, plus normalized output and P03 staging.
# Failed/cancelled fills keep this conservative acquisition charge. Successful
# fills account actual acquired + retained bytes; retained evidence is never evicted.
FILL_RESERVATION = 8 * MAX_BYTES
FILL_SECONDS = 45
LOCK_WAIT_SECONDS = 22
MAX_FILLS = 4
BUCKET = "buyer-discovery"


def _json(data: bytes) -> Any:
    def pairs(values: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def constant(_value: str) -> None:
        raise ValueError("non-finite JSON")

    return json.loads(data, object_pairs_hook=pairs, parse_constant=constant)


def safe_cause(error: BaseException, stage: str) -> dict[str, Any]:
    """Preserve actionable codes/status without exception text, URLs or raw rows."""
    source = error.to_error_detail() if isinstance(error, ContractViolation) else None
    code = (
        source.code
        if source is not None
        else {
            ValueError: "BUYER_LOCAL_VALUE_ERROR",
            TypeError: "BUYER_LOCAL_TYPE_ERROR",
            KeyError: "BUYER_LOCAL_KEY_ERROR",
            TimeoutError: "BUYER_TIMEOUT",
            asyncio.CancelledError: "BUYER_CANCELLED",
        }.get(type(error), "BUYER_LOCAL_FAILURE")
    )
    result: dict[str, Any] = {
        "stage": stage,
        "cause_code": code if re.fullmatch(r"[A-Z0-9_]{1,100}", code) else "BUYER_LOCAL_FAILURE",
    }
    if source is not None:
        status = source.details.get("status_code")
        if type(status) is int and 100 <= status <= 599:
            result["status_code"] = status
        category = source.details.get("transport_category")
        if isinstance(category, str) and category in {
            "connect_timeout",
            "read_timeout",
            "write_timeout",
            "pool_timeout",
            "timeout",
            "connect_error",
            "read_error",
            "write_error",
            "close_error",
            "local_protocol_error",
            "remote_protocol_error",
            "proxy_error",
            "unsupported_protocol",
            "transport_error",
        }:
            result["transport_category"] = category
    return result


def host_policy() -> HostPolicy:
    return HostPolicy(
        host_policy_id="buyer-discovery-socrata",
        allowed_schemes={"https"},
        allowed_hosts={"www.datos.gov.co"},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        max_concurrency=2,
        requests_per_second=2,
        burst=1,
        connect_timeout_seconds=5,
        # Rare phrases can require a full year scan. Avoid restarting a healthy
        # projection at 12s. The outer deadline still covers every request and retry.
        read_timeout_seconds=41,
        max_response_bytes=MAX_BYTES,
        retryable_status_codes={429, 500, 502, 503, 504},
        max_attempts=2,
        user_agent="CPDI-bounded-buyer-discovery/1",
    )


class Clock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


async def _anonymous_request(request: httpx.Request) -> None:
    # Connection reuse must not pass publisher cookies between public queries.
    request.headers.pop("cookie", None)


class OpportunityReads:
    def __init__(
        self,
        root: Path,
        *,
        scratch_root: Path,
        now: Callable[[], float] = time.time,
        schema_monitor=None,
    ) -> None:
        if not isinstance(root, Path) or not isinstance(scratch_root, Path):
            raise TypeError("Buyer reader root and scratch_root must be Path values.")
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        namespace = hashlib.sha256(str(self.root).encode()).hexdigest()[:20]
        self.scratch = scratch_root.resolve() / f"buyer-{namespace}"
        self.scratch.mkdir(parents=True, exist_ok=True)
        self.store = LocalFilesystemObjectStore(self.root / "objects", bucket=BUCKET)
        self.cache = PublicReadCache(self.root / "cache.sqlite", rolling_day=True)
        self.now = now
        self.schema_monitor = schema_monitor
        self._inflight: dict[str, asyncio.Task] = {}
        self._slots = asyncio.BoundedSemaphore(MAX_FILLS)
        self._owner: TextIO | None = None
        self._active = 0
        self._pool: httpx.AsyncClient | None = None
        self._http: ManagedHttpClient | None = None

    def _transport(self) -> ManagedHttpClient:
        if self._http is None:
            policy = host_policy()
            self._pool = httpx.AsyncClient(
                follow_redirects=False,
                limits=httpx.Limits(max_connections=policy.max_concurrency, keepalive_expiry=30),
                event_hooks={"request": [_anonymous_request]},
            )
            self._http = ManagedHttpClient(
                HostPolicyRegistry([policy]),
                self.scratch,
                clock=Clock(),
                client=self._pool,
                max_redirects=0,
            )
        return self._http

    async def close(self) -> None:
        # A disconnected visitor can leave a shielded fill finishing in the background.
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._pool is not None:
            await self._pool.aclose()
            self._pool = None
            self._http = None

    @staticmethod
    def cache_key(scope: BuyerScope) -> str:
        scope = validate_scope(scope)
        return canonical_json_hash(
            {
                "version": VERSION,
                "scope": scope.model_dump(mode="json"),
                "query": query_parameters(scope),
                "schema": used_schema(scope),
            }
        )

    def _load(self, ref: ObjectRef, expected_id: str) -> dict[str, Any]:
        try:
            if (
                ref.bucket != BUCKET
                or ref.key.root != f"snapshots/{expected_id}.json"
                or ref.size_bytes > MAX_BYTES
            ):
                raise ValueError("identity")
            with self.store.open_reader(ref) as reader:
                body = reader.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise ValueError("size")
            snapshot = BuyerSnapshot.model_validate_json(body)
            if (
                snapshot.snapshot_id != expected_id
                or snapshot.query_sha256 != canonical_json_hash(query_parameters(snapshot.scope))
                or snapshot.schema_sha256 != canonical_json_hash(used_schema(snapshot.scope))
            ):
                raise ValueError("binding")
            self._verify_bundle(snapshot, ref)
            return snapshot.model_dump(mode="json")
        except (ContractViolation, ValidationError, ValueError, TypeError, KeyError, OSError):
            raise IntegrityFailure(
                "La evidencia guardada no supera la verificación de integridad.",
                code="BUYER_SNAPSHOT_INTEGRITY",
            ) from None

    def _object_bytes(self, ref: ObjectRef) -> bytes:
        if ref.bucket != BUCKET or ref.size_bytes > MAX_BYTES:
            raise ValueError("bounded object identity")
        with self.store.open_reader(ref) as reader:
            data = reader.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("bounded object size")
        return data

    def _verify_bundle(self, snapshot: BuyerSnapshot, snapshot_ref: ObjectRef) -> None:
        prefix = f"provenance/{snapshot.snapshot_id}/"
        objects = list(self.store.list_prefix(prefix, limit=2))
        if len(objects) != 1:
            raise ValueError("missing or ambiguous provenance binding")
        stat = objects[0]
        if stat.key.root != f"{prefix}{stat.sha256.hex_digest}.json":
            raise ValueError("provenance filename hash")
        ref = ObjectRef(
            bucket=BUCKET,
            key=stat.key,
            sha256=stat.sha256,
            size_bytes=stat.size_bytes,
            content_type="application/json",
        )
        bundle = _json(self._object_bytes(ref))
        if (
            bundle["version"] != "buyer-provenance/1"
            or bundle["snapshot_ref"] != snapshot_ref.model_dump(mode="json")
            or bundle["snapshot_id"] != snapshot.snapshot_id
            or bundle["query"] != [list(pair) for pair in query_parameters(snapshot.scope)]
            or bundle["metadata_bodies_retained"] is not False
        ):
            raise ValueError("provenance binding")
        projection_ref = ObjectRef.model_validate(bundle["projection_ref"])
        if projection_ref.key.root != f"projections/{projection_ref.sha256.hex_digest}.json":
            raise ValueError("projection identity")
        rows = _json(self._object_bytes(projection_ref))
        if canonical_json_hash(rows) != bundle["original_projection_sha256"]:
            raise ValueError("original projection hash")
        receipts = bundle["responses"]
        if not isinstance(receipts, list) or len(receipts) != 3:
            raise ValueError("response receipts")
        for index, receipt in enumerate(receipts):
            endpoint = "resource" if index == 1 else "api/views"
            expected_url = f"{HOST}/{endpoint}/{snapshot.dataset_id}.json"
            stamp = datetime.fromisoformat(receipt["retrieved_at"])
            if (
                set(receipt) != {"url", "status", "retrieved_at", "body_sha256", "size_bytes"}
                or receipt["url"] != expected_url
                or receipt["status"] != 200
                or stamp.tzinfo is None
                or type(receipt["size_bytes"]) is not int
                or not 0 < receipt["size_bytes"] <= MAX_BYTES
                or not re.fullmatch(r"[a-f0-9]{64}", receipt["body_sha256"])
            ):
                raise ValueError("response receipt identity")
        if (
            receipts[1]["body_sha256"] != projection_ref.sha256.hex_digest
            or receipts[1]["size_bytes"] != projection_ref.size_bytes
        ):
            raise ValueError("original response binding")
        replay = normalize_snapshot(
            snapshot.scope,
            rows,
            bundle["metadata_before"],
            bundle["metadata_after"],
            observed_at=snapshot.observed_at,
        )
        # Source-bound fields must replay exactly. Historical presentation wording
        # remains pinned by the DTO's own snapshot hash, not replaced by new copy.
        historical = snapshot.model_dump(mode="json")
        replayed = replay.model_dump(mode="json")
        for field in ("snapshot_id", "limitations"):
            historical.pop(field)
            replayed.pop(field)
        if replayed != historical:
            raise ValueError("original projection replay")

    def resolve(self, snapshot_id: str) -> dict[str, Any]:
        """Resolve by content-bound ID, not TTL/cache; never instantiate a client."""
        if not isinstance(snapshot_id, str) or not re.fullmatch(r"bd-[a-f0-9]{64}", snapshot_id):
            raise ContractViolation("Identificador inválido.", code="BUYER_SNAPSHOT_ID_INVALID")
        key = ObjectKey(f"snapshots/{snapshot_id}.json")
        try:
            stat = self.store.stat(key)
        except NotFound:
            raise NotFound(
                "No se encontró la evidencia solicitada.", code="BUYER_SNAPSHOT_NOT_FOUND"
            ) from None
        ref = ObjectRef(
            bucket=BUCKET,
            key=key,
            sha256=stat.sha256,
            size_bytes=stat.size_bytes,
            content_type="application/json",
        )
        # The ID binds the entire normalized document independently of stat/ref.
        return self._load(ref, snapshot_id)

    def _cached(self, scope: BuyerScope) -> dict[str, Any] | None:
        entry = self.cache.lookup(self.cache_key(scope))
        if entry is None:
            return None
        try:
            ref = ObjectRef.model_validate_json(entry[1])
            match = re.fullmatch(r"snapshots/(bd-[a-f0-9]{64})\.json", ref.key.root)
            if match is None:
                raise ValueError("identity")
            snapshot = self._load(ref, match[1])
            if snapshot["scope"] != scope.model_dump(mode="json"):
                raise ValueError("scope")
            observed = datetime.fromisoformat(snapshot["observed_at"]).timestamp()
            ages = (self.now() - entry[0], self.now() - observed)
        except (ValidationError, ValueError, TypeError):
            raise IntegrityFailure(
                "El índice de consultas no supera la verificación.",
                code="BUYER_CACHE_INTEGRITY",
            ) from None
        # No stale-success fallback, even for a rate limit or transport failure.
        return snapshot if all(0 <= age < TTL for age in ages) else None

    @asynccontextmanager
    async def _fill_lock(self) -> AsyncIterator[None]:
        # One process owns the root, including its shared upstream pacing.
        # Only its event loop can admit overlapping, independently staged runs.
        try:
            async with asyncio.timeout(LOCK_WAIT_SECONDS):
                await self._slots.acquire()
                try:
                    while self._owner is None:
                        lock = (self.root / "fill.lock").open("a")
                        try:
                            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            lock.close()
                            await asyncio.sleep(0.05)
                        except BaseException:
                            lock.close()
                            raise
                        else:
                            self._owner = lock
                except BaseException:
                    self._slots.release()
                    raise
        except TimeoutError:
            raise RateLimited(
                "Otra consulta está cargando evidencia. Reintenta más tarde.",
                code="BUYER_FILL_BUSY",
            ) from None
        self._active += 1
        try:
            yield
        finally:
            self._active -= 1
            self._slots.release()
            if not self._active:
                owner, self._owner = self._owner, None
                if owner is not None:
                    owner.close()

    def _cleanup(self) -> None:
        # The first entrant sweeps crashed runs before creating any workspace.
        if self._active != 1:
            return
        for orphan in self.scratch.glob("run-*"):
            if orphan.is_dir() and not orphan.is_symlink():
                shutil.rmtree(orphan)

    def free_bytes(self) -> int:
        return min(shutil.disk_usage(path).free for path in (self.root, self.scratch))

    def _reserve(self, key: str, run_id: str) -> None:
        # All current fills may still consume their full reservation.
        if self.free_bytes() < MIN_FREE_BYTES + max(1, self._active) * FILL_RESERVATION:
            raise DependencyUnavailable(
                "Espacio insuficiente para guardar evidencia.", code="BUYER_EVIDENCE_BUDGET"
            )
        try:
            self.cache.reserve(key, run_id, self.now(), FILL_RESERVATION, None)
        except RateLimited:
            raise RateLimited(
                "Espera un minuto antes de repetir esta consulta.", code="BUYER_QUERY_BUDGET"
            ) from None

    def preview(self, scope: BuyerScope) -> dict[str, Any]:
        """A separate, dated index. No proof ID or live result-cache entry."""
        scope = validate_scope(scope)
        root = os.environ.get("TRAZA_BUYER_INDEX")
        if not root:
            raise DependencyUnavailable("Índice no disponible.", code="BUYER_INDEX_UNAVAILABLE")
        path = Path(root) / f"{scope.stage}-{scope.year}.sqlite"
        term = scope.term.upper()
        # FTS5 detail=none stores membership only. Look up literal trigrams,
        # then check the entire substring to reject out-of-order candidates.
        pieces = dict.fromkeys(term[i : i + 3] for i in range(len(term) - 2))
        match = " AND ".join('"' + part.replace('"', '""') + '"' for part in pieces)
        rows = []
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                deadline = time.monotonic() + 3
                db.set_progress_handler(lambda: int(time.monotonic() > deadline), 5000)
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA mmap_size=268435456")
                ((stage, year, dataset, revision, observed, entries, receipts, truth),) = (
                    db.execute("SELECT * FROM meta LIMIT 2")
                )
                if (
                    (stage, year, dataset) != (scope.stage, scope.year, SOURCES[scope.stage])
                    or not 0 <= self.now() - observed <= 48 * 3600
                    or not truth
                    or not re.fullmatch("[0-9a-f]{64}", receipts)
                    or type(entries) is not int
                    or entries < 0
                ):
                    raise ValueError("source identity")
                if entries > 0:
                    cursor = db.execute(
                        "SELECT source,buyer,record,description,published FROM grams "
                        "JOIN item ON item.rowid=grams.rowid WHERE grams MATCH ? LIMIT 4096",
                        (match,),
                    )
                    for source, buyer, record, description, published in cursor:
                        if term not in description[:12000].upper() or not buyer or not record:
                            continue
                        rows.append(
                            {
                                "source_row": source,
                                "buyer": buyer[:500],
                                "record": record[:300],
                                "description": description[:12000],
                                "published": published[:500],
                            }
                        )
                        if len(rows) == 10:
                            break
        except (ValueError, TypeError, sqlite3.Error, OSError):
            raise DependencyUnavailable(
                "Índice no disponible.", code="BUYER_INDEX_UNAVAILABLE"
            ) from None
        return {
            "version": "buyer-preview/1",
            "stage": stage,
            "year": year,
            "term": scope.term,
            "dataset": dataset,
            "revision": revision,
            "indexed_at": datetime.fromtimestamp(observed, UTC).isoformat(),
            "rows": rows,
        }

    async def read(self, scope: BuyerScope) -> dict[str, Any]:
        scope = validate_scope(scope)
        # Share only identical public work within this event loop. Each HTTP
        # caller still passes its own policy, validation and admission checks.
        key = self.cache_key(scope)
        pending = self._inflight.get(key)
        if pending is not None and not pending.done():
            result = await asyncio.shield(pending)
            return {**result, "cache_state": "reused"}
        task = asyncio.create_task(self._bounded_read(scope))
        self._inflight[key] = task

        def retire(done):
            if self._inflight.get(key) is done:
                del self._inflight[key]
            if not done.cancelled():
                done.exception()  # All visitors may have disconnected.

        task.add_done_callback(retire)
        return await asyncio.shield(task)

    async def _bounded_read(self, scope: BuyerScope) -> dict[str, Any]:
        # One deadline includes lock contention, cache checks and the source fill.
        # It stays below the BFF's 50-second timeout; no timeout restarts the query.
        try:
            async with asyncio.timeout(FILL_SECONDS):
                return await self._read(scope)
        except TimeoutError:
            raise DependencyUnavailable(
                "La consulta excedió el tiempo permitido.",
                code="BUYER_SOURCE_TIMEOUT",
                details={"stage": scope.stage},
            ) from None

    def _check_revision(self, scope: BuyerScope) -> BuyerScope:
        # A follow-up must match a verified first page for this exact public query.
        first = scope.model_copy(update={"page": None, "revision": None})
        if scope.page:
            initial = self._cached(first)
            if (
                not initial
                or not initial["truncated"]
                or initial["source_revision"] != scope.revision
            ):
                raise ContractViolation("Reinicia la consulta.", code="BUYER_SOURCE_CHANGED")
        return first

    async def _read(self, scope: BuyerScope) -> dict[str, Any]:
        self._check_revision(scope)
        cached = self._cached(scope)
        if cached is not None:
            return BuyerResult(snapshot=cached, cache_state="reused").model_dump(mode="json")
        async with self._fill_lock():
            self._cleanup()
            first = self._check_revision(scope)
            cached = self._cached(scope)
            if cached is not None:
                return BuyerResult(snapshot=cached, cache_state="reused").model_dump(mode="json")
            key, run_id = self.cache_key(scope), f"buyer-{uuid.uuid4().hex}"
            self._reserve(key, run_id)
            try:
                snapshot, reference, acquired = await self._fill(scope, run_id)
                # Reopen and verify all three retained objects before publishing.
                verified = await asyncio.to_thread(self._load, reference, snapshot["snapshot_id"])
                self.cache.commit(key, run_id, self.now(), reference, actual_bytes=acquired)
                return BuyerResult(snapshot=verified, cache_state="fetched").model_dump(mode="json")
            except BaseException as error:
                details = safe_cause(error, scope.stage)
                code = details["cause_code"]
                self.cache.fail(run_id, code)
                if scope.page and code == "BUYER_SOURCE_CHANGED":
                    self.cache.expire(self.cache_key(first))
                if isinstance(error, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
                    raise
                if isinstance(error, ContractViolation) and code.startswith("BUYER_"):
                    raise
                if isinstance(error, RateLimited):
                    raise RateLimited(
                        "La fuente limita temporalmente esta consulta.",
                        code="BUYER_SOURCE_RATE_LIMITED",
                        details=details,
                    ) from None
                if isinstance(error, ResourceLimitExceeded):
                    raise ResourceLimitExceeded(
                        "La respuesta excede el límite permitido.",
                        code="BUYER_SOURCE_TOO_LARGE",
                        details=details,
                    ) from None
                raise DependencyUnavailable(
                    "No se pudo completar la consulta acotada de esta etapa.",
                    code="BUYER_SOURCE_UNAVAILABLE",
                    details=details,
                ) from None

    def _retain(
        self,
        snapshot: BuyerSnapshot,
        work: Path,
        *,
        projection_path: Path,
        metadata_before: dict,
        metadata_after: dict,
        responses: list[dict],
    ) -> tuple[ObjectRef, int]:
        original = projection_path.read_bytes()
        if len(original) > MAX_BYTES:
            raise ResourceLimitExceeded("Proyección excesiva.", code="BUYER_SOURCE_TOO_LARGE")
        rows = _json(original)
        # Revalidate BEFORE retaining raw bytes, including the sentinel and all
        # selected keys. Metadata owner/contact bodies never enter the store.
        replay = normalize_snapshot(
            snapshot.scope,
            rows,
            metadata_before,
            metadata_after,
            observed_at=snapshot.observed_at,
        )
        if replay != snapshot:
            raise IntegrityFailure("Proyección distinta.", code="BUYER_FETCH_INTEGRITY")
        projection_ref = self.store.put_file(
            projection_path,
            ObjectKey(f"projections/{hashlib.sha256(original).hexdigest()}.json"),
            ObjectMetadata(content_type="application/json"),
        )
        data = canonical_json_dumps(snapshot).encode()
        if len(data) > MAX_BYTES:
            raise ResourceLimitExceeded(
                "La proyección excede el límite permitido.", code="BUYER_SNAPSHOT_TOO_LARGE"
            )
        path = work / "snapshot.json"
        path.write_bytes(data)
        snapshot_ref = self.store.put_file(
            path,
            ObjectKey(f"snapshots/{snapshot.snapshot_id}.json"),
            ObjectMetadata(content_type="application/json"),
        )

        def selected_metadata(payload: dict) -> dict:
            validated = validate_metadata(snapshot.scope, payload)
            return {
                "id": snapshot.dataset_id,
                "licenseId": payload["licenseId"],
                "rowsUpdatedAt": validated.revision,
                "columns": [
                    {"fieldName": name, "dataTypeName": kind}
                    for name, kind in used_schema(snapshot.scope).items()
                ],
            }

        bundle = {
            "version": "buyer-provenance/1",
            "snapshot_id": snapshot.snapshot_id,
            "snapshot_ref": snapshot_ref.model_dump(mode="json"),
            "query": query_parameters(snapshot.scope),
            "projection_ref": projection_ref.model_dump(mode="json"),
            "original_projection_sha256": canonical_json_hash(rows),
            "metadata_before": selected_metadata(metadata_before),
            "metadata_after": selected_metadata(metadata_after),
            "metadata_bodies_retained": False,
            "responses": responses,
        }
        body = canonical_json_dumps(bundle).encode()
        if len(body) > MAX_BYTES:
            raise ResourceLimitExceeded("Recibo excesivo.", code="BUYER_SNAPSHOT_TOO_LARGE")
        bundle_path = work / "provenance.json"
        bundle_path.write_bytes(body)
        bundle_ref = self.store.put_file(
            bundle_path,
            ObjectKey(f"provenance/{snapshot.snapshot_id}/{hashlib.sha256(body).hexdigest()}.json"),
            ObjectMetadata(content_type="application/json"),
        )
        return snapshot_ref, sum(r.size_bytes for r in (snapshot_ref, projection_ref, bundle_ref))

    async def _acquire(self, stage, query, run_id, work, *, revision=None):
        """One bounded P07 acquisition shared by discovery and exact-row reads."""
        dataset = SOURCES[stage]
        metadata_url = f"{HOST}/api/views/{dataset}.json"
        rows_url = f"{HOST}/resource/{dataset}.json"
        context = RunContext(
            trace_id=run_id,
            pipeline_run_id=run_id,
            package_id="P22",
            idempotency_key=run_id,
            requested_by="public-buyer-discovery",
        )
        policy = host_policy()
        pooled = ManagedHttpClient is _REAL_MANAGED_HTTP
        http = (
            self._transport()
            if pooled
            else ManagedHttpClient(
                HostPolicyRegistry([policy]), work, clock=Clock(), max_redirects=0
            )
        )
        payloads, responses, acquired = [], [], 0
        projection_path = None
        try:
            for index, url in enumerate((metadata_url, rows_url, metadata_url)):
                request = FetchRequest(
                    source_system_id="socrata-www-datos-gov-co",
                    asset_id=f"buyer-{dataset}",
                    url=url,
                    query=query if index == 1 else [],
                    host_policy_id=policy.host_policy_id,
                    expected_content_types=["application/json"],
                    max_response_bytes=MAX_BYTES,
                    idempotency_key=f"{run_id}:{index}",
                )
                fetched = (
                    await http.fetch(request, context, spool_dir=work)
                    if pooled
                    else await http.fetch(request, context)
                )
                if fetched.observation.status_code != 200:
                    raise DependencyUnavailable(
                        "La fuente rechazó la consulta de esta etapa.",
                        code="BUYER_SOURCE_ACCESS_UNAVAILABLE"
                        if fetched.observation.status_code in {401, 403}
                        else "BUYER_SOURCE_UNAVAILABLE",
                        details={
                            "stage": stage,
                            "status_code": fetched.observation.status_code,
                            "phase": ("metadata_before", "projection", "metadata_after")[index],
                        },
                    )
                if fetched.classification != "expected_data" or fetched.warning_codes:
                    raise ContractViolation(
                        "La fuente no devolvió el formato aprobado.",
                        code="BUYER_SOURCE_FORMAT_INVALID",
                        details={"stage": stage},
                    )
                data = fetched.local_spool_path.read_bytes()
                if (
                    len(data) > MAX_BYTES
                    or len(data) != fetched.size_bytes
                    or hashlib.sha256(data).hexdigest() != fetched.sha256.hex_digest
                ):
                    raise IntegrityFailure(
                        "La respuesta no supera la verificación.", code="BUYER_FETCH_INTEGRITY"
                    )
                try:
                    payload = _json(data)
                except (ValueError, UnicodeError):
                    raise ContractViolation(
                        "La fuente no devolvió JSON válido.",
                        code="BUYER_SOURCE_FORMAT_INVALID",
                        details={"stage": stage},
                    ) from None
                acquired += len(data)
                responses.append(
                    {
                        "url": str(fetched.observation.final_url),
                        "status": fetched.observation.status_code,
                        "retrieved_at": fetched.observation.retrieved_at.isoformat(),
                        "body_sha256": fetched.sha256.hex_digest,
                        "size_bytes": fetched.size_bytes,
                    }
                )
                if index != 1:
                    from ops.runtime.source_drift import validate_metadata_with_incident

                    metadata = validate_metadata_with_incident(
                        stage,
                        payload,
                        monitor=self.schema_monitor,
                        response_sha256=fetched.sha256.hex_digest,
                        run_id=run_id,
                        phase="metadata_before" if index == 0 else "metadata_after",
                        observed_at=datetime.fromtimestamp(self.now(), UTC),
                    )
                    if revision and metadata.revision != revision:
                        raise ContractViolation(
                            "Reinicia la consulta.", code="BUYER_SOURCE_CHANGED"
                        )
                else:
                    projection_path = fetched.local_spool_path
                payloads.append(payload)
        finally:
            if not pooled:
                await http.close()
        if projection_path is None:
            raise IntegrityFailure("Proyección ausente.", code="BUYER_FETCH_INTEGRITY")
        return payloads, responses, projection_path, acquired

    async def _fill(self, scope: BuyerScope, run_id: str) -> tuple[dict, ObjectRef, int]:
        with tempfile.TemporaryDirectory(prefix="run-", dir=self.scratch) as temporary:
            work = Path(temporary)
            payloads, responses, projection_path, acquired = await self._acquire(
                scope.stage, query_parameters(scope), run_id, work, revision=scope.revision
            )
            snapshot = normalize_snapshot(
                scope,
                payloads[1],
                payloads[0],
                payloads[2],
                observed_at=datetime.fromtimestamp(self.now(), UTC).isoformat(),
            )
            # Keep durable writes and their fsyncs off the HTTP event loop.
            # A cancelled waiter must not delete scratch files under a writer.
            retain = asyncio.create_task(
                asyncio.to_thread(
                    self._retain,
                    snapshot,
                    work,
                    projection_path=projection_path,
                    metadata_before=payloads[0],
                    metadata_after=payloads[2],
                    responses=responses,
                )
            )
            try:
                reference, retained_bytes = await asyncio.shield(retain)
            except asyncio.CancelledError:
                await asyncio.gather(retain, return_exceptions=True)
                raise
        return snapshot.model_dump(mode="json"), reference, acquired + retained_bytes

    async def revalidate_contract(self, identity):
        from ops.runtime.contract_reads import ContractRevalidationReads

        return await ContractRevalidationReads(self).read(identity)

    def resolve_contract(self, proof_id):
        from ops.runtime.contract_reads import ContractRevalidationReads

        return ContractRevalidationReads(self).resolve(proof_id)
