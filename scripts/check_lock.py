"""Validate uv.lock integrity and reject forbidden or drifted lock state."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        ".ruff_cache",
        ".pytest_cache",
        ".mypy_cache",
        "__pycache__",
        "artifacts",
        "node_modules",
        "dist",
        "build",
        ".eggs",
        "tests",
    }
)


def _load_toml(path: Path) -> dict[str, object]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _forbidden_distributions(root: Path) -> set[str]:
    matrix_path = root / "DEPENDENCY_MATRIX.toml"
    forbidden = {"lancedb"}
    if not matrix_path.is_file():
        return forbidden
    matrix = _load_toml(matrix_path)
    declared = matrix.get("forbidden_distributions", [])
    if isinstance(declared, list):
        forbidden.update(str(item) for item in declared)
    return {name.lower() for name in forbidden}


def _iter_lock_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for path in root.rglob("uv.lock"):
        if any(part in SKIP_DIR_NAMES for part in path.relative_to(root).parts[:-1]):
            continue
        found.append(path)
    return found


def check_lock(root: Path) -> list[str]:
    """Return lock-integrity violations for `root`."""
    violations: list[str] = []
    lock_path = root / "uv.lock"
    if not lock_path.is_file():
        return [f"missing lock: {lock_path}"]
    if lock_path.stat().st_size == 0:
        return [f"empty lock: {lock_path}"]

    try:
        lock = _load_toml(lock_path)
    except tomllib.TOMLDecodeError as exc:
        return [f"invalid lock: {lock_path}: {exc}"]

    packages = lock.get("package", [])
    if not isinstance(packages, list):
        violations.append(f"{lock_path}: package table must be a list")
        packages = []

    forbidden = _forbidden_distributions(root)
    for entry in packages:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name", "")).lower()
        if name in forbidden:
            violations.append(f"lock drift: forbidden distribution {name} present in uv.lock")

    extra_locks = [path for path in _iter_lock_files(root) if path.resolve() != lock_path.resolve()]
    for path in extra_locks:
        rel = path.relative_to(root)
        violations.append(f"lock drift: package-local lockfile is forbidden: {rel}")

    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        # CI exports UV_FROZEN workflow-wide. Current uv then downgrades `--check` to
        # an existence-only check (older uv rejects the pair), so drop it here.
        env = {key: value for key, value in os.environ.items() if key != "UV_FROZEN"}
        result = subprocess.run(
            ["uv", "lock", "--check"],
            cwd=root,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
            violations.append(f"lock drift: uv lock --check failed: {detail}")

    report_script = Path(__file__).resolve().parent / "export_lock_report.py"
    report_path = root / "artifacts" / "dependencies" / "lock-report.json"
    if report_script.is_file() and report_path.is_file() and pyproject.is_file():
        result = subprocess.run(
            [sys.executable, str(report_script), "--check"],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
            violations.append(f"lock drift: lock report is stale: {detail}")
    return violations


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the lock checker."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Workspace or fixture root containing uv.lock.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run lock integrity checks and exit non-zero on violations."""
    args = parse_args(argv)
    root = (args.root or Path(__file__).resolve().parents[1]).resolve()
    try:
        violations = check_lock(root)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"lock check error: {exc}", file=sys.stderr)
        return 1
    if violations:
        for violation in violations:
            print(violation, file=sys.stderr)
        print(f"{len(violations)} lock violation(s) found", file=sys.stderr)
        return 1
    print("lock checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
