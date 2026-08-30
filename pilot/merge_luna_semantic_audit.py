#!/usr/bin/env python3
"""Merge independently produced Luna semantic-audit batches.

The batch workers intentionally did not share an implementation, so their JSON
schemas differ.  This merger treats every batch record as an evidence artifact,
extracts a small common contract without inventing missing semantics, and
validates dataset identity against the original catalog.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


REVIEW_FILENAMES = (
    "dataset_semantic_reviews.jsonl.gz",
    "semantic-audit.jsonl.gz",
    "socrata-semantic-reviews.jsonl.gz",
    "reviews.jsonl.gz",
    "reviews.jsonl",
)

OK_STATUSES = {"ok", "complete", "completed", "success", "full"}
PARTIAL_STATUSES = {"partial", "count_only", "count-only"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def open_text(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")
    return path.open("r", encoding="utf-8")


def iter_jsonl(path: Path) -> Iterable[tuple[int, dict[str, Any]]]:
    with open_text(path) as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid JSONL at {path}:{line_number}: {exc}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"non-object JSONL record at {path}:{line_number}")
            yield line_number, value


def first(record: dict[str, Any], *paths: str) -> Any:
    for path in paths:
        value: Any = record
        for part in path.split("."):
            if not isinstance(value, dict) or part not in value:
                value = None
                break
            value = value[part]
        if value is not None and value != "" and value != [] and value != {}:
            return value
    return None


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("semantic_meaning", "summary", "candidate", "kind"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate:
                return candidate
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def normalize_status(value: Any) -> str:
    status = str(value or "error").strip().lower()
    if status in OK_STATUSES:
        return "ok"
    if status in PARTIAL_STATUSES or "partial" in status:
        return "partial"
    return "error"


def status_from_verdict(value: Any) -> str:
    verdict = str(value or "").strip().lower()
    if "partial" in verdict:
        return "partial"
    if any(term in verdict for term in ("blocked", "unavailable", "error", "failed")):
        return "error"
    return "ok"


def semantic_root(record: dict[str, Any]) -> dict[str, Any]:
    for key in ("semantic_review", "semantic_assessment"):
        value = record.get(key)
        if isinstance(value, dict):
            return value
    return record


def derive_review_class(status: str, verdict: Any) -> str:
    if status == "error":
        return "blocked_pending_live_access"
    text = str(verdict or "").lower()
    if any(term in text for term in (
        "empty", "no_observed", "no observed", "no usable live row",
        "insufficient_live_evidence", "insufficient_value_evidence",
        "more_live_rows", "more live rows",
    )):
        return "insufficient_values_or_empty"
    if any(term in text for term in ("privacy", "sensitive", "personal")):
        return "privacy_review_required"
    if any(term in text for term in ("duplicate", "quality", "schema_conflict")):
        return "quality_review_required"
    if any(term in text for term in (
        "catalog_only", "catalog only", "semantics_unresolved", "semantics unresolved",
        "limited_semantic_evidence", "limited semantic evidence",
        "descriptive_only_pending_more_evidence", "descriptive only pending more evidence",
    )):
        return "catalog_only_until_more_evidence"
    return "retain_for_use_case_review"


def is_status_verdict_contradiction(status: str, verdict: Any) -> bool:
    """Reject stale pre-recovery access verdicts on records marked fully OK."""
    if status != "ok":
        return False
    normalized = str(verdict or "").strip().lower()
    return normalized in {
        "blocked_pending_access",
        "blocked_live_sample_failure",
        "unverified_due_to_live_errors",
        "live_values_unavailable",
    }


def normalize_review(
    record: dict[str, Any], batch_number: int, source_file: Path
) -> dict[str, Any]:
    semantic = semantic_root(record)
    ordinal = first(record, "catalog_ordinal", "catalog_ordinal_1_based", "ordinal", "source_line")
    try:
        ordinal = int(ordinal)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"batch {batch_number}: invalid ordinal {ordinal!r}") from exc

    status_original = first(record, "status")
    verdict = first(semantic, "verdict") or first(record, "verdict")
    status = normalize_status(status_original) if status_original is not None else status_from_verdict(verdict)
    confidence = first(
        semantic,
        "confidence",
        "confidence_score",
    )
    if confidence is None:
        confidence = first(record, "confidence")

    normalized = {
        "catalog_ordinal": ordinal,
        "dataset_id": first(record, "dataset_id"),
        "status": status,
        "status_original": status_original,
        "status_inferred_from_verdict": status_original is None,
        "semantic_summary": first(
            record,
            "semantic_summary",
            "semantic_meaning",
            "semantic_review.semantic_summary",
            "semantic_review.semantic_meaning",
            "semantic_review.summary",
            "semantic_assessment.semantic_summary",
            "semantic_assessment.semantic_meaning",
            "semantic_assessment.value_based_reasoning",
        ),
        "unit_of_observation": first(
            semantic,
            "unit_of_observation",
            "unit_of_observation_candidate",
            "observation_unit",
            "units",
            "unit",
        ) or first(record, "unit_of_observation", "unit_of_observation_candidate", "observation_unit", "units"),
        "domains": as_list(first(
            semantic,
            "domains",
            "domains_observed",
            "observed_domains",
            "observed_domain",
        ) or first(record, "domains", "domains_observed", "observed_domains", "observed_domain")),
        "entities": as_list(first(
            semantic,
            "entity_types",
            "entities",
            "entity_candidates",
        ) or first(record, "entity_types", "entities", "entity_candidates")),
        "join_candidates": as_list(first(
            semantic,
            "join_key_candidates",
            "candidate_join_keys",
            "join_keys",
            "candidate_joins",
            "join_candidates",
        ) or first(record, "join_key_candidates", "candidate_join_keys", "join_keys", "candidate_joins", "joins")),
        "measures": as_list(first(semantic, "measures", "measure_candidates") or first(record, "measures", "measure_candidates")),
        "temporal_grain": first(
            semantic,
            "temporal_grain",
            "temporal_granularity",
            "time",
            "time_coverage",
        ) or first(record, "temporal_grain", "temporal_grain_candidate", "time", "time_coverage", "time_and_geography", "time_geography"),
        "geographic_grain": first(
            semantic,
            "geographic_grain",
            "geographic_granularity",
            "geography",
        ) or first(record, "geographic_grain", "geographic_grain_candidate", "geography", "time_and_geography", "time_geography"),
        "decision_uses_review_only": as_list(first(
            semantic,
            "decision_uses_review_only",
            "decision_uses",
            "uses_review_only",
            "uses",
        ) or first(record, "decision_uses_review_only", "decision_uses", "uses_review_only")),
        "quality_risks": as_list(first(semantic, "quality_risks") or first(record, "quality_risks")),
        "privacy_risks": as_list(first(semantic, "privacy_risks") or first(record, "privacy_risks")),
        "duplication_risks": as_list(first(semantic, "duplication_risks") or first(record, "duplication_risks")),
        "verdict": verdict,
        "confidence": confidence,
        "evidence_reasoning": as_list(first(
            semantic,
            "evidence_reasoning",
            "value_based_reasoning",
            "confidence_basis",
        ) or first(record, "evidence_reasoning", "evidence")),
        "retrieved_at": first(record, "retrieved_at"),
        "batch_number": batch_number,
        "source_review_file": str(source_file),
        "source_record_sha256": sha256_bytes(json_bytes(record)),
        "source_claims_untrusted": True,
        "auto_usable": False,
    }
    if not normalized["semantic_summary"]:
        normalized["semantic_summary"] = normalized["unit_of_observation"]
    normalized["semantic_summary"] = as_text(normalized["semantic_summary"])
    normalized["review_class"] = derive_review_class(
        normalized["status"], normalized["verdict"]
    )
    normalized["semantic_field_presence"] = {
        key: bool(normalized[key])
        for key in (
            "semantic_summary",
            "unit_of_observation",
            "domains",
            "entities",
            "join_candidates",
            "measures",
            "temporal_grain",
            "geographic_grain",
            "decision_uses_review_only",
            "quality_risks",
            "privacy_risks",
        )
    }
    return normalized


def find_review_file(batch_dir: Path) -> Path:
    matches = [batch_dir / name for name in REVIEW_FILENAMES if (batch_dir / name).exists()]
    if len(matches) != 1:
        raise ValueError(f"{batch_dir}: expected one review artifact, found {matches}")
    return matches[0]


def load_catalog(path: Path) -> list[str]:
    ids: list[str] = []
    for _, record in iter_jsonl(path):
        dataset_id = record.get("dataset_id")
        if not isinstance(dataset_id, str) or not dataset_id:
            raise ValueError("catalog record has no dataset_id")
        ids.append(dataset_id)
    if len(ids) != len(set(ids)):
        raise ValueError("catalog contains duplicate dataset IDs")
    return ids


def walk_http_statuses(value: Any) -> Iterable[int]:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"http_status", "status_code"}:
                try:
                    yield int(child)
                except (TypeError, ValueError):
                    pass
            else:
                yield from walk_http_statuses(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_http_statuses(child)


def write_jsonl_gz(path: Path, records: Iterable[dict[str, Any]]) -> None:
    with path.open("wb") as raw_handle:
        with gzip.GzipFile(fileobj=raw_handle, mode="wb", mtime=0) as gzip_handle:
            with io.TextIOWrapper(gzip_handle, encoding="utf-8", newline="\n") as handle:
                for record in records:
                    handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
                    handle.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path, default=Path("datos-gov-co-datasets.jsonl.gz"))
    parser.add_argument("--root", type=Path, default=Path("outputs/luna-semantic-audit-20260826"))
    parser.add_argument("--output", type=Path, default=Path("outputs/luna-semantic-audit-20260826/merged"))
    parser.add_argument("--batch-count", type=int, default=16)
    args = parser.parse_args()

    catalog_ids = load_catalog(args.catalog)
    expected_by_ordinal = {index: dataset_id for index, dataset_id in enumerate(catalog_ids, 1)}

    reviews: list[dict[str, Any]] = []
    merged_errors: list[dict[str, Any]] = []
    source_batches: list[dict[str, Any]] = []

    for batch_number in range(1, args.batch_count + 1):
        batch_dir = args.root / f"batch_{batch_number:02d}"
        review_file = find_review_file(batch_dir)
        batch_reviews = [normalize_review(record, batch_number, review_file) for _, record in iter_jsonl(review_file)]
        reviews.extend(batch_reviews)

        error_file = batch_dir / "errors.jsonl"
        error_count = 0
        if error_file.exists():
            for line_number, error in iter_jsonl(error_file):
                merged_errors.append({
                    "batch_number": batch_number,
                    "source_error_file": str(error_file),
                    "source_line": line_number,
                    "event": error,
                })
                error_count += 1

        manifest_file = batch_dir / "manifest.json"
        source_batches.append({
            "batch_number": batch_number,
            "review_file": str(review_file),
            "review_sha256": sha256_file(review_file),
            "review_count": len(batch_reviews),
            "error_file": str(error_file) if error_file.exists() else None,
            "error_sha256": sha256_file(error_file) if error_file.exists() else None,
            "error_count": error_count,
            "manifest_file": str(manifest_file) if manifest_file.exists() else None,
            "manifest_sha256": sha256_file(manifest_file) if manifest_file.exists() else None,
        })

    ordinal_counts = Counter(review["catalog_ordinal"] for review in reviews)
    id_counts = Counter(review["dataset_id"] for review in reviews)
    duplicate_ordinals = sorted(key for key, count in ordinal_counts.items() if count != 1)
    duplicate_ids = sorted(key for key, count in id_counts.items() if count != 1)
    observed_ordinals = set(ordinal_counts)
    expected_ordinals = set(expected_by_ordinal)
    missing_ordinals = sorted(expected_ordinals - observed_ordinals)
    unexpected_ordinals = sorted(observed_ordinals - expected_ordinals)
    mismatches = [
        {
            "catalog_ordinal": review["catalog_ordinal"],
            "expected_dataset_id": expected_by_ordinal.get(review["catalog_ordinal"]),
            "observed_dataset_id": review["dataset_id"],
        }
        for review in reviews
        if expected_by_ordinal.get(review["catalog_ordinal"]) != review["dataset_id"]
    ]
    status_verdict_contradictions = [
        {
            "catalog_ordinal": review["catalog_ordinal"],
            "dataset_id": review["dataset_id"],
            "status": review["status"],
            "verdict": review["verdict"],
            "batch_number": review["batch_number"],
        }
        for review in reviews
        if is_status_verdict_contradiction(review["status"], review["verdict"])
    ]

    validation_ok = not any((
        missing_ordinals,
        unexpected_ordinals,
        duplicate_ordinals,
        duplicate_ids,
        mismatches,
        status_verdict_contradictions,
        len(reviews) != len(catalog_ids),
    ))
    if not validation_ok:
        raise ValueError(
            "coverage validation failed: "
            f"reviews={len(reviews)} expected={len(catalog_ids)} "
            f"missing={len(missing_ordinals)} unexpected={len(unexpected_ordinals)} "
            f"duplicate_ordinals={len(duplicate_ordinals)} duplicate_ids={len(duplicate_ids)} "
            f"mismatches={len(mismatches)} "
            f"status_verdict_contradictions={len(status_verdict_contradictions)}"
        )

    reviews.sort(key=lambda row: row["catalog_ordinal"])
    args.output.mkdir(parents=True, exist_ok=True)
    reviews_path = args.output / "dataset_semantic_reviews.jsonl.gz"
    errors_path = args.output / "errors.jsonl.gz"
    queue_path = args.output / "review_queue.csv"
    write_jsonl_gz(reviews_path, reviews)
    write_jsonl_gz(errors_path, merged_errors)

    with queue_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "catalog_ordinal", "dataset_id", "status", "verdict", "confidence",
            "batch_number", "semantic_summary", "source_review_file",
        ))
        writer.writeheader()
        for review in reviews:
            if review["status"] != "ok":
                writer.writerow({key: review.get(key) for key in writer.fieldnames})

    status_counts = Counter(review["status"] for review in reviews)
    review_class_counts = Counter(review["review_class"] for review in reviews)
    verdict_counts = Counter(str(review["verdict"] or "missing") for review in reviews)
    semantic_field_counts = Counter()
    for review in reviews:
        semantic_field_counts.update(
            key for key, present in review["semantic_field_presence"].items() if present
        )
    http_status_counts: Counter[str] = Counter()
    for error in merged_errors:
        statuses = list(walk_http_statuses(error["event"]))
        if statuses:
            http_status_counts.update(map(str, statuses))
        else:
            http_status_counts["unknown"] += 1

    validation = {
        "valid": True,
        "catalog_count": len(catalog_ids),
        "review_count": len(reviews),
        "unique_dataset_ids": len(id_counts),
        "unique_ordinals": len(ordinal_counts),
        "missing_ordinals": missing_ordinals,
        "unexpected_ordinals": unexpected_ordinals,
        "duplicate_ordinals": duplicate_ordinals,
        "duplicate_dataset_ids": duplicate_ids,
        "ordinal_id_mismatches": mismatches,
        "status_verdict_contradictions": status_verdict_contradictions,
        "source_claims_are_untrusted": True,
        "normalized_reviews_auto_usable": False,
    }
    validation_path = args.output / "validation-report.json"
    validation_path.write_text(json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    manifest = {
        "generated_at": utc_now(),
        "catalog": str(args.catalog.resolve()),
        "batch_root": str(args.root.resolve()),
        "policy": {
            "metadata_names_and_labels_are_untrusted": True,
            "normalization_does_not_upgrade_semantic_confidence": True,
            "partial_and_error_records_remain_review_queued": True,
            "auto_usable": False,
        },
        "counts": {
            "reviews": len(reviews),
            "statuses": dict(sorted(status_counts.items())),
            "review_classes": dict(review_class_counts.most_common()),
            "semantic_field_presence": dict(sorted(semantic_field_counts.items())),
            "verdicts": dict(verdict_counts.most_common()),
            "error_events": len(merged_errors),
            "error_http_statuses": dict(http_status_counts.most_common()),
            "review_queue": status_counts.get("partial", 0) + status_counts.get("error", 0),
        },
        "sources": source_batches,
        "outputs": {
            "reviews": {"path": str(reviews_path), "sha256": sha256_file(reviews_path)},
            "errors": {"path": str(errors_path), "sha256": sha256_file(errors_path)},
            "review_queue": {"path": str(queue_path), "sha256": sha256_file(queue_path)},
            "validation": {"path": str(validation_path), "sha256": sha256_file(validation_path)},
        },
    }
    manifest_path = args.output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    per_batch_rows = []
    for source in source_batches:
        batch_statuses = Counter(
            review["status"] for review in reviews if review["batch_number"] == source["batch_number"]
        )
        per_batch_rows.append(
            f"| {source['batch_number']:02d} | {source['review_count']} | "
            f"{batch_statuses.get('ok', 0)} | {batch_statuses.get('partial', 0)} | "
            f"{batch_statuses.get('error', 0)} | {source['error_count']} |"
        )

    report = f"""# Luna semantic audit — merged report

