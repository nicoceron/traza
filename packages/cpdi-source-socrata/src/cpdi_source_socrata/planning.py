"""Deterministic SODA 3/SODA 2 snapshot and pagination planning."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any, Literal

from cpdi_contracts import (
    CheckpointCandidate,
    ContractViolation,
    FetchRequest,
    HashRef,
    PlannedFetch,
    SnapshotPlan,
    SourceAsset,
    SourcePureDependencies,
    SourceRevisionSummary,
    canonical_json_hash,
)
from cpdi_source_socrata.contracts import (
    SOCRATA_HOST_POLICY_ID,
    SOCRATA_SOURCE_SYSTEM_ID,
)
from cpdi_source_socrata.discovery import split_external_identity
from cpdi_source_socrata.models import (
    SocrataCapabilities,
    SocrataExtractionPolicy,
    SocrataFilter,
    SocrataPage,
    SocrataPaginationProof,
    SocrataPartitionWindow,
    policy_from_metadata,
)

_TABULAR_KINDS = frozenset({"native_dataset", "derived_view"})
_SYSTEM_ORDER = ":id ASC"
_SYSTEM_AND_DATA_WILDCARD = ":*, *"
_SAFE_WHERE_PART = re.compile(r"^:?[A-Za-z_][A-Za-z0-9_]*\s*(?:=|!=|<=|>=|<|>)\s*'(?:''|[^'])*'$")


def _metadata_resource(asset: SourceAsset) -> Mapping[str, Any]:
    resource = asset.source_metadata.get("resource")
    if isinstance(resource, Mapping):
        return resource
    return asset.source_metadata


def _bool_metadata(metadata: Mapping[str, Any], key: str, default: bool) -> bool:
    value = metadata.get(key, default)
    return value if isinstance(value, bool) else default


def _row_count(metadata: Mapping[str, Any]) -> int | None:
    for key in ("row_count", "rows", "rows_count", "viewRows"):
        value = metadata.get(key)
        if isinstance(value, int) and value >= 0:
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    return None


def _source_epoch(metadata: Mapping[str, Any]) -> int | None:
    for key in ("rowsUpdatedAt", "rows_updated_at", "data_updated_at_epoch"):
        value = metadata.get(key)
        if isinstance(value, int) and value >= 0:
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    return None


def _schema_fingerprint(metadata: Mapping[str, Any]) -> HashRef | None:
    columns = metadata.get("columns")
    if not isinstance(columns, list):
        names = metadata.get("columns_field_name")
        datatypes = metadata.get("columns_datatype")
        if isinstance(names, list):
            columns = [
                {
                    "fieldName": name,
                    "dataTypeName": (
                        datatypes[index]
                        if isinstance(datatypes, list) and index < len(datatypes)
                        else None
                    ),
                }
                for index, name in enumerate(names)
            ]
        else:
            return None
    stable = []
    for column in columns:
        if not isinstance(column, Mapping):
            continue
        stable.append(
            {
                "dataTypeName": column.get("dataTypeName"),
                "fieldName": column.get("fieldName"),
                "id": column.get("id"),
                "position": column.get("position"),
            }
        )
    return HashRef(hex_digest=canonical_json_hash(stable))


def _checkpoint_mapping(previous: SourceRevisionSummary | None) -> Mapping[str, Any]:
    checkpoint = previous.checkpoint if previous is not None else None
    return checkpoint if isinstance(checkpoint, Mapping) else {}


def _to_utc_iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat().replace("+00:00", "Z")


def _safe_legacy_where(where: str) -> str:
    """Keep the legacy argument bounded while steering callers to typed filters."""
    if (
        not isinstance(where, str)
        or not where
        or any(marker in where for marker in (";", "--", "/*", "*/"))
        or re.search(r"\bor\b", where, re.IGNORECASE)
    ):
        raise ContractViolation(
            "Raw Socrata filters are not allowed.", code="SOCRATA_FILTER_INJECTION_BLOCKED"
        )
    parts = where.split(" AND ")
    if not all(_SAFE_WHERE_PART.fullmatch(part) for part in parts):
        raise ContractViolation(
            "Raw Socrata filters are not allowed.", code="SOCRATA_FILTER_INJECTION_BLOCKED"
        )
    return where


def _where_clause(filters: Sequence[SocrataFilter], where: str | None = None) -> str | None:
    if filters and where is not None:
        raise ContractViolation(
            "Typed filters and raw filters cannot be combined.", code="SOCRATA_FILTER_INVALID"
        )
    if filters:
        return " AND ".join(item.to_soql() for item in filters)
    return _safe_legacy_where(where) if where is not None else None


def _select_clause(columns: Sequence[str] | None) -> tuple[str, ...] | None:
    if columns is None:
        return None
    policy = SocrataExtractionPolicy.from_mapping(
        {"columns": list(columns), "disable_full_export": True}
    )
    return policy.effective_columns


def _select_expression(columns: Sequence[str] | None) -> str:
    """Select hidden row identities even when the source projection is otherwise unrestricted."""
    selected = _select_clause(columns)
    return _SYSTEM_AND_DATA_WILDCARD if selected is None else ", ".join(selected)


class SocrataPaginationStrategy:
    """Build stable page requests and verify observed system-row identities."""

    def __init__(self, *, page_size: int = 50_000, max_pages: int = 20_000) -> None:
        if not 1 <= page_size <= 50_000:
            raise ValueError("Socrata page_size must be between 1 and 50000")
        if not 1 <= max_pages <= 100_000:
            raise ValueError("Socrata max_pages must be between 1 and 100000")
        self.page_size = page_size
        self.max_pages = max_pages

    def plan_pages(
        self,
        *,
        domain: str,
        socrata_id: str,
        row_count: int,
        api_version: Literal["soda3", "soda2"],
        where: str | None = None,
        filters: Sequence[SocrataFilter] = (),
        select_columns: Sequence[str] | None = None,
    ) -> tuple[SocrataPage, ...]:
        """Plan every page from an observed count using ``:id`` total ordering."""
        if row_count < 0:
            raise ValueError("row_count cannot be negative")
        page_count = math.ceil(row_count / self.page_size)
        if page_count > self.max_pages:
            raise ContractViolation(
                "Socrata page plan exceeds the configured cap.",
                code="SOCRATA_PAGE_PLAN_LIMIT",
            )
        pages: list[SocrataPage] = []
        selected = _select_clause(select_columns)
        select_expression = _SYSTEM_AND_DATA_WILDCARD if selected is None else ", ".join(selected)
        base_select = "SELECT " + select_expression
        rendered_where = _where_clause(filters, where)
        if rendered_where:
            base_select += f" WHERE {rendered_where}"
        query_text = f"{base_select} ORDER BY {_SYSTEM_ORDER}"
        for index in range(page_count):
            offset = index * self.page_size
            if api_version == "soda3":
                url = f"https://{domain}/api/v3/views/{socrata_id}/query.json"
                query = (
                    ("query", query_text),
                    ("pageNumber", str(index + 1)),
                    ("pageSize", str(self.page_size)),
                    ("includeSystem", "true"),
                    ("includeSynthetic", "true"),
                    ("orderingSpecifier", "total"),
                )
            else:
                url = f"https://{domain}/resource/{socrata_id}.json"
                query_items = [
                    ("$select", select_expression),
                    ("$order", _SYSTEM_ORDER),
                    ("$limit", str(self.page_size)),
                    ("$offset", str(offset)),
                ]
                if rendered_where:
                    query_items.append(("$where", rendered_where))
                query = tuple(query_items)
            pages.append(
                SocrataPage(
                    page_number=index + 1,
                    offset=offset,
                    limit=self.page_size,
                    api_version=api_version,
                    url=url,
                    query=tuple(query),
                    ordering=_SYSTEM_ORDER,
                    identity_field=":id",
                )
            )
        return tuple(pages)

    def reconciliation_query(
        self,
        *,
        domain: str,
        socrata_id: str,
        api_version: Literal["soda3", "soda2"],
        where: str | None = None,
        filters: Sequence[SocrataFilter] = (),
    ) -> tuple[str, tuple[tuple[str, str], ...]]:
        """Return a bounded count request paired with every page plan."""
        rendered_where = _where_clause(filters, where)
        count = "SELECT count(*) AS count"
        if rendered_where:
            count += f" WHERE {rendered_where}"
        if api_version == "soda3":
            return (
                f"https://{domain}/api/v3/views/{socrata_id}/query.json",
                (("query", count), ("includeSystem", "false")),
            )
        query_items = [("$select", "count(*) AS count")]
        if rendered_where:
            query_items.append(("$where", rendered_where))
        return f"https://{domain}/resource/{socrata_id}.json", tuple(query_items)

    def verify_identities(
        self,
        pages: Sequence[Sequence[str]],
        *,
        expected_count: int | None = None,
        expected_identities: Iterable[str] | None = None,
    ) -> SocrataPaginationProof:
        """Detect duplicates, ordering drift, count gaps, and explicit ID gaps."""
        flattened = [str(identity) for page in pages for identity in page]
        counts = Counter(flattened)
        duplicates = tuple(sorted(identity for identity, count in counts.items() if count > 1))
        boundaries: list[tuple[str, str]] = []
        for page in pages:
            for before, after in pairwise(page):
                if str(before) >= str(after):
                    boundaries.append((str(before), str(after)))
        for before_page, after_page in pairwise(pages):
            if before_page and after_page and str(before_page[-1]) >= str(after_page[0]):
                boundaries.append((str(before_page[-1]), str(after_page[0])))
        expected = tuple(str(identity) for identity in expected_identities or ())
        missing = tuple(sorted(set(expected) - set(flattened)))
        unexpected = tuple(sorted(set(flattened) - set(expected))) if expected else ()
        warnings: list[str] = []
        if duplicates:
            warnings.append("SOCRATA_DUPLICATE_ROW_IDENTITY")
        if boundaries:
            warnings.append("SOCRATA_NON_MONOTONIC_PAGE_ORDER")
        if expected_count is not None and len(flattened) != expected_count:
            warnings.append("SOCRATA_COUNT_MISMATCH")
        if missing:
            warnings.append("SOCRATA_MISSING_EXPECTED_IDENTITY")
        if unexpected:
            warnings.append("SOCRATA_UNEXPECTED_IDENTITY")
        return SocrataPaginationProof(
            valid=not warnings,
            observed_count=len(flattened),
            expected_count=expected_count,
            first_identity=flattened[0] if flattened else None,
            last_identity=flattened[-1] if flattened else None,
            duplicate_identities=duplicates,
            non_monotonic_boundaries=tuple(boundaries),
            missing_expected_identities=missing,
            unexpected_identities=unexpected,
            warning_codes=tuple(warnings),
        )


class SocrataSnapshotPlanner:
    """Create bounded metadata, count, export, and deterministic page fetch plans."""

    def __init__(
        self,
        dependencies: SourcePureDependencies,
        pagination: SocrataPaginationStrategy | None = None,
        *,
        max_response_bytes: int = 268_435_456,
        overlap_seconds: int = 3_600,
    ) -> None:
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        if overlap_seconds < 0:
            raise ValueError("overlap_seconds cannot be negative")
        self._dependencies = dependencies
        self.pagination = pagination or SocrataPaginationStrategy()
        self.max_response_bytes = max_response_bytes
        self.overlap_seconds = overlap_seconds

    @staticmethod
    def _capabilities(metadata: Mapping[str, Any]) -> SocrataCapabilities:
        return SocrataCapabilities(
            soda3_query=_bool_metadata(metadata, "soda3_query", True),
            soda3_export=_bool_metadata(metadata, "soda3_export", True),
            soda2=_bool_metadata(metadata, "soda2", True),
            app_token_required=_bool_metadata(metadata, "soda3_app_token_required", True),
        )

    @staticmethod
    def _request(
        asset: SourceAsset,
        *,
        url: str,
        query: Sequence[tuple[str, str]] = (),
        accept: str,
        suffix: str,
        max_response_bytes: int,
    ) -> FetchRequest:
        return FetchRequest(
            source_system_id=asset.source_system_id,
            asset_id=asset.asset_id,
            url=url,
            query=list(query),
            headers={"Accept": accept},
            host_policy_id=SOCRATA_HOST_POLICY_ID,
            expected_content_types=[accept],
            max_response_bytes=max_response_bytes,
            idempotency_key=f"socrata:{asset.asset_id}:{suffix}",
        )

    @staticmethod
    def _replacement_suspected(
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
        metadata: Mapping[str, Any],
        schema_hash: HashRef | None,
    ) -> bool:
        if previous is None:
            return False
        if metadata.get("replacement_detected") is True:
            return True
        checkpoint = _checkpoint_mapping(previous)
        marker = metadata.get("replacement_marker") or metadata.get("publicationGroup")
        previous_marker = checkpoint.get("replacement_marker")
        if marker is not None and previous_marker is not None and marker != previous_marker:
            return True
        current_epoch = _source_epoch(metadata)
        previous_epoch = checkpoint.get("rows_updated_at")
        rolled_back = (
            isinstance(current_epoch, int)
            and isinstance(previous_epoch, int)
            and current_epoch < previous_epoch
        )
        schema_replaced = (
            schema_hash is not None
            and previous.schema_hash is not None
            and schema_hash != previous.schema_hash
        )
        previous_external = checkpoint.get("external_id")
        identity_changed = previous_external is not None and previous_external != asset.external_id
        return (
            identity_changed or rolled_back or (schema_replaced and bool(marker != previous_marker))
        )

    def _metadata_part(self, asset: SourceAsset, domain: str, socrata_id: str) -> PlannedFetch:
        request = self._request(
            asset,
            url=f"https://{domain}/api/views/{socrata_id}",
            accept="application/json",
            suffix="metadata",
            max_response_bytes=min(self.max_response_bytes, 33_554_432),
        )
        return PlannedFetch(
            part_id="metadata",
            role="metadata",
            request=request,
            parser_hint="json",
            required=True,
        )

    def _count_part(
        self,
        asset: SourceAsset,
        domain: str,
        socrata_id: str,
        api_version: Literal["soda3", "soda2"],
        where: str | None = None,
        *,
        filters: Sequence[SocrataFilter] = (),
        part_id: str = "reconciliation-count",
        suffix: str = "count",
    ) -> PlannedFetch:
        url, query = self.pagination.reconciliation_query(
            domain=domain,
            socrata_id=socrata_id,
            api_version=api_version,
            where=where,
            filters=filters,
        )
        return PlannedFetch(
            part_id=part_id,
            role="metadata",
            request=self._request(
                asset,
                url=url,
                query=query,
                accept="application/json",
                suffix=suffix,
                max_response_bytes=1_048_576,
            ),
            parser_hint="json",
            required=True,
        )

    def _file_or_metadata_plan(
        self,
        asset: SourceAsset,
        domain: str,
        socrata_id: str,
        metadata: Mapping[str, Any],
    ) -> SnapshotPlan:
        parts = [self._metadata_part(asset, domain, socrata_id)]
        download_url = metadata.get("download_link") or metadata.get("download_url")
        if asset.resource_kind == "file" and isinstance(download_url, str):
            canonical_download = self._dependencies.canonicalize_url(download_url)
            parts.append(
                PlannedFetch(
                    part_id="file",
                    role="data",
                    request=self._request(
                        asset,
                        url=canonical_download,
                        accept="application/octet-stream",
                        suffix="file",
                        max_response_bytes=self.max_response_bytes,
                    ),
                    parser_hint=None,
                    required=True,
                )
            )
        mode = "full_snapshot" if len(parts) > 1 else "metadata_only"
        warnings = (
            []
            if len(parts) > 1 or asset.resource_kind != "file"
            else ["SOCRATA_FILE_DISTRIBUTION_MISSING"]
        )
        return SnapshotPlan(
            asset_id=asset.asset_id,
            mode=mode,
            parts=parts,
            access_class=asset.access_class,
            warnings=warnings,
        )

    def plan_snapshot(
        self,
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
    ) -> SnapshotPlan:
        if asset.source_system_id != SOCRATA_SOURCE_SYSTEM_ID:
            raise ContractViolation(
                "Snapshot asset source does not match Socrata.", code="SOCRATA_SOURCE_MISMATCH"
            )
        domain, socrata_id = split_external_identity(asset.external_id)
        metadata = _metadata_resource(asset)
        if asset.resource_kind not in _TABULAR_KINDS:
            return self._file_or_metadata_plan(asset, domain, socrata_id, metadata)

        capabilities = self._capabilities(metadata)
        # Extraction policy is governance input injected at the trusted
        # top-level orchestration boundary.  Nested source ``resource``
        # metadata remains evidence only and must never override it.
        policy = policy_from_metadata(asset.source_metadata)
        if not capabilities.soda3_query and not capabilities.soda2:
            return SnapshotPlan(
                asset_id=asset.asset_id,
                mode="metadata_only",
                parts=[self._metadata_part(asset, domain, socrata_id)],
                access_class=asset.access_class,
                warnings=["SOCRATA_DATA_API_UNAVAILABLE"],
            )
        api_version: Literal["soda3", "soda2"] = "soda3" if capabilities.soda3_query else "soda2"
        schema_hash = _schema_fingerprint(metadata)
        replacement = self._replacement_suspected(asset, previous, metadata, schema_hash)
        current_epoch = _source_epoch(metadata)
        incremental_filters: tuple[SocrataFilter, ...] = ()
        mode: Literal["full_snapshot", "incremental"] = "full_snapshot"
        previous_epoch = None
        if previous is not None and not replacement:
            checkpoint = _checkpoint_mapping(previous)
            candidate = checkpoint.get("rows_updated_at")
            if isinstance(candidate, int):
                previous_epoch = candidate
            elif previous.source_updated_at is not None:
                previous_epoch = int(previous.source_updated_at.timestamp())
            if previous_epoch is not None:
                overlap_epoch = max(0, previous_epoch - self.overlap_seconds)
                incremental_filters = (
                    SocrataFilter(":updated_at", ">=", (_to_utc_iso(overlap_epoch),)),
                )
                mode = "incremental"

        parts: list[PlannedFetch] = [self._metadata_part(asset, domain, socrata_id)]
        count = _row_count(metadata)
        warnings: list[str] = []

        if policy is None:
            policy_filters: tuple[SocrataFilter, ...] = ()
            partitions: tuple[SocrataPartitionWindow, ...] = ()
            selected_columns = None
        else:
            policy_filters = policy.filters
            partitions = policy.partition_windows
            selected_columns = policy.effective_columns if policy.projection_active else None

        if (
            mode == "full_snapshot"
            and policy is not None
            and policy.disable_full_export
            and (policy.projection_active or policy.partitioning_active)
        ):
            warnings.append("SOCRATA_FULL_EXPORT_DISABLED_BY_POLICY")

        if not partitions:
            combined_filters = (*policy_filters, *incremental_filters)
            parts.append(
                self._count_part(
                    asset,
                    domain,
                    socrata_id,
                    api_version,
                    filters=combined_filters,
                )
            )

        export_allowed = policy is None or (
            not policy.projection_active
            and not policy.partitioning_active
            and not policy.disable_full_export
        )
        if (
            mode == "full_snapshot"
            and api_version == "soda3"
            and capabilities.soda3_export
            and export_allowed
            and not partitions
        ):
            combined_filters = (*policy_filters, *incremental_filters)
            rendered_where = _where_clause(combined_filters)
            export_select = "SELECT " + _select_expression(selected_columns)
            export_query = f"{export_select} ORDER BY {_SYSTEM_ORDER}"
            if rendered_where:
                export_query = f"{export_select} WHERE {rendered_where} ORDER BY {_SYSTEM_ORDER}"
            parts.append(
                PlannedFetch(
                    part_id="data-export",
                    role="data",
                    request=self._request(
                        asset,
                        url=f"https://{domain}/api/v3/views/{socrata_id}/export.csv",
                        query=(("query", export_query), ("orderingSpecifier", "total")),
                        accept="text/csv",
                        suffix="export",
                        max_response_bytes=self.max_response_bytes,
                    ),
                    parser_hint="csv",
                    expected_record_count=count,
                    required=True,
                )
            )
        elif not partitions:
            if count is None:
                raise ContractViolation(
                    "A bounded Socrata page plan requires an observed row count.",
                    code="SOCRATA_ROW_COUNT_REQUIRED",
                )
            pages = self.pagination.plan_pages(
                domain=domain,
                socrata_id=socrata_id,
                row_count=count,
                api_version=api_version,
                filters=(*policy_filters, *incremental_filters),
                select_columns=selected_columns,
            )
            for page in pages:
                parts.append(
                    PlannedFetch(
                        part_id=f"data-page-{page.page_number:06d}",
                        role="data",
                        request=self._request(
                            asset,
                            url=page.url,
                            query=page.query,
                            accept="application/json",
                            suffix=f"page-{page.page_number:06d}",
                            max_response_bytes=self.max_response_bytes,
                        ),
                        parser_hint="json",
                        expected_record_count=min(page.limit, max(0, count - page.offset)),
                        required=True,
                    )
                )
        else:
            for partition_number, window in enumerate(partitions, start=1):
                partition_filters = (
                    (
                        *policy_filters,
                        *incremental_filters,
                        SocrataFilter(policy.partition_column, ">=", (window.start,)),
                        SocrataFilter(policy.partition_column, "<", (window.end,)),
                    )
                    if policy is not None and policy.partition_column is not None
                    else ()
                )
                parts.append(
                    self._count_part(
                        asset,
                        domain,
                        socrata_id,
                        api_version,
                        filters=partition_filters,
                        part_id=f"reconciliation-count-p{partition_number:06d}",
                        suffix=f"count-p{partition_number:06d}",
                    )
                )
                pages = self.pagination.plan_pages(
                    domain=domain,
                    socrata_id=socrata_id,
                    row_count=window.row_count,
                    api_version=api_version,
                    filters=partition_filters,
                    select_columns=selected_columns,
                )
                for page in pages:
                    parts.append(
                        PlannedFetch(
                            part_id=f"data-page-p{partition_number:06d}-{page.page_number:06d}",
                            role="data",
                            request=self._request(
                                asset,
                                url=page.url,
                                query=page.query,
                                accept="application/json",
                                suffix=f"partition-{partition_number:06d}-page-{page.page_number:06d}",
                                max_response_bytes=self.max_response_bytes,
                            ),
                            parser_hint="json",
                            expected_record_count=min(
                                page.limit, max(0, window.row_count - page.offset)
                            ),
                            required=True,
                        )
                    )

        overlap_value = None
        if previous_epoch is not None:
            overlap_value = max(0, previous_epoch - self.overlap_seconds)
        checkpoint = CheckpointCandidate(
            kind="socrata.updated_at",
            value={
                "external_id": asset.external_id,
                "replacement_marker": metadata.get("replacement_marker")
                or metadata.get("publicationGroup"),
                "rows_updated_at": current_epoch,
                "schema_sha256": schema_hash.hex_digest if schema_hash else None,
                "planned_at": self._dependencies.clock.now_utc().isoformat(),
            },
            overlap_value=overlap_value,
        )
        if capabilities.app_token_required and api_version == "soda3":
            warnings.append("SOCRATA_APP_TOKEN_INJECTED_BY_P07")
        if replacement:
            warnings.append("SOCRATA_FULL_REPLACEMENT_SUSPECTED")
        if schema_hash is not None and previous is not None and previous.schema_hash != schema_hash:
            warnings.append("SOCRATA_SCHEMA_DRIFT_OBSERVED")
        return SnapshotPlan(
            asset_id=asset.asset_id,
            mode="full_snapshot" if replacement else mode,
            parts=parts,
            checkpoint_candidate=checkpoint,
            replacement_suspected=replacement,
            access_class=asset.access_class,
            warnings=warnings,
        )


def build_snapshot_planner(dependencies: SourcePureDependencies) -> SocrataSnapshotPlanner:
    """Build the pure Socrata snapshot planner."""
    return SocrataSnapshotPlanner(dependencies)


__all__ = [
    "SocrataPaginationStrategy",
    "SocrataSnapshotPlanner",
    "build_snapshot_planner",
]
