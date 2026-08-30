#!/usr/bin/env python3
"""Repair ANDA samples for nested archives and formats added after the first pass."""

from __future__ import annotations

import argparse
import gzip
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from extract_dane_corpora import PublicHttp, process_data_file


RECOVERABLE_FORMATS = {"zip", "parquet", "sas7bdat", "xlsx", "xlsm", "xls", "rar", "sas", "stata", "cvs", ""}


def needs_repair(data_file: dict, only_formats: set[str] | None = None) -> bool:
    members = data_file.get("members", [])
    if only_formats is not None:
        return any(member.get("format") in only_formats for member in members)
    return bool(
        any(member.get("format") in RECOVERABLE_FORMATS for member in members)
        or any(member.get("error") or member.get("status") for member in members)
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=Path("dane-anda-studies.jsonl.gz"))
    parser.add_argument("--output", type=Path, default=Path("dane-anda-studies-repaired.jsonl.gz"))
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--temp-dir", type=Path, default=Path("/tmp/dane-anda-repair"))
    parser.add_argument("--only-formats", nargs="*", default=None)
    args = parser.parse_args()

    records = []
    jobs = []
    with gzip.open(args.input, "rt", encoding="utf-8") as handle:
        for record in map(json.loads, handle):
            records.append(record)
            for index, data_file in enumerate(record.get("data_files", [])):
                if needs_repair(data_file, set(args.only_formats) if args.only_formats is not None else None):
                    jobs.append((record["study_id"], index, data_file))

    http = PublicHttp()
    repaired = 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        future_map = {
            pool.submit(process_data_file, http, study_id, data_file, args.temp_dir): (study_id, index)
            for study_id, index, data_file in jobs
        }
        for future in as_completed(future_map):
            study_id, index = future_map[future]
            replacement = future.result()
            for record in records:
                if record["study_id"] == study_id:
                    record["data_files"][index] = replacement
                    repaired += 1
                    break

    with gzip.open(args.output, "wt", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

    print(json.dumps({"input": str(args.input.resolve()), "output": str(args.output.resolve()), "records": len(records), "repair_jobs": len(jobs), "repaired": repaired}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
