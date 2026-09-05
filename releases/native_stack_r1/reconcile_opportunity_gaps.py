"""Reconcile inventory evidence without deleting sources or promoting semantics.

Inputs are read-only. Generated coverage contains hashes/counts, not sample rows.
The optional external correction is a deterministic reclassification preserving
the original verification receipts, not a new network verification.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from cpdi_contracts import canonical_json_hash
from cpdi_source_web import scoped_candidate
from releases.native_stack_r1.external_catalog_reconciliation import write_jsonl_gz


def records(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def sha(path):
    return hashlib.file_digest(Path(path).open("rb"), "sha256").hexdigest()


def align(current, old):
    prior = {r["dataset_id"]: r for r in old}
    result = []
    seen = set()
    for record in current:
        identifier = record["external_id"]
        if identifier in seen:
            raise ValueError("CURRENT_DATASET_ID_DUPLICATE")
        seen.add(identifier)
        profile = prior.get(identifier)
        source = record["source_metadata"]["literal"]["socrata_view"]
        result.append(
            {
                "dataset_id": identifier,
                "evidence_status": profile["evidence_status"]
                if profile
                else "not_previously_profiled",
                "semantic_domains": profile.get("domains", ["unknown"]) if profile else ["unknown"],
                "sample_rows_observed": profile.get("sample_rows_observed") if profile else None,
                "historical_profile_hash": profile.get("source_record_sha256") if profile else None,
                "missing_metadata_fields": [
                    k for k in ("description", "category", "licenseId") if not source.get(k)
                ],
                "exact_count_observed_at": record["source_metadata"].get("count_observed_at"),
                "review_required": True,
                "auto_usable": False,
            }
        )
    return {
        "records": result,
        "current_count": len(result),
        "prior_count": len(prior),
        "missing_prior_profiles": sorted(seen - prior.keys()),
        "historical_ids_absent_current": sorted(prior.keys() - seen),
        "status_counts": dict(Counter(r["evidence_status"] for r in result)),
        "unknown_semantic_domains": sum(r["semantic_domains"] == ["unknown"] for r in result),
        "policy": "counts_and_schema_do_not_certify_semantics_or_authorize_joins",
    }


def canonical_cdge(rows):
    identities = defaultdict(list)
    for ordinal, row in enumerate(rows, 1):
        key = (str(row.get("catalog")), str(row["item_id"]))
        identities[key].append({"ordinal": ordinal, "record_sha256": canonical_json_hash(row)})
    return [
        {
            "catalog": k[0],
            "item_id": k[1],
            "occurrences": v,
            "occurrence_count": len(v),
            "content_conflict": len({r["record_sha256"] for r in v}) > 1,
            "auto_delete": False,
            "canonical_identity_only": True,
        }
        for k, v in sorted(identities.items())
    ]


def correct_external(data):
    path = data / "external-metadata-manifest.json"
    manifest = json.loads(path.read_text())
    asset = data / manifest["assets"]["path"]
    if sha(asset) != manifest["assets"]["sha256"]:
        raise ValueError("INPUT_MANIFEST_HASH_MISMATCH")
    prior_hash = manifest["registry_sha256"]
    rows, changed = [], []
    for row in records(asset):
        resolution = row["source_metadata"].get("resolution")
        if resolution:
            candidates = resolution.get("candidates") or []
            revised = [scoped_candidate(c) for c in candidates]
            changes = sum(a != b for a, b in zip(candidates, revised, strict=True))
            if changes:
                resolution["candidates"] = revised
                resolution["scope_review"] = {
                    "version": "colombia-source-scope/1",
                    "excluded_candidates": changes,
                    "original_direct_candidate_count": resolution.get("direct_candidate_count"),
                    "prior_registry_sha256": prior_hash,
                    "reachability_is_not_relevance": True,
                }
                resolution["direct_candidate_count"] = max(
                    0, (resolution.get("direct_candidate_count") or 0) - changes
                )
                row["fingerprint_sha256"] = canonical_json_hash(
                    {k: v for k, v in row.items() if k != "fingerprint_sha256"}
                )
                changed.append({"external_id": row["external_id"], "excluded_candidates": changes})
        rows.append(row)
    if changed:
        generated = write_jsonl_gz(asset, rows)
        manifest["assets"]["sha256"] = generated["sha256"]
        manifest["evidence"]["scope_review_prior_registry_sha256"] = prior_hash
        core = {
            k: manifest[k]
            for k in (
                "contract_version",
                "sources",
                "assets",
                "errors",
                "evidence",
                "counts",
                "invariants",
            )
        }
        manifest["registry_sha256"] = canonical_json_hash(core)
        path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--correct-external", action="store_true")
    args = parser.parse_args()
    data = Path(__file__).parent / "data"
    current = data / "socrata-public-metadata-registry.jsonl.gz"
    old = args.audit_root / "outputs/normalized-intelligence-20260826/normalized-datasets.jsonl.gz"
    cdge = args.audit_root / "dane-cdge-catalog.jsonl.gz"
    result = align(records(current), records(old))
    result["inputs"] = {p.name: sha(p) for p in (current, old, cdge)}
    result["cdge_canonical_identities"] = canonical_cdge(records(cdge))
    result["external_scope_corrections"] = correct_external(data) if args.correct_external else []
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(
        json.dumps(
            {k: v for k, v in result.items() if k not in {"records", "cdge_canonical_identities"}}
        )
    )


if __name__ == "__main__":
    main()