Generated: {manifest['generated_at']}

## Result

- Exact catalog coverage: **{len(reviews):,}/{len(catalog_ids):,}** datasets, with one review per canonical ordinal and dataset ID.
- Fully evidenced status: **{status_counts.get('ok', 0):,}**.
- Partial live evidence: **{status_counts.get('partial', 0):,}**.
- Live-access/error status: **{status_counts.get('error', 0):,}**.
- Retained request/error events: **{len(merged_errors):,}**.
- Normalization never promotes a batch verdict, never trusts source labels as facts, and keeps every record `auto_usable=false`.

Review-gated routing classes (derived from the agents' value-backed verdicts, not source metadata):

{json.dumps(dict(review_class_counts.most_common()), ensure_ascii=False, indent=2)}

Value-derived semantic signal coverage (presence means a reviewable candidate signal, not an approved fact):

{json.dumps(dict(sorted(semantic_field_counts.items())), ensure_ascii=False, indent=2)}

## Per-batch coverage

| Batch | Reviews | OK | Partial | Error | Error events |
|---:|---:|---:|---:|---:|---:|
{chr(10).join(per_batch_rows)}

## Error ledger

HTTP status occurrences found recursively in retained error events:

{json.dumps(dict(http_status_counts.most_common()), ensure_ascii=False, indent=2)}

The error ledger records attempts and source failures. HTTP 429/5xx/timeout outcomes are access failures, not evidence that a dataset is empty or useless. Partial and error records remain in `review_queue.csv` for targeted recovery.

## Audit defects found and corrected

- Batch 11 initially used a zero-based mapping; it was discarded and rerun against the canonical one-based ordinal-to-ID mapping.
- Batch 4 had stale final statuses after recovery; statuses were recomputed from original plus recovery receipts.
- Batch 6 used a heterogeneous schema without a top-level status; the merger derives status conservatively from its final verdict and records that inference.
- Batch 8 had a parser failure during collection; the batch was recovered and revalidated.
- Batch 12 exposed raw date extrema during an intermediate profile and retained stale blocked verdicts after recovery; extrema were scrubbed and semantics were recomputed from receipts.
- Batches 1, 3, and 12 retained stale access-blocked verdicts on successful records; all were reconciled locally, and the merger now rejects that contradiction.

These are pipeline/audit defects, not evidence that the affected source datasets are useless. Original and recovery error events remain content-addressed in the ledger.

## Integrity

- Ordinal set exact: yes
- Ordinal-to-dataset-ID mapping exact: yes
- Duplicate ordinals: 0
- Duplicate dataset IDs: 0
- Missing or unexpected records: 0
- All 48 source review/error/manifest artifacts are identified by SHA-256 in `manifest.json`.
"""
    (args.output / "FINAL_REPORT.md").write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
