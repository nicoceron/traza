"""CLI entry point for cpdi-contracts schema and fixture tooling.

Usage::

    python -m cpdi_contracts.cli generate-schemas
    python -m cpdi_contracts.cli generate-arrow-schemas
    python -m cpdi_contracts.cli generate-fixtures
    python -m cpdi_contracts.cli run-fixtures
    python -m cpdi_contracts.cli check-compatibility

All commands accept ``--root`` to override the repository root (defaults to
the git workspace root inferred from the package location).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from cpdi_contracts.compatibility import check_compatibility, has_breaking_changes
from cpdi_contracts.schema_export import (
    arrow_directory_hash,
    generate_arrow_schemas,
    generate_json_schemas,
    json_schema_directory_hash,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


def _default_root() -> Path:
    """Return the repository root inferred from this file's location."""
    return REPO_ROOT


def cmd_generate_schemas(args: argparse.Namespace) -> int:
    """Generate JSON schema files under contracts/jsonschema/."""
    root = Path(args.root)
    output_dir = root / "contracts" / "jsonschema"
    written = generate_json_schemas(output_dir)
    digest = json_schema_directory_hash(output_dir)
    print(f"wrote {len(written)} JSON schema files to {output_dir}")
    print(f"directory sha256: {digest}")
    return 0


def cmd_generate_arrow_schemas(args: argparse.Namespace) -> int:
    """Generate PyArrow schema files and manifest under contracts/arrow/."""
    root = Path(args.root)
    output_dir = root / "contracts" / "arrow"
    written = generate_arrow_schemas(output_dir)
    digest = arrow_directory_hash(output_dir)
    print(f"wrote {len(written)} Arrow schema files to {output_dir}")
    print(f"directory sha256: {digest}")
    return 0


def cmd_generate_fixtures(args: argparse.Namespace) -> int:
    """Generate golden valid and invalid fixtures under fixtures/contracts/."""
    from cpdi_contracts.fixtures import generate_fixtures

    root = Path(args.root)
    valid_dir = root / "fixtures" / "contracts" / "valid"
    invalid_dir = root / "fixtures" / "contracts" / "invalid"
    valid_paths, invalid_paths = generate_fixtures(valid_dir, invalid_dir)
    print(f"wrote {len(valid_paths)} valid fixtures to {valid_dir}")
    print(f"wrote {len(invalid_paths)} invalid fixtures to {invalid_dir}")
    return 0


def cmd_run_fixtures(args: argparse.Namespace) -> int:
    """Validate all golden fixtures: valid ones deserialize, invalid ones raise."""
    from cpdi_contracts.fixtures import iter_invalid_fixtures, iter_valid_fixtures

    root = Path(args.root)
    valid_dir = root / "fixtures" / "contracts" / "valid"
    invalid_dir = root / "fixtures" / "contracts" / "invalid"
    from pydantic import TypeAdapter, ValidationError

    failures = 0
    for name, contract, payload in iter_valid_fixtures(valid_dir):
        try:
            TypeAdapter(contract).validate_python(payload)
        except Exception as exc:
            print(f"VALID FIXTURE FAILED: {name}: {exc}", file=sys.stderr)
            failures += 1

    for name, contract, payload, _kind in iter_invalid_fixtures(invalid_dir):
        try:
            TypeAdapter(contract).validate_python(payload)
            print(f"INVALID FIXTURE NOT REJECTED: {name}", file=sys.stderr)
            failures += 1
        except ValidationError:
            pass

    total = len(list(iter_valid_fixtures(valid_dir))) + len(
        list(iter_invalid_fixtures(invalid_dir))
    )
    if failures:
        print(f"{failures} fixture failure(s) out of {total}", file=sys.stderr)
        return 1
    print(f"all {total} golden fixtures passed")
    return 0


def cmd_check_compatibility(args: argparse.Namespace) -> int:
    """Compare current schemas against a baseline directory."""
    root = Path(args.root)
    current_dir = Path(args.current) if args.current else root / "contracts" / "jsonschema"
    baseline_dir = Path(args.baseline)
    if not baseline_dir.is_dir():
        print(f"baseline directory not found: {baseline_dir}", file=sys.stderr)
        return 2
    changes = check_compatibility(baseline_dir, current_dir)
    report = [
        {"model": change.model, "kind": change.kind, "description": change.description}
        for change in changes
    ]
    print(json.dumps(report, indent=2, sort_keys=True))
    if has_breaking_changes(changes):
        print(
            f"{sum(1 for c in changes if c.kind == 'breaking')} breaking change(s) detected",
            file=sys.stderr,
        )
        return 1
    print(f"{len(changes)} additive change(s), 0 breaking")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="cpdi_contracts.cli",
        description="Deterministic schema and fixture tooling for cpdi-contracts.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Repository root (default: inferred workspace root).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("generate-schemas", help="Generate JSON schemas to contracts/jsonschema/.")
    sub.add_parser("generate-arrow-schemas", help="Generate Arrow schemas to contracts/arrow/.")
    sub.add_parser("generate-fixtures", help="Generate golden fixtures to fixtures/contracts/.")
    sub.add_parser("run-fixtures", help="Validate all golden fixtures.")

    compat = sub.add_parser(
        "check-compatibility", help="Compare current schemas against a baseline."
    )
    compat.add_argument(
        "--baseline",
        type=Path,
        required=True,
        help="Baseline JSON schema directory.",
    )
    compat.add_argument(
        "--current",
        type=Path,
        default=None,
        help="Current JSON schema directory (default: contracts/jsonschema).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Dispatch CLI subcommands."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.root is None:
        args.root = _default_root()
    args.root = Path(args.root).resolve()
    if args.command == "generate-schemas":
        return cmd_generate_schemas(args)
    if args.command == "generate-arrow-schemas":
        return cmd_generate_arrow_schemas(args)
    if args.command == "generate-fixtures":
        return cmd_generate_fixtures(args)
    if args.command == "run-fixtures":
        return cmd_run_fixtures(args)
    if args.command == "check-compatibility":
        return cmd_check_compatibility(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
