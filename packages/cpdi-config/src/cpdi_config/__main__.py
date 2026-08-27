"""Command-line export/check entry point for the P02 settings contract."""

from __future__ import annotations

import argparse
from pathlib import Path

from cpdi_config.export import canonical_contract_bytes, contract_sha256, write_contract

REPO_ROOT = Path(__file__).resolve().parents[4]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["export-contract"])
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "contracts" / "config" / "settings-v1.json",
    )
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    expected = canonical_contract_bytes()
    if args.check:
        if not args.output.is_file() or args.output.read_bytes() != expected:
            print(f"settings contract is stale: {args.output}")
            return 1
    else:
        write_contract(args.output)
    print(f"settings contract sha256: {contract_sha256()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
