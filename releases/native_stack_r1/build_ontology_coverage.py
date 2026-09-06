"""Stream all current inventories into a source-identity-preserving review queue.

No network and no raw rows. Historical profiles and proposed joins remain
historical/review-only. Executable mappings are declared independently.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

from cpdi_contracts import canonical_json_hash


def records(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build(data: Path, audit: Path, output: Path, presence: Path | None = None):
    paths = {
        "socrata": data / "socrata-public-metadata-registry.jsonl.gz",
        "external": data / "external-metadata-registry.jsonl.gz",
        "profiles": audit / "normalized-datasets.jsonl.gz",
        "fields": audit / "normalized-fields.jsonl.gz",
        "candidates": audit / "normalized-semantic-candidates.jsonl.gz",
        "joins": audit / "normalized-joins.jsonl.gz",
    }
    profiles = {}
    for row in records(paths["profiles"]):
        if row["dataset_id"] in profiles:
            raise ValueError("ONTOLOGY_DUPLICATE_PROFILE")
        profiles[row["dataset_id"]] = row
    fields = Counter(row["dataset_id"] for row in records(paths["fields"]))
    candidates = Counter(row["dataset_id"] for row in records(paths["candidates"]))
    joins = Counter(row["left_dataset_id"] for row in records(paths["joins"]))
    presence_by_id = {}
    if presence:
        paths["supplemental_presence"] = presence
        receipt = json.loads(presence.read_text())
        if receipt["raw_values_retained"] is not False:
            raise ValueError("ONTOLOGY_RAW_VALUES_DENIED")
        for row in receipt["records"]:
            if (
                row["dataset_id"] in presence_by_id
                or row.get("auto_usable") is not False
                or row["review_required"] is not True
            ):
                raise ValueError("ONTOLOGY_PRESENCE_RECEIPT_INVALID")
            presence_by_id[row["dataset_id"]] = row
    output.mkdir(parents=True, exist_ok=True)
    mapping_file = data / "ontology-mappings.json"
    mappings = json.loads(mapping_file.read_text())
    mapping_by_id = {row["source_identity"]: row for row in mappings["mappings"]}
    current, seen = [], set()
    for family in ("socrata", "external"):
        for record in records(paths[family]):
            external_id = record["external_id"]
            identity = (
                f"www.datos.gov.co:{external_id}"
                if family == "socrata"
                else f"{record['source_system_id']}:{external_id}"
            )
            if identity in seen:
                raise ValueError("ONTOLOGY_DUPLICATE_CURRENT_IDENTITY")
            seen.add(identity)
            historical = profiles.get(external_id) if family == "socrata" else None
            mapping = mapping_by_id.get(identity)
            supplemental = presence_by_id.get(external_id) if family == "socrata" else None
            current.append(
                {
                    "source_identity": identity,
                    "external_id": external_id,
                    "source_system_id": record["source_system_id"],
                    "title_untrusted": str(record.get("title_untrusted") or "")[:400],
                    "catalog_record_sha256": canonical_json_hash(record),
                    "inspection_status": "historical_sample_profile"
                    if historical
                    else "not_profiled",
                    "historical_evidence_status": historical.get("evidence_status")
                    if historical
                    else None,
                    "historical_profile_sha256": historical.get("source_record_sha256")
                    if historical
                    else None,
                    "sample_rows_observed": historical.get("sample_rows_observed")
                    if historical
                    else None,
                    "historical_domains_unreviewed": historical.get("domains", ["unknown"])
                    if historical
                    else ["unknown"],
                    "observed_fields": fields[external_id] if historical else 0,
                    "semantic_candidates": candidates[external_id] if historical else 0,
                    "proposed_joins": joins[external_id] if historical else 0,
                    "mapping_ids": [mapping["mapping_id"]] if mapping else [],
                    "access_presence_status": supplemental["status"]
                    if supplemental
                    else "not_in_supplemental_batch",
                    "access_presence_receipt_sha256": canonical_json_hash(supplemental)
                    if supplemental
                    else None,
                    "access_presence_observed_at": supplemental.get("observed_at")
                    if supplemental
                    else None,
                    "access_presence_total_rows": supplemental.get("total_rows")
                    if supplemental
                    else None,
                    "workflow_status": "executable_projection"
                    if mapping
                    else "needs_review"
                    if historical
                    else "not_profiled",
                    "historical_candidates_auto_usable": False,
                    "review_required": True,
                }
            )
    current.sort(key=lambda row: row["source_identity"])
    target = output / "ontology-coverage.jsonl.gz"
    with (
        target.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed,
    ):
        for row in current:
            compressed.write(
                (
                    json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    + "\n"
                ).encode()
            )
    manifest = {
        "version": "ontology-coverage/1",
        "records": len(current),
        "artifact": target.name,
        "artifact_sha256": sha(target),
        "input_sha256": {name: sha(path) for name, path in paths.items()},
        "mapping_sha256": sha(mapping_file),
        "inspection_statuses": dict(Counter(row["inspection_status"] for row in current)),
        "workflow_statuses": dict(Counter(row["workflow_status"] for row in current)),
        "source_systems": dict(Counter(row["source_system_id"] for row in current)),
        "unmatched_mapping_sources": sorted(mapping_by_id.keys() - seen),
        "supplemental_presence_records": len(presence_by_id),
        "raw_rows_retained": False,
        "fresh_endpoint_audit": False,
        "historical_candidates_auto_promoted": False,
        "scope_note": (
            "Not profiled means absent from this historical content-audit corpus, "
            "not never examined anywhere. External records include catalog/service "
            "resources, not necessarily distinct tabular datasets."
        ),
    }
    (output / "ontology-coverage-manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    )
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--presence", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.data, args.audit, args.output, args.presence), ensure_ascii=False))
