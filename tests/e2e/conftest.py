from __future__ import annotations

import sys
from pathlib import Path

import pytest

from cpdi_contracts import DependencyUnavailable
from cpdi_search import require_lance_cpu

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session")
def lance_runtime() -> None:
    """Skip a test that executes Lance where cpdi_search refuses to load it.

    The published Linux x86_64 Lance wheel executes AVX2 instructions on import,
    so the runtime guard refuses it on CPUs without AVX2 (LANCE_CPU_UNSUPPORTED)
    instead of letting the process crash. Such tests are skipped there with the
    guard's code and message; everywhere else they run and must pass.
    """
    try:
        require_lance_cpu()
    except DependencyUnavailable as error:
        detail = error.to_error_detail()
        pytest.skip(f"{detail.code}: {detail.safe_message}")
