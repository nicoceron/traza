"""Pure national Socrata inventory discovery and literal metadata normalization."""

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
from cpdi_source_socrata.contracts import (
    SOCRATA_SOURCE_DESCRIPTOR,
    SOCRATA_SOURCE_SYSTEM_ID,
)

type InventoryDocument = Mapping[str, Any]
type InventoryPageLoader = Callable[
    [str, int, int], InventoryDocument | Awaitable[InventoryDocument]
]
type InventoryScrollPageLoader = Callable[
    [str, str, int], InventoryDocument | Awaitable[InventoryDocument]
]

_FOUR_BY_FOUR_LENGTH = 9


def is_socrata_id(value: object) -> bool:
    """Return whether *value* is a lowercase/uppercase Socrata 4x4 identifier."""
    if not isinstance(value, str) or len(value) != _FOUR_BY_FOUR_LENGTH or value[4] != "-":
        return False
    return all(character.isascii() and character.isalnum() for character in value[:4] + value[5:])


def normalize_domain(seed: str) -> str:
    """Extract one lowercase DNS tenant from a discovery seed."""
    candidate = seed.strip()
    parsed = urlsplit(candidate if "://" in candidate else f"https://{candidate}")
    domain = (parsed.hostname or "").lower().rstrip(".")
    if not domain or "." not in domain or any(character.isspace() for character in domain):
        raise ContractViolation("Socrata seed must name a DNS tenant.", code="SOCRATA_BAD_SEED")
    if parsed.scheme.lower() != "https":
        raise ContractViolation("Socrata discovery requires HTTPS.", code="SOCRATA_HTTPS_REQUIRED")
    return domain


def external_identity(domain: str, socrata_id: str) -> str:
    """Build the frozen external identity: domain plus Socrata 4x4 ID."""
    if not is_socrata_id(socrata_id):
        raise ContractViolation("Invalid Socrata 4x4 identifier.", code="SOCRATA_BAD_ID")
    return f"{domain}:{socrata_id.lower()}"


def split_external_identity(value: str | None) -> tuple[str, str]:
    """Validate and split a frozen Socrata external identity."""
    if not value or ":" not in value:
        raise ContractViolation(
            "Socrata assets require domain plus 4x4 external identity.",
            code="SOCRATA_EXTERNAL_ID_REQUIRED",
        )
    domain, socrata_id = value.rsplit(":", 1)
    normalized = normalize_domain(domain)
    if not is_socrata_id(socrata_id):
        raise ContractViolation("Invalid Socrata 4x4 identifier.", code="SOCRATA_BAD_ID")
    return normalized, socrata_id.lower()


def classify_catalog_record(record: Mapping[str, Any]) -> str:
    """Classify one literal Global Catalog record without trusting its title."""
    resource = record.get("resource")
    resource = resource if isinstance(resource, Mapping) else {}
    raw_type = (
        str(resource.get("type") or resource.get("assetType") or record.get("assetType") or "")
        .strip()
        .lower()
    )
    parent_ids = resource.get("parent_fxf") or resource.get("parentViewId")
    has_parent = bool(parent_ids)
    if raw_type in {"filter", "chart", "visualization", "datalens"}:
        return "derived_view"
    if raw_type in {"map", "geospatial"}:
        return "map"
    if raw_type in {"story", "storypage", "story_page"}:
        return "story"
    if raw_type in {"file", "blob", "attachment"}:
        return "file"
    if raw_type in {"href", "link", "external", "external_link"}:
        return "external_link"
    if raw_type in {"dataset", "table", "tabular"}:
        return "derived_view" if has_parent else "native_dataset"
    return "unknown_asset"


def _parent_id(record: Mapping[str, Any]) -> str | None:
    resource = record.get("resource")
    resource = resource if isinstance(resource, Mapping) else {}
    raw = resource.get("parent_fxf") or resource.get("parentViewId")
    if isinstance(raw, list):
        raw = next((item for item in raw if is_socrata_id(item)), None)
    return str(raw).lower() if is_socrata_id(raw) else None


