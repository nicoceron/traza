"""Socrata view metadata (``/api/views/<id>.json``): identity, revision and columns.

Shared by every reader that binds a reviewed field list to a live dataset, so
the parsing rules and their failure reasons exist once.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal


class SocrataMetadataError(ValueError):
    """Why a view metadata document is unusable: identity, revision or columns."""

    def __init__(self, reason: Literal["identity", "revision", "columns"]) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SocrataView:
    dataset_id: str
    revision: str
    rows_updated_at: int
    view_last_modified: int | None
    licence_id: str | None
    # fieldName -> dataTypeName for every non-system column.
    columns: dict[str, str]


def parse_view_metadata(payload: object, dataset_id: str) -> SocrataView:
    """Validate identity, the ``rowsUpdatedAt`` revision and an unambiguous column list."""

    if not isinstance(payload, dict) or payload.get("id") != dataset_id:
        raise SocrataMetadataError("identity")
    revision = payload.get("rowsUpdatedAt")
    if type(revision) not in (str, int) or not re.fullmatch(r"[0-9]{1,20}", str(revision)):
        raise SocrataMetadataError("revision")
    columns = payload.get("columns")
    if not isinstance(columns, list):
        raise SocrataMetadataError("columns")
    found: dict[str, str] = {}
    for column in columns:
        if not isinstance(column, dict):
            raise SocrataMetadataError("columns")
        name, kind = column.get("fieldName"), column.get("dataTypeName")
        if not isinstance(name, str) or name in found:
            raise SocrataMetadataError("columns")
        if name.startswith(":"):
            continue
        found[name] = kind if isinstance(kind, str) else ""
    modified = payload.get("viewLastModified")
    licence = payload.get("licenseId")
    return SocrataView(
        dataset_id=dataset_id,
        revision=str(revision),
        rows_updated_at=int(revision),
        view_last_modified=modified if type(modified) is int else None,
        licence_id=licence if isinstance(licence, str) else None,
        columns=found,
    )
