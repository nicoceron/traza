"""Independent exhaustive preimage verification for recovered legacy field links."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from releases.native_stack_r1.source_foundation_acceptance import digest, rows


def preimages(key: str) -> dict[str, str]:
    return {
        "utf8": hashlib.sha256(key.encode("utf-8")).hexdigest(),
        "json_string": hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest(),
    }


def verify(data: Path, audit: Path, component: Path) -> dict:
    batch_by_id = {
        r["dataset_id"]: r["batch_number"] for r in rows(audit / "normalized-datasets.jsonl.gz")
    }
    current = {}
    for resource in rows(data / "socrata-public-metadata-registry.jsonl.gz"):
        identity = resource["external_id"]
        columns = (
            resource.get("source_metadata", {})
            .get("literal", {})
            .get("socrata_view", {})
            .get("columns", [])
        )
        keys = [
            c["fieldName"]
            for c in columns
            if isinstance(c.get("fieldName"), str) and c["fieldName"]
        ]
        if identity in current or len(keys) != len(set(keys)):
            raise ValueError("INDEPENDENT_CURRENT_IDENTITY_DUPLICATE")
        current[identity] = keys
    lookup = {}
    for identity, keys in current.items():
        per_hash = defaultdict(list)
        for key in keys:
            for convention, value in preimages(key).items():
                per_hash[value].append((key, convention))
        lookup[identity] = per_hash
    old = {}
    proof, convention_counts, unmatched = {}, Counter(), Counter()
    for field in rows(audit / "normalized-fields.jsonl.gz"):
        key = (field["dataset_id"], field["source_field_key_sha256"])
        if key in old:
            raise ValueError("INDEPENDENT_HISTORICAL_IDENTITY_DUPLICATE")
        old[key] = field["evidence_hash"]
        matches = lookup.get(key[0], {}).get(key[1], [])
        if len(matches) > 1:
            raise ValueError("INDEPENDENT_HASH_PREIMAGE_AMBIGUOUS")
        if matches:
            api_key, convention = matches[0]
            proof[key] = (api_key, convention)
            convention_counts[(batch_by_id[key[0]], convention)] += 1
        else:
            unmatched[
                "current_resource_unmatched_field"
                if key[0] in current
                else "historical_only_resource_field"
            ] += 1
    observed, witnessed = set(), set()
    legacy_counts = Counter()
    for field in rows(component / "source-field-ledger.jsonl.gz"):
        if field.get("current_field_present") is not True:
            continue
        ds = field["dataset_id"]
        name = field["api_field_name"]
        identity = (ds, name)
        if identity in observed:
            raise ValueError("INDEPENDENT_CURRENT_FIELD_OUTPUT_DUPLICATE")
        observed.add(identity)
        if ds not in current or name not in current[ds]:
            raise ValueError("INDEPENDENT_CURRENT_FIELD_OUTPUT_UNEXPECTED")
        if field["source_field_key_sha256"] != preimages(name)["utf8"]:
            raise ValueError("INDEPENDENT_CANONICAL_FIELD_HASH_MISMATCH")
        if field.get("historical_evidence_available") is True:
            legacy = (
                field.get("historical_source_field_key_sha256") or field["source_field_key_sha256"]
            )
            historical_identity = (ds, legacy)
            if historical_identity not in proof or proof[historical_identity][0] != name:
                raise ValueError("INDEPENDENT_LEGACY_LINK_NOT_WITNESSED")
            if field["historical_field_evidence_sha256"] != old[historical_identity]:
                raise ValueError("INDEPENDENT_LEGACY_EVIDENCE_HASH_MISMATCH")
            witnessed.add(historical_identity)
            legacy_counts[proof[historical_identity][1]] += 1
    expected = {(ds, key) for ds, keys in current.items() for key in keys}
    if observed != expected or witnessed != set(proof):
        raise ValueError("INDEPENDENT_FIELD_LINK_COVERAGE_INCOMPLETE")
    reference_counts = {}
    for kind, old_name, new_name, id_key, dataset_key, field_key in (
        (
            "candidates",
            "normalized-semantic-candidates.jsonl.gz",
            "source-semantic-candidate-refs.jsonl.gz",
            "candidate_id",
            "dataset_id",
            "field_id",
        ),
        (
            "joins",
            "normalized-joins.jsonl.gz",
            "source-observed-join-refs.jsonl.gz",
            "join_id",
            "left_dataset_id",
            "left_field_id",
        ),
    ):
        original = {r[id_key]: r for r in rows(audit / old_name)}
        reference_seen, states = set(), Counter()
        for ref in rows(component / new_name):
            identity = ref[id_key]
            if identity not in original or identity in reference_seen:
                raise ValueError("INDEPENDENT_REFERENCE_IDENTITY_MISMATCH")
            reference_seen.add(identity)
            source = original[identity]
            ds, fid = source[dataset_key], source.get(field_key)
            if ref["dataset_id"] != ds or ref["evidence_sha256"] != source["evidence_hash"]:
                raise ValueError("INDEPENDENT_REFERENCE_EVIDENCE_MISMATCH")
            dataset_scope = kind == "candidates" and not fid
            legacy_key = fid.rsplit(":", 1)[-1] if fid else None
            match = proof.get((ds, legacy_key))
            orphan = not (match or (dataset_scope and ds in batch_by_id))
            if ref["orphan_evidence"] is not orphan or ref["current_field_present"] is not bool(
                match
            ):
                raise ValueError("INDEPENDENT_REFERENCE_SCOPE_MISMATCH")
            if dataset_scope and ref.get("candidate_scope") != "dataset":
                raise ValueError("INDEPENDENT_DATASET_CANDIDATE_MISCLASSIFIED")
            if match and ref["api_field_name"] != match[0]:
                raise ValueError("INDEPENDENT_REFERENCE_PREIMAGE_MISMATCH")
            if ref["auto_usable"] is not False or ref["review_required"] is not True:
                raise ValueError("INDEPENDENT_REFERENCE_UNSAFE_PROMOTION")
            states[
                "dataset_scoped"
                if dataset_scope
                else "unmatched_field"
                if orphan
                else "current_field_linked"
            ] += 1
        if reference_seen != set(original):
            raise ValueError("INDEPENDENT_REFERENCE_COVERAGE_INCOMPLETE")
        reference_counts[kind] = {"records": len(reference_seen), **dict(states)}
    return {
        "status": "pass",
        "current_declared_fields": len(expected),
        "historical_fields": len(old),
        "historical_field_links_verified": len(witnessed),
        "current_fields_without_historical_profile": len(expected) - len(witnessed),
        "unmatched_historical_fields": dict(unmatched),
        "witnessed_encoding_counts": dict(legacy_counts),
        "reference_link_verification": reference_counts,
        "encoding_by_historical_batch": [
            {"batch": batch, "encoding": convention, "fields": count}
            for (batch, convention), count in sorted(convention_counts.items())
        ],
        "input_sha256": {
            "current_catalog": digest(data / "socrata-public-metadata-registry.jsonl.gz"),
            "historical_fields": digest(audit / "normalized-fields.jsonl.gz"),
            "historical_datasets": digest(audit / "normalized-datasets.jsonl.gz"),
            "reconciled_fields": digest(component / "source-field-ledger.jsonl.gz"),
            "reconciled_candidate_refs": digest(
                component / "source-semantic-candidate-refs.jsonl.gz"
            ),
            "reconciled_join_refs": digest(component / "source-observed-join-refs.jsonl.gz"),
        },
        "raw_rows_retained": False,
        "semantic_approval": False,
        "proof_scope": "exact_field_key_encoding_and_retained_evidence_not_business_meaning",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "audit", "component", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.data, args.audit, args.component)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
