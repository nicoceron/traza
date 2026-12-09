"""Verify strict public Arrow logical-type contract mapping."""

from __future__ import annotations

import pytest

from cpdi_contracts import logical_type_to_arrow


def test_public_logical_type_mapper_strictly_rejects_unknown() -> None:
    assert str(logical_type_to_arrow("string", strict=True)) == "string"
    with pytest.raises(ValueError, match="UNSUPPORTED_LOGICAL_ARROW_TYPE"):
        logical_type_to_arrow("unrecognized", strict=True)
