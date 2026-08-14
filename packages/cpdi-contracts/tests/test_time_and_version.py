"""Tests for UTC helpers, contract version, and Pydantic v2 usage."""

from __future__ import annotations

from datetime import UTC, datetime

import pydantic

from cpdi_contracts import CONTRACT_VERSION, utc_now


def test_contract_version_is_1_0_0() -> None:
    """The public contract version is frozen at 1.0.0."""
    assert CONTRACT_VERSION == "1.0.0"
    assert CONTRACT_VERSION.startswith("1.0")


def test_utc_now_is_timezone_aware_utc() -> None:
    """utc_now returns a timezone-aware datetime in UTC."""
    now = utc_now()
    assert isinstance(now, datetime)
    assert now.tzinfo is not None
    assert now.utcoffset() == UTC.utcoffset(now)


def test_pydantic_v2_is_installed() -> None:
    """The workspace resolves Pydantic v2, not v1."""
    assert pydantic.VERSION.startswith("2")
