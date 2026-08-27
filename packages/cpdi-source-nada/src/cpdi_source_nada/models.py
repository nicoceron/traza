"""Pure normalized NADA metadata and package inventory models."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class NadaVariableDefinition:
    variable_id: str
    file_id: str | None
    name: str | None
    label: str | None
    universe: str | None
    concept: str | None
    categories: tuple[tuple[str, str], ...]
    missing_values: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class NadaPackageMember:
    member_path: str
    size_bytes: int
    sha256: str | None
    media_type: str | None
    permitted: bool


@dataclass(frozen=True, slots=True)
class NadaPackageInventory:
    package_id: str
    members: tuple[NadaPackageMember, ...]
    total_size_bytes: int
    complete: bool

    @classmethod
    def from_records(
        cls,
        package_id: str,
        records: Sequence[Mapping[str, Any]],
        *,
        permitted: bool,
        complete: bool,
    ) -> NadaPackageInventory:
        members: list[NadaPackageMember] = []
        seen: set[str] = set()
        for record in records:
            path = str(record.get("path") or record.get("member_path") or "")
            pure = PurePosixPath(path)
            if (
                not path
                or path.startswith("/")
                or "\\" in path
                or ".." in pure.parts
                or path in seen
            ):
                raise ValueError("unsafe or duplicate NADA package member path")
            seen.add(path)
            size = record.get("size_bytes", 0)
            if not isinstance(size, int) or size < 0:
                raise ValueError("invalid NADA package member size")
            digest = record.get("sha256")
            if digest is not None and (
                not isinstance(digest, str) or _SHA256.fullmatch(digest) is None
            ):
                raise ValueError("invalid NADA package member SHA-256")
            media_type = record.get("media_type")
            members.append(
                NadaPackageMember(
                    member_path=path,
                    size_bytes=size,
                    sha256=digest,
                    media_type=str(media_type) if media_type is not None else None,
                    permitted=permitted,
                )
            )
        return cls(
            package_id=package_id,
            members=tuple(members),
            total_size_bytes=sum(member.size_bytes for member in members),
            complete=complete,
        )


def _text(value: Any) -> str | None:
    return str(value) if value not in {None, ""} else None


def normalize_variables(records: Sequence[Mapping[str, Any]]) -> tuple[NadaVariableDefinition, ...]:
    """Map NADA JSON/DDI-shaped variable metadata without retaining observation values."""
    normalized: list[NadaVariableDefinition] = []
    for index, record in enumerate(records):
        variable_id = _text(record.get("variable_id") or record.get("vid") or record.get("id"))
        if variable_id is None:
            variable_id = f"ordinal-{index:08d}"
        raw_categories = record.get("categories") or record.get("values") or []
        categories: list[tuple[str, str]] = []
        if isinstance(raw_categories, list):
            for category in raw_categories:
                if not isinstance(category, Mapping):
                    continue
                value = _text(category.get("value") or category.get("code"))
                label = _text(category.get("label") or category.get("text"))
                if value is not None and label is not None:
                    categories.append((value, label))
        raw_missing = record.get("missing_values") or record.get("missing") or []
        if isinstance(raw_missing, str):
            raw_missing = [raw_missing]
        missing = tuple(str(value) for value in raw_missing if value is not None)
        normalized.append(
            NadaVariableDefinition(
                variable_id=variable_id,
                file_id=_text(record.get("file_id") or record.get("fid")),
                name=_text(record.get("name") or record.get("var_name")),
                label=_text(record.get("label") or record.get("labl")),
                universe=_text(record.get("universe") or record.get("universe_text")),
                concept=_text(record.get("concept") or record.get("concepts")),
                categories=tuple(categories),
                missing_values=missing,
            )
        )
    return tuple(normalized)


__all__ = [
    "NadaPackageInventory",
    "NadaPackageMember",
    "NadaVariableDefinition",
    "normalize_variables",
]
