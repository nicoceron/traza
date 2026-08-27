"""Immutable metric definition, version, query-artifact, and policy registry."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CursorPage,
    CursorPageRequest,
    HashRef,
    MetricDefinition,
    MetricFilters,
    MetricVersion,
    NotFound,
    canonical_json_dumps,
    canonical_json_hash,
)

from .cursor import CursorCodec
from .models import MetricPolicy


def _jsonable(value: object) -> object:
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return model_dump(mode="json")
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_jsonable(item) for item in value]
    return value


class MetricRegistry:
    def __init__(
        self,
        definitions: Sequence[MetricDefinition],
        versions: Sequence[MetricVersion],
        policies: Mapping[str, MetricPolicy],
        *,
        cursor_secret: bytes = b"cpdi-metric-registry-cursor-secret",
    ) -> None:
        self._definitions = {item.metric_code: item for item in definitions}
        self._versions = {str(item.metric_version_id): item for item in versions}
        self._policies = dict(policies)
        self._cursor = CursorCodec(cursor_secret)
        self._validate(definitions, versions)

    def _validate(
        self,
        definitions: Sequence[MetricDefinition],
        versions: Sequence[MetricVersion],
    ) -> None:
        if len(self._definitions) != len(definitions):
            raise Conflict("Metric code is duplicated.", code="METRIC_DEFINITION_DUPLICATE")
        if len(self._versions) != len(versions):
            raise Conflict("Metric version ID is duplicated.", code="METRIC_VERSION_DUPLICATE")
        version_numbers: dict[str, set[int]] = defaultdict(set)
        for version in versions:
            if version.metric_code not in self._definitions:
                raise ContractViolation(
                    "Metric version references an unknown definition.",
                    code="METRIC_DEFINITION_UNKNOWN",
                )
            if version.version in version_numbers[version.metric_code]:
                raise Conflict(
                    "Metric version number is duplicated.", code="METRIC_VERSION_NUMBER_DUPLICATE"
                )
            version_numbers[version.metric_code].add(version.version)
            policy = self._policies.get(str(version.metric_version_id))
            if policy is None:
                raise ContractViolation(
                    "Metric version has no immutable execution policy.",
                    code="METRIC_POLICY_MISSING",
                )
            query_hash = hashlib.sha256(policy.normalized_query.encode()).hexdigest()
            if query_hash != version.query_hash.hex_digest:
                raise ContractViolation(
                    "Approved query hash does not match normalized query bytes.",
                    code="METRIC_QUERY_HASH_MISMATCH",
                )
            if policy.unit != self._definitions[version.metric_code].unit:
                raise ContractViolation(
                    "Metric policy unit contradicts its definition.",
                    code="METRIC_UNIT_CONTRADICTION",
                )
            schema = version.parameter_schema
            if schema.get("type") != "object" or schema.get("additionalProperties") is not False:
                raise ContractViolation(
                    "Metric parameter schema must be a closed object.",
                    code="METRIC_PARAMETER_SCHEMA_OPEN",
                )
            if policy.suppression_threshold is not None:
                if policy.support_count_column is None or not policy.suppressed_value_columns:
                    raise ContractViolation(
                        "Suppression threshold requires support and value columns.",
                        code="METRIC_SUPPRESSION_POLICY_INVALID",
                    )
        for definition in definitions:
            current_id = str(definition.current_version_id)
            current = self._versions.get(current_id)
            if current is None or current.metric_code != definition.metric_code:
                raise ContractViolation(
                    "Metric current version pointer is invalid.",
                    code="METRIC_CURRENT_VERSION_INVALID",
                )
            if self._policies[current_id].approval_status != "approved":
                raise ContractViolation(
                    "Metric current version must be approved.",
                    code="METRIC_CURRENT_VERSION_NOT_APPROVED",
                )

    def get_definition(self, code: str) -> MetricDefinition:
        try:
            return self._definitions[code]
        except KeyError:
            raise NotFound("Metric definition was not found.", code="METRIC_NOT_FOUND") from None

    def get_version(self, metric_version_id: str) -> MetricVersion:
        try:
            return self._versions[str(metric_version_id)]
        except KeyError:
            raise NotFound(
                "Metric version was not found.", code="METRIC_VERSION_NOT_FOUND"
            ) from None

    def get_policy(self, metric_version_id: str) -> MetricPolicy:
        self.get_version(metric_version_id)
        return self._policies[str(metric_version_id)]

    def list(
        self,
        filters: MetricFilters,
        page: CursorPageRequest,
    ) -> CursorPage[MetricDefinition]:
        query = (filters.query or "").casefold().strip()
        items = [
            definition
            for definition in self._definitions.values()
            if (
                not query
                or query
                in (
                    f"{definition.metric_code} {definition.display_name} {definition.description}"
                ).casefold()
            )
            and (not filters.dimensions or set(filters.dimensions).issubset(definition.dimensions))
            and (
                not filters.current_only
                or self._policies[str(definition.current_version_id)].approval_status == "approved"
            )
        ]
        items.sort(key=lambda item: item.metric_code)
        fingerprint = canonical_json_hash(filters.model_dump(mode="json"))
        offset = self._cursor.decode(page.cursor, fingerprint) if page.cursor else 0
        selected = items[offset : offset + page.limit]
        next_offset = offset + len(selected)
        next_cursor = (
            self._cursor.encode(next_offset, fingerprint) if next_offset < len(items) else None
        )
        return CursorPage[MetricDefinition](items=selected, next_cursor=next_cursor)

    def registry_hash(self) -> HashRef:
        payload = []
        for code in sorted(self._definitions):
            definition = self._definitions[code]
            version_rows = []
            for version in sorted(
                (item for item in self._versions.values() if item.metric_code == code),
                key=lambda item: item.version,
            ):
                version_rows.append(
                    {
                        "version": version.model_dump(mode="json"),
                        "policy": _jsonable(asdict(self._policies[str(version.metric_version_id)])),
                    }
                )
            payload.append(
                {"definition": definition.model_dump(mode="json"), "versions": version_rows}
            )
        digest = hashlib.sha256(canonical_json_dumps(payload).encode()).hexdigest()
        return HashRef(hex_digest=digest)


__all__ = ["MetricRegistry"]
