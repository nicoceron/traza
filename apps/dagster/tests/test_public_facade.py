from __future__ import annotations

from cpdi_orchestration.definitions import build_definitions as implementation
from cpdi_orchestration.public import ORCHESTRATION_CONTRACT_VERSION, build_definitions


def test_documented_public_facade_is_importable_and_exact() -> None:
    assert ORCHESTRATION_CONTRACT_VERSION == "1.0"
    assert build_definitions is implementation
