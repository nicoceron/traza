"""Verify and register the existing materialized Socrata corpus without copying rows.

The materialization plan contains untrusted source labels.  Eligibility and release
registration are therefore derived from live receipts, checkpoint state, Parquet
structure and hashes.  Every external dataset remains review-required and is never
automatically exposed through the public gold/report query surface.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from cpdi_lakehouse import ExternalParquetDataset, install_external_parquet_views

DATASET_ID = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}$")
PART_NAME = re.compile(r"^part-(?P<index>[0-9]{6})\.parquet$")
SENSITIVITY_NAME = re.compile(
    r"(?:^|_)(?:"
    r"cedula|c[eé]dula|documento|identificacion|identificaci[oó]n|nit|nombres?|"
    r"apellidos?|razon_social|raz[oó]n_social|representante|correo|email|e_mail|"
    r"telefono|tel[eé]fono|celular|direccion|direcci[oó]n|placa|matricula|"
    r"nacimiento|sexo|genero|g[eé]nero"
    r")(?:_|$)",
    re.IGNORECASE,
)


class CorpusVerificationError(RuntimeError):
    """Raised when the external materialization receipts do not reconcile."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(4 * 1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise CorpusVerificationError(message)


def _resolve_under(root: Path, relative: Path) -> Path:
    _require(not relative.is_absolute(), "CORPUS_PATH_MUST_BE_RELATIVE")
    resolved = (root / relative).resolve(strict=True)
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise CorpusVerificationError("CORPUS_PATH_TRAVERSAL") from error
    return resolved


def _parse_json_list(value: str, field: str) -> list[Any]:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as error:
        raise CorpusVerificationError(f"SELECTION_{field.upper()}_INVALID") from error
    _require(isinstance(parsed, list), f"SELECTION_{field.upper()}_INVALID")
    return parsed


def _load_selection(path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    with path.open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            dataset_id = row.get("dataset_id", "")
            _require(bool(DATASET_ID.fullmatch(dataset_id)), "SELECTION_DATASET_ID_INVALID")
            _require(dataset_id not in records, "SELECTION_DATASET_ID_DUPLICATED")
            _require(row.get("selected", "").lower() == "true", "SELECTION_NOT_SELECTED")
            records[dataset_id] = {
                "dataset_id": dataset_id,
                "selection_rank": int(row["selection_rank"]),
                "catalog_ordinal": int(row["catalog_ordinal"]),
                "title_untrusted": row["title_untrusted"],
                "publisher_untrusted": row["publisher_untrusted"],
                "category_untrusted": row["category_untrusted"],
                "license_untrusted": row["license_untrusted"],
                "privacy_level_observed": row["privacy_level"],
                "live_row_count_at_selection": int(row["live_row_count"]),
                "observed_field_count": int(row["observed_field_count"]),
                "observed_capabilities": _parse_json_list(
                    row["observed_capabilities_json"], "observed_capabilities"
                ),
                "target_use_cases": _parse_json_list(
                    row["target_use_cases_json"], "target_use_cases"
                ),
                "value_score": int(row["value_score"]),
                "score_reasons": _parse_json_list(row["score_reasons_json"], "score_reasons"),
                "gate_reasons": _parse_json_list(row["gate_reasons_json"], "gate_reasons"),
                "selection_reason": row["selection_reason"],
                "duplicate_representative_dataset_id": (
                    row["duplicate_representative_dataset_id"] or None
                ),
            }
    return records


def _sqlite_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)


def _normalize_db_path(corpus_root: Path, stored: str) -> Path:
    """Convert the producer's project-relative path to a corpus-relative path."""

    candidate = Path(stored)
    parts = candidate.parts
    try:
        marker = parts.index(corpus_root.name)
    except ValueError as error:
        raise CorpusVerificationError("CHECKPOINT_PATH_ROOT_MISMATCH") from error
    relative = Path(*parts[marker + 1 :])
    return _resolve_under(corpus_root, relative)


@dataclass(frozen=True)
class VerifiedCorpus:
    """A deterministic, row-free release registry and its verified source root."""

    root: Path
    document: dict[str, Any]

    @property
    def datasets(self) -> tuple[dict[str, Any], ...]:
        return tuple(self.document["datasets"])

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        rendered = json.dumps(self.document, ensure_ascii=False, indent=2).encode("utf-8")
        path.write_bytes(rendered + b"\n")


