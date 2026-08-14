"""Export and validate immutable package/task verification evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REQUIRED_EVIDENCE_FIELDS: tuple[str, ...] = (
    "package_id",
    "contract_version",
    "base_commit",
    "commands",
    "test_count",
    "schema_hashes",
    "fixture_hashes",
    "generated_at",
    "status",
)

CONTRACT_VERSION = "1.0"


def git_commit(root: Path) -> str:
    """Return the current HEAD commit, or unknown when git is unavailable."""
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return "unknown"
    return result.stdout.strip() or "unknown"


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hash_tree(root: Path, relative: str) -> dict[str, str]:
    """Hash regular files under `root / relative` with stable relative keys."""
    base = root / relative
    if not base.exists():
        return {}
    hashes: dict[str, str] = {}
    if base.is_file():
        hashes[relative.replace("\\", "/")] = sha256_file(base)
        return hashes
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        hashes[rel] = sha256_file(path)
    return hashes


def canonical_dumps(payload: Mapping[str, Any]) -> str:
    """Serialize evidence with deterministic key order."""
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def content_hash(payload: Mapping[str, Any]) -> str:
    """Hash canonical evidence excluding the content_hash field itself."""
    body = {key: value for key, value in payload.items() if key != "content_hash"}
    return hashlib.sha256(canonical_dumps(body).encode("utf-8")).hexdigest()


def parse_generated_at(value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp, accepting a trailing Z."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def build_evidence(
    *,
    package_id: str,
    base_commit: str,
    result_commit: str,
    commands: Sequence[Mapping[str, Any]],
    test_count: Mapping[str, int],
    schema_hashes: Mapping[str, str],
    fixture_hashes: Mapping[str, str],
    lock_report_hash: str,
    status: str,
    generated_at: datetime | None = None,
    task_id: str | None = None,
    contract_version: str = CONTRACT_VERSION,
) -> dict[str, Any]:
    """Build a complete evidence document, including a content hash."""
    timestamp = generated_at or datetime.now(UTC)
    payload: dict[str, Any] = {
        "package_id": package_id,
        "contract_version": contract_version,
        "base_commit": base_commit,
        "result_commit": result_commit,
        "commands": [dict(item) for item in commands],
        "test_count": dict(test_count),
        "schema_hashes": dict(schema_hashes),
        "fixture_hashes": dict(fixture_hashes),
        "lock_report_hash": lock_report_hash,
        "generated_at": timestamp.isoformat(),
        "status": status,
    }
    if task_id:
        payload["task_id"] = task_id
    payload["content_hash"] = content_hash(payload)
    return payload


def write_evidence(path: Path, payload: Mapping[str, Any]) -> None:
    """Write canonical evidence JSON to `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_dumps(payload), encoding="utf-8")


def validate_evidence(
    payload: Mapping[str, Any],
    *,
    root: Path | None = None,
) -> list[str]:
    """Return validation errors, including stale or hand-edited evidence."""
    violations: list[str] = []
    missing = [field for field in REQUIRED_EVIDENCE_FIELDS if field not in payload]
    if missing:
        violations.append(f"stale evidence: missing fields: {', '.join(missing)}")
        return violations

    generated_at = parse_generated_at(payload.get("generated_at"))
    if generated_at is None:
        violations.append("stale evidence: generated_at is missing or not ISO-8601")
    elif generated_at.tzinfo is None:
        violations.append("stale evidence: generated_at must be timezone-aware")

    status = payload.get("status")
    if status not in {"pass", "fail"}:
        violations.append("stale evidence: status must be pass or fail")

    commands = payload.get("commands")
    if not isinstance(commands, list) or not commands:
        violations.append("stale evidence: commands must be a non-empty list")
    else:
        for index, command in enumerate(commands):
            if (
                not isinstance(command, dict)
                or "command" not in command
                or "exit_code" not in command
            ):
                violations.append(f"stale evidence: commands[{index}] missing command/exit_code")

    test_count = payload.get("test_count")
    if not isinstance(test_count, dict) or not {"passed", "failed", "skipped"} <= set(test_count):
        violations.append("stale evidence: test_count must include passed/failed/skipped")

    expected_hash = content_hash(payload)
    actual_hash = payload.get("content_hash")
    if actual_hash != expected_hash:
        violations.append("stale evidence: content_hash mismatch; file looks hand-edited")

    if root is not None:
        current = git_commit(root)
        base_commit = payload.get("base_commit")
        if current != "unknown" and base_commit not in {current, "unknown"}:
            violations.append(f"stale evidence: base_commit {base_commit} does not match {current}")
    return violations


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for evidence export/validation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate an evidence file instead of writing one.",
    )
    parser.add_argument(
        "--evidence",
        type=Path,
        default=None,
        help="Evidence JSON to validate when --check is set.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Repository root used for stale-commit comparison.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Validate or report the evidence-export interface."""
    args = parse_args(argv)
    if not args.check:
        print("use scripts/verify_package.py to generate evidence", file=sys.stderr)
        return 2
    if args.evidence is None:
        print("--evidence is required with --check", file=sys.stderr)
        return 2
    if not args.evidence.is_file():
        print(f"missing evidence: {args.evidence}", file=sys.stderr)
        return 1
    try:
        payload = json.loads(args.evidence.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"stale evidence: invalid JSON: {exc}", file=sys.stderr)
        return 1
    if not isinstance(payload, dict):
        print("stale evidence: root must be an object", file=sys.stderr)
        return 1
    root = args.root.resolve() if args.root is not None else None
    violations = validate_evidence(payload, root=root)
    if violations:
        for violation in violations:
            print(violation, file=sys.stderr)
        return 1
    print("evidence is current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
