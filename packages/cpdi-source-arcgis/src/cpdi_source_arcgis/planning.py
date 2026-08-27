"""Complete ArcGIS snapshot planning and pagination reconciliation."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise
from typing import Any
from urllib.parse import urlsplit

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    PlannedFetch,
    SnapshotPlan,
    SourceAsset,
    SourcePureDependencies,
    SourceRevisionSummary,
    canonical_json_hash,
)
from cpdi_source_arcgis.contracts import ARCGIS_HOST_POLICY_ID, ARCGIS_SOURCE_SYSTEM_ID
from cpdi_source_arcgis.metadata import advertised_ogc_endpoints, layer_profile
from cpdi_source_arcgis.models import (
    ArcGisAdaptiveDecision,
    ArcGisLayerProfile,
    ArcGisPage,
    ArcGisPaginationMode,
    ArcGisPaginationProof,
)


def _literal_metadata(asset: SourceAsset) -> Mapping[str, Any]:
    literal = asset.source_metadata.get("literal")
    return literal if isinstance(literal, Mapping) else asset.source_metadata


def _normalized_metadata(asset: SourceAsset) -> Mapping[str, Any]:
    normalized = asset.source_metadata.get("normalized")
    return normalized if isinstance(normalized, Mapping) else {}


def _identity_key(value: object) -> tuple[int, int | str]:
    text = str(value)
    try:
        return 0, int(text)
    except ValueError:
        return 1, text


class ArcGisPaginationStrategy:
    """Prefer object-ID chunking; allow offset only under explicit stable-order support."""

    def __init__(self, *, batch_size: int = 1_000, minimum_batch_size: int = 25) -> None:
        if not 1 <= minimum_batch_size <= batch_size <= 10_000:
            raise ValueError("ArcGIS batch sizes must satisfy 1 <= minimum <= batch <= 10000")
        self.batch_size = batch_size
        self.minimum_batch_size = minimum_batch_size

    @staticmethod
    def profile(
        metadata: Mapping[str, Any], *, service_url: str = "https://invalid.example"
    ) -> ArcGisLayerProfile:
        return layer_profile(metadata, service_url=service_url)

    @staticmethod
    def choose(profile: ArcGisLayerProfile) -> ArcGisPaginationMode:
        if profile.object_id_field:
            return "object_id_batches"
        if profile.supports_pagination and profile.supports_order_by:
            return "stable_offset"
        return "unsupported"

    def object_id_pages(
        self,
        profile: ArcGisLayerProfile,
        object_ids: Iterable[object],
    ) -> tuple[ArcGisPage, ...]:
        if not profile.object_id_field:
            raise ContractViolation(
                "Object-ID pagination requires an OID field.", code="ARCGIS_OID_REQUIRED"
            )
        identities = tuple(sorted({str(value) for value in object_ids}, key=_identity_key))
        size = min(self.batch_size, profile.max_record_count, 1_000)
        pages: list[ArcGisPage] = []
        for index in range(0, len(identities), size):
            batch = identities[index : index + size]
            query = [
                ("objectIds", ",".join(batch)),
                ("outFields", "*"),
                ("returnGeometry", "true"),
                (
                    "f",
                    "geojson"
                    if any(item.casefold() == "geojson" for item in profile.query_formats)
                    else "json",
                ),
            ]
            if profile.supports_order_by:
                query.append(("orderByFields", f"{profile.object_id_field} ASC"))
            pages.append(
                ArcGisPage(
                    part_id=f"features-oid-{len(pages) + 1:06d}",
                    mode="object_id_batches",
                    query=tuple(query),
                    expected_object_ids=batch,
                    offset=None,
                    limit=len(batch),
                )
            )
        return tuple(pages)

    def offset_pages(
        self, profile: ArcGisLayerProfile, *, expected_count: int
    ) -> tuple[ArcGisPage, ...]:
        if expected_count < 0:
            raise ValueError("expected_count cannot be negative")
        if not profile.supports_pagination or not profile.supports_order_by:
            raise ContractViolation(
                "Offset pagination requires explicit pagination and ordering support.",
                code="ARCGIS_UNSAFE_OFFSET",
            )
        if not profile.fields:
            raise ContractViolation(
                "Offset pagination requires at least one declared order field.",
                code="ARCGIS_ORDER_FIELD_REQUIRED",
            )
        order_field = profile.object_id_field or profile.fields[0].name
        size = min(self.batch_size, profile.max_record_count)
        page_count = math.ceil(expected_count / size)
        pages: list[ArcGisPage] = []
        for index in range(page_count):
            offset = index * size
            limit = min(size, expected_count - offset)
            pages.append(
                ArcGisPage(
                    part_id=f"features-offset-{index + 1:06d}",
                    mode="stable_offset",
                    query=(
                        ("where", "1=1"),
                        ("outFields", "*"),
                        ("returnGeometry", "true"),
                        ("orderByFields", f"{order_field} ASC"),
                        ("resultOffset", str(offset)),
                        ("resultRecordCount", str(limit)),
                        (
                            "f",
                            "geojson"
                            if any(item.casefold() == "geojson" for item in profile.query_formats)
                            else "json",
                        ),
                    ),
                    expected_object_ids=(),
                    offset=offset,
                    limit=limit,
                )
            )
        return tuple(pages)

    def adaptive_reduction(
        self,
        current_batch_size: int,
        *,
        status_code: int | None = None,
        exceeded_transfer_limit: bool = False,
        source_error_code: int | None = None,
    ) -> ArcGisAdaptiveDecision:
        if current_batch_size < 1:
            raise ValueError("current_batch_size must be positive")
        retryable_statuses = {408, 413, 414, 429, 500, 502, 503, 504}
        source_limit_errors = {400, 500, 1000, 1003}
        should_reduce = (
            exceeded_transfer_limit
            or status_code in retryable_statuses
            or source_error_code in source_limit_errors
        )
        if not should_reduce:
            return ArcGisAdaptiveDecision(
                retry=False,
                previous_batch_size=current_batch_size,
                next_batch_size=current_batch_size,
                warning_code=None,
            )
        reduced = max(self.minimum_batch_size, current_batch_size // 2)
        retry = reduced < current_batch_size or current_batch_size == self.minimum_batch_size
        return ArcGisAdaptiveDecision(
            retry=retry,
            previous_batch_size=current_batch_size,
            next_batch_size=reduced,
            warning_code="ARCGIS_BATCH_REDUCED",
        )

    def reconcile(
        self,
        pages: Sequence[Sequence[object]],
        *,
        mode: ArcGisPaginationMode,
        expected_count: int | None = None,
        expected_object_ids: Iterable[object] | None = None,
        exceeded_transfer_limits: Sequence[bool] = (),
    ) -> ArcGisPaginationProof:
        flattened = [str(value) for page in pages for value in page]
        counts = Counter(flattened)
        duplicates = tuple(
            sorted((value for value, count in counts.items() if count > 1), key=_identity_key)
        )
        expected = tuple(
            sorted({str(value) for value in expected_object_ids or ()}, key=_identity_key)
        )
        missing = tuple(sorted(set(expected) - set(flattened), key=_identity_key))
        unexpected = (
            tuple(sorted(set(flattened) - set(expected), key=_identity_key)) if expected else ()
        )
        boundaries: list[tuple[str, str]] = []
        for page in pages:
            for before, after in pairwise(str(value) for value in page):
                if _identity_key(before) >= _identity_key(after):
                    boundaries.append((before, after))
        for before_page, after_page in pairwise(pages):
            if before_page and after_page:
                before = str(before_page[-1])
                after = str(after_page[0])
                if _identity_key(before) >= _identity_key(after):
                    boundaries.append((before, after))
        warnings: list[str] = []
        if duplicates:
            warnings.append("ARCGIS_DUPLICATE_OBJECT_ID")
        if missing:
            warnings.append("ARCGIS_MISSING_OBJECT_ID")
        if unexpected:
            warnings.append("ARCGIS_UNEXPECTED_OBJECT_ID")
        if boundaries:
            warnings.append("ARCGIS_UNSTABLE_PAGE_ORDER")
        if expected_count is not None and len(flattened) != expected_count:
            warnings.append("ARCGIS_COUNT_MISMATCH")
        if any(exceeded_transfer_limits):
            warnings.append("ARCGIS_TRANSFER_LIMIT_EXCEEDED")
        return ArcGisPaginationProof(
            valid=not warnings,
            mode=mode,
            expected_count=expected_count,
            observed_count=len(flattened),
            unique_observed_count=len(counts),
            duplicate_object_ids=duplicates,
            missing_object_ids=missing,
            unexpected_object_ids=unexpected,
            non_monotonic_boundaries=tuple(boundaries),
            warning_codes=tuple(warnings),
        )


class ArcGisSnapshotPlanner:
    """Plan metadata/count/OID evidence and deterministic feature payload parts."""

    def __init__(
        self,
        dependencies: SourcePureDependencies,
        pagination: ArcGisPaginationStrategy | None = None,
        *,
        max_response_bytes: int = 536_870_912,
    ) -> None:
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        self._dependencies = dependencies
        self.pagination = pagination or ArcGisPaginationStrategy()
        self.max_response_bytes = max_response_bytes

    @staticmethod
    def _request(
        asset: SourceAsset,
        *,
        url: str,
        query: Sequence[tuple[str, str]],
        accept: str,
        suffix: str,
        max_response_bytes: int,
    ) -> FetchRequest:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname != "geoportal.dane.gov.co":
            raise ContractViolation(
                "ArcGIS fetch escaped the approved host.", code="ARCGIS_HOST_ESCAPE"
            )
        return FetchRequest(
            source_system_id=asset.source_system_id,
            asset_id=asset.asset_id,
            url=url,
            query=list(query),
            headers={"Accept": accept},
            host_policy_id=ARCGIS_HOST_POLICY_ID,
            expected_content_types=[accept],
            max_response_bytes=max_response_bytes,
            idempotency_key=f"arcgis:{asset.asset_id}:{suffix}",
        )

    def _feature_parts(
        self,
        asset: SourceAsset,
        pages: Sequence[ArcGisPage],
    ) -> list[PlannedFetch]:
        query_url = f"{str(asset.canonical_url).rstrip('/')}/query"
        parts = []
        for page in pages:
            output_format = dict(page.query).get("f")
            media_type = (
                "application/geo+json" if output_format == "geojson" else "application/json"
            )
            page_hash = canonical_json_hash(page.query)[:16]
            parts.append(
                PlannedFetch(
                    part_id=page.part_id,
                    role="geometry" if asset.resource_kind == "arcgis_feature_layer" else "data",
                    request=self._request(
                        asset,
                        url=query_url,
                        query=page.query,
                        accept=media_type,
                        suffix=f"features:{page_hash}",
                        max_response_bytes=self.max_response_bytes,
                    ),
                    parser_hint="geojson-arcgis",
                    expected_record_count=page.limit,
                    required=True,
                )
            )
        return parts

    def plan_feature_pages(
        self,
        asset: SourceAsset,
        *,
        object_ids: Iterable[object] | None = None,
        expected_count: int | None = None,
    ) -> list[PlannedFetch]:
        """Second-phase fanout after count/OID evidence has been preserved."""
        literal = _literal_metadata(asset)
        profile = self.pagination.profile(
            literal, service_url=str(asset.canonical_url).rsplit("/", 1)[0]
        )
        if object_ids is not None:
            return self._feature_parts(asset, self.pagination.object_id_pages(profile, object_ids))
        if expected_count is not None:
            return self._feature_parts(
                asset, self.pagination.offset_pages(profile, expected_count=expected_count)
            )
        raise ContractViolation(
            "Feature fanout requires preserved object IDs or a proven count.",
            code="ARCGIS_FANOUT_EVIDENCE_REQUIRED",
        )

    def plan_snapshot(
        self,
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
    ) -> SnapshotPlan:
        del previous
        if asset.source_system_id != ARCGIS_SOURCE_SYSTEM_ID:
            raise ContractViolation("Snapshot asset is not ArcGIS.", code="ARCGIS_SOURCE_MISMATCH")
        base_url = str(asset.canonical_url).rstrip("/")
        metadata_part = PlannedFetch(
            part_id="metadata",
            role="metadata",
            request=self._request(
                asset,
                url=base_url,
                query=(("f", "pjson"),),
                accept="application/json",
                suffix="metadata",
                max_response_bytes=min(self.max_response_bytes, 33_554_432),
            ),
            parser_hint="json",
            required=True,
        )
        if asset.resource_kind in {"arcgis_folder", "arcgis_service"}:
            parts = [metadata_part]
            literal = _literal_metadata(asset)
            if asset.resource_kind == "arcgis_service":
                for kind, url in advertised_ogc_endpoints(base_url, literal):
                    parts.append(
                        PlannedFetch(
                            part_id=f"ogc-{kind.casefold()}-capabilities",
                            role="metadata",
                            request=self._request(
                                asset,
                                url=url.split("?", 1)[0],
                                query=(("service", kind), ("request", "GetCapabilities")),
                                accept="application/xml",
                                suffix=f"ogc:{kind.casefold()}",
                                max_response_bytes=min(self.max_response_bytes, 67_108_864),
                            ),
                            parser_hint=None,
                            required=False,
                        )
                    )
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="metadata_only",
                parts=parts,
                access_class="PUBLIC",
            )
        if asset.resource_kind not in {"arcgis_feature_layer", "arcgis_table"}:
            raise ContractViolation(
                "ArcGIS resource kind is unsupported.", code="ARCGIS_KIND_UNSUPPORTED"
            )
        literal = _literal_metadata(asset)
        normalized = _normalized_metadata(asset)
        profile = self.pagination.profile(literal, service_url=base_url.rsplit("/", 1)[0])
        query_url = f"{base_url}/query"
        parts = [
            metadata_part,
            PlannedFetch(
                part_id="count",
                role="metadata",
                request=self._request(
                    asset,
                    url=query_url,
                    query=(("where", "1=1"), ("returnCountOnly", "true"), ("f", "json")),
                    accept="application/json",
                    suffix="count",
                    max_response_bytes=16_777_216,
                ),
                parser_hint="json",
                required=True,
            ),
            PlannedFetch(
                part_id="object-ids",
                role="metadata",
                request=self._request(
                    asset,
                    url=query_url,
                    query=(("where", "1=1"), ("returnIdsOnly", "true"), ("f", "json")),
                    accept="application/json",
                    suffix="object-ids",
                    max_response_bytes=67_108_864,
                ),
                parser_hint="json",
                required=bool(profile.object_id_field),
            ),
        ]
        warnings = list(profile.crs_warning_codes)
        known_ids = normalized.get("object_ids") or literal.get("objectIds")
        known_count = normalized.get("record_count") or literal.get("recordCount")
        if isinstance(known_ids, list):
            parts.extend(self.plan_feature_pages(asset, object_ids=known_ids))
        elif (
            isinstance(known_count, int)
            and known_count >= 0
            and self.pagination.choose(profile) == "stable_offset"
        ):
            parts.extend(self.plan_feature_pages(asset, expected_count=known_count))
        else:
            warnings.append("ARCGIS_TWO_PHASE_FANOUT_REQUIRED")
        if self.pagination.choose(profile) == "unsupported":
            warnings.append("ARCGIS_COMPLETE_PAGINATION_UNSUPPORTED")
        return SnapshotPlan(
            asset_id=asset.asset_id,
            mode="full_snapshot",
            parts=parts,
            checkpoint_candidate=None,
            replacement_suspected=False,
            access_class="PUBLIC",
            warnings=list(dict.fromkeys(warnings)),
        )


def build_snapshot_planner(dependencies: SourcePureDependencies) -> ArcGisSnapshotPlanner:
    return ArcGisSnapshotPlanner(dependencies)


__all__ = [
    "ArcGisPaginationStrategy",
    "ArcGisSnapshotPlanner",
    "build_snapshot_planner",
]
