"""P22 read-through composition for closed public aggregate projections.

P07 owns HTTP and raw evidence; source recipes own interpretation. This service
does not expose an arbitrary query executor or make a catalog source analytical.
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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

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
    RawArtifactManifest,
    RunContext,
    SourceAsset,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.decision_reads import DecisionRecord
from cpdi_contracts.territory_briefs import DepartmentBriefSelection, DepartmentBriefSnapshot
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient, RawPreservationService
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_source_socrata import (
    DECISION_DEPARTMENTS as DEPARTMENTS,
    DECISION_RECIPE_VERSION as VERSION,
    DECISION_RECIPES as RECIPES,
    compare_decision_periods as compare_periods,
    decision_query_parameters as query_parameters,
    decision_recipe_request as recipe_request,
    normalize_decision_rows as normalize_rows,
)

TTL = 6 * 3600
STALE_LIMIT = 48 * 3600
MAX_BYTES = 2 * 1024 * 1024
FILL_RESERVATION = 6 * MAX_BYTES
STORAGE_BUDGET = 512 * 1024 * 1024
_BOGOTA = ZoneInfo("America/Bogota")


class Clock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


class DecisionReads:
    def __init__(self, root: Path, *, fetcher: Any = None, now: Any = time.time) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir(exist_ok=True)
        self.store = LocalFilesystemObjectStore(self.root / "objects", bucket="decisions")
        self.cache = PublicReadCache(self.root / "cache.sqlite")
        self.fetcher = fetcher
        self.now = now

    def _latest_year(self) -> int:
        return max(2025, datetime.fromtimestamp(self.now(), _BOGOTA).year)

    def catalog(self) -> dict[str, Any]:
        latest_year = self._latest_year()
        return {
            "version": VERSION,
            "recipes": [r.public(latest_year=latest_year) for r in RECIPES.values()],
            "departments": [{"code": k, "name": v} for k, v in DEPARTMENTS.items()],
            "retention": {
                "cache_seconds": TTL,
                "scratch_seconds": 0,
                "evidence": "immutable_aggregate_responses_and_results",
            },
            "not_implemented": [
                "arbitrary_question_execution",
                "unreviewed_identity_joins",
                "complete_compliance_clearance",
                "all_108_opportunities",
            ],
        }

    def _cached(self, key: str) -> tuple[float, dict[str, Any]] | None:
        row = self.cache.lookup(key)
        if row is None:
            return None
        with self.store.open_reader(ObjectRef.model_validate_json(row[1])) as reader:
            payload = json.load(reader)
        # Verify retained evidence, not just the derived JSON or an HTTP success.
        for receipt in payload["evidence"]:
            for field in ("body_ref", "manifest_ref"):
                with self.store.open_reader(ObjectRef.model_validate(receipt[field])):
                    pass
        return row[0], payload

    @staticmethod
    def _response(payload: dict[str, Any], status: str, now: float, *, error: str | None = None):
        # Evidence storage locators are internal; public sources, hashes and exact
        # query parameters are sufficient for the user-facing provenance panel.
        result = json.loads(json.dumps(payload))
        for receipt in result["evidence"]:
            receipt.pop("body_ref", None)
            receipt.pop("manifest_ref", None)
        result["cache_status"] = status
        result["served_at"] = datetime.fromtimestamp(now, UTC).isoformat()
        result["upstream_error"] = error
        result["retained_result_sha256"] = canonical_json_hash(payload)
        return result

    def retained_snapshot(self, selector: DepartmentBriefSelection) -> DepartmentBriefSnapshot:
        """Prove one exact immutable result and its source recipe; never fill the cache."""
        selector = DepartmentBriefSelection.model_validate(selector)
        key = ObjectKey(f"results/{selector.retained_result_sha256}.json")
        try:
            stat = self.store.stat(key)
        except NotFound:
            raise NotFound(
                "Retained decision result is unavailable.", code="DECISION_RESULT_UNAVAILABLE"
            ) from None
        if (
            stat.sha256 is None
            or stat.sha256.hex_digest != selector.retained_result_sha256
            or stat.size_bytes > MAX_BYTES
        ):
            raise IntegrityFailure(
                "Retained decision identity changed.", code="DECISION_RETAINED_INTEGRITY"
            )
        root = ObjectRef(
            bucket=stat.bucket, key=key, sha256=stat.sha256, size_bytes=stat.size_bytes
        )
        refs = [root]

        def read(ref):
            if ref.size_bytes > MAX_BYTES:
                raise ValueError("Retained object exceeds the reviewed bound")
            with self.store.open_reader(ref) as stream:
                data = stream.read(MAX_BYTES + 1)
            if (
                len(data) != ref.size_bytes
                or hashlib.sha256(data).hexdigest() != ref.sha256.hex_digest
            ):
                raise ValueError("Retained object changed during read")
            return data

        try:
            raw = read(root)
            payload = json.loads(raw)
            if canonical_json_dumps(payload).encode() != raw:
                raise ValueError("Retained result is not canonical")
            latest_year = self._latest_year()
            recipe = recipe_request(
                selector.recipe_id, selector.department, selector.year, max_year=latest_year
            )
            retained_years = (
                payload.get("recipe", {}).get("years")
                if isinstance(payload.get("recipe"), dict)
                else None
            )
            retained_latest = (
                retained_years[-1]
                if isinstance(retained_years, list)
                and retained_years
                and all(type(item) is int for item in retained_years)
                and 2025 <= retained_years[-1] <= latest_year
                and retained_years[-1] >= selector.year
                else None
            )
            if (
                retained_latest is None
                or payload["recipe"] != recipe.public(latest_year=retained_latest)
                or payload["department"]
                != {
                    "code": selector.department,
                    "name": DEPARTMENTS[selector.department],
                }
            ):
                raise ValueError("Retained recipe or department changed")
            if payload["run_id"] != selector.run_id or payload["year"] != selector.year:
                raise ValueError("Retained result scope changed")
            reproduced = []
            for receipt in payload["evidence"]:
                period = receipt["year"]
                if period not in {selector.year - 1, selector.year}:
                    raise ValueError("Retained period changed")
                query = query_parameters(recipe, selector.department, period, max_year=latest_year)
                if receipt["query"] != [list(pair) for pair in query]:
                    raise ValueError("Retained query changed")
                body_ref = ObjectRef.model_validate(receipt["body_ref"])
                manifest_ref = ObjectRef.model_validate(receipt["manifest_ref"])
                refs.extend([body_ref, manifest_ref])
                body = read(body_ref)
                manifest = RawArtifactManifest.model_validate_json(read(manifest_ref))
                url = f"https://www.datos.gov.co/resource/{recipe.dataset_id}.json"
                if (
                    manifest.body != body_ref
                    or manifest_ref.sha256.hex_digest != receipt["manifest_sha256"]
                    or body_ref.sha256.hex_digest != receipt["body_sha256"]
                    or body_ref.size_bytes != receipt["size_bytes"]
                    or str(manifest.revision_id) != receipt["revision_id"]
                    or manifest.source_system_id != "socrata-www-datos-gov-co"
                    or manifest.asset_id
                    != f"decision-{recipe.dataset_id}-{selector.department}-{period}"
                    or manifest.external_id != recipe.dataset_id
                    or str(manifest.canonical_url) != recipe.source_url
                    or manifest.access_class != "PUBLIC_AGGREGATE"
                    or manifest.pipeline_run_id != selector.run_id
                    or manifest.software != {"decision-recipes": VERSION}
                    or manifest.http.status_code != 200
                    or str(manifest.http.request_url) != url
                    or str(manifest.http.final_url) != url
                    or manifest.http.redirect_chain
                    or manifest.retrieved_at.isoformat() != receipt["retrieved_at"]
                    or manifest.source_metadata is None
                ):
                    raise ValueError("Retained source proof changed")
                refs.append(manifest.source_metadata)
                if json.loads(read(manifest.source_metadata)) != {
                    "recipe_version": VERSION,
                    "query": [list(pair) for pair in query],
                    "department": selector.department,
                    "year": period,
                }:
                    raise ValueError("Retained source parameters changed")
                reproduced.extend(normalize_rows(recipe, json.loads(body), period))
            if (
                reproduced != payload["rows"]
                or compare_periods(recipe, reproduced, selector.year) != payload["comparisons"]
            ):
                raise ValueError("Retained normalized result changed")
            public = json.loads(raw)
            for receipt in public["evidence"]:
                del receipt["body_ref"], receipt["manifest_ref"]
            record = DecisionRecord.model_validate(public)
            # Do not accept a source replacement that occurred during interpretation.
            for ref in refs:
                read(ref)
            return DepartmentBriefSnapshot(
                selector=selector,
                result_json=canonical_json_dumps(record),
                result_sha256=canonical_json_hash(record),
            )
        except (ValueError, KeyError, TypeError):
            raise IntegrityFailure(
                "Retained decision evidence failed validation.", code="DECISION_RETAINED_INTEGRITY"
            ) from None

    async def read(self, recipe_id: str, department: str, year: int) -> dict[str, Any]:
        latest_year = self._latest_year()
        recipe = recipe_request(recipe_id, department, year, max_year=latest_year)
        key = hashlib.sha256(
            canonical_json_dumps(
                {
                    "recipe": recipe.public(latest_year=latest_year),
                    "department": department,
                    "year": year,
                    "queries": [
                        query_parameters(recipe, department, p, max_year=latest_year)
                        for p in (year - 1, year)
                    ],
                }
            ).encode()
        ).hexdigest()
        cached = self._cached(key)
        if cached and 0 <= self.now() - cached[0] < TTL:
            return self._response(cached[1], "reused", self.now())
        # Kernel-backed lock also covers multiple API workers and restarts.
        with (self.root / "fill.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RateLimited(
                    "Otro análisis se está cargando. Reintenta en breve.", code="DECISION_FILL_BUSY"
                ) from None
            # A killed process releases flock but may leave its own temporary
            # directory. Sweep only this service's run directories while owning
            # the same cross-process lock; never touch retained objects.
            for orphan in self.scratch.glob("run-*"):
                if orphan.is_dir() and not orphan.is_symlink():
                    shutil.rmtree(orphan)
            cached = self._cached(key)
            if cached and 0 <= self.now() - cached[0] < TTL:
                return self._response(cached[1], "reused", self.now())
            run_id = f"decision-{uuid.uuid4().hex}"
            before_bytes = sum(
                p.stat().st_size for p in (self.root / "objects").rglob("*") if p.is_file()
            )
            self.cache.reserve(key, run_id, self.now(), FILL_RESERVATION, STORAGE_BUDGET)
            try:
                async with asyncio.timeout(45):
                    payload, reference = await self._fill(
                        recipe, department, year, run_id, latest_year=latest_year
                    )
                self.cache.commit(key, run_id, self.now(), reference)
                return self._response(payload, "fetched", self.now())
            except BaseException as error:
                code = (
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else type(error).__name__
                )
                self.cache.fail(run_id, code)
                # Only transport failure may reuse evidence with an explicit stale label.
                transport = isinstance(error, TimeoutError) or code in {
                    "HTTP_429",
                    "HTTP_500",
                    "HTTP_502",
                    "HTTP_503",
                    "HTTP_504",
                    "FETCH_RETRIES_EXHAUSTED",
                }
                if transport and cached and 0 <= self.now() - cached[0] <= STALE_LIMIT:
                    return self._response(cached[1], "stale", self.now(), error=code)
                if isinstance(error, (asyncio.CancelledError, ContractViolation)):
                    raise
                raise DependencyUnavailable(
                    "No se pudo completar la consulta acotada.", code="DECISION_SOURCE_UNAVAILABLE"
                ) from None
            finally:
                after_bytes = sum(
                    p.stat().st_size for p in (self.root / "objects").rglob("*") if p.is_file()
                )
                self.cache.account(run_id, max(0, after_bytes - before_bytes))

    async def _fill(
        self, recipe: Any, department: str, year: int, run_id: str, *, latest_year: int
    ):
        rows, evidence = [], []
        context = RunContext(
            trace_id=run_id,
            pipeline_run_id=run_id,
            package_id="P22",
            idempotency_key=run_id,
            requested_by="public-aggregate-read",
        )
        with tempfile.TemporaryDirectory(prefix="run-", dir=self.scratch) as temporary:
            work = Path(temporary)
            policy = HostPolicy(
                host_policy_id="decision-socrata",
                allowed_schemes={"https"},
                allowed_hosts={"www.datos.gov.co"},
                allowed_redirect_hosts=set(),
                allowed_methods={"GET"},
                max_concurrency=1,
                requests_per_second=1,
                burst=1,
                connect_timeout_seconds=5,
                read_timeout_seconds=12,
                max_response_bytes=MAX_BYTES,
                retryable_status_codes={429, 500, 502, 503, 504},
                max_attempts=2,
                user_agent="CPDI-bounded-public-decisions/1",
            )
            http = (
                None
                if self.fetcher
                else ManagedHttpClient(HostPolicyRegistry([policy]), work, clock=Clock())
            )
            try:
                for period in (year - 1, year):
                    query = query_parameters(recipe, department, period, max_year=latest_year)
                    asset_id = f"decision-{recipe.dataset_id}-{department}-{period}"
                    request = FetchRequest(
                        source_system_id="socrata-www-datos-gov-co",
                        asset_id=asset_id,
                        url=f"https://www.datos.gov.co/resource/{recipe.dataset_id}.json",
                        query=query,
                        host_policy_id=policy.host_policy_id,
                        expected_content_types=["application/json"],
                        max_response_bytes=MAX_BYTES,
                        idempotency_key=f"{run_id}:{period}",
                    )
                    fetched = await (
                        self.fetcher(request, context, work)
                        if self.fetcher
                        else http.fetch(request, context)
                    )
                    if fetched.observation.status_code != 200:
                        raise DependencyUnavailable(
                            "La fuente rechazó la consulta.",
                            code=f"HTTP_{fetched.observation.status_code}",
                        )
                    payload = json.loads(fetched.local_spool_path.read_bytes())
                    normalized = normalize_rows(recipe, payload, period)
                    asset = SourceAsset(
                        asset_id=asset_id,
                        source_system_id=request.source_system_id,
                        external_id=recipe.dataset_id,
                        canonical_url=recipe.source_url,
                        resource_kind="bounded_aggregate_projection",
                        title=recipe.title,
                        access_class="PUBLIC_AGGREGATE",
                        materialization_tier=1,
                        source_metadata={},
                    )
                    raw = RawPreservationService(
                        self.store,
                        lambda _id, asset=asset: asset,
                        work,
                        software={"decision-recipes": VERSION},
                    )
                    preserved = raw.preserve(
                        request,
                        fetched,
                        canonical_json_dumps(
                            {
                                "recipe_version": VERSION,
                                "query": query,
                                "department": department,
                                "year": period,
                            }
                        ).encode(),
                        context,
                    )
                    rows.extend(normalized)
                    evidence.append(
                        {
                            "dataset_id": recipe.dataset_id,
                            "source_url": recipe.source_url,
                            "query": query,
                            "year": period,
                            "group_count": len(normalized),
                            "retrieved_at": fetched.observation.retrieved_at.isoformat(),
                            "body_sha256": fetched.sha256.hex_digest,
                            "size_bytes": fetched.size_bytes,
                            "revision_id": str(preserved.manifest.revision_id),
                            "manifest_sha256": preserved.manifest_ref.sha256.hex_digest,
                            "body_ref": preserved.body.model_dump(mode="json"),
                            "manifest_ref": preserved.manifest_ref.model_dump(mode="json"),
                        }
                    )
                result = {
                    "schema_version": VERSION,
                    "run_id": run_id,
                    "recipe": recipe.public(latest_year=latest_year),
                    "department": {"code": department, "name": DEPARTMENTS[department]},
                    "year": year,
                    "rows": rows,
                    "comparisons": compare_periods(recipe, rows, year),
                    "evidence": evidence,
                    "coverage": "bounded_source_aggregate_not_universal",
                    "empty_periods": [
                        p for p in (year - 1, year) if not any(r["year"] == p for r in rows)
                    ],
                    "scratch_removed": True,
                    "created_at": datetime.fromtimestamp(self.now(), UTC).isoformat(),
                }
                data = canonical_json_dumps(result).encode()
                digest = hashlib.sha256(data).hexdigest()
                target = work / "result.json"
                target.write_bytes(data)
                ref = self.store.put_file(
                    target,
                    ObjectKey(f"results/{digest}.json"),
                    ObjectMetadata(content_type="application/json"),
                )
            finally:
                if http is not None:
                    await http.close()
        # The caller receives success only after TemporaryDirectory cleanup exits.
        return result, ref
