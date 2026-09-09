"""Published DANE annex indicators. No respondent records or sample estimators.

Read-only workbook parsing uses openpyxl (XLSX) and xlrd (XLS). Network work is
explicitly opted into and uses P07; ordinary consumers read the retained JSON.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from cpdi_source_web.household_indicators import (
    PINNED_HASHES,
    SOURCES,
    VERSION,
    assemble_household_indicators_from_cells as _assemble,
    build_household_indicators as _build_household_indicators,
    build_publications as _build_publications,
    cell_coordinates as _coordinates,
    egit_publication_id,
    load_household_indicators as _load_household_indicators,
    validate_household_manifest_files as _validate_manifest_files,
)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "releases/native_stack_r1/data/household-indicators"


def build_household_indicators(output=DEFAULT_OUTPUT):
    return _build_household_indicators(output)


def build_publications(output=DEFAULT_OUTPUT):
    return _build_publications(output)


def load_household_indicators(output=DEFAULT_OUTPUT):
    return _load_household_indicators(output)


def extract(output=DEFAULT_OUTPUT):
    """Extract only reviewed published cells. Fail closed on any changed input workbook."""
    output = Path(output)
    acquisition = json.loads((output / "acquisition.json").read_text())
    receipts = {r["key"]: r for r in acquisition}
    evidence = {"version": VERSION, "sources": {}}
    books, matrices = {}, {}
    try:
        for key, source in SOURCES.items():
            path = output / ".scratch" / (key + Path(source["url"]).suffix)
            if (
                _sha(path) != PINNED_HASHES[key]
                or receipts[key]["source_sha256"] != PINNED_HASHES[key]
            ):
                raise ValueError("SOURCE_PIN_MISMATCH")
            books[key] = Annex(path)
            evidence["sources"][key] = {
                **source,
                "key": key,
                "source_sha256": PINNED_HASHES[key],
                "bytes": receipts[key]["bytes"],
                "retrieved_at": receipts[key]["retrieved_at"],
                "cells": {},
            }

        def get(key, sheet, ref):
            if (key, sheet) not in matrices:
                matrices[key, sheet] = books[key].cells(sheet, max_row=140, max_col=90)
            r, c = _coordinates(ref)
            value = matrices[key, sheet][r][c]
            if value is None or value == "":
                raise ValueError(f"EMPTY_REQUIRED_CELL:{key}:{sheet}:{ref}")
            evidence["sources"][key]["cells"].setdefault(sheet, {})[ref] = value
            return value

        result = _assemble(get)
        # Re-open each original and independently compare every exported value cell.
        verified = 0
        for key, source in SOURCES.items():
            other = Annex(books[key].path)
            try:
                sheets = {}
                for row in result["rows"]:
                    if row["source_url"] != source["url"]:
                        continue
                    loc = row["source_locator"]
                    if loc["worksheet"] not in sheets:
                        sheets[loc["worksheet"]] = other.cells(loc["worksheet"], 140, 90)
                    r, c = _coordinates(loc["cell"])
                    if row["value"] != sheets[loc["worksheet"]][r][c]:
                        raise ValueError("WORKBOOK_VALUE_RECHECK_FAILED")
                    verified += 1
            finally:
                other.close()
        _write_json(output / "cell-evidence.json", evidence)
        result = build_household_indicators(output)
        _write_live_rows(output, result)
        verification = {
            "version": VERSION,
            "status": "passed",
            "verified_at": datetime.now(UTC).isoformat(),
            "actual_workbook_value_cells_reopened_and_checked": verified,
            "network_requests": len(acquisition),
            "live_ui_rows": sum(r["study_id"] is not None for r in result["rows"]),
            "unbound_egit_2026_rows_excluded_from_ui": 0,
            "unbound_anda_publication_rows": sum(r["unbound_anda"] for r in result["rows"]),
            "download_bytes": sum(r["bytes"] for r in acquisition),
            "source_errors": [],
            "families": {
                s["family"]: sum(r["family"] == s["family"] for r in result["rows"])
                for s in SOURCES.values()
            },
            "no_microdata_or_synthetic_rows": True,
            "raw_workbooks_removed": False,
        }
        _write_json(output / "verification.json", verification)
        _write_manifest(output)
        load_household_indicators(output)
    finally:
        for book in books.values():
            book.close()
    print(
        json.dumps(
            {
                "rows": len(result["rows"]),
                "families": verification["families"],
                "status": verification["status"],
            }
        )
    )


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _write_manifest(output):
    counts = {
        "cell-evidence.json": len(SOURCES),
        "acquisition.json": len(SOURCES),
        "verification.json": 1,
        "study-bindings.json": 6,
        "publications.json": 1,
        "indicators.jsonl.gz": len(build_household_indicators(output)["rows"]),
    }
    _write_json(
        output / "manifest.json",
        {
            "version": VERSION,
            "status": "verified_published_aggregates_partial_coverage",
            "files": {
                name: {"sha256": _sha(output / name), "records": count}
                for name, count in counts.items()
            },
        },
    )


def _write_live_rows(output, result):
    registry = ROOT / "releases/native_stack_r1/data/survey-discovery/studies.jsonl.gz"
    required = {
        "566": "DANE-DIMPE-ENPH-2016-2017",
        "909": "DANE-DIMPE-ENTIC-H-2024",
        "905": "DANE-DIMPE-ECV-2025",
        "743": "DANE-DIMPE-EM-2021",
        "914": "DANE-DIMPE-EMICRON-2025",
        "864": "DANE-DIMPE-EGIT-2024",
    }
    selected = []
    with gzip.open(registry, "rt") as stream:
        for ordinal, line in enumerate(stream, 1):
            row = json.loads(line)
            sid = str(row["study_id"])
            if sid in required:
                if row["idno_untrusted"] != required[sid]:
                    raise ValueError("REGISTRY_STUDY_WAVE_MISMATCH")
                selected.append(
                    {
                        "study_id": sid,
                        "idno": row["idno_untrusted"],
                        "title": row["title_untrusted"],
                        "metadata_url": row["metadata_url"],
                        "registry_record_ordinal": ordinal,
                        "registry_provenance": row["provenance"],
                    }
                )
    if {r["study_id"] for r in selected} != set(required):
        raise ValueError("MISSING_REQUIRED_STUDY")
    _write_json(
        output / "study-bindings.json",
        {
            "version": VERSION,
            "registry_sha256": _sha(registry),
            "registry_path": str(registry.relative_to(ROOT)),
            "bindings": selected,
            "unbound": [{"family": "EGIT", "period": "2026-Q1", "study_id": None}],
        },
    )
    _write_indicator_publication_files(output, result)


def _write_indicator_publication_files(output, result):
    _write_json(output / "publications.json", build_publications(output))
    encoded = "".join(
        json.dumps(r, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
        for r in result["rows"]
    ).encode()
    (output / "indicators.jsonl.gz").write_bytes(gzip.compress(encoded, mtime=0))


def publish_retained(output=DEFAULT_OUTPUT):
    """Add publication identities offline; preserve ANDA binding and raw source receipts."""
    output = Path(output)
    _validate_manifest_files(output)
    result = build_household_indicators(output)
    new_rows = {r["indicator_id"]: r for r in result["rows"]}
    with gzip.open(output / "indicators.jsonl.gz", "rt") as stream:
        prior_rows = [json.loads(line) for line in stream]
    for prior in prior_rows:
        current = new_rows[prior["indicator_id"]]
        if any(current[k] != value for k, value in prior.items()):
            raise ValueError("EXISTING_INDICATOR_CHANGED")
    bindings_sha = _sha(output / "study-bindings.json")
    _write_indicator_publication_files(output, result)
    verification = json.loads((output / "verification.json").read_text())
    verification.update(
        live_ui_rows=len(result["rows"]),
        unbound_egit_2026_rows_excluded_from_ui=0,
        unbound_anda_publication_rows=6,
        publication_identity_extension={
            "network_requests": 0,
            "source": "existing_hash_pinned_cell_receipts",
            "prior_runtime_rows_preserved": len(prior_rows),
            "anda_bindings_sha256_unchanged": bindings_sha,
            "runtime_publication_integration": "pending_main_verification",
        },
    )
    _write_json(output / "verification.json", verification)
    _write_manifest(output)
    load_household_indicators(output)
    if _sha(output / "study-bindings.json") != bindings_sha:
        raise ValueError("ANDA_BINDINGS_CHANGED")
    print(json.dumps({"rows": len(result["rows"]), "publication_id": egit_publication_id()}))


def remove_verified_workbooks(output=DEFAULT_OUTPUT):
    """Delete only the six exact pinned temporary annexes after successful receipt replay."""
    output = Path(output)
    load_household_indicators(output)
    paths = [output / ".scratch" / (k + Path(s["url"]).suffix) for k, s in SOURCES.items()]
    for key, path in zip(SOURCES, paths, strict=True):
        if _sha(path) != PINNED_HASHES[key]:
            raise ValueError("REFUSE_TO_DELETE_UNRECOGNIZED_INPUT")
    for path in paths:
        path.unlink()
    (output / ".scratch").rmdir()
    verification = json.loads((output / "verification.json").read_text())
    verification["raw_workbooks_removed"] = True
    _write_json(output / "verification.json", verification)
    _write_manifest(output)
    load_household_indicators(output)


def _sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


async def acquire(output):
    """Six published annexes only: 8 MB each, 30 MB total, 1 rps, one attempt."""
    from cpdi_contracts import FetchRequest, HostPolicy, RunContext, utc_now
    from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient

    class Clock:
        def now_utc(self):
            return utc_now()

    output.mkdir(parents=True, exist_ok=True)
    if (output / "acquisition.json").exists():
        raise ValueError("ACQUISITION_EXISTS_NO_IMPLICIT_REDOWNLOAD")
    scratch = output / ".scratch"
    scratch.mkdir(mode=0o700, exist_ok=True)
    receipts = []
    policy = HostPolicy(
        host_policy_id="household-published-annexes/1",
        allowed_hosts={"www.dane.gov.co"},
        allowed_schemes={"https"},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        retryable_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1,
        burst=1,
        max_response_bytes=8_000_000,
        max_attempts=1,
        connect_timeout_seconds=15,
        read_timeout_seconds=45,
        retryable_status_codes={429, 500, 502, 503, 504},
        user_agent="cpdi-household-annexes/1",
    )
    with tempfile.TemporaryDirectory(prefix="p07-", dir=scratch) as spool:
        client = ManagedHttpClient(HostPolicyRegistry([policy]), Path(spool), clock=Clock())
        try:
            for key, source in SOURCES.items():
                remaining = 30_000_000 - sum(r.get("bytes", 0) for r in receipts)
                receipt = {
                    "key": key,
                    **source,
                    "retrieved_at": utc_now().isoformat(),
                    "transport": "P07 ManagedHttpClient",
                    "attempts": 1,
                }
                receipts.append(receipt)
                fetched = None
                try:
                    request = FetchRequest(
                        source_system_id="dane-published-annexes",
                        asset_id=key,
                        url=source["url"],
                        method="GET",
                        host_policy_id=policy.host_policy_id,
                        max_response_bytes=min(8_000_000, remaining),
                        idempotency_key="household-" + key,
                        expected_content_types=[
                            "application/vnd.ms-excel",
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            "application/octet-stream",
                        ],
                    )
                    async with asyncio.timeout(60):
                        fetched = await client.fetch(
                            request,
                            RunContext(
                                trace_id="household-annexes",
                                pipeline_run_id="household-annexes",
                                package_id="P07",
                                idempotency_key=request.idempotency_key,
                                requested_by="household-sidecar",
                                dry_run=False,
                            ),
                        )
                    receipt.update(
                        status_code=fetched.observation.status_code,
                        bytes=fetched.size_bytes,
                        source_sha256=fetched.sha256.hex_digest,
                        content_type=fetched.detected_content_type,
                    )
                    if fetched.observation.status_code != 200:
                        raise ValueError("SOURCE_HTTP_ERROR")
                    dest = scratch / (key + Path(source["url"]).suffix)
                    shutil.copyfile(fetched.local_spool_path, dest)
                    receipt["status"] = "downloaded_temporary"
                except Exception as error:
                    receipt.update(status="failed", error_type=type(error).__name__)
                    if hasattr(error, "to_error_detail"):
                        receipt["error_code"] = error.to_error_detail().code
                finally:
                    if fetched is not None:
                        fetched.local_spool_path.unlink(missing_ok=True)
                    (output / "acquisition.json").write_text(json.dumps(receipts, indent=2) + "\n")
                await asyncio.sleep(1)
        finally:
            await client.close()
    print(json.dumps(receipts))


class Annex:
    """Read only. Use explicit sheet and cells, never positional guesses across vintages."""

    def __init__(self, path):
        self.path = Path(path)
        self.xls = self.path.suffix == ".xls"
        if self.xls:
            import xlrd

            self.book = xlrd.open_workbook(str(path), on_demand=True)
            self.names = self.book.sheet_names()
        else:
            import openpyxl

            self.book = openpyxl.load_workbook(path, read_only=True, data_only=True)
            self.names = self.book.sheetnames

    def cells(self, sheet, max_row=60, max_col=16):
        if self.xls:
            s = self.book.sheet_by_name(sheet)
            return [
                [s.cell_value(r, c) for c in range(min(s.ncols, max_col))]
                for r in range(min(s.nrows, max_row))
            ]
        return [
            [c.value for c in row]
            for row in self.book[sheet].iter_rows(max_row=max_row, max_col=max_col)
        ]

    def close(self):
        if self.xls:
            self.book.release_resources()
        else:
            self.book.close()


def inspect_annex(path, sheet=None):
    annex = Annex(path)
    try:
        print(json.dumps({"sheets": annex.names}, ensure_ascii=False))
        name = sheet or annex.names[0]
        for n, row in enumerate(annex.cells(name), 1):
            if any(v is not None and v != "" for v in row):
                print(n, json.dumps(row, ensure_ascii=False, default=str))
    finally:
        annex.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--acquire", action="store_true")
    parser.add_argument("--inspect", type=Path)
    parser.add_argument("--sheet")
    parser.add_argument("--extract", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--publish-retained", action="store_true")
    parser.add_argument("--remove-verified-workbooks", action="store_true")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if args.acquire:
        asyncio.run(acquire(args.output))
    elif args.inspect:
        inspect_annex(args.inspect, args.sheet)
    elif args.extract:
        extract(args.output)
    elif args.publish_retained:
        publish_retained(args.output)
    elif args.remove_verified_workbooks:
        remove_verified_workbooks(args.output)
    elif args.verify:
        result = load_household_indicators(args.output)
        print(
            json.dumps(
                {
                    "version": result["version"],
                    "rows": len(result["rows"]),
                    "status": result["status"],
                }
            )
        )
