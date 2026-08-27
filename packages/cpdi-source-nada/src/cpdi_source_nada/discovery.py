"""Pure, provider-injected discovery for NADA collections and studies."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit

from cpdi_contracts import (
    ContractViolation,
    DiscoveredResource,
    DiscoveryBatch,
    DiscoveryCursor,
    DiscoveryRequest,
    HashRef,
    SourcePureDependencies,
    canonical_json_hash,
)
from cpdi_source_nada.contracts import NADA_SOURCE_DESCRIPTOR, NADA_SOURCE_SYSTEM_ID

type NadaCatalogPageLoader = Callable[
    [str, int, int], Mapping[str, Any] | Awaitable[Mapping[str, Any]]
]


def normalize_nada_domain(seed: str) -> str:
    parsed = urlsplit(seed if "://" in seed else f"https://{seed}")
    domain = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme.lower() != "https" or not domain or "." not in domain:
        raise ContractViolation("NADA seed must be an HTTPS DNS host.", code="NADA_BAD_SEED")
    return domain


def nada_study_identity(domain: str, idno: str) -> str:
    cleaned = idno.strip()
    if not cleaned or any(character.isspace() for character in cleaned):
        raise ContractViolation("NADA IDNo is invalid.", code="NADA_BAD_IDNO")
    return f"{domain}:study:{cleaned}"


def split_nada_study_identity(value: str | None) -> tuple[str, str]:
    if not value or ":study:" not in value:
        raise ContractViolation("NADA study identity is required.", code="NADA_IDENTITY_REQUIRED")
    domain, idno = value.split(":study:", 1)
    domain = normalize_nada_domain(domain)
    nada_study_identity(domain, idno)
    return domain, idno


def _collection_identity(domain: str, repository_id: str) -> str:
    return f"{domain}:collection:{repository_id}"


class NadaDiscoverer:
    descriptor = NADA_SOURCE_DESCRIPTOR

    def __init__(
        self,
        dependencies: SourcePureDependencies,
        page_loader: NadaCatalogPageLoader | None = None,
        *,
        page_size: int = 100,
    ) -> None:
        if not 1 <= page_size <= 1_000:
            raise ValueError("NADA page_size must be between 1 and 1000")
        self._dependencies = dependencies
        self._page_loader = page_loader
        self._page_size = page_size

    @staticmethod
    def _token(domain: str, page: int, seed: str) -> str:
        return canonical_json_hash(
            {"connector": "nada", "domain": domain, "page": page, "seed": seed}
        )

    def _start_page(self, request: DiscoveryRequest, domain: str) -> int:
        if request.cursor is None:
            return 1
        page = request.cursor.state.get("page")
        if not isinstance(page, int) or page < 1 or request.cursor.state.get("domain") != domain:
            raise ContractViolation("Invalid NADA cursor.", code="NADA_BAD_CURSOR")
        if request.cursor.token != self._token(domain, page, request.seed):
            raise ContractViolation("NADA cursor integrity failed.", code="NADA_CURSOR_INTEGRITY")
        return page

    async def _load(self, domain: str, page: int, page_size: int) -> Mapping[str, Any]:
        if self._page_loader is None:
            raise ContractViolation(
                "A managed NADA catalog provider must be injected by composition.",
                code="NADA_CATALOG_PROVIDER_REQUIRED",
            )
        result = self._page_loader(domain, page, page_size)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, Mapping):
            raise ContractViolation(
                "NADA provider returned a non-object.", code="NADA_CATALOG_SHAPE"
            )
        return result

    def _collection(self, domain: str, record: Mapping[str, Any]) -> DiscoveredResource:
        repository_id = str(record.get("repositoryid") or record.get("repositoryID") or "").strip()
        if not repository_id:
            raise ContractViolation(
                "NADA collection has no repository ID.", code="NADA_COLLECTION_ID"
            )
        literal = deepcopy(dict(record))
        fingerprint = canonical_json_hash(literal)
        return DiscoveredResource(
            source_system_id=NADA_SOURCE_SYSTEM_ID,
            external_id=_collection_identity(domain, repository_id),
            canonical_url=f"https://{domain}/index.php/catalog/{repository_id}",
            resource_kind="nada_collection",
            title=str(record.get("title")) if record.get("title") is not None else None,
            parent_external_id=None,
            relation_type=None,
            source_metadata={"literal": literal, "normalized": {"repository_id": repository_id}},
            access_hint="METADATA_ONLY",
            fingerprint=HashRef(hex_digest=fingerprint),
        )

    def _study(self, domain: str, record: Mapping[str, Any]) -> DiscoveredResource:
        idno = str(record.get("idno") or "").strip()
        identity = nada_study_identity(domain, idno)
        repository_id = record.get("repositoryid")
        url = record.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            numeric_id = record.get("id")
            url = f"https://{domain}/index.php/catalog/{numeric_id or idno}"
        literal = deepcopy(dict(record))
        fingerprint = canonical_json_hash(literal)
        access_code = record.get("data_access_type") or record.get("form_model")
        return DiscoveredResource(
            source_system_id=NADA_SOURCE_SYSTEM_ID,
            external_id=identity,
            canonical_url=self._dependencies.canonicalize_url(url),
            resource_kind="nada_study",
            title=str(record.get("title")) if record.get("title") is not None else None,
            parent_external_id=(
                _collection_identity(domain, str(repository_id)) if repository_id else None
            ),
            relation_type="member_of" if repository_id else None,
            source_metadata={
                "literal": literal,
                "normalized": {
                    "access_code": str(access_code).lower() if access_code else None,
                    "catalog_numeric_id": str(record.get("id")) if record.get("id") else None,
                    "changed": record.get("changed"),
                    "idno": idno,
                    "repository_id": str(repository_id) if repository_id else None,
                    "year_end": record.get("year_end"),
                    "year_start": record.get("year_start"),
                },
            },
            access_hint=str(access_code).upper() if access_code else "METADATA_ONLY",
            fingerprint=HashRef(hex_digest=fingerprint),
        )

    async def discover(self, request: DiscoveryRequest):
        if request.source_system_id != NADA_SOURCE_SYSTEM_ID:
            raise ContractViolation("Discovery source is not NADA.", code="NADA_SOURCE_MISMATCH")
        domain = normalize_nada_domain(request.seed)
        page = self._start_page(request, domain)
        emitted = 0
        seen: set[str] = set()
        while emitted < request.max_items:
            limit = min(self._page_size, request.max_items - emitted)
            document = await self._load(domain, page, limit)
            collections = document.get("collections") if page == 1 else []
            if collections is None:
                collections = []
            result = document.get("result")
            result = result if isinstance(result, Mapping) else document
            rows = result.get("rows", [])
            if not isinstance(collections, list) or not isinstance(rows, list):
                raise ContractViolation(
                    "NADA catalog page shape is invalid.", code="NADA_CATALOG_SHAPE"
                )
            resources: list[DiscoveredResource] = []
            if emitted == 0:
                resources.extend(
                    self._collection(domain, record)
                    for record in collections
                    if isinstance(record, Mapping)
                )
            resources.extend(
                self._study(domain, record) for record in rows if isinstance(record, Mapping)
            )
            remaining = request.max_items - emitted
            resources = resources[:remaining]
            for resource in resources:
                identity = resource.external_id or str(resource.canonical_url)
                if identity in seen:
                    raise ContractViolation(
                        "NADA catalog repeated an asset.", code="NADA_DUPLICATE"
                    )
                seen.add(identity)
            emitted += len(resources)
            found_raw = result.get("found") or result.get("total")
            found = int(found_raw) if str(found_raw).isdigit() else None
            offset_raw = result.get("offset", (page - 1) * limit)
            offset = int(offset_raw) if str(offset_raw).isdigit() else (page - 1) * limit
            study_terminal = len(rows) < limit or (
                found is not None and offset + len(rows) >= found
            )
            capped = emitted >= request.max_items and not study_terminal
            next_page = page + 1
            cursor = None
            if not study_terminal:
                cursor = DiscoveryCursor(
                    token=self._token(domain, next_page, request.seed),
                    state={"domain": domain, "page": next_page},
                )
            yield DiscoveryBatch(
                items=resources,
                next_cursor=cursor,
                terminal=study_terminal,
                observations={
                    "domain": domain,
                    "page": page,
                    "collections": len(collections),
                    "studies": len(rows),
                    "reported_found": found,
                    "max_items_reached": capped,
                    "observed_at": self._dependencies.clock.now_utc().isoformat(),
                },
            )
            if study_terminal or capped:
                break
            page = next_page


def build_discoverer(dependencies: SourcePureDependencies) -> NadaDiscoverer:
    return NadaDiscoverer(dependencies)


__all__ = [
    "NadaCatalogPageLoader",
    "NadaDiscoverer",
    "build_discoverer",
    "nada_study_identity",
    "normalize_nada_domain",
    "split_nada_study_identity",
]
