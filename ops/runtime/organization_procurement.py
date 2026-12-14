"""P22 receipt-backed procurement join for one accepted directory company.

The organization reader owns network policy, storage and the admission ledger;
this delegate reads the two SECOP II sources of one exact directory NIT. P09
validates every response and the partition, and P15 performs the exact join.
Only the computed projection is retained: never the base NIT, provider codes,
other registrants' identifiers or source metadata bodies.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import re
import shutil
import tempfile
import time
import uuid
from collections.abc import Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    FetchRequest,
    HostPolicy,
    IntegrityFailure,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    RateLimited,
    RunContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_metrics import build_company_procurement_join
from cpdi_source_socrata import (
    COMPANY_PROVIDER_BRIDGE_JOIN_ID,
    validate_company_procurement_partition,
)
from cpdi_source_socrata.company_procurement import (
    CONTRACTS_METADATA_URL,
    CONTRACTS_SOURCE,
    CONTRACTS_URL,
    MAX_PROVIDER_CODES,
    PROVIDER_REGISTRY_SOURCE,
    REGISTRY_METADATA_URL,
    REGISTRY_URL,
    VERSION as PROCUREMENT_VERSION,
    contract_groups_query,
    contract_rows_query,
    normalize_contract_groups,
    normalize_contract_rows,
    normalize_registry_rows,
    normalize_reverse_rows,
    procurement_cohort,
    query_sha256,
    registry_query,
    reverse_query,
    undated_groups_query,
    validate_procurement_metadata,
)
from ops.runtime.opportunity_reads import _anonymous_request, _json
from ops.runtime.organization_reads import STORAGE_BUDGET, Clock
from ops.runtime.socrata_auth import socrata_request_headers

PROCUREMENT_TTL_SECONDS = 6 * 3600
# One deadline covers lock wait, every bounded request and retention; it stays
# below the public BFF's 50-second organization read timeout.
PROCUREMENT_FILL_SECONDS = 45
PROCUREMENT_LOCK_WAIT_SECONDS = 5
PROCUREMENT_MAX_BYTES = 2 * 1024 * 1024
# Nine bounded responses plus the retained projection; released to the retained
# size when the fill ends, so failures never consume the storage budget.
PROCUREMENT_RESERVATION = 10 * PROCUREMENT_MAX_BYTES
PROCUREMENT_LIMITATIONS = (
    "Unión exacta: NIT base del directorio aceptado -> código de proveedor SECOP II "
    "(qmzu-gj57) -> contrato (jbjy-vk9h). No se usan nombres para unir.",
    "Solo se consultó la forma base del NIT sin puntos, guiones ni espacios; un registro "
    "publicado con dígito de verificación concatenado u otra forma no participa.",
    "Valor registrado de contratos en COP nominales según la fuente: no son pagos, "
    "facturación, ingresos ni participación de mercado.",
    "Cohorte por fecha de firma; un contrato registrado no es ejecución ni pago.",
    "Ausencia de contratos en la cohorte no prueba ausencia de relación comercial.",
)


def _procurement_policy() -> HostPolicy:
    return HostPolicy(
        host_policy_id="organization-procurement",
        allowed_schemes={"https"},
        allowed_hosts={"www.datos.gov.co"},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1,
        burst=1,
        connect_timeout_seconds=5,
        read_timeout_seconds=12,
        max_response_bytes=PROCUREMENT_MAX_BYTES,
        retryable_status_codes={429, 500, 502, 503, 504},
        max_attempts=2,
        user_agent="CPDI-organization-procurement/1",
    )


def directory_identity(candidate: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    """The accepted directory candidate that binds the join, and its internal NIT.

    Only the masked identifier and source/revision binding leave this function;
    the base NIT stays an internal query value and is never returned or retained.
    """
    try:
        nit_base = candidate["nit_base"]
        identity = {
            "candidate_id": candidate["candidate_id"],
            "identifier_scheme": candidate["identifier_scheme"],
            "identifier_masked": candidate["identifier_masked"],
            "source_ids": list(candidate["source_ids"]),
            "directory_revision_id": candidate["revision_id"],
            "directory_observed_at": candidate["observed_at"],
            "literal_name_conflict": candidate["literal_name_conflict"],
            "binding": "exact_nit_base_of_accepted_directory_candidate",
        }
        valid = (
            isinstance(nit_base, str)
            and re.fullmatch(r"[1-9][0-9]{8}", nit_base) is not None
            and re.fullmatch(r"company-candidate-[a-f0-9]{64}", identity["candidate_id"])
            is not None
            and identity["identifier_scheme"] == "NIT_CO_BASE"
            and identity["identifier_masked"] == "******" + nit_base[-3:]
            and 1 <= len(identity["source_ids"]) <= 5
            and all(isinstance(item, str) and item for item in identity["source_ids"])
            and isinstance(identity["directory_revision_id"], str)
            and re.fullmatch(r"[a-f0-9]{64}", identity["directory_revision_id"]) is not None
            and isinstance(identity["directory_observed_at"], str)
            and type(identity["literal_name_conflict"]) is bool
        )
        if valid:
            datetime.fromisoformat(identity["directory_observed_at"])
    except (KeyError, TypeError, ValueError):
        valid = False
    if not valid:
        raise ContractViolation(
            "The directory candidate cannot bind a procurement join.",
            code="COMPANY_PROCUREMENT_IDENTITY_INVALID",
        )
    return identity, nit_base


class OrganizationProcurementReads:
    """Delegate of ``OrganizationReads``; mirrors contract revalidation's owner use."""

    def __init__(self, owner):
        self.owner = owner
        self.cache = owner.procurement_cache

    def _transport(self) -> ManagedHttpClient:
        http = getattr(self.owner, "_procurement_http", None)
        if http is None:
            policy = _procurement_policy()
            pool = httpx.AsyncClient(
                follow_redirects=False,
                limits=httpx.Limits(max_connections=policy.max_concurrency, keepalive_expiry=30),
                event_hooks={"request": [_anonymous_request]},
            )
            http = ManagedHttpClient(
                HostPolicyRegistry([policy]),
                self.owner.scratch,
                clock=Clock(),
                client=pool,
                max_redirects=0,
            )
            self.owner._procurement_pool = pool
            self.owner._procurement_http = http
        return http

    @asynccontextmanager
    async def _lock(self):
        # Separate from the single-source fill lock: a nine-request join must not
        # make lookups or screening report a busy source for its whole duration.
        with (self.owner.root / "procurement-fill.lock").open("a") as lock:
            deadline = time.monotonic() + PROCUREMENT_LOCK_WAIT_SECONDS
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise RateLimited(
                            "A procurement read is loading.", code="ORGANIZATION_FILL_BUSY"
                        ) from None
                    await asyncio.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _cached(self, key, binding):
        row = self.cache.lookup(key)
        if row is None:
            return None
        if not 0 <= self.owner.now() - row[0] < PROCUREMENT_TTL_SECONDS:
            return None
        try:
            reference = ObjectRef.model_validate_json(row[1])
            if reference.size_bytes > PROCUREMENT_MAX_BYTES:
                raise ValueError("size")
            with self.owner.store.open_reader(reference) as reader:
                retained = _json(reader.read(PROCUREMENT_MAX_BYTES + 1))
            if (
                retained["binding"] != binding
                or canonical_json_hash(retained["result"]) != retained["result_sha256"]
            ):
                raise ValueError("binding")
        except (ContractViolation, KeyError, TypeError, ValueError, OSError):
            raise IntegrityFailure(
                "Retained procurement join is invalid.", code="COMPANY_PROCUREMENT_CACHE_INVALID"
            ) from None
        return {**retained["result"], "cache_status": "reused"}

    async def _cached_async(self, key, binding):
        local = self._cached(key, binding)
        if local is not None:
            return local
        remote = getattr(self.owner, "remote_store", None)
        if remote is None:
            return None
        hydrated = await remote.hydrate_by_cache_key_async(
            "procurement",
            key,
            self.owner.store,
            scratch_dir=self.owner.scratch,
            max_age_seconds=PROCUREMENT_TTL_SECONDS,
            now=self.owner.now(),
        )
        if hydrated is None:
            return None
        try:
            if hydrated.root_ref.size_bytes > PROCUREMENT_MAX_BYTES:
                return None
            with self.owner.store.open_reader(hydrated.root_ref) as reader:
                retained = _json(reader.read(PROCUREMENT_MAX_BYTES + 1))
            if (
                retained["binding"] != binding
                or canonical_json_hash(retained["result"]) != retained["result_sha256"]
            ):
                return None
        except (ContractViolation, KeyError, TypeError, ValueError, OSError):
            return None
        self.cache.hydrate(key, hydrated.cached_at, hydrated.root_ref)
        return {**retained["result"], "cache_status": "reused"}

    async def read(self, candidate: Mapping[str, Any], year: int) -> dict:
        """Receipt-backed exact join of one accepted directory identity to SECOP II."""
        identity, nit_base = directory_identity(candidate)
        procurement_cohort(year)
        binding = {
            "version": PROCUREMENT_VERSION,
            "join_id": COMPANY_PROVIDER_BRIDGE_JOIN_ID,
            "candidate_id": identity["candidate_id"],
            "directory_revision_id": identity["directory_revision_id"],
            "year": year,
        }
        # The key binds the internal NIT through a one-way hash only.
        key = canonical_json_hash({**binding, "nit_base": nit_base})
        inflight = getattr(self.owner, "_procurement_inflight", None)
        if inflight is not None:
            pending = inflight.get(key)
            if pending is not None and not pending.done():
                result = await asyncio.shield(pending)
                return {**result, "cache_status": "reused"}
            task = asyncio.create_task(self._read_uncached(identity, nit_base, year, binding, key))
            inflight[key] = task

            def _retire(done: asyncio.Task) -> None:
                if inflight.get(key) is done:
                    del inflight[key]
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(_retire)
            return await asyncio.shield(task)
        return await self._read_uncached(identity, nit_base, year, binding, key)

    async def _read_uncached(
        self,
        identity: dict[str, Any],
        nit_base: str,
        year: int,
        binding: dict[str, Any],
        key: str,
    ) -> dict:
        try:
            async with asyncio.timeout(PROCUREMENT_FILL_SECONDS):
                cached = await self._cached_async(key, binding)
                if cached:
                    return cached
                async with self._lock():
                    for orphan in self.owner.scratch.glob("procurement-run-*"):
                        if orphan.is_dir() and not orphan.is_symlink():
                            shutil.rmtree(orphan)
                    cached = await self._cached_async(key, binding)
                    if cached:
                        return cached
                    run_id = f"organization-procurement-{uuid.uuid4().hex}"
                    self.cache.reserve(
                        key, run_id, self.owner.now(), PROCUREMENT_RESERVATION, STORAGE_BUDGET
                    )
                    retained = 0
                    try:
                        result, reference = await self._fill(
                            identity, nit_base, year, binding, run_id
                        )
                        retained = reference.size_bytes
                        cached_at = self.owner.now()
                        self.cache.commit(key, run_id, cached_at, reference)
                        remote = getattr(self.owner, "remote_store", None)
                        if remote is not None:
                            await asyncio.to_thread(
                                remote.publish_bundle,
                                "procurement",
                                local_store=self.owner.store,
                                root_ref=reference,
                                refs=[reference],
                                cache_key=key,
                                id_key=None,
                                cached_at=cached_at,
                                observed_at=result.get("checked_at"),
                            )
                        return {**result, "cache_status": "fetched"}
                    except BaseException as error:
                        code = (
                            error.to_error_detail().code
                            if isinstance(error, ContractViolation)
                            else type(error).__name__
                        )
                        self.cache.fail(run_id, code)
                        raise
                    finally:
                        # The storage budget covers retained evidence only; raw
                        # responses never survive the scratch directory.
                        self.cache.account(run_id, retained)
        except TimeoutError:
            raise DependencyUnavailable(
                "The procurement sources did not answer in time.",
                code="COMPANY_PROCUREMENT_TIMEOUT",
            ) from None
        except asyncio.CancelledError:
            raise
        except ContractViolation as error:
            # P07 details can carry a request locator holding the internal NIT;
            # only the fixed code (and partition issue codes) cross this boundary.
            detail = error.to_error_detail()
            partition = detail.code == "COMPANY_PROCUREMENT_PARTITION_UNVERIFIED"
            details = detail.details if partition else None
            raise type(error)(detail.safe_message, code=detail.code, details=details) from None
        except Exception:
            # Exception text could carry a query value; only a fixed code leaves.
            raise DependencyUnavailable(
                "The procurement sources are unavailable.",
                code="COMPANY_PROCUREMENT_SOURCE_UNAVAILABLE",
            ) from None

    async def _get(self, http, work, run_id, receipts, role, url, query):
        sequence = len(receipts)
        request = FetchRequest(
            source_system_id="socrata-www-datos-gov-co",
            asset_id="organization-procurement",
            url=url,
            query=query,
            headers=socrata_request_headers(
                url, error_code="COMPANY_PROCUREMENT_APP_TOKEN_INVALID"
            ),
            host_policy_id="organization-procurement",
            expected_content_types=["application/json"],
            max_response_bytes=PROCUREMENT_MAX_BYTES,
            idempotency_key=f"{run_id}:{sequence}",
        )
        context = RunContext(
            trace_id=run_id,
            pipeline_run_id=run_id,
            package_id="P22",
            idempotency_key=f"{run_id}:{sequence}",
            requested_by="organization-procurement",
        )
        fetched = await (
            self.owner.fetcher(request, context, work)
            if self.owner.fetcher
            else http.fetch(request, context, spool_dir=work)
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
        with fetched.local_spool_path.open("rb") as reader:
            body = reader.read(PROCUREMENT_MAX_BYTES + 1)
        if (
            len(body) > PROCUREMENT_MAX_BYTES
            or len(body) != fetched.size_bytes
            or hashlib.sha256(body).hexdigest() != fetched.sha256.hex_digest
        ):
            raise ContractViolation(
                "Source body failed validation.", code="ORGANIZATION_BODY_INVALID"
            )
        try:
            payload = _json(body)
        except (ValueError, UnicodeError):
            raise ContractViolation(
                "The source did not return valid JSON.", code="ORGANIZATION_CONTENT_INVALID"
            ) from None
        receipts.append(
            {
                "role": role,
                "url": url,
                "query_sha256": query_sha256(query) if query else None,
                "retrieved_at": fetched.observation.retrieved_at.astimezone(UTC).isoformat(),
                "body_sha256": fetched.sha256.hex_digest,
                "size_bytes": len(body),
            }
        )
        return payload

    async def _fill(self, identity, nit_base, year, binding, run_id):
        start, end = procurement_cohort(year)
        receipts: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(
            prefix="procurement-run-", dir=self.owner.scratch
        ) as temporary:
            work = Path(temporary)
            http = None if self.owner.fetcher else self._transport()

            async def get(role, url, query=()):
                return await self._get(http, work, run_id, receipts, role, url, list(query))

            registry_before = validate_procurement_metadata(
                PROVIDER_REGISTRY_SOURCE,
                await get("registry_metadata_before", REGISTRY_METADATA_URL),
            )
            contracts_before = validate_procurement_metadata(
                CONTRACTS_SOURCE, await get("contracts_metadata_before", CONTRACTS_METADATA_URL)
            )
            provider_rows = normalize_registry_rows(
                await get("provider_registry", REGISTRY_URL, registry_query(nit_base)),
                nit_base,
            )
            codes = sorted({row["provider_code"] for row in provider_rows if row["provider_code"]})
            reverse, groups, undated, rows, truncated = [], [], [], [], False
            if 1 <= len(codes) <= MAX_PROVIDER_CODES:
                reverse = normalize_reverse_rows(
                    await get("provider_reverse", REGISTRY_URL, reverse_query(codes)),
                    codes,
                    nit_base,
                )
                groups = normalize_contract_groups(
                    await get("contract_groups", CONTRACTS_URL, contract_groups_query(codes, year)),
                    codes,
                )
                undated = normalize_contract_groups(
                    await get(
                        "undated_contract_groups", CONTRACTS_URL, undated_groups_query(codes)
                    ),
                    codes,
                    undated=True,
                )
                rows, truncated = normalize_contract_rows(
                    await get("contract_rows", CONTRACTS_URL, contract_rows_query(codes, year)),
                    codes,
                    year,
                )
            registry_after = validate_procurement_metadata(
                PROVIDER_REGISTRY_SOURCE,
                await get("registry_metadata_after", REGISTRY_METADATA_URL),
            )
            contracts_after = validate_procurement_metadata(
                CONTRACTS_SOURCE, await get("contracts_metadata_after", CONTRACTS_METADATA_URL)
            )
        partition = validate_company_procurement_partition(
            {
                "temporal_mode": "as_observed_source_snapshot",
                "partition_receipt_sha256": canonical_json_hash(receipts),
                "sources": {
                    source: {
                        "schema_sha256": before["schema_sha256"]
                        if before["schema_sha256"] == after["schema_sha256"]
                        else None,
                        "rows_updated_before": before["rows_updated_at"],
                        "rows_updated_after": after["rows_updated_at"],
                        "retrieval_started_at": next(
                            item["retrieved_at"] for item in receipts if item["url"] in urls
                        ),
                        "retrieval_finished_at": next(
                            item["retrieved_at"]
                            for item in reversed(receipts)
                            if item["url"] in urls
                        ),
                    }
                    for source, before, after, urls in (
                        (
                            PROVIDER_REGISTRY_SOURCE,
                            registry_before,
                            registry_after,
                            {REGISTRY_URL, REGISTRY_METADATA_URL},
                        ),
                        (
                            CONTRACTS_SOURCE,
                            contracts_before,
                            contracts_after,
                            {CONTRACTS_URL, CONTRACTS_METADATA_URL},
                        ),
                    )
                },
            }
        )
        if not partition["accepted"]:
            raise DependencyUnavailable(
                "The sources changed or could not be bound during the read.",
                code="COMPANY_PROCUREMENT_PARTITION_UNVERIFIED",
                details={"issue_codes": partition["issue_codes"]},
            )
        join = build_company_procurement_join(
            provider_rows=provider_rows,
            reverse_rows=reverse,
            contract_groups=groups,
            undated_groups=undated,
            contract_rows=rows,
            contract_rows_truncated=truncated,
            cohort_start=start,
            cohort_end=end,
            max_provider_codes=MAX_PROVIDER_CODES,
        )
        result = {
            **join,
            "version": PROCUREMENT_VERSION,
            "directory_identity": identity,
            "partition": {
                "accepted": True,
                "temporal_mode": "as_observed_source_snapshot",
                "rows_updated_at": partition["facts"]["rows_updated_at"],
                "partition_receipt_sha256": partition["facts"]["partition_receipt_sha256"],
                "schema_sha256": {
                    PROVIDER_REGISTRY_SOURCE: registry_before["schema_sha256"],
                    CONTRACTS_SOURCE: contracts_before["schema_sha256"],
                },
            },
            "responses": receipts,
            "limitations": list(PROCUREMENT_LIMITATIONS),
            "checked_at": datetime.fromtimestamp(self.owner.now(), UTC).isoformat(),
            "retention": "organization_projection_only",
        }
        data = canonical_json_dumps(
            {"binding": binding, "result": result, "result_sha256": canonical_json_hash(result)}
        ).encode()
        if len(data) > PROCUREMENT_MAX_BYTES:
            raise ContractViolation(
                "Procurement projection exceeded its bound.", code="ORGANIZATION_PROJECTION_BOUND"
            )
        with tempfile.TemporaryDirectory(
            prefix="procurement-run-", dir=self.owner.scratch
        ) as temporary:
            target = Path(temporary) / "procurement.json"
            target.write_bytes(data)
            reference = self.owner.store.put_file(
                target,
                ObjectKey(f"procurement/{hashlib.sha256(data).hexdigest()}.json"),
                ObjectMetadata(content_type="application/json"),
            )
        return result, reference
