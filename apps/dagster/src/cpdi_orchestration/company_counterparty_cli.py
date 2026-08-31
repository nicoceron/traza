"""Run one bounded company-counterparty retrieval through the configured P21 runtime."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from cpdi_contracts import ContractViolation
from cpdi_orchestration.runtime import load_configured_resources

_MAX_IDENTIFIER_BYTES = 128


def _identifier(path: Path) -> str:
    if not path.is_absolute():
        raise ContractViolation(
            "Company identifier file must be absolute.",
            code="COMPANY_COUNTERPARTY_IDENTIFIER_FILE_INVALID",
        )
    try:
        descriptor = path.stat()
        payload = path.read_bytes()
    except OSError:
        raise ContractViolation(
            "Company identifier file is unavailable.",
            code="COMPANY_COUNTERPARTY_IDENTIFIER_FILE_INVALID",
        ) from None
    if (
        path.is_symlink()
        or not path.is_file()
        or descriptor.st_mode & 0o077
        or not 0 < len(payload) <= _MAX_IDENTIFIER_BYTES
    ):
        raise ContractViolation(
            "Company identifier file is invalid.",
            code="COMPANY_COUNTERPARTY_IDENTIFIER_FILE_INVALID",
        )
    try:
        value = payload.decode("ascii").strip()
    except UnicodeDecodeError:
        raise ContractViolation(
            "Company identifier file is invalid.",
            code="COMPANY_COUNTERPARTY_IDENTIFIER_FILE_INVALID",
        ) from None
    if not value:
        raise ContractViolation(
            "Company identifier file is empty.",
            code="COMPANY_COUNTERPARTY_IDENTIFIER_FILE_INVALID",
        )
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nit-file", type=Path, required=True)
    parser.add_argument("--period-start", type=date.fromisoformat, required=True)
    parser.add_argument("--period-end", type=date.fromisoformat, required=True)
    parser.add_argument("--refresh-catalog", action="store_true")
    parser.add_argument("--max-rows", type=int, default=5_000)
    parser.add_argument("--max-bytes", type=int, default=25_000_000)
    return parser


def run(argv: Sequence[str] | None = None) -> dict[str, Any]:
    args = _parser().parse_args(argv)
    company_nit = _identifier(args.nit_file)
    request_seed = "\0".join(
        (company_nit, args.period_start.isoformat(), args.period_end.isoformat())
    )
    request_hash = hashlib.sha256(request_seed.encode("ascii")).hexdigest()
    run_id = f"company-counterparty-{request_hash[:24]}"
    context = {
        "pipeline_run_id": run_id,
        "trace_id": run_id,
        "idempotency_key": f"company-counterparty:{request_hash[:40]}",
        "requested_by": os.environ.get("CPDI_REQUESTED_BY", "company-counterparty-cli"),
    }
    resources = load_configured_resources()
    scan: dict[str, Any] | None = None
    if args.refresh_catalog:
        result = resources.ingestion.discovery.run_stage(
            "catalog/source_scan",
            {
                **context,
                "source_system_id": "socrata-www-datos-gov-co",
                "seed": "www.datos.gov.co",
                "max_items": 10_000,
            },
        )
        scan = {
            "scan_run_id": str(result.scan.scan_run_id),
            "discovered_count": int(result.discovered_count),
            "terminal": bool(result.terminal),
            "warning_codes": sorted(str(item) for item in result.warnings),
        }
        if not result.terminal:
            raise ContractViolation(
                "Socrata catalog scan did not reach its terminal cursor.",
                code="COMPANY_COUNTERPARTY_CATALOG_SCAN_INCOMPLETE",
            )
    result = resources.metrics.run_stage(
        "company/counterparty",
        {
            **context,
            "allow_live_network": True,
            "request": {
                "request_id": run_id,
                "company_nit": company_nit,
                "period_start": args.period_start.isoformat(),
                "period_end": args.period_end.isoformat(),
                "max_rows": args.max_rows,
                "max_bytes": args.max_bytes,
                "max_pages": 1,
            },
        },
    )
    return {"catalog_scan": scan, "company_counterparty": result}


def main(argv: Sequence[str] | None = None) -> int:
    try:
        result = run(argv)
    except ContractViolation as error:
        print(
            json.dumps(
                {
                    "status": "failed",
                    "safe_error_code": error.to_error_detail().code,
                },
                sort_keys=True,
            )
        )
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":"), default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main", "run"]