class MaterializedSocrataCorpus:
    """Validate the 213-dataset snapshot corpus from immutable receipts."""

    def __init__(self, corpus_root: Path, selection_csv: Path) -> None:
        self.root = corpus_root.resolve(strict=True)
        self.selection_csv = selection_csv.resolve(strict=True)
        _require(self.root.is_dir(), "CORPUS_ROOT_NOT_DIRECTORY")

    def verify(self, *, deep_hashes: bool = True) -> VerifiedCorpus:
        report_path = self.root / "validation-report.json"
        checkpoint_path = self.root / "materialization-checkpoint.sqlite"
        _require(report_path.is_file(), "CORPUS_VALIDATION_REPORT_MISSING")
        _require(checkpoint_path.is_file(), "CORPUS_CHECKPOINT_MISSING")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        _require(report.get("status") == "pass", "CORPUS_VALIDATION_NOT_PASS")
        selected = _load_selection(self.selection_csv)
        expected_count = int(report.get("selected_datasets", -1))
        _require(expected_count == len(selected), "CORPUS_SELECTION_COUNT_MISMATCH")
        _require(report.get("complete_datasets") == expected_count, "CORPUS_NOT_ALL_COMPLETE")

        connection = _sqlite_read_only(checkpoint_path)
        connection.row_factory = sqlite3.Row
        try:
            datasets = connection.execute(
                "SELECT * FROM datasets ORDER BY selection_rank, dataset_id"
            ).fetchall()
            pages = connection.execute(
                "SELECT * FROM pages ORDER BY dataset_id, page_index"
            ).fetchall()
        finally:
            connection.close()
        _require(len(datasets) == expected_count, "CHECKPOINT_DATASET_COUNT_MISMATCH")
        _require({row["dataset_id"] for row in datasets} == set(selected), "MEMBERSHIP_MISMATCH")

        pages_by_dataset: dict[str, list[sqlite3.Row]] = {}
        for page in pages:
            pages_by_dataset.setdefault(page["dataset_id"], []).append(page)

        output: list[dict[str, Any]] = []
        total_rows = 0
        total_bytes = 0
        total_parts = 0
        for dataset in datasets:
            dataset_id = dataset["dataset_id"]
            selection = selected[dataset_id]
            _require(dataset["status"] == "complete", f"DATASET_NOT_COMPLETE:{dataset_id}")
            _require(dataset["error"] is None, f"DATASET_ERROR_PRESENT:{dataset_id}")
            _require(
                int(dataset["selection_rank"]) == selection["selection_rank"],
                f"SELECTION_RANK_MISMATCH:{dataset_id}",
            )
            _require(
                int(dataset["actual_rows"]) == int(dataset["expected_rows"]),
                f"ROW_RECONCILIATION_FAILED:{dataset_id}",
            )
            _require(
                dataset["source_rows_updated_at_before"] == dataset["source_rows_updated_at_after"],
                f"SOURCE_CHANGED_DURING_MATERIALIZATION:{dataset_id}",
            )
            snapshot_dir = _normalize_db_path(self.root, dataset["snapshot_dir"])
            expected_snapshot_parent = self.root / "datasets" / dataset_id
            _require(
                snapshot_dir.parent == expected_snapshot_parent,
                f"SNAPSHOT_DATASET_PATH_MISMATCH:{dataset_id}",
            )
            manifest_path = _resolve_under(
                self.root, snapshot_dir.relative_to(self.root) / "snapshot-manifest.json"
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            _require(manifest.get("dataset_id") == dataset_id, f"MANIFEST_ID_MISMATCH:{dataset_id}")
            _require(manifest.get("status") == "complete", f"MANIFEST_NOT_COMPLETE:{dataset_id}")
            _require(
                manifest.get("raw_api_pages_retained") is False,
                f"RAW_API_PAGES_RETAINED:{dataset_id}",
            )
            _require(
                int(manifest.get("actual_rows", -1)) == int(dataset["actual_rows"]),
                f"MANIFEST_ROW_MISMATCH:{dataset_id}",
            )

            dataset_pages = pages_by_dataset.get(dataset_id, [])
            _require(
                len(dataset_pages) == int(dataset["completed_pages"]),
                f"PAGE_COUNT_MISMATCH:{dataset_id}",
            )
            _require(bool(dataset_pages), f"NO_PARQUET_PARTS:{dataset_id}")
            fields: list[dict[str, Any]] | None = None
            parts: list[dict[str, Any]] = []
            row_sum = 0
            byte_sum = 0
            for expected_index, page in enumerate(dataset_pages):
                _require(
                    int(page["page_index"]) == expected_index,
                    f"PAGE_INDEX_GAP:{dataset_id}",
                )
                parquet_path = _normalize_db_path(self.root, page["parquet_path"])
                _require(parquet_path.parent == snapshot_dir, f"PART_PATH_MISMATCH:{dataset_id}")
                part_match = PART_NAME.fullmatch(parquet_path.name)
                if part_match is None:
                    raise CorpusVerificationError(f"PART_NAME_INVALID:{dataset_id}")
                _require(
                    int(part_match.group("index")) == expected_index,
                    f"PART_INDEX_MISMATCH:{dataset_id}",
                )
                stat = parquet_path.stat()
                _require(
                    stat.st_size == int(page["parquet_bytes"]),
                    f"PART_SIZE_MISMATCH:{dataset_id}",
                )
                if deep_hashes:
                    _require(
                        _sha256(parquet_path) == page["parquet_sha256"],
                        f"PART_HASH_MISMATCH:{dataset_id}:{expected_index}",
                    )
                metadata = pq.read_metadata(parquet_path)
                _require(
                    metadata.num_rows == int(page["row_count"]),
                    f"PART_ROW_MISMATCH:{dataset_id}:{expected_index}",
                )
                schema = pq.read_schema(parquet_path)
                current_fields = [
                    {
                        "name": field.name,
                        "physical_type": str(field.type),
                        "nullable": field.nullable,
                    }
                    for field in schema
                ]
                if fields is None:
                    fields = current_fields
                else:
                    _require(fields == current_fields, f"PART_SCHEMA_DRIFT:{dataset_id}")
                parts.append(
                    {
                        "relative_path": parquet_path.relative_to(self.root).as_posix(),
                        "row_count": int(page["row_count"]),
                        "size_bytes": int(page["parquet_bytes"]),
                        "parquet_sha256": page["parquet_sha256"],
                        "source_response_sha256": page["response_sha256"],
                    }
                )
                row_sum += int(page["row_count"])
                byte_sum += int(page["parquet_bytes"])
            _require(
                row_sum == int(dataset["actual_rows"]),
                f"PART_ROWS_TOTAL_MISMATCH:{dataset_id}",
            )
            _require(
                byte_sum == int(dataset["parquet_bytes"]),
                f"PART_BYTES_TOTAL_MISMATCH:{dataset_id}",
            )

            field_names = [field["name"] for field in fields or []]
            sensitivity_signals = sorted(
                name for name in field_names if SENSITIVITY_NAME.search(name)
            )
            output.append(
                {
                    **selection,
                    "status": "verified_external_bronze",
                    "snapshot_version": dataset["source_rows_updated_at_after"],
                    "snapshot_relative_path": snapshot_dir.relative_to(self.root).as_posix(),
                    "snapshot_manifest_sha256": _sha256(manifest_path),
                    "rows": int(dataset["actual_rows"]),
                    "parquet_bytes": int(dataset["parquet_bytes"]),
                    "fields": fields or [],
                    "parts": parts,
                    "sensitivity_field_name_signals": sensitivity_signals,
                    "sensitivity_signal_present": bool(sensitivity_signals),
                    "auto_queryable": False,
                    "review_required": True,
                    "promotion_state": "external_bronze_only",
                    "public_api_exposed": False,
                }
            )
            total_rows += row_sum
            total_bytes += byte_sum
            total_parts += len(parts)

        output.sort(key=lambda item: (item["selection_rank"], item["dataset_id"]))
        _require(total_rows == int(report["materialized_rows"]), "CORPUS_ROW_TOTAL_MISMATCH")
        _require(total_bytes == int(report["parquet_bytes"]), "CORPUS_BYTE_TOTAL_MISMATCH")
        _require(total_parts == int(report["parquet_parts"]), "CORPUS_PART_TOTAL_MISMATCH")
        registry: dict[str, Any] = {
            "schema_version": "1.0",
            "release_id": "cpdi-native-stack-r1",
            "source_kind": "materialized_socrata_external_bronze",
            "source_validation_status": report["status"],
            "source_validation_generated_at": report["generated_at"],
            "selection_policy": {
                "metadata_trusted_for_eligibility": False,
                "requires_live_evidence": True,
                "requires_observed_use_case_shape": True,
                "privacy_access_duplicate_size_gates_applied": True,
                "disk_budget_applied": True,
                "all_datasets_require_review": True,
                "automatic_gold_promotion": False,
            },
            "dataset_count": len(output),
            "row_count": total_rows,
            "parquet_part_count": total_parts,
            "parquet_bytes": total_bytes,
            "datasets": output,
        }
        registry["registry_sha256"] = hashlib.sha256(_canonical_bytes(registry)).hexdigest()
        return VerifiedCorpus(root=self.root, document=registry)


def verify_registry(document: Mapping[str, Any]) -> None:
    candidate = dict(document)
    claimed = candidate.pop("registry_sha256", None)
    _require(isinstance(claimed, str), "REGISTRY_HASH_MISSING")
    actual = hashlib.sha256(_canonical_bytes(candidate)).hexdigest()
    _require(actual == claimed, "REGISTRY_HASH_MISMATCH")
    datasets = candidate.get("datasets")
    if not isinstance(datasets, list):
        raise CorpusVerificationError("REGISTRY_DATASETS_INVALID")
    _require(candidate.get("dataset_count") == len(datasets), "REGISTRY_DATASET_COUNT_MISMATCH")
    for dataset in datasets:
        _require(dataset.get("auto_queryable") is False, "REGISTRY_AUTO_QUERYABLE_FORBIDDEN")
        _require(dataset.get("review_required") is True, "REGISTRY_REVIEW_REQUIRED_MISSING")
        _require(dataset.get("public_api_exposed") is False, "REGISTRY_PUBLIC_EXPOSURE_FORBIDDEN")


def install_duckdb_views(
    registry: Mapping[str, Any],
    corpus_root: Path,
    database_path: Path,
) -> dict[str, Any]:
    """Create an analyst-local, review-gated external-bronze catalog."""

    verify_registry(registry)
    root = corpus_root.resolve(strict=True)
    external_datasets: list[ExternalParquetDataset] = []
    for dataset in registry["datasets"]:
        dataset_id = dataset["dataset_id"]
        _require(bool(DATASET_ID.fullmatch(dataset_id)), "REGISTRY_DATASET_ID_INVALID")
        paths = tuple(
            _resolve_under(root, Path(part["relative_path"])) for part in dataset["parts"]
        )
        _require(bool(paths), f"REGISTRY_PARTS_MISSING:{dataset_id}")
        for path, part in zip(paths, dataset["parts"], strict=True):
            _require(
                path.stat().st_size == part["size_bytes"],
                f"REGISTER_PART_SIZE_MISMATCH:{dataset_id}",
            )
        external_datasets.append(
            ExternalParquetDataset(
                dataset_id=dataset_id,
                selection_rank=dataset["selection_rank"],
                rows=dataset["rows"],
                parquet_bytes=dataset["parquet_bytes"],
                target_use_cases_json=json.dumps(dataset["target_use_cases"], sort_keys=True),
                sensitivity_signal_present=dataset["sensitivity_signal_present"],
                parts=paths,
            )
        )
    receipt = install_external_parquet_views(
        database_path,
        external_datasets,
        registry_sha256=registry["registry_sha256"],
    )
    return {
        "database_path": str(receipt.database_path),
        "dataset_count": receipt.dataset_count,
        "registry_sha256": receipt.registry_sha256,
        "schema": receipt.schema,
        "public_api_exposed": receipt.public_api_exposed,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-root", type=Path, required=True)
    parser.add_argument("--selection-csv", type=Path, required=True)
    parser.add_argument("--registry-output", type=Path, required=True)
    parser.add_argument("--duckdb-output", type=Path)
    parser.add_argument("--skip-deep-hashes", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    verified = MaterializedSocrataCorpus(args.corpus_root, args.selection_csv).verify(
        deep_hashes=not args.skip_deep_hashes
    )
    verified.write(args.registry_output)
    result: dict[str, Any] = {
        "registry_output": str(args.registry_output.resolve()),
        "dataset_count": verified.document["dataset_count"],
        "row_count": verified.document["row_count"],
        "registry_sha256": verified.document["registry_sha256"],
    }
    if args.duckdb_output:
        result["duckdb"] = install_duckdb_views(
            verified.document, verified.root, args.duckdb_output
        )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
