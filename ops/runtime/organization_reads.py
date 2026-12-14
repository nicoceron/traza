"""P22 bounded source snapshots for public organization evidence.

P07 owns network access, P09/P12 validate projections, P03/P05 own storage.
Only safe projections survive. Raw OFAC files are removed with scratch.
The receipt-backed procurement join is delegated to ``organization_procurement``.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import shutil
import tempfile
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from cpdi_app_state import PublicReadCache
from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    FetchRequest,
    HostPolicy,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    RateLimited,
    RunContext,
    canonical_json_dumps,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_source_socrata import (
    COMPANY_LOOKUP_URL as COMPANY_URL,
    COMPANY_LOOKUP_VERSION as COMPANY_VERSION,
    lookup_query,
    normalize_lookup,
)
from cpdi_source_web import (
    OFAC_ALT_URL as ALT_URL,
    OFAC_ORGANIZATION_VERSION as OFAC_VERSION,
    OFAC_SDN_URL as SDN_URL,
    UN_CONSOLIDATED_URL,
    UN_EXPECTED_CONTENT_TYPES,
    UN_ORGANIZATION_VERSION,
    UN_REDIRECT_HOSTS,
    normalize_aliases,
    normalize_sdn,
    normalized_name,
    screen_name,
)
from ops.runtime.socrata_auth import socrata_request_headers

STORAGE_BUDGET = 512 * 1024 * 1024
MAX_BYTES = 16 * 1024 * 1024
SCREENING_SOURCE_SECONDS = 30
# A cold SDN transfer can take over 45 seconds. Keep the shared deadline
# below the 105-second web gateway limit and reserve time for the alias file.
SDN_TRANSFER_SECONDS = 70
SCREENING_BUDGET_SECONDS = 95
LOOKUP_TTL_SECONDS = 6 * 3600
LOOKUP_MAX_BYTES = 512_000
SCREENING_TTL_SECONDS = 3600
UN_SCREENING_POLICY = "primary-strong/1"
UN_SCREENING_VERSION = f"{UN_ORGANIZATION_VERSION}:{UN_SCREENING_POLICY}"


class Clock:
    def now_utc(self):
        return datetime.now(UTC)


class OrganizationReads:
    def __init__(self, root: Path, *, fetcher=None, now=time.time, remote_store=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir(exist_ok=True)
        self.store = LocalFilesystemObjectStore(self.root / "objects", bucket="organizations")
        self.cache = PublicReadCache(self.root / "cache.sqlite")
        # Own admission ledger: joins never consume the lookup/screening budget.
        self.procurement_cache = PublicReadCache(self.root / "procurement-cache.sqlite")
        self.fetcher, self.now = fetcher, now
        # Shared only by redacted procurement joins; raw-NIT lookups stay strictly local.
        self.remote_store = remote_store
        self._procurement_inflight: dict[str, asyncio.Task] = {}
        self._procurement_pool: httpx.AsyncClient | None = None
        self._procurement_http: ManagedHttpClient | None = None

    async def close(self) -> None:
        tasks = list(self._procurement_inflight.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._procurement_pool is not None:
            await self._procurement_pool.aclose()
            self._procurement_pool = None
            self._procurement_http = None

    def _cached(self, key, ttl, url, query, version):
        row = self.cache.lookup(key)
        if row is None or not 0 <= self.now() - row[0] < ttl:
            return None
        with self.store.open_reader(ObjectRef.model_validate_json(row[1])) as reader:
            result = json.load(reader)
        body = canonical_json_dumps(result["projection"]).encode()
        evidence = result["evidence"]
        if (
            hashlib.sha256(body).hexdigest() != evidence["projection_sha256"]
            or evidence["source_url"] != url
            or canonical_json_dumps(evidence["query"]) != canonical_json_dumps(query)
            or evidence["normalization_version"] != version
        ):
            raise DependencyUnavailable(
                "Retained projection is invalid.", code="ORGANIZATION_EVIDENCE_INVALID"
            )
        return {**result, "cache_status": "reused"}

    async def _snapshot(
        self, url, query, parser, *, version, ttl, max_bytes=MAX_BYTES, timeout_seconds=35
    ):
        if url not in {COMPANY_URL, SDN_URL, ALT_URL}:
            raise ContractViolation(
                "Source is not allowlisted.", code="ORGANIZATION_SOURCE_INVALID"
            )
        key = hashlib.sha256(
            canonical_json_dumps({"url": url, "query": query, "version": version}).encode()
        ).hexdigest()
        cached = self._cached(key, ttl, url, query, version)
        if cached:
            return cached
        with (self.root / "fill.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RateLimited(
                    "A source snapshot is loading.", code="ORGANIZATION_FILL_BUSY"
                ) from None
            # SIGKILL releases flock but bypasses TemporaryDirectory cleanup.
            # Only this lock's run directories are disposable; retained objects
            # and symlink targets must survive the next exclusive source fill.
            for orphan in self.scratch.glob("run-*"):
                if orphan.is_dir() and not orphan.is_symlink():
                    shutil.rmtree(orphan)
            cached = self._cached(key, ttl, url, query, version)
            if cached:
                return cached
            run_id = f"organization-{uuid.uuid4().hex}"
            before = sum(
                p.stat().st_size for p in (self.root / "objects").rglob("*") if p.is_file()
            )
            self.cache.reserve(key, run_id, self.now(), 3 * max_bytes, STORAGE_BUDGET)
            try:
                async with asyncio.timeout(timeout_seconds):
                    result, reference = await self._fetch(
                        url, query, parser, version, run_id, max_bytes
                    )
                self.cache.commit(key, run_id, self.now(), reference)
                return {**result, "cache_status": "fetched"}
            except BaseException as error:
                code = (
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else type(error).__name__
                )
                self.cache.fail(run_id, code)
                if isinstance(error, (asyncio.CancelledError, ContractViolation)):
                    raise
                raise DependencyUnavailable(
                    "The organization source is unavailable.",
                    code="ORGANIZATION_SOURCE_TIMEOUT"
                    if isinstance(error, TimeoutError)
                    else "ORGANIZATION_SOURCE_UNAVAILABLE",
                ) from None
            finally:
                after = sum(
                    p.stat().st_size for p in (self.root / "objects").rglob("*") if p.is_file()
                )
                self.cache.account(run_id, max(0, after - before))

    async def _fetch(self, url, query, parser, version, run_id, max_bytes):
        host = urlsplit(url).hostname
        policy = HostPolicy(
            host_policy_id="organization-snapshot",
            allowed_schemes={"https"},
            allowed_hosts={host},
            # Observed official SLS GET redirect, not a wildcard Amazon/S3 grant.
            allowed_redirect_hosts={"wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com"}
            if url in {SDN_URL, ALT_URL}
            else set(UN_REDIRECT_HOSTS)
            if url == UN_CONSOLIDATED_URL
            else set(),
            allowed_methods={"GET"},
            max_concurrency=1,
            requests_per_second=1,
            burst=1,
            connect_timeout_seconds=5,
            read_timeout_seconds=15,
            max_response_bytes=max_bytes,
            max_attempts=2 if url in {SDN_URL, ALT_URL} else 1,
            retryable_status_codes={502, 503, 504} if url in {SDN_URL, ALT_URL} else set(),
            user_agent="CPDI-organization-evidence/1",
        )
        context = RunContext(
            trace_id=run_id,
            pipeline_run_id=run_id,
            package_id="P22",
            idempotency_key=run_id,
            requested_by="organization-evidence",
        )
        request = FetchRequest(
            source_system_id="socrata-www-datos-gov-co"
            if url == COMPANY_URL
            else "unsc-consolidated-sanctions"
            if url == UN_CONSOLIDATED_URL
            else "ofac-sanctions-list-service",
            asset_id="organization-publication",
            url=url,
            query=query,
            headers=socrata_request_headers(url, error_code="ORGANIZATION_APP_TOKEN_INVALID"),
            host_policy_id=policy.host_policy_id,
            idempotency_key=run_id,
            expected_content_types=["application/json"]
            if url == COMPANY_URL
            else list(UN_EXPECTED_CONTENT_TYPES)
            if url == UN_CONSOLIDATED_URL
            else ["text/csv", "application/octet-stream", "text/plain"],
            max_response_bytes=max_bytes,
        )
        with tempfile.TemporaryDirectory(prefix="run-", dir=self.scratch) as temporary:
            work = Path(temporary)
            http = (
                None
                if self.fetcher
                else ManagedHttpClient(HostPolicyRegistry([policy]), work, clock=Clock())
            )
            try:
                fetched = await (
                    self.fetcher(request, context, work)
                    if self.fetcher
                    else http.fetch(request, context)
                )
                if fetched.observation.status_code != 200:
                    raise DependencyUnavailable(
                        "The source rejected the request.",
                        code=f"HTTP_{fetched.observation.status_code}",
                    )
                if fetched.classification != "expected_data":
                    raise ContractViolation(
                        "The source returned an unexpected publication type.",
                        code="ORGANIZATION_CONTENT_INVALID",
                    )
                # Retain the P07 byte limit even for injected transports and corrupt spools.
                with fetched.local_spool_path.open("rb") as reader:
                    body = reader.read(max_bytes + 1)
                if (
                    len(body) > max_bytes
                    or len(body) != fetched.size_bytes
                    or hashlib.sha256(body).hexdigest() != fetched.sha256.hex_digest
                ):
                    raise ContractViolation(
                        "Source body failed validation.", code="ORGANIZATION_BODY_INVALID"
                    )
                projection = parser(body)
                normalized = canonical_json_dumps(projection).encode()
                if len(normalized) > max_bytes * 2:
                    raise ContractViolation(
                        "Source projection exceeded its bound.",
                        code="ORGANIZATION_PROJECTION_BOUND",
                    )
                result = {
                    "projection": projection,
                    "evidence": {
                        "source_url": url,
                        "query": query,
                        "retrieved_at": fetched.observation.retrieved_at.isoformat(),
                        "source_body_sha256": fetched.sha256.hex_digest,
                        "source_bytes": len(body),
                        "projection_sha256": hashlib.sha256(normalized).hexdigest(),
                        "normalization_version": version,
                        "retention": "organization_projection_only",
                    },
                    "scratch_removed": True,
                }
                data = canonical_json_dumps(result).encode()
                target = work / "projection.json"
                target.write_bytes(data)
                reference = self.store.put_file(
                    target,
                    ObjectKey(f"projections/{hashlib.sha256(data).hexdigest()}.json"),
                    ObjectMetadata(content_type="application/json"),
                )
                return result, reference
            finally:
                if http:
                    await http.close()

    async def lookup(self, kind: str, value: str) -> dict:
        query = lookup_query(kind, value)

        def normalize_scoped(body):
            result = normalize_lookup(json.loads(body))
            for row in result["observations"]:
                if (kind == "nit" and row["nit"] != value.strip()) or (
                    kind == "name" and value.strip().upper() not in row["name"].upper()
                ):
                    raise ContractViolation(
                        "Source scope differs from request.", code="LOOKUP_SCOPE_MISMATCH"
                    )
            return result

        snapshot = await self._snapshot(
            COMPANY_URL,
            query,
            normalize_scoped,
            version=COMPANY_VERSION,
            ttl=LOOKUP_TTL_SECONDS,
            max_bytes=LOOKUP_MAX_BYTES,
        )
        result = snapshot["projection"]
        # Verify the exact requested identifier independently of remote filtering.
        if kind == "nit" and any(row["nit"] != value.strip() for row in result["observations"]):
            raise DependencyUnavailable(
                "Source returned a different identifier.", code="LOOKUP_SCOPE_MISMATCH"
            )
        return {
            "version": COMPANY_VERSION,
            **result,
            "evidence": snapshot["evidence"],
            "cache_status": snapshot["cache_status"],
            "scratch_removed": snapshot["scratch_removed"],
        }

    async def procurement(self, candidate: Mapping[str, Any], year: int) -> dict:
        """Receipt-backed exact join of one accepted directory identity to SECOP II."""
        from ops.runtime.organization_procurement import OrganizationProcurementReads

        return await OrganizationProcurementReads(self).read(candidate, year)

    @staticmethod
    def _unavailable(version, code):
        return {
            "version": version,
            "status": "unavailable",
            "candidates": [],
            "evidence": [],
            "errors": [code],
            "clearance": False,
            "auto_merge": False,
            "not_checked": ["all_screening_sources"],
            "aliases_complete": False,
            "primary_organizations_checked": 0,
            "strong_aliases_checked": 0,
            "truncated": False,
        }

    async def _screening_snapshot(self, url, parser, version, deadline):
        # The cache key contains only source URL, parser/revision and empty query.
        # Neither the subject name nor any tenant/request context reaches P05/P07.
        try:
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError
            async with asyncio.timeout_at(deadline):
                return await self._snapshot(
                    url,
                    [],
                    parser,
                    version=version,
                    ttl=SCREENING_TTL_SECONDS,
                    timeout_seconds=SDN_TRANSFER_SECONDS
                    if url == SDN_URL
                    else SCREENING_SOURCE_SECONDS,
                )
        except ContractViolation:
            raise
        except Exception as error:
            # Corrupt caches and local IO failures are also isolated by source.
            # Do not expose exception text that could contain a subject or credential.
            raise DependencyUnavailable(
                "The screening source is unavailable.",
                code="ORGANIZATION_SCREENING_TIMEOUT"
                if isinstance(error, TimeoutError)
                else "ORGANIZATION_SOURCE_UNAVAILABLE",
            ) from None

    async def _screen_ofac(self, name, deadline):
        snapshots, errors = [], []
        try:
            main = await self._screening_snapshot(SDN_URL, normalize_sdn, OFAC_VERSION, deadline)
            snapshots.append(main)
        except ContractViolation as error:
            return self._unavailable(OFAC_VERSION, error.to_error_detail().code), snapshots
        aliases = None
        try:
            identifiers = {row["listing_id"] for row in main["projection"]["entries"]}
            alternate = await self._screening_snapshot(
                ALT_URL,
                lambda body: normalize_aliases(body, identifiers),
                f"{OFAC_VERSION}:{main['evidence']['projection_sha256']}",
                deadline,
            )
            aliases = alternate["projection"]
            snapshots.append(alternate)
        except ContractViolation as error:
            errors.append(error.to_error_detail().code)
        return {
            "version": OFAC_VERSION,
            **screen_name(name, main["projection"], aliases),
            "evidence": [snapshot["evidence"] for snapshot in snapshots],
            "errors": errors,
        }, snapshots

    async def _screen_un(self, name, deadline):
        # Preserve the independent receipt for policies that require the UN list.
        # Never treat missing commercial permission as a negative search result.
        return self._unavailable(UN_SCREENING_VERSION, "UN_MANUAL_REVIEW_REQUIRED"), []

    def _source_check(self, source_id, result, snapshots):
        evidence = result["evidence"]
        unavailable = result["status"] == "unavailable"
        partial = not result["aliases_complete"] or bool(result["errors"])
        statuses = {snapshot["cache_status"] for snapshot in snapshots}
        version_body = canonical_json_dumps(
            [(row["source_url"], row["source_body_sha256"]) for row in evidence]
        ).encode()
        return {
            "source_id": source_id,
            "normalization_version": result["version"],
            "status": "unavailable"
            if unavailable
            else "partial"
            if partial
            else "matched"
            if result["candidates"]
            else "no_name_candidate",
            "candidates": [
                {
                    **{
                        key: row[key]
                        for key in ("listing_id", "name", "programs", "matched_name", "method")
                    },
                    **{
                        key: None if key == "listed_on" and row.get(key) == "na" else row.get(key)
                        for key in (
                            "source_key",
                            "listed_on",
                            "version_num",
                            "alias_quality",
                            "alias_type",
                        )
                    },
                }
                for row in result["candidates"]
            ],
            "evidence": evidence,
            "errors": result["errors"],
            "list_version": f"sha256:{hashlib.sha256(version_body).hexdigest()}"
            if evidence
            else None,
            "source_updated_at": snapshots[0]["projection"].get("source_updated_at")
            if snapshots
            else None,
            "checked_at": datetime.fromtimestamp(self.now(), UTC).isoformat(),
            "cache_status": "unavailable"
            if unavailable
            else "partial"
            if partial
            else "fetched"
            if "fetched" in statuses
            else "reused",
            **{
                key: result[key]
                for key in (
                    "aliases_complete",
                    "primary_organizations_checked",
                    "strong_aliases_checked",
                    "truncated",
                    "clearance",
                    "auto_merge",
                    "not_checked",
                )
            },
        }

    async def _checked_source(self, source_id, version, reader, name, deadline):
        try:
            result, snapshots = await reader(name, deadline)
            return result, self._source_check(source_id, result, snapshots)
        except Exception as error:
            # Also isolate interpretation failures after fetching a valid snapshot.
            # CancelledError intentionally propagates to stop the whole request.
            code = (
                error.to_error_detail().code
                if isinstance(error, ContractViolation)
                else ("ORGANIZATION_SOURCE_UNAVAILABLE")
            )
            result = self._unavailable(version, code)
            return result, self._source_check(source_id, result, [])

    async def _selected_screening(self, name: str, source_ids: list[str]) -> list[tuple]:
        readers = {
            "OFAC_SDN": (OFAC_VERSION, self._screen_ofac),
            "UN_SECURITY_COUNCIL": (UN_SCREENING_VERSION, self._screen_un),
        }
        if (
            not source_ids
            or len(source_ids) != len(set(source_ids))
            or any(source_id not in readers for source_id in source_ids)
        ):
            raise ContractViolation(
                "Select distinct supported screening sources.", code="SCREENING_SOURCES_INVALID"
            )
        needle = normalized_name(name) if isinstance(name, str) else ""
        if (
            not isinstance(name, str)
            or not 3 <= len(name.strip()) <= 160
            or not 3 <= len(needle) <= 160
            or not any(c.isalpha() for c in needle)
        ):
            raise ContractViolation("Use an organization name.", code="SCREENING_NAME_INVALID")
        deadline = asyncio.get_running_loop().time() + SCREENING_BUDGET_SECONDS
        return [
            await self._checked_source(source_id, *readers[source_id], name, deadline)
            for source_id in source_ids
        ]

    async def screening_sources(self, name: str, source_ids: list[str]) -> list[dict]:
        """Private policy selection; excluded sources are never fetched or retained."""
        return [check for _, check in await self._selected_screening(name, source_ids)]

    async def screening(self, name: str) -> dict:
        (ofac, ofac_check), (_, un_check) = await self._selected_screening(
            name, ["OFAC_SDN", "UN_SECURITY_COUNCIL"]
        )
        # Existing fields remain strictly OFAC-only, including its not_checked list.
        return {
            **ofac,
            "checks": [ofac_check, un_check],
        }
