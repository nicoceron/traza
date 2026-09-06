"""Validate and package an existing count/presence audit; never infer semantics.

No network. The recovery checkpoint is derived after the source run, not evidence
that the older profiler checkpointed live. Intermediate retry attempts were not
retained by that profiler and are explicitly unavailable.
"""

import argparse
import gzip
import hashlib
import json
import re
from pathlib import Path

from cpdi_contracts import canonical_json_dumps, canonical_json_hash


def require(condition):
    if not condition:
        raise ValueError("PRESENCE_RECEIPT_VALIDATION_FAILED")


def package(alignment: Path, source: Path, output: Path):
    assignment = json.loads(alignment.read_text())
    receipt = json.loads(source.read_text())
    expected = set(assignment["missing_prior_profiles"])
    rows = receipt["records"]
    require(receipt["raw_values_retained"] is False and receipt["scratch_removed"] is True)
    require(receipt["alignment_sha256"] == hashlib.sha256(alignment.read_bytes()).hexdigest())
    require(len(rows) == len(expected) == len({r["dataset_id"] for r in rows}))
    require({r["dataset_id"] for r in rows} == expected)
    allowed = {
        "dataset_id",
        "status",
        "total_rows",
        "fields",
        "body_sha256",
        "observed_at",
        "request_url",
        "query",
        "review_required",
        "semantic_status",
        "auto_usable",
        "code",
    }
    for row in rows:
        require(not (row.keys() - allowed))
        require(row["review_required"] is True and row["auto_usable"] is False)
        if row["status"] == "presence_profile_complete":
            require(row["semantic_status"] == "unknown_pending_semantic_review")
            require(re.fullmatch(r"[a-f0-9]{64}", row["body_sha256"]))
            require(
                row["request_url"] == f"https://www.datos.gov.co/resource/{row['dataset_id']}.json"
            )
            require(row["total_rows"] >= 0)
            for field in row["fields"]:
                require(set(field) == {"name", "non_null_count", "null_count"})
                require(field["non_null_count"] >= 0 and field["null_count"] >= 0)
                require(field["non_null_count"] + field["null_count"] == row["total_rows"])
            expected_select = "count(*) as total," + ",".join(
                f"count({f['name']}) as f{i}" for i, f in enumerate(row["fields"])
            )
            require(row["query"] == [["$select", expected_select], ["$limit", "1"]])
        else:
            require(row["status"] == "blocked" and row["code"])
    output.mkdir(parents=True, exist_ok=True)

    def dump(name, value):
        (output / name).write_text(json.dumps(value, indent=2) + "\n")

    dump("source-receipt.json", receipt)

    with (output / "presence-receipts.jsonl.gz").open("wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as stream:
            for row in rows:
                stream.write((canonical_json_dumps(row) + "\n").encode())
    dump(
        "checkpoint.json",
        {
            "kind": "post_run_recovery_checkpoint",
            "records": {
                r["dataset_id"]: {"status": r["status"], "receipt_sha256": canonical_json_hash(r)}
                for r in rows
            },
        },
    )
    failures = [r for r in rows if r["status"] != "presence_profile_complete"]
    dump(
        "errors.json",
        {
            "final_failures": failures,
            "intermediate_retry_attempts": None,
            "limitation": (
                "Older profiler retained final outcomes only; "
                "no claim of zero intermediate failures."
            ),
        },
    )
    # Independent read-back of framing, count, per-record hashes and error parity.
    with gzip.open(output / "presence-receipts.jsonl.gz", "rt") as stream:
        restored = [json.loads(line) for line in stream]
    checkpoint = json.loads((output / "checkpoint.json").read_text())["records"]
    require(restored == rows)
    require(
        all(
            checkpoint[r["dataset_id"]]["receipt_sha256"] == canonical_json_hash(r)
            for r in restored
        )
    )
    require(json.loads((output / "errors.json").read_text())["final_failures"] == failures)
    manifest = {
        "version": "supplemental-presence-package/1",
        "dataset_ids": sorted(expected),
        "records": len(rows),
        "final_failures": len(failures),
        "source_receipt_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "artifacts": {
            name: hashlib.sha256((output / name).read_bytes()).hexdigest()
            for name in (
                "presence-receipts.jsonl.gz",
                "checkpoint.json",
                "errors.json",
                "source-receipt.json",
            )
        },
        "validation": "PASS",
        "semantic_review_complete": False,
        "auto_usable": False,
        "raw_values_retained": False,
    }
    dump("manifest.json", manifest)
    (output / "REPORT.md").write_text(
        f"# Supplemental count/presence receipts\n\n{len(rows)} exact assigned IDs; "
        f"{len(failures)} final failures. Framing, count, hashes, queries and checkpoint "
        "parity PASS. No raw row values retained.\n\nThese checks establish accessibility "
        "and non-null field counts, not semantic meaning or valid joins. Original "
        "normalized audit remains unchanged. The post-run recovery checkpoint cannot "
        "recover unrecorded intermediate retry events.\n"
    )
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("alignment", "source", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(package(args.alignment, args.source, args.output)))
