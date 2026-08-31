"""Run a package verification suite and write immutable evidence JSON."""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from export_verification import (  # noqa: E402
    CONTRACT_VERSION,
    build_evidence,
    git_commit,
    hash_tree,
    sha256_file,
    write_evidence,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_TESTS: dict[str, tuple[str, ...]] = {
    "P00": ("tests/foundation",),
    "P01": ("packages/cpdi-contracts/tests",),
    "P02": ("packages/cpdi-config/tests",),
    "P03": ("packages/cpdi-object-store/tests",),
    "P04": ("packages/cpdi-catalog-state/tests",),
    "P05": ("packages/cpdi-app-state/tests",),
    "P06": ("packages/cpdi-lakehouse/tests",),
    "P07": ("packages/cpdi-ingest/tests",),
    "P08": ("packages/cpdi-parsers/tests",),
    "P09": ("packages/cpdi-source-socrata/tests",),
    "P10": ("packages/cpdi-source-nada/tests",),
    "P11": ("packages/cpdi-source-arcgis/tests",),
    "P12": ("packages/cpdi-source-web/tests",),
    "P13": ("packages/cpdi-quality/tests",),
    "P14": ("packages/cpdi-geography/tests",),
    "P15": ("packages/cpdi-metrics/tests",),
    "P16": ("packages/cpdi-search/tests",),
    "P17": ("packages/cpdi-query/tests",),
    "P18": ("packages/cpdi-reports/tests",),
    "P19": ("packages/cpdi-agent/tests",),
    "P20": ("apps/api/tests",),
    "P21": ("apps/dagster/tests",),
    "P22": ("ops/tests",),
    "P23": ("packages/cpdi-observability/tests",),
    "P24": ("apps/web-contract/tests",),
    "P25": ("tests/e2e",),
}

# Schema/fixture generation commands run before tests for packages that own
# generated contract artifacts. Keyed by package id.
PACKAGE_GENERATE_COMMANDS: dict[str, tuple[tuple[str, ...], ...]] = {
    "P01": (
        ("uv", "run", "python", "-m", "cpdi_contracts.cli", "generate-schemas"),
        ("uv", "run", "python", "-m", "cpdi_contracts.cli", "generate-arrow-schemas"),
        ("uv", "run", "python", "-m", "cpdi_contracts.cli", "generate-fixtures"),
    ),
    "P02": (("uv", "run", "python", "-m", "cpdi_config", "export-contract"),),
}

SUMMARY_RE = re.compile(
    r"(?P<failed>\d+) failed|"
    r"(?P<passed>\d+) passed|"
    r"(?P<skipped>\d+) skipped|"
    r"(?P<xfailed>\d+) xfailed|"
    r"(?P<xpassed>\d+) xpassed|"
    r"(?P<errors>\d+) error"
)


def load_packages(root: Path) -> dict[str, dict[str, Any]]:
    """Load package.toml records keyed by package id."""
    packages: dict[str, dict[str, Any]] = {}
    for path in root.rglob("package.toml"):
        if "fixtures" in path.parts:
            continue
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        package_id = data.get("id")
        if isinstance(package_id, str):
            packages[package_id] = data
    return packages


def default_commands(package_id: str) -> list[list[str]]:
    """Return the offline verification command sequence for a package."""
    commands = [
        ["uv", "run", "python", "scripts/check_boundaries.py", "--package", package_id],
        ["uv", "run", "python", "scripts/check_references.py", package_id],
        ["uv", "run", "python", "scripts/check_lock.py"],
    ]
    for generate in PACKAGE_GENERATE_COMMANDS.get(package_id, ()):
        commands.append(list(generate))
    test_paths = PACKAGE_TESTS.get(package_id)
    if test_paths:
        pytest_command = [
            "uv",
            "run",
            "pytest",
            *test_paths,
            "-q",
            "--tb=no",
            "--ignore=tests/foundation/test_verification.py",
        ]
        if package_id == "P25":
            # The default workspace suite deliberately deselects the release-only
            # evidence gate. P25 is the explicit release runner and must execute it.
            pytest_command.extend(
                ["-m", "not live and not requires_hetzner and not requires_openai"]
            )
        commands.append(pytest_command)
    else:
        commands.append(["uv", "run", "pytest", "--collect-only", "-q"])
    return commands


def parse_pytest_counts(output: str) -> dict[str, int]:
    """Parse pytest summary counts from captured output."""
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    for match in SUMMARY_RE.finditer(output):
        if match.group("passed"):
            counts["passed"] += int(match.group("passed"))
        if match.group("failed"):
            counts["failed"] += int(match.group("failed"))
        if match.group("skipped"):
            counts["skipped"] += int(match.group("skipped"))
        if match.group("errors"):
            counts["failed"] += int(match.group("errors"))
    return counts


def run_command(command: Sequence[str], cwd: Path) -> dict[str, Any]:
    """Run one verification command and return its recorded result."""
    result = subprocess.run(
        list(command),
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )
    return {
        "command": " ".join(shlex.quote(part) for part in command),
        "exit_code": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def collect_hashes(root: Path) -> tuple[dict[str, str], dict[str, str], str]:
    """Collect schema, fixture, and lock-report hashes."""
    schema_hashes = {}
    schema_hashes.update(hash_tree(root, "contracts/jsonschema"))
    schema_hashes.update(hash_tree(root, "contracts/arrow"))
    fixture_hashes = hash_tree(root, "fixtures")
    lock_report = root / "artifacts" / "dependencies" / "lock-report.json"
    lock_report_hash = sha256_file(lock_report) if lock_report.is_file() else ""
    return schema_hashes, fixture_hashes, lock_report_hash


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for package verification."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package_id", help="Package id to verify, e.g. P00.")
    parser.add_argument(
        "--task",
        default=None,
        help="Optional task id for artifacts/verification/tasks/<task>.json.",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=None,
        help="Evidence root (default: artifacts/verification).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Repository root (default: workspace root).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run package verification and write package/task evidence files."""
    args = parse_args(argv)
    root = (args.root or REPO_ROOT).resolve()
    packages = load_packages(root)
    if args.package_id not in packages:
        print(f"unknown package id: {args.package_id}", file=sys.stderr)
        return 2

    recorded: list[dict[str, Any]] = []
    test_count = {"passed": 0, "failed": 0, "skipped": 0}
    status = "pass"
    for command in default_commands(args.package_id):
        record = run_command(command, root)
        recorded.append(
            {
                "command": record["command"],
                "exit_code": record["exit_code"],
            }
        )
        combined = f"{record['stdout']}\n{record['stderr']}"
        parsed = parse_pytest_counts(combined)
        if any(part == "pytest" for part in command) or "pytest" in record["command"]:
            test_count = parsed
        if record["exit_code"] != 0:
            status = "fail"
            print(record["stderr"] or record["stdout"], file=sys.stderr)

    schema_hashes, fixture_hashes, lock_report_hash = collect_hashes(root)
    commit = git_commit(root)
    task_id = args.task or f"{args.package_id}-VERIFY"
    evidence = build_evidence(
        package_id=args.package_id,
        task_id=task_id,
        base_commit=commit,
        result_commit=commit,
        commands=recorded,
        test_count=test_count,
        schema_hashes=schema_hashes,
        fixture_hashes=fixture_hashes,
        lock_report_hash=lock_report_hash,
        status=status,
        contract_version=str(packages[args.package_id].get("contract_version", CONTRACT_VERSION)),
    )
    output_root = (args.output_root or (root / "artifacts" / "verification")).resolve()
    package_path = output_root / "packages" / f"{args.package_id}.json"
    task_path = output_root / "tasks" / f"{task_id}.json"
    write_evidence(package_path, evidence)
    write_evidence(task_path, evidence)
    print(json.dumps(evidence, indent=2, sort_keys=True))
    print(f"wrote {package_path}")
    print(f"wrote {task_path}")
    return 0 if status == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
