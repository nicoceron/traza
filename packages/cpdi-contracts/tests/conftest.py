"""Test configuration for cpdi-contracts.

Suppresses the Pydantic 2.11+ deprecation warning about accessing
``model_fields`` on instances.  The existing tests use this pattern and
cannot be modified.
"""

from __future__ import annotations

import warnings

import pytest


@pytest.fixture(autouse=True)
def _suppress_model_fields_deprecation() -> None:
    """Ignore the specific Pydantic deprecation warning per-test."""
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r".*Accessing the 'model_fields' attribute on the instance.*",
        )
        yield
