"""Explicit bounded P07 refresh + local-only shared corporate directory.

Integration (constructor does not create files or fetch):
    CompanyDirectory(settings.state_dir / 'company-directory').discover(query, limit)
Operator CLI: python -m ops.runtime.company_directory refresh --root ABSOLUTE_PATH
Main may schedule that command daily in the approved API image, same UID/volume.
After catalog adoption, directory.sqlite is only a staging buffer: the source
operations studio validates and explicitly publishes an immutable generation.
Do not schedule inside requests/startup. A nonblocking lock prevents overlap.
Exit != 0 requires review; the previous committed SQLite snapshot is retained.
Checkpoints are validation receipts, NOT resumable approvals: a new attempt always
rechecks metadata/count and restarts ordered paging. No partial page reuse.
RUES new workers use reviewed server-ID seek, not offset checkpoint continuation.
refresh-rues requires --worker-image-reference, --worker-config-digest and
--worker-context-sha256, bound by the external operator to the actual worker pod.
No SECOP/DANE loader is enabled; their coverage remains explicitly blocked.

RUES (separate operator job, never run together with 6cat/build/Dagster refresh):
    python -m ops.runtime.company_directory refresh-rues --root ABSOLUTE_PATH
    python -m ops.runtime.company_directory status-rues --root ABSOLUTE_PATH
    python -m ops.runtime.company_directory rues-contract --root ABSOLUTE_PATH
Main must preflight the exact code/image before launch. Job limits: 500m CPU,
512MiB RAM; deadline3600s. Hard acquisition caps:3m FILTERED rows,1GiB HTTP body
bytes including consumed retry/partial bodies,8GiB old+staging+index/journal.
RUES:10000 rows/page; 6cat:5000 rows/page. Sequential P07, at most2 retries;
long Retry-After defers/fails.
New source metadata revisions require classification review, not auto-approval.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx

from cpdi_catalog_state.company_directory import (
    CompanyDirectoryStore,
    RuesDirectoryStore,
    RuesStaging,
)
from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    FetchRequest,
    HostPolicy,
    NotFound,
    RateLimited,
    RunContext,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_source_socrata.company_directory import (
    MAX_BYTES,
    METADATA_URL,
    PAGE_SIZE,
    RUES_10K_EVIDENCE,
    RUES_CATEGORY,
    RUES_EVIDENCE,
    RUES_EXCLUDED_CODES,
    RUES_LEGAL_FORMS,
    RUES_MAX_BYTES,
    RUES_MAX_DISK,
    RUES_MAX_ROWS,
    RUES_METADATA_URL,
    RUES_PAGE_SIZE,
    RUES_SECONDS,
    RUES_SELECT,
    RUES_SOURCE_ID,
    RUES_URL,
    RUES_VERSION,
    SOURCE_ID,
    URL,
    VERSION,
    count_rows,
    metadata_revision,
    normalized_name,
    page_query,
    parse_query,
    project_page,
    require,
    rues_count_rows,
    rues_filter,
    rues_metadata_revision,
    rues_project_page,
    rues_query,
    rues_seek_query,
    rues_traversal_contract,
)
from ops.runtime.socrata_auth import socrata_request_headers

PAGE_BYTES = 5_000_000
RUES_PAGE_BYTES = 10_000_000
REFRESH_SECONDS = 600
RUES_REVIEWED_REVISION_ID = "2e09fe68a3431bcca6dfb7c042c7bc1a7d2ba38ce5ade70779122b3cda04d972"
RUES_METADATA_POLICY = {
    "version": "rues-reviewed-field-metadata/1",
    "revision_id": RUES_REVIEWED_REVISION_ID,
    "review_diagnosis_sha256": "36249719ff18c403d5ea7f3097b7125e5f90a35c1edabde8936765bdb5f16732",
    "filter_sha256": "d1e7a37e6c61f9234ba727b04eecc3e4900bd01ee9752f36222736f1b006629a",
    "projection_sha256": "25fa23184f38a980cb78d77938aa127e7982944054ca37d64ba477cbba0cfc1a",
    "noncontract_metadata": "not_used_to_approve_classification",
}


def rues_require_traversal_review(evidence=None):
    # Match the actual reviewed protocol receipt, never an arbitrary caller hash.
    # The full candidate still requires operator resource monitoring; no RAM
    # peak or full-source acceptance follows from this bounded old-image probe.
    evidence = RUES_10K_EVIDENCE if evidence is None else evidence
    require(
        evidence == RUES_10K_EVIDENCE
        and RUES_10K_EVIDENCE["status"] == "reviewed"
        and isinstance(RUES_10K_EVIDENCE["receipt_sha256"], str)
        and re.fullmatch(r"[a-f0-9]{64}", RUES_10K_EVIDENCE["receipt_sha256"]) is not None,
        "DIRECTORY_RUES_TRAVERSAL_REVIEW_REQUIRED",
    )


def rues_response_bytes(*, data_page: bool = False) -> int:
    require(type(data_page) is bool, "DIRECTORY_PAGE_BOUND")
    return RUES_PAGE_BYTES if data_page else PAGE_BYTES


def rues_require_reviewed_revision(revision):
    """Reviewed-field equality, not whole-metadata semantic equivalence."""
    calculated = hashlib.sha256(
        json.dumps(
            {k: v for k, v in revision.items() if k != "revision_id"},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    require(
        revision["revision_id"] == calculated == RUES_REVIEWED_REVISION_ID
        and hashlib.sha256(rues_filter().encode()).hexdigest()
        == RUES_METADATA_POLICY["filter_sha256"]
        and hashlib.sha256(RUES_SELECT.encode()).hexdigest()
        == RUES_METADATA_POLICY["projection_sha256"],
        "DIRECTORY_RUES_REVIEW_REQUIRED",
    )


def rues_metadata_observation(payload, body_sha256, body_bytes):
    """Safe allowlist only; never cache metadata bodies or their embedded values."""
    fields = payload if isinstance(payload, dict) else {}
    return {
        "body_sha256": body_sha256,
        "body_bytes": body_bytes,
        "rowsUpdatedAt": fields.get("rowsUpdatedAt")
        if type(fields.get("rowsUpdatedAt")) is int
        else None,
        "viewLastModified": fields.get("viewLastModified")
        if type(fields.get("viewLastModified")) is int
        else None,
        "gate_status": "not_validated",
        "revision_id": None,
    }


def rues_bind_metadata(payload, body_sha256, body_bytes, audit, phase):
    """Main-reviewed policy; historical raw evidence is NOT a current-byte gate.

    P09 revision construction stays unchanged. Descriptions/system-column metadata
    are outside this validator. Noncontract metadata is excluded from classification,
    not asserted to be known volatile counters.
    """
    require(phase in {"before", "after"}, "DIRECTORY_METADATA_PHASE_INVALID")
    observed = rues_metadata_observation(payload, body_sha256, body_bytes)
    audit[phase] = observed
    observed["gate_status"] = "rejected"
    require(
        isinstance(body_sha256, str)
        and re.fullmatch(r"[a-f0-9]{64}", body_sha256)
        and type(body_bytes) is int
        and 0 < body_bytes <= PAGE_BYTES,
        "DIRECTORY_METADATA_RECEIPT_INVALID",
    )
    require(
        observed["rowsUpdatedAt"] is not None and observed["viewLastModified"] is not None,
        "DIRECTORY_RUES_REVIEW_REQUIRED",
    )
    revision = rues_metadata_revision(payload)
    rues_require_reviewed_revision(revision)
    observed.update({"gate_status": "pass", "revision_id": revision["revision_id"]})
    return revision


def rues_failure_record(run_id, worker, error, metadata_audit):
    return {
        "status": "failed",
        "run_id": run_id,
        "worker_identity": worker,
        "safe_code": error.to_error_detail().code
        if isinstance(error, ContractViolation)
        else type(error).__name__,
        "checked_at": Clock().now_utc().isoformat(),
        "promotion_outcome": "inspect_generation_run_id_before_retry",
        "metadata_binding_policy": dict(RUES_METADATA_POLICY),
        "metadata_audit": metadata_audit,
    }


def rues_worker_identity(
    image_reference: str | None, config_digest: str | None, context_sha256: str | None
) -> dict:
    """Explicit operator OCI binding plus actual installed-source byte hashes.

    A process cannot attest its own OCI config; operator must independently
    verify these supplied values against the deployed worker before launch.
    """
    require(
        isinstance(context_sha256, str)
        and re.fullmatch(r"[a-f0-9]{64}", context_sha256)
        and isinstance(config_digest, str)
        and re.fullmatch(r"sha256:[a-f0-9]{64}", config_digest)
        and image_reference == "ghcr.io/nicoceron/col-data-engine/api:sha-" + context_sha256[:40],
        "DIRECTORY_WORKER_IDENTITY_REQUIRED",
    )
    paths = {
        "P04": Path(sys.modules[RuesStaging.__module__].__file__),
        "P09": Path(sys.modules[rues_seek_query.__module__].__file__),
        "runtime": Path(__file__),
    }
    return {
        "image_reference": image_reference,
        "config_digest": config_digest,
        "context_sha256": context_sha256,
        "source_sha256": {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in paths.items()},
        "binding": "operator_verified_oci_with_installed_source_hashes",
    }


class Clock:
    def now_utc(self):
        return datetime.now(UTC)


class RuesHttpBudget:
    """Count every consumed response chunk, including interrupted retry attempts.

    P07 remains responsible for DNS, policy, retries and Retry-After. The HTTPX
    response hook only meters its byte stream; it never performs a request.
    Identity encoding makes projected and transport body accounting identical.
    https://www.python-httpx.org/advanced/event-hooks/
    """

    def __init__(self):
        self.consumed = 0

    def consume(self, size: int):
        require(type(size) is int and size >= 0, "DIRECTORY_BYTES_BOUND")
        self.consumed += size
        require(self.consumed <= RUES_MAX_BYTES, "DIRECTORY_BYTES_BOUND")

    async def attach(self, response: httpx.Response):
        require(
            response.headers.get("content-encoding", "identity").lower() == "identity",
            "DIRECTORY_ENCODING_UNSUPPORTED",
        )
        response.stream = _RuesBudgetStream(response.stream, self)


class _RuesBudgetStream(httpx.AsyncByteStream):
    def __init__(self, stream: httpx.AsyncByteStream, budget: RuesHttpBudget):
        self.stream, self.budget = stream, budget

    async def __aiter__(self):
        async for chunk in self.stream:
            self.budget.consume(len(chunk))
            yield chunk

    async def aclose(self):
        await self.stream.aclose()


def _private_json(path: Path, value: dict) -> None:
    """Atomic safe receipt, never a raw publication/body or identifier dump."""
    fd, name = tempfile.mkstemp(prefix=".directory-receipt-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _candidate_order(candidate: dict) -> tuple:
    """Comparable lexical features, not corpus-dependent BM25 or source preference."""
    return candidate["match_rank"], normalized_name(candidate["name"]), candidate["candidate_id"]


class CompanyDirectory:
    def __init__(self, root: Path, *, catalog=None):
        self.catalog = catalog
        self.root = Path(root).absolute()
        require(not self.root.is_symlink(), "DIRECTORY_PATH_UNSAFE")
        self.store = CompanyDirectoryStore(self.root / "directory.sqlite")
        self.rues_store = RuesDirectoryStore(self.root / "rues.sqlite")

    def accepted_store(self):
        """Only a never-adopted projection may read the historical mutable file."""
        if self.catalog is None:
            return self.store
        from cpdi_catalog_state import SourceGenerationFiles
        from cpdi_contracts import ReadContext

        with self.catalog.read(
            ReadContext(trace_id="directory-generation", purpose_code="public_directory")
        ) as session:
            head = session.source_generations.head()
            if head.current_generation_id is None:
                return self.store
            generation = session.source_generations.get(head.current_generation_id)
        from ops.runtime.source_generations import directory_generation_contract

        require(
            generation.contract == directory_generation_contract(),
            "SOURCE_GENERATION_CONTRACT_CHANGED",
        )
        return SourceGenerationFiles(self.root / "generations").reader(generation)

    def discover(self, query: str, limit: int = 20) -> dict:
        parsed = parse_query(query)
        require(type(limit) is int and 1 <= limit <= 20, "DIRECTORY_LIMIT_INVALID")
        results, states = [], []
        deadline = time.monotonic() + 10
        for original in (self.store, self.rues_store):
            store = original
            try:
                if original is self.store:
                    store = self.accepted_store()
                if not store.path.exists():
                    states.append(
                        {
                            "source_id": store.source_id,
                            "status": "not_loaded",
                            "scope": store.scope,
                            "reasons": ["no_accepted_generation"],
                        }
                    )
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DependencyUnavailable(
                        "Directory request deadline.", code="DIRECTORY_READ_DEADLINE"
                    )
                bounded = store.with_read_timeout(min(store.read_timeout_seconds, remaining))
                result = bounded.discover(parsed, limit)
            except (
                DependencyUnavailable,
                ContractViolation,
                json.JSONDecodeError,
                KeyError,
                ValueError,
                TypeError,
                OSError,
            ) as error:
                code = (
                    error.to_error_detail().code
                    if isinstance(error, (DependencyUnavailable, ContractViolation))
                    else "DIRECTORY_SOURCE_IO_UNAVAILABLE"
                    if isinstance(error, OSError)
                    else "DIRECTORY_CONTENT_INVALID"
                )
                states.append(
                    {
                        "source_id": store.source_id,
                        "status": "unavailable",
                        "scope": store.scope,
                        "reasons": [code],
                    }
                )
                continue
            results.append(result)
            states.append({"source_id": store.source_id, "status": "loaded", **result["coverage"]})
        if not results:
            raise DependencyUnavailable(
                "No directory source completed a validated read.",
                code="DIRECTORY_ALL_SOURCES_UNAVAILABLE",
            )
        partial = any(s["status"] == "unavailable" for s in states)
        candidates = sorted(
            (c for r in results for c in r["candidates"]),
            key=_candidate_order,
        )
        suggestions = (
            sorted(
                (c for r in results for c in r["suggestions"]),
                key=_candidate_order,
            )[:5]
            if not candidates
            else []
        )
        freshness = [
            {"source_id": r["coverage"]["source_ids"][0], **r["freshness"]} for r in results
        ]
        oldest = min(freshness, key=lambda f: f["observed_at"])
        return {
            **results[0],
            "candidates": candidates[:limit],
            "suggestions": suggestions,
            "partial": partial,
            "search": {
                **results[0]["search"],
                "total_candidates_scanned": sum(
                    r["search"]["total_candidates_scanned"] for r in results
                ),
                "pool_truncated": any(r["search"]["pool_truncated"] for r in results),
                "request_budget_seconds": 10,
                "per_source": [
                    {"source_id": r["coverage"]["source_ids"][0], **r["search"]} for r in results
                ],
            },
            "ambiguous": len(candidates) > 1 or any(r["ambiguous"] for r in results),
            "truncated": len(candidates) > limit or any(r["truncated"] for r in results),
            "coverage": {
                "source_ids": [s["source_id"] for s in states if s["status"] == "loaded"],
                "scope": results[0]["coverage"]["scope"]
                if len(results) == 1 and results[0]["coverage"]["source_ids"] == [SOURCE_ID]
                else "retained_corporate_source_observations",
                "all_companies": False,
                **{
                    k: sum(r["coverage"][k] for r in results)
                    for k in (
                        "source_rows",
                        "retained_observations",
                        "candidate_count",
                        "excluded_rows",
                    )
                },
                "exclusions": {
                    key: sum(r["coverage"]["exclusions"].get(key, 0) for r in results)
                    for key in {key for r in results for key in r["coverage"]["exclusions"]}
                },
                "publication_scan_complete": all(
                    r["coverage"]["publication_scan_complete"] for r in results
                ),
                "blocked_sources": results[0]["coverage"]["blocked_sources"],
                "per_source": states,
            },
            "freshness": {k: v for k, v in oldest.items() if k != "source_id"}
            | {
                "per_source": freshness,
                "status": "stale" if any(f["status"] == "stale" for f in freshness) else "fresh",
            },
            "warnings": sorted(
                {w for r in results for w in r["warnings"]}
                | {"Source registrations remain distinct; no cross-source NIT merge."}
                | (
                    {
                        "Partial search: unavailable sources are not empty; "
                        "counts cover successful sources only."
                    }
                    if partial
                    else set()
                )
            ),
        }

    def lookup_candidate(self, candidate_id: str) -> dict:
        require(
            isinstance(candidate_id, str)
            and re.fullmatch(r"company-candidate-[a-f0-9]{64}", candidate_id) is not None,
            "DIRECTORY_CANDIDATE_INVALID",
        )
        failed, present = False, False
        for original in (self.store, self.rues_store):
            store = original
            try:
                if original is self.store:
                    store = self.accepted_store()
                if store.path.exists():
                    present = True
                    return store.lookup_candidate(candidate_id)
            except NotFound:
                pass
            except (
                DependencyUnavailable,
                ContractViolation,
                json.JSONDecodeError,
                KeyError,
                ValueError,
                TypeError,
                OSError,
            ):
                failed = True
        if failed:
            raise DependencyUnavailable(
                "Candidate could not be checked in every source.",
                code="DIRECTORY_CANDIDATE_SOURCE_UNAVAILABLE",
            )
        if not present:
            raise DependencyUnavailable(
                "Company directory is not loaded.", code="DIRECTORY_NOT_LOADED"
            )
        raise NotFound("Directory candidate was not found.")

    async def refresh_rues(
        self,
        *,
        worker_image_reference: str | None = None,
        worker_config_digest: str | None = None,
        worker_context_sha256: str | None = None,
    ) -> dict:
        worker = rues_worker_identity(
            worker_image_reference, worker_config_digest, worker_context_sha256
        )
        rues_require_traversal_review()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        root_stat = self.root.lstat()
        require(
            stat.S_ISDIR(root_stat.st_mode)
            and root_stat.st_uid == os.geteuid()
            and stat.S_IMODE(root_stat.st_mode) in {0o700, 0o2700},
            "DIRECTORY_PATH_UNSAFE",
        )
        # Same lock as 6cat; separate generation, no concurrent volume-heavy refresh.
        fd = os.open(self.root / "refresh.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RateLimited(
                    "Directory refresh is running.", code="DIRECTORY_REFRESH_BUSY"
                ) from None
            run_id = "rues-directory-" + uuid4().hex
            deadline = time.monotonic() + RUES_SECONDS
            metadata_audit = {}
            try:
                async with asyncio.timeout(RUES_SECONDS):
                    return await self._refresh_rues(run_id, deadline, worker, metadata_audit)
            except BaseException as error:
                # Never assert no promotion after an ambiguous post-rename fsync/receipt error.
                _private_json(
                    self.root / "rues-refresh-status.json",
                    rues_failure_record(run_id, worker, error, metadata_audit),
                )
                if isinstance(error, (asyncio.CancelledError, ContractViolation)):
                    raise
                raise DependencyUnavailable(
                    "RUES refresh failed; inspect safe receipt.", code="DIRECTORY_REFRESH_FAILED"
                ) from None

    async def _refresh_rues(
        self, run_id: str, deadline: float, worker: dict, metadata_audit: dict
    ) -> dict:
        rues_require_traversal_review()
        policy = HostPolicy(
            host_policy_id="rues-company-directory",
            allowed_schemes={"https"},
            allowed_hosts={"www.datos.gov.co"},
            allowed_redirect_hosts=set(),
            allowed_methods={"GET"},
            max_concurrency=1,
            requests_per_second=1,
            burst=1,
            connect_timeout_seconds=5,
            read_timeout_seconds=35,
            max_response_bytes=RUES_PAGE_BYTES,
            max_attempts=3,
            retryable_status_codes={429, 500, 502, 503, 504},
            user_agent="CPDI-corporate-directory/1",
        )
        context = RunContext(
            trace_id=run_id,
            pipeline_run_id=run_id,
            package_id="P22",
            idempotency_key=run_id,
            requested_by="rues-directory-refresh",
        )
        budget = RuesHttpBudget()
        manifest = {
            "version": RUES_VERSION,
            "source_id": RUES_SOURCE_ID,
            "status": "in_progress",
            "run_id": run_id,
            "worker_identity": worker,
            "metadata_binding_policy": dict(RUES_METADATA_POLICY),
            "metadata_audit": metadata_audit,
            "traversal": rues_traversal_contract(),
            "filter": rues_filter(),
            "source_bytes": 0,
            "pages": [],
            "fetched_rows": 0,
            "exclusions": dict.fromkeys(
                ("invalid_nit", "invalid_dv", "unusable_source_name", "missing_registration"), 0
            ),
            "excluded_rows": 0,
        }
        with tempfile.TemporaryDirectory(prefix="rues-http-", dir=self.root) as scratch:
            async with httpx.AsyncClient(
                follow_redirects=False,
                headers={"Accept-Encoding": "identity"},
                event_hooks={"response": [budget.attach]},
            ) as client:
                http = ManagedHttpClient(
                    HostPolicyRegistry([policy]),
                    Path(scratch),
                    clock=Clock(),
                    client=client,
                    max_redirects=0,
                )
                try:

                    async def fetch(url, query, metadata_phase=None, *, data_page=False):
                        response_bytes = rues_response_bytes(data_page=data_page)
                        require(
                            not data_page or (url == RUES_URL and metadata_phase is None),
                            "DIRECTORY_SOURCE_IDENTITY",
                        )
                        require(time.monotonic() < deadline, "DIRECTORY_DEADLINE")
                        require(budget.consumed < RUES_MAX_BYTES, "DIRECTORY_BYTES_BOUND")
                        require(url in {RUES_URL, RUES_METADATA_URL}, "DIRECTORY_SOURCE_IDENTITY")
                        fetched = await http.fetch(
                            FetchRequest(
                                source_system_id="socrata-www-datos-gov-co",
                                asset_id="c82u-588k",
                                url=url,
                                query=query,
                                headers=socrata_request_headers(
                                    url, error_code="DIRECTORY_APP_TOKEN_INVALID"
                                ),
                                host_policy_id=policy.host_policy_id,
                                idempotency_key=run_id,
                                expected_content_types=["application/json"],
                                max_response_bytes=min(
                                    response_bytes, RUES_MAX_BYTES - budget.consumed
                                ),
                            ),
                            context,
                        )
                        try:
                            require(
                                fetched.observation.status_code == 200
                                and fetched.classification == "expected_data",
                                "DIRECTORY_HTTP_RESPONSE_INVALID",
                            )
                            with fetched.local_spool_path.open("rb") as stream:
                                body = stream.read(response_bytes + 1)
                            require(
                                len(body) <= response_bytes
                                and len(body) == fetched.size_bytes
                                and hashlib.sha256(body).hexdigest() == fetched.sha256.hex_digest,
                                "DIRECTORY_BODY_INVALID",
                            )
                            manifest["source_bytes"] = budget.consumed
                            if metadata_phase is not None:
                                require(
                                    url == RUES_METADATA_URL
                                    and metadata_phase in {"before", "after"},
                                    "DIRECTORY_METADATA_PHASE_INVALID",
                                )
                                # Capture the verified raw receipt even if JSON parsing fails.
                                metadata_audit[metadata_phase] = rues_metadata_observation(
                                    None, fetched.sha256.hex_digest, len(body)
                                )
                            return json.loads(body), fetched.sha256.hex_digest, len(body)
                        finally:
                            fetched.local_spool_path.unlink(missing_ok=True)

                    metadata, metadata_sha, metadata_bytes = await fetch(
                        RUES_METADATA_URL, [], "before"
                    )
                    revision = rues_bind_metadata(
                        metadata, metadata_sha, metadata_bytes, metadata_audit, "before"
                    )
                    count, count_sha, _ = await fetch(RUES_URL, rues_query())
                    expected = rues_count_rows(count)
                    category_query = [
                        (
                            "$where",
                            "codigo_categoria_matricula='01' AND "
                            f"categoria_matricula='{RUES_CATEGORY}'",
                        ),
                        ("$select", "count(*)"),
                        ("$limit", "1"),
                    ]
                    category, category_sha, _ = await fetch(RUES_URL, category_query)
                    category_total = rues_count_rows(category)
                    require(category_total >= expected, "DIRECTORY_COUNT_INVALID")
                    manifest.update(
                        {
                            "expected_rows": expected,
                            "source_revision": revision,
                            "revision_id": revision["revision_id"],
                            "metadata_sha256": metadata_sha,
                            "count_sha256": count_sha,
                            "category_count_sha256": category_sha,
                            "scope_exclusions": {
                                "category_01_rows": category_total,
                                "category_01_outside_filter_rows": category_total - expected,
                                "reviewed_natural_category_org_disagreement": 7093,
                                "excluded_legal_form_scope": (
                                    "ESAL, ambiguous and unreviewed legal forms"
                                ),
                                "excluded_legal_form_codes": RUES_EXCLUDED_CODES,
                                "registration_status_filter": None,
                            },
                        }
                    )
                    with RuesStaging(self.rues_store.path, manifest, deadline=deadline) as stage:
                        cursor = None
                        for offset in range(0, expected, RUES_PAGE_SIZE):
                            query = rues_seek_query(cursor)
                            fetched_at = time.monotonic()
                            payload, sha, size = await fetch(RUES_URL, query, data_page=True)
                            http_seconds = time.monotonic() - fetched_at
                            projected_at = time.monotonic()
                            projected = rues_project_page(
                                payload, revision_id=revision["revision_id"], page_sha256=sha
                            )
                            projection_seconds = time.monotonic() - projected_at
                            staged_at = time.monotonic()
                            stage.add_page(
                                projected, offset=offset, sha256=sha, cursor=cursor, query=query
                            )
                            staging_seconds = time.monotonic() - staged_at
                            cursor = projected["row_ids"][-1]
                            manifest["fetched_rows"] += len(payload)
                            manifest["excluded_rows"] += projected["excluded_rows"]
                            for reason, n in projected["exclusions"].items():
                                manifest["exclusions"][reason] += n
                            manifest["pages"].append(
                                {
                                    "offset": offset,
                                    "rows": len(payload),
                                    "sha256": sha,
                                    "bytes": size,
                                    "continuation": stage.last_continuation,
                                    "http_decode_seconds": round(http_seconds, 4),
                                    "projection_seconds": round(projection_seconds, 4),
                                    "staging_seconds": round(staging_seconds, 4),
                                }
                            )
                            del payload, projected
                            _private_json(self.root / "rues-refresh-checkpoint.json", manifest)
                        tail_query = rues_seek_query(cursor, 1)
                        tail, tail_sha, _ = await fetch(RUES_URL, tail_query, data_page=True)
                        require(tail == [], "DIRECTORY_COUNT_PAGE_MISMATCH")
                        manifest["terminal_continuation"] = stage.record_terminal(
                            tail, cursor=cursor, query=tail_query, sha256=tail_sha
                        )
                        final_count, final_count_sha, _ = await fetch(RUES_URL, rues_query())
                        final_category, final_category_sha, _ = await fetch(
                            RUES_URL, category_query
                        )
                        final_metadata, final_metadata_sha, final_metadata_bytes = await fetch(
                            RUES_METADATA_URL, [], "after"
                        )
                        final_revision = rues_bind_metadata(
                            final_metadata,
                            final_metadata_sha,
                            final_metadata_bytes,
                            metadata_audit,
                            "after",
                        )
                        require(
                            rues_count_rows(final_count) == expected
                            and rues_count_rows(final_category) == category_total,
                            "DIRECTORY_COUNT_DRIFT",
                        )
                        require(
                            final_revision == revision,
                            "DIRECTORY_REVISION_DRIFT",
                        )
                        manifest.update(
                            {
                                "status": "complete",
                                "revision_rechecked": True,
                                "terminal_empty_page": True,
                                "unique_source_rows": expected,
                                "tail_sha256": tail_sha,
                                "final_count_sha256": final_count_sha,
                                "final_category_count_sha256": final_category_sha,
                                "final_metadata_sha256": final_metadata_sha,
                                "observed_at": Clock().now_utc().isoformat(),
                            }
                        )
                        retained = stage.finish(manifest)
                    summary = {
                        k: retained[k]
                        for k in (
                            "status",
                            "run_id",
                            "source_id",
                            "revision_id",
                            "expected_rows",
                            "candidate_count",
                            "retained_observations",
                            "excluded_rows",
                            "exclusions",
                            "scope_exclusions",
                            "worker_identity",
                            "traversal",
                            "source_bytes",
                            "observed_at",
                        )
                    }
                    summary.update(
                        {
                            "status": "pass",
                            "sqlite_bytes": self.rues_store.path.stat().st_size,
                            "all_companies": False,
                            "raw_spools_retained": False,
                        }
                    )
                    _private_json(self.root / "rues-refresh-status.json", summary)
                    return summary
                finally:
                    await http.close()

    async def refresh(self) -> dict:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        root_stat = self.root.lstat()
        require(
            stat.S_ISDIR(root_stat.st_mode)
            and root_stat.st_uid == os.geteuid()
            and stat.S_IMODE(root_stat.st_mode) in {0o700, 0o2700},
            "DIRECTORY_PATH_UNSAFE",
        )
        fd = os.open(self.root / "refresh.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RateLimited(
                    "Company directory refresh is running.", code="DIRECTORY_REFRESH_BUSY"
                ) from None
            run_id = "company-directory-" + uuid4().hex
            try:
                async with asyncio.timeout(REFRESH_SECONDS):
                    return await self._refresh(run_id)
            except BaseException as error:
                code = (
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else type(error).__name__
                )
                _private_json(
                    self.root / "refresh-status.json",
                    {
                        "status": "failed",
                        "run_id": run_id,
                        "checked_at": Clock().now_utc().isoformat(),
                        "safe_code": code,
                        "partial_snapshot_promoted": False,
                    },
                )
                if isinstance(error, (asyncio.CancelledError, ContractViolation)):
                    raise
                raise DependencyUnavailable(
                    "Directory refresh failed; inspect safe receipt.",
                    code="DIRECTORY_REFRESH_FAILED",
                ) from None

    async def _refresh(self, run_id: str) -> dict:
        policy = HostPolicy(
            host_policy_id="company-directory",
            allowed_schemes={"https"},
            allowed_hosts={"www.datos.gov.co"},
            allowed_redirect_hosts=set(),
            allowed_methods={"GET"},
            max_concurrency=1,
            requests_per_second=1,
            burst=1,
            connect_timeout_seconds=5,
            read_timeout_seconds=25,
            max_response_bytes=PAGE_BYTES,
            max_attempts=1,
            retryable_status_codes=set(),
            user_agent="CPDI-corporate-directory/1",
        )
        context = RunContext(
            trace_id=run_id,
            pipeline_run_id=run_id,
            package_id="P22",
            idempotency_key=run_id,
            requested_by="company-directory-refresh",
        )
        manifest = {
            "version": VERSION,
            "source_id": SOURCE_ID,
            "run_id": run_id,
            "status": "in_progress",
            "source_bytes": 0,
            "pages": [],
            "fetched_rows": 0,
            "excluded_rows": 0,
            "exclusions": {"outside_corporate_nit_scope": 0, "unusable_source_name": 0},
            "revision_rechecked": False,
            "terminal_empty_page": False,
        }
        with tempfile.TemporaryDirectory(prefix="directory-scratch-", dir=self.root) as scratch:
            http = ManagedHttpClient(HostPolicyRegistry([policy]), Path(scratch), clock=Clock())
            try:

                async def fetch(url: str, query: list[tuple[str, str]]) -> tuple[object, str, int]:
                    require(url in {URL, METADATA_URL}, "DIRECTORY_SOURCE_IDENTITY")
                    fetched = await http.fetch(
                        FetchRequest(
                            source_system_id="socrata-www-datos-gov-co",
                            asset_id="6cat-2gcs",
                            url=url,
                            query=query,
                            headers=socrata_request_headers(
                                url, error_code="DIRECTORY_APP_TOKEN_INVALID"
                            ),
                            host_policy_id=policy.host_policy_id,
                            idempotency_key=run_id,
                            expected_content_types=["application/json"],
                            max_response_bytes=PAGE_BYTES,
                        ),
                        context,
                    )
                    try:
                        require(
                            fetched.observation.status_code == 200
                            and fetched.classification == "expected_data",
                            "DIRECTORY_HTTP_RESPONSE_INVALID",
                        )
                        with fetched.local_spool_path.open("rb") as stream:
                            body = stream.read(PAGE_BYTES + 1)
                        require(
                            len(body) <= PAGE_BYTES
                            and len(body) == fetched.size_bytes
                            and hashlib.sha256(body).hexdigest() == fetched.sha256.hex_digest,
                            "DIRECTORY_BODY_INVALID",
                        )
                        manifest["source_bytes"] += len(body)
                        require(manifest["source_bytes"] <= MAX_BYTES, "DIRECTORY_BYTES_BOUND")
                        return json.loads(body), fetched.sha256.hex_digest, len(body)
                    finally:
                        fetched.local_spool_path.unlink(missing_ok=True)

                metadata, metadata_sha, _ = await fetch(METADATA_URL, [])
                revision = metadata_revision(metadata)
                count, count_sha, _ = await fetch(URL, [("$select", "count(*)")])
                expected = count_rows(count)
                manifest.update(
                    {
                        "revision_id": revision["revision_id"],
                        "source_revision": revision,
                        "metadata_sha256": metadata_sha,
                        "count_sha256": count_sha,
                        "expected_rows": expected,
                    }
                )
                observations, seen = [], set()
                for offset in range(0, expected, PAGE_SIZE):
                    payload, page_sha, size = await fetch(URL, page_query(offset))
                    projected = project_page(
                        payload, revision_id=revision["revision_id"], page_sha256=page_sha
                    )
                    require(
                        len(payload) == min(PAGE_SIZE, expected - offset), "DIRECTORY_SHORT_PAGE"
                    )
                    require(
                        not seen.intersection(projected["row_ids"]),
                        "DIRECTORY_DUPLICATE_SOURCE_ROW",
                    )
                    seen.update(projected["row_ids"])
                    observations.extend(projected["observations"])
                    manifest["excluded_rows"] += projected["excluded_rows"]
                    for reason, count in projected["exclusions"].items():
                        manifest["exclusions"][reason] += count
                    manifest["fetched_rows"] += len(payload)
                    manifest["pages"].append(
                        {"offset": offset, "rows": len(payload), "sha256": page_sha, "bytes": size}
                    )
                    _private_json(self.root / "refresh-checkpoint.json", manifest)
                tail, tail_sha, _ = await fetch(URL, page_query(expected, 1))
                require(tail == [], "DIRECTORY_COUNT_PAGE_MISMATCH")
                final_count, final_count_sha, _ = await fetch(URL, [("$select", "count(*)")])
                final_metadata, final_metadata_sha, _ = await fetch(METADATA_URL, [])
                require(count_rows(final_count) == expected, "DIRECTORY_COUNT_DRIFT")
                require(metadata_revision(final_metadata) == revision, "DIRECTORY_REVISION_DRIFT")
                manifest.update(
                    {
                        "status": "complete",
                        "unique_source_rows": len(seen),
                        "revision_rechecked": True,
                        "terminal_empty_page": True,
                        "tail_sha256": tail_sha,
                        "final_count_sha256": final_count_sha,
                        "final_metadata_sha256": final_metadata_sha,
                        "observed_at": Clock().now_utc().isoformat(),
                    }
                )
                # No observable new generation until every bound and evidence gate passed.
                retained = self.store.replace_snapshot(observations, manifest)
                _private_json(
                    self.root / "refresh-checkpoint.json", {**manifest, "status": "committed"}
                )
                summary = {
                    "status": "pass",
                    "source_id": SOURCE_ID,
                    "revision_id": manifest["revision_id"],
                    "source_rows": expected,
                    "candidate_count": retained["candidate_count"],
                    "retained_observations": len(observations),
                    "excluded_rows": manifest["excluded_rows"],
                    "exclusions": manifest["exclusions"],
                    "source_bytes": manifest["source_bytes"],
                    "pages": len(manifest["pages"]),
                    "observed_at": manifest["observed_at"],
                    "all_companies": False,
                    "coverage": "supersoc_largest_companies_publication_only",
                    "raw_spools_retained": False,
                }
                _private_json(self.root / "refresh-status.json", summary)
                return summary
            finally:
                await http.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["refresh", "status", "refresh-rues", "status-rues", "rues-contract"]
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--worker-image-reference")
    parser.add_argument("--worker-config-digest")
    parser.add_argument("--worker-context-sha256")
    args = parser.parse_args()
    require(args.root.is_absolute(), "DIRECTORY_ABSOLUTE_PATH_REQUIRED")
    service = CompanyDirectory(args.root)
    try:
        if args.action == "refresh":
            result = asyncio.run(service.refresh())
        elif args.action == "refresh-rues":
            result = asyncio.run(
                service.refresh_rues(
                    worker_image_reference=args.worker_image_reference,
                    worker_config_digest=args.worker_config_digest,
                    worker_context_sha256=args.worker_context_sha256,
                )
            )
        elif args.action == "rues-contract":
            result = {
                "version": RUES_VERSION,
                "source_id": RUES_SOURCE_ID,
                "filter": rues_filter(),
                "select": RUES_SELECT,
                "legal_forms": RUES_LEGAL_FORMS,
                "excluded_legal_form_codes": RUES_EXCLUDED_CODES,
                "evidence": RUES_EVIDENCE,
                "metadata_binding_policy": dict(RUES_METADATA_POLICY),
                "traversal": rues_traversal_contract(),
                "max_rows": RUES_MAX_ROWS,
                "max_http_bytes": RUES_MAX_BYTES,
                "max_disk_bytes": RUES_MAX_DISK,
                "deadline_seconds": RUES_SECONDS,
                "page_rows": RUES_PAGE_SIZE,
                "data_response_bytes": RUES_PAGE_BYTES,
                "metadata_response_bytes": PAGE_BYTES,
                "max_retries": 2,
                "all_companies": False,
                "launch_requires_main_preflight": True,
            }
        else:
            snapshot = (
                service.rues_store if args.action == "status-rues" else service.store
            ).snapshot()
            result = {
                k: snapshot[k]
                for k in (
                    "status",
                    "source_id",
                    "revision_id",
                    "expected_rows",
                    "candidate_count",
                    "retained_observations",
                    "observed_at",
                )
            }
        print(json.dumps(result, sort_keys=True))
    except Exception as error:
        code = (
            error.to_error_detail().code
            if isinstance(error, ContractViolation)
            else type(error).__name__
        )
        print(json.dumps({"status": "failed", "safe_code": code}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
