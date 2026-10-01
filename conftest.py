"""Repository-wide pytest hooks shared by every test root.

Retained datasets under ``releases/native_stack_r1/data`` are installed with the
data release and are deliberately not in Git (see ``.gitignore``), so a clean
checkout, including CI, does not have them. Tests that read them declare it with
``@pytest.mark.retained_data("<dataset>", ...)``: they run and must pass wherever
every named dataset is installed, and are skipped, naming the missing path,
everywhere else. Tests that do not declare the marker always run.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
RETAINED_DATA = ROOT / "releases/native_stack_r1/data"
# Mirrors the gitignored retained datasets in .gitignore. An unknown name is a
# usage error rather than a silent skip that would never run anywhere.
RETAINED_DATASETS = frozenset({"source-foundation", "survey-discovery"})


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        for marker in item.iter_markers("retained_data"):
            unknown = sorted(set(marker.args) - RETAINED_DATASETS)
            if not marker.args or unknown or marker.kwargs:
                raise pytest.UsageError(
                    f"{item.nodeid}: retained_data takes one or more of "
                    f"{sorted(RETAINED_DATASETS)}, got {marker.args!r} {marker.kwargs!r}"
                )
            missing = [
                (RETAINED_DATA / name).relative_to(ROOT).as_posix()
                for name in marker.args
                if not (RETAINED_DATA / name).is_dir()
            ]
            if missing:
                item.add_marker(
                    pytest.mark.skip(reason="retained data not installed: " + ", ".join(missing))
                )
