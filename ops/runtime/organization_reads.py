"""P22 bounded source snapshots for public organization evidence.

P07 owns network access, P09/P12 validate projections, P03/P05 own storage.
Only safe projections survive: mixed OFAC raw files are removed with scratch.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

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
    normalize_aliases,
    normalize_sdn,
    normalized_name,
    screen_name,
)

STORAGE_BUDGET = 512 * 1024 * 1024
MAX_BYTES = 16 * 1024 * 1024


class Clock:
    def now_utc(self):
        return datetime.now(UTC)


class OrganizationReads:
    def __init__(self, root: Path, *, fetcher=None, now=time.time):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir(exist_ok=True)
        self.store = LocalFilesystemObjectStore(self.root / "objects", bucket="organizations")
        self.cache = PublicReadCache(self.root / "cache.sqlite")
        self.fetcher, self.now = fetcher, now

    def _cached(self, key, ttl):
        row = self.cache.lookup(key)
        if row is None or not 0 <= self.now() - row[0] < ttl:
            return None
        with self.store.open_reader(ObjectRef.model_validate_json(row[1])) as reader:
            result = json.load(reader)
        body = canonical_json_dumps(result["projection"]).encode()
        if hashlib.sha256(body).hexdigest() != result["evidence"]["projection_sha256"]:
            raise DependencyUnavailable(
                "Retained projection is invalid.", code="ORGANIZATION_EVIDENCE_INVALID"
            )
        return {**result, "cache_status": "reused"}

    async def _snapshot(self, url, query, parser, *, version, ttl, max_bytes=MAX_BYTES):
        if url not in {COMPANY_URL, SDN_URL, ALT_URL}:
            raise ContractViolation(
                "Source is not allowlisted.", code="ORGANIZATION_SOURCE_INVALID"
            )
        key = hashlib.sha256(
            canonical_json_dumps({"url": url, "query": query, "version": version}).encode()
        ).hexdigest()
        cached = self._cached(key, ttl)
        if cached:
            return cached
        with (self.root / "fill.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RateLimited(
                    "A source snapshot is loading.", code="ORGANIZATION_FILL_BUSY"
                ) from None
            cached = self._cached(key, ttl)
            if cached:
                return cached
            run_id = f"organization-{uuid.uuid4().hex}"
            before = sum(
                p.stat().st_size for p in (self.root / "objects").rglob("*") if p.is_file()
            )
            self.cache.reserve(key, run_id, self.now(), 3 * max_bytes, STORAGE_BUDGET)
            try:
                async with asyncio.timeout(35):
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
                    code="ORGANIZATION_SOURCE_UNAVAILABLE",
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
            else set(),
            allowed_methods={"GET"},
            max_concurrency=1,
            requests_per_second=1,
            burst=1,
            connect_timeout_seconds=5,
            read_timeout_seconds=15,
            max_response_bytes=max_bytes,
            max_attempts=1,
            retryable_status_codes=set(),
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
            else "ofac-sanctions-list-service",
            asset_id="organization-publication",
            url=url,
            query=query,
            host_policy_id=policy.host_policy_id,
            idempotency_key=run_id,
            expected_content_types=["application/json"]
            if url == COMPANY_URL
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
                body = fetched.local_spool_path.read_bytes()
                if (
                    len(body) > max_bytes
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
            ttl=6 * 3600,
            max_bytes=512_000,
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

    async def screening(self, name: str) -> dict:
        if not 3 <= len(name.strip()) <= 160 or not any(c.isalpha() for c in normalized_name(name)):
            raise ContractViolation("Use an organization name.", code="SCREENING_NAME_INVALID")
        evidence, errors = [], []
        try:
            main = await self._snapshot(SDN_URL, [], normalize_sdn, version=OFAC_VERSION, ttl=3600)
            evidence.append(main["evidence"])
        except ContractViolation as error:
            return {
                "version": OFAC_VERSION,
                "status": "unavailable",
                "candidates": [],
                "evidence": [],
                "errors": [error.to_error_detail().code],
                "clearance": False,
                "auto_merge": False,
                "not_checked": ["all_screening_sources"],
                "aliases_complete": False,
                "primary_organizations_checked": 0,
                "strong_aliases_checked": 0,
                "truncated": False,
            }
        aliases = None
        try:
            identifiers = {row["listing_id"] for row in main["projection"]["entries"]}
            alternate = await self._snapshot(
                ALT_URL,
                [],
                lambda body: normalize_aliases(body, identifiers),
                version=f"{OFAC_VERSION}:{main['evidence']['projection_sha256']}",
                ttl=3600,
            )
            aliases = alternate["projection"]
            evidence.append(alternate["evidence"])
        except ContractViolation as error:
            errors.append(error.to_error_detail().code)
        return {
            "version": OFAC_VERSION,
            **screen_name(name, main["projection"], aliases),
            "evidence": evidence,
            "errors": errors,
        }
