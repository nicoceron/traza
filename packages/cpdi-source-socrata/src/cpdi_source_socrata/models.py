"""Pure Socrata planning and reconciliation value objects."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class SocrataCapabilities:
    """Capabilities observed for one Socrata asset."""

    soda3_query: bool
    soda3_export: bool
    soda2: bool
    app_token_required: bool


@dataclass(frozen=True, slots=True)
class SocrataPage:
    """One deterministic page in a snapshot plan."""

    page_number: int
    offset: int
    limit: int
    api_version: Literal["soda3", "soda2"]
    url: str
    query: tuple[tuple[str, str], ...]
    ordering: str
    identity_field: str


@dataclass(frozen=True, slots=True)
class SocrataPaginationProof:
    """Evidence that observed page identities form one stable, complete stream."""

    valid: bool
    observed_count: int
    expected_count: int | None
    first_identity: str | None
    last_identity: str | None
    duplicate_identities: tuple[str, ...]
    non_monotonic_boundaries: tuple[tuple[str, str], ...]
    missing_expected_identities: tuple[str, ...]
    unexpected_identities: tuple[str, ...]
    warning_codes: tuple[str, ...]


__all__ = [
    "SocrataCapabilities",
    "SocrataPage",
    "SocrataPaginationProof",
]
