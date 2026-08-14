"""Export a deterministic lock report from uv.lock."""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = REPO_ROOT / "uv.lock"
MATRIX_PATH = REPO_ROOT / "DEPENDENCY_MATRIX.toml"
REPORT_PATH = REPO_ROOT / "artifacts" / "dependencies" / "lock-report.json"


def _source_label(source: dict[str, Any] | None) -> str:
    """Return a stable source string from a uv.lock source table."""
    if not source:
        return "unknown"
    if "registry" in source:
        return f"registry+{source['registry']}"
    if "editable" in source:
        return f"editable+{source['editable']}"
    if "virtual" in source:
        return f"virtual+{source['virtual']}"
    if "path" in source:
        return f"path+{source['path']}"
    if "git" in source:
        return f"git+{source['git']}"
    if "url" in source:
        return f"url+{source['url']}"
    keys = ",".join(sorted(source))
    return f"other+{keys}"


def _package_hash(entry: dict[str, Any]) -> str:
    """Pick a deterministic content hash from sdist or wheel metadata."""
    sdist = entry.get("sdist")
    if isinstance(sdist, dict) and sdist.get("hash"):
        return str(sdist["hash"])
    wheels = entry.get("wheels")
    if isinstance(wheels, list):
        hashes = sorted(
            str(wheel["hash"]) for wheel in wheels if isinstance(wheel, dict) and wheel.get("hash")
        )
        if hashes:
            return hashes[0]
    return ""


def build_report() -> dict[str, Any]:
    """Build the lock report payload from the committed lock and matrix."""
    if not LOCK_PATH.is_file():
        raise FileNotFoundError(f"missing lock file: {LOCK_PATH}")
    lock = tomllib.loads(LOCK_PATH.read_text(encoding="utf-8"))
    matrix = tomllib.loads(MATRIX_PATH.read_text(encoding="utf-8"))

    packages: list[dict[str, str]] = []
    for entry in lock.get("package", []):
        name = str(entry["name"])
        packages.append(
            {
                "name": name,
                "version": str(entry.get("version", "")),
                "source": _source_label(entry.get("source")),
                "hash": _package_hash(entry),
            }
        )
    packages.sort(key=lambda item: item["name"])

    groups = ["dev"]
    optional_groups = [
        str(item["optional_group"])
        for item in matrix.get("dependency", [])
        if item.get("optional_group")
    ]
    python_constraint = str(lock.get("requires-python", matrix["python_version"]))
    report: dict[str, Any] = {
        "python": python_constraint,
        "requires_python": python_constraint,
        "platform": "any",
        "groups": groups,
        "optional_groups": sorted(set(optional_groups)),
        "lock_owner": matrix.get("lock_owner", "P00"),
        "packages": packages,
    }
    markers = lock.get("resolution-markers")
    if isinstance(markers, list):
        report["resolution_markers"] = [str(item) for item in markers]
    lock_version = lock.get("version")
    if lock_version is not None:
        report["lock_version"] = lock_version
    return report


def dumps_report(report: dict[str, Any]) -> str:
    """Serialize a lock report with stable key order."""
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


def write_report(report: dict[str, Any]) -> str:
    """Write the lock report to the canonical artifact path."""
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = dumps_report(report)
    REPORT_PATH.write_text(payload, encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    """Generate or check the deterministic lock report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail if the committed lock report differs from uv.lock.",
    )
    args = parser.parse_args(argv)

    report = build_report()
    payload = dumps_report(report)
    if args.check:
        if not REPORT_PATH.is_file():
            print(f"missing lock report: {REPORT_PATH}", file=sys.stderr)
            return 1
        existing = REPORT_PATH.read_text(encoding="utf-8")
        if existing != payload:
            print(
                "lock report is stale; regenerate with scripts/export_lock_report.py",
                file=sys.stderr,
            )
            return 1
        print(payload, end="")
        return 0

    write_report(report)
    print(payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
