from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path


def validate(output: Path) -> dict:
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    audit_path = output / "socrata-value-audit.jsonl.gz"
    ids = set()
    statuses: Counter[str] = Counter()
    sample_failures = []
    count_failures = []
    raw_value_policy_failures = []
    with gzip.open(audit_path, "rt", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            record = json.loads(line)
            dataset_id = record["dataset_id"]
            if dataset_id in ids:
                raise ValueError(f"duplicate dataset id {dataset_id} at line {line_number}")
            ids.add(dataset_id)
            statuses[record["status"]] += 1
            if not (record.get("sample_request") or {}).get("ok"):
                sample_failures.append(dataset_id)
            if not (record.get("count_request") or {}).get("ok"):
                count_failures.append(dataset_id)
            if (record.get("request_policy") or {}).get("raw_values_retained") is not False:
                raw_value_policy_failures.append(dataset_id)
    checks = {
        "records": len(ids),
        "unique_dataset_ids": len(ids),
        "status_counts": dict(sorted(statuses.items())),
        "sample_failures": sample_failures,
        "count_failures": count_failures,
        "raw_value_policy_failures": raw_value_policy_failures,
        "output_sha256": hashlib.sha256(audit_path.read_bytes()).hexdigest(),
    }
    failures = []
    if len(ids) != manifest["records_exported"]:
        failures.append("record_count_mismatch")
    if checks["status_counts"] != manifest["status_counts"]:
        failures.append("status_count_mismatch")
    if checks["output_sha256"] != manifest["output_sha256"]:
        failures.append("output_hash_mismatch")
    if sample_failures:
        failures.append(f"sample_failures:{len(sample_failures)}")
    if raw_value_policy_failures:
        failures.append(f"raw_value_policy_failures:{len(raw_value_policy_failures)}")
    report = {"status": "pass" if not failures else "fail", "checks": checks, "accepted_partial_boundary": {"count_failures": len(count_failures)}, "failures": failures}
    (output / "validation-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = validate(args.output)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