def _literal_json(record: Mapping[str, Any]) -> dict[str, Any]:
    # deepcopy prevents callers from mutating the record after its fingerprint is frozen.
    literal = deepcopy(dict(record))
    canonical_json_hash(literal)  # validates that NaN/unsupported values are not hidden.
    return literal


class SocrataDiscoverer:
    """Interpret catalog pages supplied by a P07-owned adapter.

    This class intentionally has no HTTP client. Production composition injects
    an async page loader backed by the managed ingestion client; tests inject
    recorded documents.
    """

    descriptor = SOCRATA_SOURCE_DESCRIPTOR

    def __init__(
        self,
        dependencies: SourcePureDependencies,
        page_loader: InventoryPageLoader | None = None,
        scroll_page_loader: InventoryScrollPageLoader | None = None,
        *,
        page_size: int = 1_000,
    ) -> None:
        if not 1 <= page_size <= 1_000:
            raise ValueError("Socrata catalog page_size must be between 1 and 1000")
        self._dependencies = dependencies
        self._page_loader = page_loader
        self._scroll_page_loader = scroll_page_loader
        self._page_size = page_size

    @staticmethod
    def _cursor_token(domain: str, offset: int, seed: str) -> str:
        return canonical_json_hash(
            {"connector": "socrata", "domain": domain, "offset": offset, "seed": seed}
        )

    def _read_cursor(self, request: DiscoveryRequest, domain: str) -> int:
        if request.cursor is None:
            return 0
        raw_offset = request.cursor.state.get("offset")
        cursor_domain = request.cursor.state.get("domain")
        if not isinstance(raw_offset, int) or raw_offset < 0 or cursor_domain != domain:
            raise ContractViolation("Invalid Socrata discovery cursor.", code="SOCRATA_BAD_CURSOR")
        expected = self._cursor_token(domain, raw_offset, request.seed)
        if request.cursor.token != expected:
            raise ContractViolation(
                "Socrata discovery cursor integrity failed.", code="SOCRATA_CURSOR_INTEGRITY"
            )
        return raw_offset

    @staticmethod
    def _scroll_cursor_token(domain: str, scroll_id: str, seed: str) -> str:
        return canonical_json_hash(
            {
                "connector": "socrata",
                "domain": domain,
                "pagination": "resource_id_deep_scroll",
                "scroll_id": scroll_id,
                "seed": seed,
            }
        )

    def _read_scroll_cursor(self, request: DiscoveryRequest, domain: str) -> str:
        if request.cursor is None:
            return "0"
        scroll_id = request.cursor.state.get("scroll_id")
        cursor_domain = request.cursor.state.get("domain")
        mode = request.cursor.state.get("pagination")
        if (
            not isinstance(scroll_id, str)
            or (scroll_id != "0" and not is_socrata_id(scroll_id))
            or cursor_domain != domain
            or mode != "resource_id_deep_scroll"
        ):
            raise ContractViolation("Invalid Socrata discovery cursor.", code="SOCRATA_BAD_CURSOR")
        expected = self._scroll_cursor_token(domain, scroll_id, request.seed)
        if request.cursor.token != expected:
            raise ContractViolation(
                "Socrata discovery cursor integrity failed.", code="SOCRATA_CURSOR_INTEGRITY"
            )
        return scroll_id

    async def _load_page(self, domain: str, offset: int, limit: int) -> InventoryDocument:
        if self._page_loader is None:
            raise ContractViolation(
                "A managed Socrata inventory provider must be injected by composition.",
                code="SOCRATA_INVENTORY_PROVIDER_REQUIRED",
            )
        result = self._page_loader(domain, offset, limit)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, Mapping):
            raise ContractViolation(
                "Socrata catalog provider returned a non-object document.",
                code="SOCRATA_CATALOG_SHAPE",
            )
        return result

    async def _load_scroll_page(self, domain: str, scroll_id: str, limit: int) -> InventoryDocument:
        if self._scroll_page_loader is None:
            raise ContractViolation(
                "A managed Socrata deep-scroll provider must be injected by composition.",
                code="SOCRATA_INVENTORY_PROVIDER_REQUIRED",
            )
        result = self._scroll_page_loader(domain, scroll_id, limit)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, Mapping):
            raise ContractViolation(
                "Socrata catalog provider returned a non-object document.",
                code="SOCRATA_CATALOG_SHAPE",
            )
        return result

    def _resource(self, domain: str, record: Mapping[str, Any]) -> DiscoveredResource:
        resource = record.get("resource")
        resource = resource if isinstance(resource, Mapping) else {}
        socrata_id = resource.get("id") or record.get("id")
        valid_id = str(socrata_id).lower() if is_socrata_id(socrata_id) else None
        permalink = record.get("permalink") or record.get("link")
        if not isinstance(permalink, str) or not permalink.startswith("https://"):
            if valid_id is None:
                raise ContractViolation(
                    "A Socrata catalog record has neither a 4x4 ID nor HTTPS URL.",
                    code="SOCRATA_RECORD_IDENTITY",
                )
            permalink = f"https://{domain}/d/{valid_id}"
        canonical_url = self._dependencies.canonicalize_url(permalink)
        literal = _literal_json(record)
        parent_id = _parent_id(record)
        title = resource.get("name") or record.get("name")
        return DiscoveredResource(
            source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
            external_id=(external_identity(domain, valid_id) if valid_id else None),
            canonical_url=canonical_url,
            resource_kind=classify_catalog_record(record),
            title=str(title) if title is not None else None,
            parent_external_id=(external_identity(domain, parent_id) if parent_id else None),
            relation_type="derived_from" if parent_id else None,
            source_metadata=literal,
            access_hint="PUBLIC",
            fingerprint=HashRef(hex_digest=canonical_json_hash(literal)),
        )

    async def discover(self, request: DiscoveryRequest):
        if request.source_system_id != SOCRATA_SOURCE_SYSTEM_ID:
            raise ContractViolation(
                "Discovery request source does not match Socrata.", code="SOCRATA_SOURCE_MISMATCH"
            )
        domain = normalize_domain(request.seed)
        if self._scroll_page_loader is not None:
            async for batch in self._discover_deep_scroll(request, domain):
                yield batch
            return
        offset = self._read_cursor(request, domain)
        emitted = 0
        seen: set[str] = set()
        while emitted < request.max_items:
            limit = min(self._page_size, request.max_items - emitted)
            document = await self._load_page(domain, offset, limit)
            raw_results = document.get("results")
            if not isinstance(raw_results, list):
                raise ContractViolation(
                    "Socrata catalog document is missing results[].",
                    code="SOCRATA_CATALOG_SHAPE",
                )
            if len(raw_results) > limit:
                raise ContractViolation(
                    "Socrata catalog provider exceeded the requested page limit.",
                    code="SOCRATA_CATALOG_LIMIT",
                )
            items: list[DiscoveredResource] = []
            for raw_record in raw_results:
                if not isinstance(raw_record, Mapping):
                    raise ContractViolation(
                        "Socrata catalog result is not an object.",
                        code="SOCRATA_CATALOG_SHAPE",
                    )
                item = self._resource(domain, raw_record)
                identity = item.external_id or str(item.canonical_url)
                if identity in seen:
                    raise ContractViolation(
                        "Socrata catalog repeated an asset in one traversal.",
                        code="SOCRATA_DISCOVERY_DUPLICATE",
                    )
                seen.add(identity)
                items.append(item)
            emitted += len(items)
            next_offset = offset + len(raw_results)
            terminal = len(raw_results) < limit
            capped = emitted >= request.max_items and not terminal
            next_cursor = None
            if not terminal:
                next_cursor = DiscoveryCursor(
                    token=self._cursor_token(domain, next_offset, request.seed),
                    state={"domain": domain, "offset": next_offset},
                )
            reported_total = document.get("resultSetSize")
            yield DiscoveryBatch(
                items=items,
                next_cursor=next_cursor,
                terminal=terminal,
                observations={
                    "domain": domain,
                    "offset": offset,
                    "requested_limit": limit,
                    "received": len(raw_results),
                    "reported_result_set_size": (
                        reported_total if isinstance(reported_total, int) else None
                    ),
                    "max_items_reached": capped,
                    "observed_at": self._dependencies.clock.now_utc().isoformat(),
                },
            )
            if terminal or capped:
                break
            offset = next_offset

    async def _discover_deep_scroll(self, request: DiscoveryRequest, domain: str):
        scroll_id = self._read_scroll_cursor(request, domain)
        emitted = 0
        seen: set[str] = set()
        previous_id = scroll_id if scroll_id != "0" else None
        while emitted < request.max_items:
            limit = min(self._page_size, request.max_items - emitted)
            document = await self._load_scroll_page(domain, scroll_id, limit)
            raw_results = document.get("results")
            if not isinstance(raw_results, list):
                raise ContractViolation(
                    "Socrata catalog document is missing results[].",
                    code="SOCRATA_CATALOG_SHAPE",
                )
            if len(raw_results) > limit:
                raise ContractViolation(
                    "Socrata catalog provider exceeded the requested page limit.",
                    code="SOCRATA_CATALOG_LIMIT",
                )
            items: list[DiscoveredResource] = []
            page_ids: list[str] = []
            for raw_record in raw_results:
                if not isinstance(raw_record, Mapping):
                    raise ContractViolation(
                        "Socrata catalog result is not an object.",
                        code="SOCRATA_CATALOG_SHAPE",
                    )
                item = self._resource(domain, raw_record)
                if item.external_id is None:
                    raise ContractViolation(
                        "Socrata deep-scroll inventory requires a 4x4 resource ID.",
                        code="SOCRATA_SCROLL_ID_REQUIRED",
                    )
                dataset_id = item.external_id.rsplit(":", 1)[-1]
                if dataset_id in seen or (previous_id is not None and dataset_id <= previous_id):
                    raise ContractViolation(
                        "Socrata deep-scroll traversal repeated or reordered an asset.",
                        code="SOCRATA_DISCOVERY_DUPLICATE",
                    )
                seen.add(dataset_id)
                previous_id = dataset_id
                page_ids.append(dataset_id)
                items.append(item)
            emitted += len(items)
            terminal = len(raw_results) < limit
            capped = emitted >= request.max_items and not terminal
            next_cursor = None
            next_scroll_id = page_ids[-1] if page_ids else scroll_id
            if not terminal:
                if not page_ids:
                    raise ContractViolation(
                        "Socrata deep-scroll traversal did not advance.",
                        code="SOCRATA_SCROLL_DID_NOT_ADVANCE",
                    )
                next_cursor = DiscoveryCursor(
                    token=self._scroll_cursor_token(domain, next_scroll_id, request.seed),
                    state={
                        "domain": domain,
                        "pagination": "resource_id_deep_scroll",
                        "scroll_id": next_scroll_id,
                    },
                )
            reported_total = document.get("resultSetSize")
            yield DiscoveryBatch(
                items=items,
                next_cursor=next_cursor,
                terminal=terminal,
                observations={
                    "domain": domain,
                    "pagination": "resource_id_deep_scroll",
                    "scroll_id": scroll_id,
                    "next_scroll_id": next_scroll_id,
                    "requested_limit": limit,
                    "received": len(raw_results),
                    "reported_result_set_size": (
                        reported_total if isinstance(reported_total, int) else None
                    ),
                    "max_items_reached": capped,
                    "observed_at": self._dependencies.clock.now_utc().isoformat(),
                },
            )
            if terminal or capped:
                break
            scroll_id = next_scroll_id


def build_discoverer(dependencies: SourcePureDependencies) -> SocrataDiscoverer:
    """Build the pure discoverer; composition injects its managed page loader."""
    return SocrataDiscoverer(dependencies)


__all__ = [
    "InventoryPageLoader",
    "InventoryScrollPageLoader",
    "SocrataDiscoverer",
    "build_discoverer",
    "classify_catalog_record",
    "external_identity",
    "is_socrata_id",
    "normalize_domain",
    "split_external_identity",
]
