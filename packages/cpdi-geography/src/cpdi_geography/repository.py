"""Version-aware geography reference repository and bounded read service."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CursorPage,
    CursorPageRequest,
    GeographySearchRequest,
    GeographyUnit,
    GeographyVersion,
    GeographyVersionFilters,
    NotFound,
    ReadContext,
    canonical_json_hash,
)

from .models import BoundaryChange, GeographyIdentifier


def normalize_geography_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(character for character in decomposed if not unicodedata.combining(character))
    return " ".join(
        "".join(character if character.isalnum() else " " for character in plain).split()
    )


def _active_on(start: date | None, end: date | None, reference_date: date) -> bool:
    return (start is None or start <= reference_date) and (end is None or reference_date <= end)


def _ranges_overlap(
    left_start: date | None,
    left_end: date | None,
    right_start: date | None,
    right_end: date | None,
) -> bool:
    effective_left_start = left_start or date.min
    effective_right_start = right_start or date.min
    effective_left_end = left_end or date.max
    effective_right_end = right_end or date.max
    return (
        effective_left_start <= effective_right_end and effective_right_start <= effective_left_end
    )


class _CursorCodec:
    def __init__(self, secret: bytes) -> None:
        if len(secret) < 16:
            raise ContractViolation(
                "Geography cursor secret must contain at least 16 bytes.",
                code="GEOGRAPHY_CURSOR_SECRET_WEAK",
            )
        self._secret = secret

    def encode(self, offset: int, fingerprint: str) -> str:
        body = json.dumps(
            {"fingerprint": fingerprint, "offset": offset},
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
        signature = hmac.new(self._secret, body, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(body + signature).decode().rstrip("=")

    def decode(self, token: str, fingerprint: str) -> int:
        try:
            padded = token + "=" * (-len(token) % 4)
            payload = base64.urlsafe_b64decode(padded.encode())
            body, signature = payload[:-32], payload[-32:]
            expected = hmac.new(self._secret, body, hashlib.sha256).digest()
            decoded = json.loads(body)
        except (ValueError, TypeError, json.JSONDecodeError):
            raise ContractViolation(
                "Geography cursor is malformed.", code="GEOGRAPHY_CURSOR_INVALID"
            ) from None
        if not hmac.compare_digest(signature, expected):
            raise ContractViolation(
                "Geography cursor integrity check failed.", code="GEOGRAPHY_CURSOR_INVALID"
            )
        if decoded.get("fingerprint") != fingerprint:
            raise ContractViolation(
                "Geography cursor does not belong to this query.",
                code="GEOGRAPHY_CURSOR_QUERY_MISMATCH",
            )
        offset = decoded.get("offset")
        if not isinstance(offset, int) or offset < 0:
            raise ContractViolation(
                "Geography cursor offset is invalid.", code="GEOGRAPHY_CURSOR_INVALID"
            )
        return offset


class GeographyReferenceService:
    """Immutable reference service preserving every territorial version."""

    def __init__(
        self,
        versions: Sequence[GeographyVersion],
        units: Sequence[GeographyUnit],
        *,
        identifiers: Sequence[GeographyIdentifier] = (),
        cursor_secret: bytes = b"cpdi-geography-r1-cursor-secret",
        boundary_fingerprints: Mapping[tuple[str, str], str] | None = None,
    ) -> None:
        self._versions = {item.geography_version_id: item for item in versions}
        if len(self._versions) != len(versions):
            raise Conflict(
                "Geography version ID is duplicated.", code="GEOGRAPHY_VERSION_DUPLICATE"
            )
        self._units = tuple(units)
        self._identifiers = tuple(identifiers)
        self._cursor = _CursorCodec(cursor_secret)
        self._boundary_fingerprints = dict(boundary_fingerprints or {})
        self._validate()
        self._by_version_and_id = {
            (unit.geography_version_id, unit.geography_id): unit for unit in self._units
        }
        self._by_id: dict[str, tuple[GeographyUnit, ...]] = {
            geography_id: tuple(sorted(items, key=self._unit_sort_key))
            for geography_id, items in self._group_by_id().items()
        }

    @staticmethod
    def _unit_sort_key(unit: GeographyUnit) -> tuple[str, str, date, str]:
        return (
            unit.scheme,
            unit.code,
            unit.valid_from or date.min,
            unit.geography_version_id,
        )

    def _group_by_id(self) -> dict[str, list[GeographyUnit]]:
        grouped: dict[str, list[GeographyUnit]] = defaultdict(list)
        for unit in self._units:
            grouped[unit.geography_id].append(unit)
        return grouped

    def _validate(self) -> None:
        if not self._versions:
            raise ContractViolation(
                "At least one geography version is required.", code="GEOGRAPHY_VERSION_REQUIRED"
            )
        seen_version_units: set[tuple[str, str]] = set()
        seen_codes: set[tuple[str, str, str]] = set()
        by_code: dict[tuple[str, str], list[GeographyUnit]] = defaultdict(list)
        version_units: set[tuple[str, str]] = {
            (unit.geography_version_id, unit.geography_id) for unit in self._units
        }
        for unit in self._units:
            version = self._versions.get(unit.geography_version_id)
            if version is None:
                raise ContractViolation(
                    "Geography unit references an unknown version.",
                    code="GEOGRAPHY_VERSION_UNKNOWN",
                )
            if unit.scheme != version.scheme:
                raise ContractViolation(
                    "Geography unit scheme contradicts its version.",
                    code="GEOGRAPHY_SCHEME_CONTRADICTION",
                )
            if unit.valid_from and unit.valid_to and unit.valid_from > unit.valid_to:
                raise ContractViolation(
                    "Geography unit has an impossible effective range.",
                    code="GEOGRAPHY_EFFECTIVE_RANGE_INVALID",
                )
            version_key = (unit.geography_version_id, unit.geography_id)
            code_key = (unit.geography_version_id, unit.scheme, unit.code)
            if version_key in seen_version_units or code_key in seen_codes:
                raise Conflict(
                    "Geography unit or code is duplicated within a version.",
                    code="GEOGRAPHY_UNIT_DUPLICATE",
                )
            seen_version_units.add(version_key)
            seen_codes.add(code_key)
            if (
                unit.parent_geography_id is not None
                and (
                    unit.geography_version_id,
                    unit.parent_geography_id,
                )
                not in version_units
            ):
                raise ContractViolation(
                    "Geography parent is absent from the same reference version.",
                    code="GEOGRAPHY_PARENT_UNKNOWN",
                )
            by_code[(unit.scheme, unit.code)].append(unit)
        for same_code in by_code.values():
            for index, left in enumerate(same_code):
                for right in same_code[index + 1 :]:
                    if left.geography_id == right.geography_id:
                        continue
                    if _ranges_overlap(
                        left.valid_from,
                        left.valid_to,
                        right.valid_from,
                        right.valid_to,
                    ):
                        raise Conflict(
                            "A code is assigned to different geographies in overlapping periods.",
                            code="GEOGRAPHY_CODE_OVERLAP",
                        )
        identifier_keys: set[tuple[str, str, date | None, str]] = set()
        known_ids = {unit.geography_id for unit in self._units}
        for identifier in self._identifiers:
            if identifier.geography_id not in known_ids:
                raise ContractViolation(
                    "Geography identifier references an unknown unit.",
                    code="GEOGRAPHY_IDENTIFIER_UNIT_UNKNOWN",
                )
            key = (
                identifier.scheme,
                identifier.value,
                identifier.valid_from,
                identifier.geography_id,
            )
            if key in identifier_keys:
                raise Conflict(
                    "Geography identifier is duplicated.",
                    code="GEOGRAPHY_IDENTIFIER_DUPLICATE",
                )
            identifier_keys.add(key)

    def all_units(self) -> tuple[GeographyUnit, ...]:
        return self._units

    def identifiers(self) -> tuple[GeographyIdentifier, ...]:
        return self._identifiers

    def search(
        self,
        request: GeographySearchRequest,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[GeographyUnit]:
        del context
        normalized_query = normalize_geography_text(request.query or "")
        items = []
        for unit in self._units:
            if request.schemes and unit.scheme not in request.schemes:
                continue
            if request.levels and unit.level not in request.levels:
                continue
            if (
                request.parent_geography_id is not None
                and unit.parent_geography_id != request.parent_geography_id
            ):
                continue
            if request.reference_date is not None and not _active_on(
                unit.valid_from, unit.valid_to, request.reference_date
            ):
                continue
            if normalized_query and normalized_query not in normalize_geography_text(
                f"{unit.code} {unit.name}"
            ):
                continue
            items.append(unit)
        items.sort(key=self._unit_sort_key)
        fingerprint = canonical_json_hash(request.model_dump(mode="json"))
        offset = self._cursor.decode(page.cursor, fingerprint) if page.cursor else 0
        selected = items[offset : offset + page.limit]
        next_offset = offset + len(selected)
        next_cursor = (
            self._cursor.encode(next_offset, fingerprint) if next_offset < len(items) else None
        )
        return CursorPage[GeographyUnit](items=selected, next_cursor=next_cursor)

    def units_for_code(
        self,
        scheme: str | None,
        code: str,
        reference_date: date | None,
        *,
        parent_code: str | None = None,
    ) -> tuple[GeographyUnit, ...]:
        candidates = [
            unit
            for unit in self._units
            if (scheme is None or unit.scheme == scheme)
            and unit.code == code
            and (
                reference_date is None or _active_on(unit.valid_from, unit.valid_to, reference_date)
            )
        ]
        if parent_code is not None:
            candidates = [
                unit
                for unit in candidates
                if unit.parent_geography_id is not None
                and self._by_version_and_id[
                    (unit.geography_version_id, unit.parent_geography_id)
                ].code
                == parent_code
            ]
        return tuple(sorted(candidates, key=self._unit_sort_key))

    def get_unit(
        self,
        scheme: str,
        code: str,
        reference_date: date | None,
    ) -> GeographyUnit:
        candidates = self.units_for_code(scheme, code, reference_date)
        if not candidates:
            raise NotFound("Geography unit was not found.", code="GEOGRAPHY_UNIT_NOT_FOUND")
        stable_ids = {item.geography_id for item in candidates}
        if len(stable_ids) > 1:
            raise Conflict(
                "Geography code was reused; an effective date or reviewed crosswalk is required.",
                code="GEOGRAPHY_CODE_AMBIGUOUS",
            )
        if len(candidates) == 1:
            return candidates[0]
        current = [
            item
            for item in candidates
            if self._versions[item.geography_version_id].status == "current"
        ]
        if len(current) == 1:
            return current[0]
        return max(
            candidates, key=lambda item: (item.valid_from or date.min, item.geography_version_id)
        )

    def get_unit_by_id(
        self,
        geography_id: str,
        reference_date: date | None,
    ) -> GeographyUnit:
        candidates = list(self._by_id.get(geography_id, ()))
        if reference_date is not None:
            candidates = [
                item
                for item in candidates
                if _active_on(item.valid_from, item.valid_to, reference_date)
            ]
        if not candidates:
            raise NotFound("Geography unit was not found.", code="GEOGRAPHY_UNIT_NOT_FOUND")
        if len(candidates) == 1:
            return candidates[0]
        current = [
            item
            for item in candidates
            if self._versions[item.geography_version_id].status == "current"
        ]
        if reference_date is None and len(current) == 1:
            return current[0]
        if reference_date is not None and len(candidates) > 1:
            raise Conflict(
                "Multiple geography versions overlap the requested date.",
                code="GEOGRAPHY_VERSION_AMBIGUOUS",
            )
        return max(
            candidates, key=lambda item: (item.valid_from or date.min, item.geography_version_id)
        )

    def get_unit_in_version(
        self,
        geography_version_id: str,
        geography_id: str,
    ) -> GeographyUnit:
        try:
            return self._by_version_and_id[(geography_version_id, geography_id)]
        except KeyError:
            raise NotFound(
                "Geography unit was not found in the requested version.",
                code="GEOGRAPHY_VERSION_UNIT_NOT_FOUND",
            ) from None

    def get_version(self, geography_version_id: str) -> GeographyVersion:
        try:
            return self._versions[geography_version_id]
        except KeyError:
            raise NotFound(
                "Geography version was not found.", code="GEOGRAPHY_VERSION_NOT_FOUND"
            ) from None

    def list_versions(self, filters: GeographyVersionFilters) -> tuple[GeographyVersion, ...]:
        versions = [
            item
            for item in self._versions.values()
            if (not filters.schemes or item.scheme in filters.schemes)
            and (not filters.statuses or item.status in filters.statuses)
            and (
                filters.reference_date is None
                or _active_on(item.valid_from, item.valid_to, filters.reference_date)
            )
        ]
        return tuple(
            sorted(
                versions,
                key=lambda item: (
                    item.scheme,
                    item.valid_from or date.min,
                    item.geography_version_id,
                ),
            )
        )

    def compare_versions(
        self,
        from_version_id: str,
        to_version_id: str,
    ) -> tuple[BoundaryChange, ...]:
        self.get_version(from_version_id)
        self.get_version(to_version_id)
        before = {
            unit.geography_id: unit
            for unit in self._units
            if unit.geography_version_id == from_version_id
        }
        after = {
            unit.geography_id: unit
            for unit in self._units
            if unit.geography_version_id == to_version_id
        }
        changes = []
        for geography_id in sorted(before.keys() | after.keys()):
            change_types: list[str] = []
            old, new = before.get(geography_id), after.get(geography_id)
            if old is None:
                change_types.append("added")
            elif new is None:
                change_types.append("removed")
            else:
                if old.code != new.code:
                    change_types.append("code")
                if old.name != new.name:
                    change_types.append("name")
                if old.parent_geography_id != new.parent_geography_id:
                    change_types.append("hierarchy")
                old_geometry = self._boundary_fingerprints.get((from_version_id, geography_id))
                new_geometry = self._boundary_fingerprints.get((to_version_id, geography_id))
                if (
                    old_geometry is not None
                    and new_geometry is not None
                    and old_geometry != new_geometry
                ):
                    change_types.append("geometry")
            if not change_types:
                continue
            non_comparable = {"added", "removed", "code", "hierarchy", "geometry"}.intersection(
                change_types
            )
            changes.append(
                BoundaryChange(
                    geography_id=geography_id,
                    from_version_id=from_version_id,
                    to_version_id=to_version_id,
                    change_types=tuple(change_types),  # type: ignore[arg-type]
                    comparable=not non_comparable,
                )
            )
        return tuple(changes)


__all__ = ["GeographyReferenceService", "normalize_geography_text"]
