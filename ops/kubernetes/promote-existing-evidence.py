#!/usr/bin/env python3
"""Create release-bound activation evidence from retained, unchanged Gold state.

This operator runs in the *new* Dagster runtime.  It performs no source fetches
and no Kubernetes changes.  The existing ``release/evidence`` runtime stage
remains the authority that constructs analytical activation evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ops.runtime.promote_dane_profile import promote as promote_dane_profile

from cpdi_api import ActivationConfig
from cpdi_contracts import (
    ContractViolation,
    LakeSnapshotRef,
    ReadContext,
    canonical_json_dumps,
    canonical_json_hash,
    logical_type_to_arrow,
)
from cpdi_geography import DaneMarketProfileProvider, DivipolaReferenceLoader
from cpdi_metrics import P15_APPROVED_VIEWS
from cpdi_query import (
    ApprovedQueryService,
    LakeQueryExecutor,
    QueryService,
    RecordingQueryAuditSink,
    SqlPolicy,
    production_approved_query_registry,
    production_curated_views,
    production_report_views,
)

RELEASE_PATTERN = re.compile(r"^sha-[0-9a-f]{40}$")
HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
IMAGE_HASH_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")
MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_SCOPED_ROWS = 10_000
BUNDLED_DANE_EVIDENCE = Path("/app/releases/native_stack_r1/data/dane-market-profile-evidence.json")

ACTIVATION_DOMAINS = frozenset(
    {
        "analytical_query",
        "metric_execution",
        "document_search",
        "geography_profiles",
        "report_drafts",
        "agent",
    }
)
PROMOTED_DOMAINS = frozenset({"analytical_query", "geography_profiles"})
COMPANY_QUERY_IDS = (
    "company-counterparty-financials-v1",
    "company-counterparty-procurement-v1",
    "company-counterparty-profile-v1",
    "company-counterparty-relationships-v1",
    "company-counterparty-review-signals-v1",
)
GOLD_TABLES = (
    "gold.entity_current",
    "gold.entity_relationship",
    "gold.quality_profiles",
    "gold.company_counterparty_entity_profiles",
    "gold.company_counterparty_entity_relationships",
    "gold.company_counterparty_match_candidates",
    "gold.company_counterparty_financial_observations",
    "gold.company_counterparty_procurement_observations",
    "gold.company_counterparty_review_signals",
    "gold.company_counterparty_composite_lineage",
)
MATERIALIZATION_TABLES = GOLD_TABLES[3:]
QUALITY_TABLES = (
    "gold.company_counterparty_financial_observations",
    "gold.company_counterparty_procurement_observations",
    "gold.quality_profiles",
)
NONEMPTY_TABLES = frozenset(
    {
        "gold.entity_current",
        "gold.quality_profiles",
        "gold.company_counterparty_entity_profiles",
        "gold.company_counterparty_composite_lineage",
    }
)


class NewSourceJobRequired(ContractViolation):
    """The retained state cannot safely support a new release activation."""


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class PromotionState:
    """Dependencies supplied by the exact new runtime under acceptance."""

    release_id: str
    state_dir: Path
    work_dir: Path
    reader_factory: Any
    lake_contracts: Mapping[str, Any] | Sequence[Any]
    promotion_service: Any
    clock: Callable[[], datetime] = field(default=_now, repr=False)


@dataclass(frozen=True, slots=True)
class _OldActivation:
    manifest: dict[str, Any]
    analytical: dict[str, Any]
    geography: dict[str, Any]
    files: Mapping[Path, str]
    manifest_sha256: str


def _reject(message: str, code: str) -> None:
    raise ContractViolation(message, code=code)


def _source_job(message: str, code: str) -> None:
    raise NewSourceJobRequired(message, code=code)


def _sha256(path: Path, *, code: str = "PROMOTION_FILE_INVALID") -> str:
    candidate = Path(path)
    try:
        descriptor = candidate.stat()
    except OSError as error:
        raise ContractViolation("Promotion input is unavailable.", code=code) from error
    if candidate.is_symlink() or not candidate.is_file() or descriptor.st_size < 1:
        _reject("Promotion input must be a non-empty regular file.", code)
    digest = hashlib.sha256()
    try:
        with candidate.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as error:
        raise ContractViolation("Promotion input is unreadable.", code=code) from error
    return digest.hexdigest()


def _read_object(path: Path, *, code: str) -> dict[str, Any]:
    candidate = Path(path)
    try:
        descriptor = candidate.stat()
        if (
            candidate.is_symlink()
            or not candidate.is_file()
            or not 0 < descriptor.st_size <= MAX_JSON_BYTES
        ):
            raise OSError("invalid file")
        payload = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ContractViolation("Promotion JSON input is invalid.", code=code) from error
    if not isinstance(payload, dict):
        _reject("Promotion JSON input must contain an object.", code)
    return payload


def _hash_value(value: object) -> str:
    if hasattr(value, "hex_digest"):
        return str(value.hex_digest)
    return str(value)


def _safe_id(value: object) -> bool:
    return isinstance(value, str) and SAFE_ID_PATTERN.fullmatch(value) is not None


def _integer(value: object, *, minimum: int = 0) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _validate_release_identity(path: Path, new_release: str) -> dict[str, str]:
    if not Path(path).is_absolute():
        _reject(
            "Release identity path must be absolute.",
            "PROMOTION_RELEASE_IDENTITY_INVALID",
        )
    receipt = _read_object(path, code="PROMOTION_RELEASE_IDENTITY_INVALID")
    if set(receipt) != {"schema_version", "kind", "release_id", "source", "images"}:
        _reject(
            "Release identity fields are incomplete or unknown.",
            "PROMOTION_RELEASE_IDENTITY_INVALID",
        )
    if (
        receipt.get("schema_version") != "1.0"
        or receipt.get("kind") != "content_snapshot"
        or receipt.get("release_id") != new_release
    ):
        _reject(
            "Release identity does not describe the new content snapshot.",
            "PROMOTION_RELEASE_IDENTITY_MISMATCH",
        )

    source = receipt.get("source")
    if not isinstance(source, Mapping) or set(source) != {
        "context_tar_path",
        "context_tar_sha256",
    }:
        _reject("Content-snapshot source identity is invalid.", "PROMOTION_SOURCE_IDENTITY_INVALID")
    raw_context_path = source.get("context_tar_path")
    expected_context_hash = source.get("context_tar_sha256")
    if (
        not isinstance(raw_context_path, str)
        or not Path(raw_context_path).is_absolute()
        or not isinstance(expected_context_hash, str)
        or HASH_PATTERN.fullmatch(expected_context_hash) is None
    ):
        _reject("Content-snapshot source identity is invalid.", "PROMOTION_SOURCE_IDENTITY_INVALID")
    actual_context_hash = _sha256(
        Path(raw_context_path), code="PROMOTION_SOURCE_SNAPSHOT_UNAVAILABLE"
    )
    if actual_context_hash != expected_context_hash:
        _reject(
            "Docker context tar hash does not match its receipt.", "PROMOTION_SOURCE_HASH_MISMATCH"
        )
    if new_release.removeprefix("sha-") != actual_context_hash[:40]:
        _reject(
            "New release is not derived from the Docker context tar.",
            "PROMOTION_SOURCE_RELEASE_MISMATCH",
        )

    images = receipt.get("images")
    if not isinstance(images, Mapping) or set(images) != {"api", "dagster"}:
        _reject(
            "Exact API and Dagster image identities are required.",
            "PROMOTION_IMAGE_IDENTITY_INVALID",
        )
    image_fingerprint: dict[str, str] = {}
    for image_name in ("api", "dagster"):
        image = images.get(image_name)
        if not isinstance(image, Mapping) or set(image) != {
            "reference",
            "content_sha256",
            "source_context_tar_sha256",
        }:
            _reject("Release image identity is invalid.", "PROMOTION_IMAGE_IDENTITY_INVALID")
        reference = image.get("reference")
        content_hash = image.get("content_sha256")
        image_context_hash = image.get("source_context_tar_sha256")
        if (
            not isinstance(reference, str)
            or len(reference) > 255
            or any(character.isspace() for character in reference)
            or "://" in reference
            or not reference.endswith(f":{new_release}")
            or not isinstance(content_hash, str)
            or IMAGE_HASH_PATTERN.fullmatch(content_hash) is None
            or image_context_hash != actual_context_hash
        ):
            _reject("Release image identity is invalid.", "PROMOTION_IMAGE_IDENTITY_INVALID")
        image_fingerprint[image_name] = content_hash
    return {
        "receipt_sha256": _sha256(path, code="PROMOTION_RELEASE_IDENTITY_INVALID"),
        "context_tar_sha256": actual_context_hash,
        "images_sha256": canonical_json_hash(image_fingerprint),
    }


def _load_old_activation(path: Path, old_release: str, work_dir: Path) -> _OldActivation:
    candidate = Path(path)
    if not candidate.is_absolute():
        _reject("Old activation manifest path must be absolute.", "PROMOTION_OLD_MANIFEST_INVALID")
    expected_root = (work_dir / "release-evidence" / old_release).resolve()
    try:
        actual_root = candidate.resolve(strict=True).parent
    except OSError as error:
        raise ContractViolation(
            "Old activation manifest is unavailable.", code="PROMOTION_OLD_MANIFEST_INVALID"
        ) from error
    if actual_root != expected_root:
        _reject(
            "Old activation manifest is outside its release directory.",
            "PROMOTION_OLD_MANIFEST_PATH_INVALID",
        )

    raw = _read_object(candidate, code="PROMOTION_OLD_MANIFEST_INVALID")
    if (
        raw.get("schema_version") != "1.0"
        or raw.get("release_id") != old_release
        or not isinstance(raw.get("domains"), Mapping)
        or set(raw["domains"]) != ACTIVATION_DOMAINS
    ):
        _reject("Old activation manifest contract is invalid.", "PROMOTION_OLD_MANIFEST_INVALID")
    configured = ActivationConfig.from_path(candidate)
    if configured.release_id != old_release:
        _reject(
            "Old activation release does not match the assertion.", "PROMOTION_OLD_RELEASE_MISMATCH"
        )
    promoted = {name for name, domain in configured.domains.items() if domain.promoted}
    if promoted != PROMOTED_DOMAINS:
        _reject(
            "Old activation domain set is not the supported live set.",
            "PROMOTION_OLD_DOMAIN_SET_INVALID",
        )

    files: dict[Path, str] = {
        candidate.resolve(): _sha256(candidate, code="PROMOTION_OLD_MANIFEST_INVALID")
    }
    payloads: dict[str, dict[str, Any]] = {}
    for domain_name in sorted(PROMOTED_DOMAINS):
        domain = configured.domains[domain_name]
        if len(domain.evidence) != 1:
            _reject(
                "Each old promoted domain must have one artifact.",
                "PROMOTION_OLD_DOMAIN_EVIDENCE_INVALID",
            )
        artifact = domain.evidence[0]
        artifact_path = artifact.path.resolve(strict=True)
        # The existing documented DANE promotion references this tracked image
        # artifact; analytical evidence remains strictly release-directory bound.
        # ActivationConfig has already checked its exact old-manifest hash.
        bundled_geography = (
            domain_name == "geography_profiles"
            and artifact.path == BUNDLED_DANE_EVIDENCE
            and not artifact.path.is_symlink()
            and artifact_path == BUNDLED_DANE_EVIDENCE.resolve()
        )
        if artifact_path.parent != expected_root and not bundled_geography:
            _reject(
                "Old domain artifact is outside its release directory.",
                "PROMOTION_OLD_ARTIFACT_PATH_INVALID",
            )
        files[artifact_path] = artifact.sha256
        payloads[domain_name] = dict(artifact.payload)
    return _OldActivation(
        manifest=raw,
        analytical=payloads["analytical_query"],
        geography=payloads["geography_profiles"],
        files=files,
        manifest_sha256=files[candidate.resolve()],
    )


def _contracts_by_table(state: PromotionState) -> dict[str, Any]:
    raw_contracts = (
        state.lake_contracts.values()
        if isinstance(state.lake_contracts, Mapping)
        else state.lake_contracts
    )
    contracts: dict[str, Any] = {}
    for contract in raw_contracts:
        table_name = str(getattr(contract, "table_name", ""))
        if table_name not in GOLD_TABLES or getattr(contract, "zone", None) != "gold":
            continue
        prior = contracts.get(table_name)
        if prior is not None and canonical_json_hash(prior) != canonical_json_hash(contract):
            _reject(
                "New runtime has conflicting Gold contracts.", "PROMOTION_GOLD_CONTRACT_CONFLICT"
            )
        contracts[table_name] = contract
    if set(contracts) != set(GOLD_TABLES):
        _reject(
            "New runtime does not provide every Company Gold contract.",
            "PROMOTION_GOLD_CONTRACT_MISSING",
        )
    for table_name in GOLD_TABLES:
        contract = contracts[table_name]
        if getattr(contract, "contract_version", None) != "1.0":
            _reject(
                "New runtime Gold contract version is unsupported.",
                "PROMOTION_GOLD_CONTRACT_VERSION_INVALID",
            )
        if (
            table_name in MATERIALIZATION_TABLES
            and getattr(contract, "write_mode", None) != "merge"
        ):
            _reject(
                "Company Gold contract is not cumulative merge mode.",
                "PROMOTION_GOLD_CONTRACT_MODE_INVALID",
            )
    return contracts


def _execute(reader: Any, sql: str, parameters: Sequence[object] = ()) -> Any:
    try:
        return reader.execute_arrow_bounded(sql, list(parameters), timeout_seconds=15)
    except TypeError:
        if parameters:
            raise
        return reader.execute_arrow_bounded(sql, timeout_seconds=15)


def _single_count(reader: Any, table_name: str, materialization_id: str) -> int:
    rows = _execute(
        reader,
        f"SELECT count(*) AS row_count FROM {table_name} WHERE materialization_id = ?",  # noqa: S608
        (materialization_id,),
    ).to_pylist()
    if len(rows) != 1 or not _integer(rows[0].get("row_count")):
        _reject("Materialization count query is invalid.", "PROMOTION_GOLD_COUNT_INVALID")
    count = rows[0]["row_count"]
    if count > MAX_SCOPED_ROWS:
        _reject(
            "Materialization exceeds the bounded promotion read.",
            "PROMOTION_GOLD_READ_BOUND_EXCEEDED",
        )
    return count


def _validate_gold_schema(
    reader: Any, table_name: str, contract: Any, *, materialization_id: str | None = None
) -> dict[str, Any]:
    """Check physical and Arrow schemas through bounded, read-only reader queries."""
    schema_name, relation_name = table_name.split(".", 1)
    try:
        actual = _execute(reader, f"SELECT * FROM {table_name} LIMIT 0").schema  # noqa: S608
        physical = _execute(
            reader,
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_catalog = 'lake' AND table_schema = ? AND table_name = ? "
            "ORDER BY ordinal_position LIMIT ?",
            (schema_name, relation_name, len(contract.columns) + 1),
        ).to_pylist()
    except Exception as error:
        raise NewSourceJobRequired(
            "Retained Gold schema could not be read.", code="PROMOTION_GOLD_READ_FAILED"
        ) from error
    expected_names = tuple(column.name for column in contract.columns)
    if (
        tuple(actual.names) != expected_names
        or tuple(row.get("column_name") for row in physical) != expected_names
    ):
        _source_job(
            "Retained Gold columns differ from the new runtime contract.",
            "PROMOTION_GOLD_SCHEMA_MISMATCH",
        )
    # The public schema exporter maps unknown logical types to string. Promotion
    # must instead fail closed; these are the additional producer-owned types.
    additional_types = {
        "json": pa.string(),
        "sha256": pa.string(),
        "list<string>": pa.list_(pa.string()),
    }
    physical_types = {
        pa.string(): "VARCHAR",
        pa.int64(): "BIGINT",
        pa.int32(): "INTEGER",
        pa.int16(): "SMALLINT",
        pa.int8(): "TINYINT",
        pa.uint32(): "UINTEGER",
        pa.float64(): "DOUBLE",
        pa.float32(): "FLOAT",
        pa.bool_(): "BOOLEAN",
        pa.date32(): "DATE",
        pa.time64("us"): "TIME",
        pa.binary(): "BLOB",
        pa.decimal128(38, 9): "DECIMAL(38,9)",
        pa.list_(pa.string()): "VARCHAR[]",
    }
    for arrow_field, column, stored in zip(actual, contract.columns, physical, strict=True):
        if column.logical_type in additional_types:
            expected_type = additional_types[column.logical_type]
        else:
            try:
                expected_type = logical_type_to_arrow(column.logical_type, strict=True)
            except ValueError:
                _reject(
                    "New runtime contract has an unsupported logical type.",
                    "PROMOTION_GOLD_CONTRACT_TYPE_UNSUPPORTED",
                )
        compatible = arrow_field.type == expected_type
        if pa.types.is_timestamp(expected_type) and pa.types.is_timestamp(arrow_field.type):
            # Logical timestamp contracts do not constrain timezone. The Company
            # producer uses UTC while empty partitions can be timezone-naive.
            compatible = arrow_field.type.unit == expected_type.unit
        if not compatible:
            _source_job(
                "Retained Gold types differ from the new runtime contract.",
                "PROMOTION_GOLD_SCHEMA_MISMATCH",
            )
        physical_type = physical_types.get(expected_type)
        if pa.types.is_timestamp(expected_type):
            physical_type = "TIMESTAMP WITH TIME ZONE" if arrow_field.type.tz else "TIMESTAMP"
        if physical_type is None or stored.get("data_type") != physical_type:
            _source_job(
                "Retained Gold physical types differ from the new runtime contract.",
                "PROMOTION_GOLD_SCHEMA_MISMATCH",
            )
        if stored.get("is_nullable") not in {"YES", "NO"}:
            _source_job(
                "Retained Gold physical nullability is unknown.",
                "PROMOTION_GOLD_NULLABILITY_MISMATCH",
            )
    # P06 creates staging and Gold tables with CTAS; ColumnContract.nullable is
    # a value-level requirement, not a promise of generated NOT NULL DDL.
    # Measure every required field, irrespective of physical/Arrow null flags.
    required = [column.name for column in contract.columns if not column.nullable]
    counts: dict[str, int] = {}
    if required:
        quoted = ['"' + name.replace('"', '""') + '"' for name in required]
        aggregates = ", ".join(
            f"count(*) FILTER (WHERE {name} IS NULL) AS {name}" for name in quoted
        )
        scope = " WHERE materialization_id = ?" if materialization_id is not None else ""
        parameters = (materialization_id,) if materialization_id is not None else ()
        try:
            rows = _execute(
                reader,
                f"SELECT {aggregates} FROM {table_name}{scope}",  # noqa: S608
                parameters,
            ).to_pylist()
        except Exception as error:
            raise NewSourceJobRequired(
                "Retained Gold required-field null counts could not be read.",
                code="PROMOTION_GOLD_READ_FAILED",
            ) from error
        if (
            len(rows) != 1
            or set(rows[0]) != set(required)
            or any(not _integer(value) or value != 0 for value in rows[0].values())
        ):
            _source_job(
                "Retained Gold violates required-field value nullability.",
                "PROMOTION_GOLD_NULLABILITY_MISMATCH",
            )
        counts = rows[0]
    return {
        "physical_schema_sha256": canonical_json_hash(physical),
        "physical_nullable_columns": [
            row["column_name"] for row in physical if row["is_nullable"] == "YES"
        ],
        "nullability_validation": "required_field_null_counts",
        "null_count_scope": "materialization" if materialization_id is not None else "table",
        "required_field_null_counts": counts,
    }


def _validate_snapshot_set(
    analytical: Mapping[str, Any], current: Mapping[str, LakeSnapshotRef]
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    raw_snapshots = analytical.get("source_snapshots")
    if not isinstance(raw_snapshots, list):
        _source_job(
            "Old activation has no complete source snapshot set.",
            "PROMOTION_SOURCE_SNAPSHOT_SET_INCOMPLETE",
        )
    try:
        snapshots = [LakeSnapshotRef.model_validate(item) for item in raw_snapshots]
    except Exception:
        _source_job(
            "Old activation source snapshots are invalid.", "PROMOTION_SOURCE_SNAPSHOT_SET_INVALID"
        )
    if len(snapshots) != len(QUALITY_TABLES) or {item.table_name for item in snapshots} != set(
        QUALITY_TABLES
    ):
        _source_job(
            "Old activation source snapshots are partial.",
            "PROMOTION_SOURCE_SNAPSHOT_SET_INCOMPLETE",
        )
    for snapshot in snapshots:
        observed = current[snapshot.table_name]
        if (
            observed.snapshot_id != snapshot.snapshot_id
            or _hash_value(observed.schema_hash) != _hash_value(snapshot.schema_hash)
            or observed.row_count != snapshot.row_count
        ):
            _source_job(
                "Retained Gold no longer matches old activation.", "PROMOTION_SOURCE_SNAPSHOT_DRIFT"
            )
    revisions = analytical.get("source_revision_ids")
    statuses = analytical.get("quality_statuses")
    if (
        not isinstance(revisions, list)
        or not revisions
        or not all(_safe_id(item) for item in revisions)
        or revisions != sorted(set(revisions))
        or not isinstance(statuses, list)
        or not statuses
        or not all(isinstance(item, str) for item in statuses)
    ):
        _source_job(
            "Old activation source lineage is incomplete.", "PROMOTION_SOURCE_LINEAGE_INCOMPLETE"
        )
    normalized_statuses = sorted({item.casefold().strip() for item in statuses})
    if not set(normalized_statuses).issubset({"pass", "warning"}):
        _source_job("Retained quality evidence is not passing.", "PROMOTION_QUALITY_NOT_PASSING")
    return (
        [item.model_dump(mode="json") for item in snapshots],
        list(revisions),
        normalized_statuses,
    )


def _fresh_gold_acceptance(
    state: PromotionState, analytical: Mapping[str, Any]
) -> tuple[dict[str, Any], str, list[dict[str, Any]], list[str], list[str]]:
    materialization_id = analytical.get("materialization_id")
    if not _safe_id(materialization_id):
        _source_job(
            "Old activation has no safe materialization identity.",
            "PROMOTION_MATERIALIZATION_ID_MISSING",
        )
    contracts = _contracts_by_table(state)
    views = [item.model_dump(mode="json") for item in P15_APPROVED_VIEWS]
    views_hash = canonical_json_hash(views)
    if (
        analytical.get("approved_view_registry_hash") != views_hash
        or canonical_json_hash(analytical.get("views")) != views_hash
    ):
        _reject(
            "Old analytical evidence does not match the new P15 view registry.",
            "PROMOTION_VIEW_REGISTRY_MISMATCH",
        )

    current: dict[str, LakeSnapshotRef] = {}
    scoped_counts: dict[str, int] = {}
    observed_revisions: set[str] = set()
    observed_statuses: set[str] = set()
    semantic_rows: dict[str, list[dict[str, Any]]] = {}
    schema_acceptance: dict[str, dict[str, Any]] = {}
    with state.reader_factory.open(
        ReadContext(
            trace_id=f"existing-evidence-promotion:{state.release_id}",
            principal_id="existing-evidence-promotion",
            tenant_id="release-promotion",
            purpose_code="release",
        ),
        purpose="metric",
    ) as reader:
        for table_name in GOLD_TABLES:
            try:
                snapshot = reader.current_snapshot(table_name)
            except Exception as error:
                raise NewSourceJobRequired(
                    "New runtime cannot read retained Company Gold.",
                    code="PROMOTION_GOLD_READ_FAILED",
                ) from error
            if snapshot.table_name != table_name or not _integer(snapshot.row_count):
                _source_job(
                    "Retained Gold does not satisfy the new runtime schema.",
                    "PROMOTION_GOLD_SCHEMA_MISMATCH",
                )
            schema_acceptance[table_name] = _validate_gold_schema(
                reader,
                table_name,
                contracts[table_name],
                materialization_id=materialization_id
                if table_name in MATERIALIZATION_TABLES
                else None,
            )
            if table_name in NONEMPTY_TABLES and snapshot.row_count == 0:
                _source_job(
                    "Required retained Gold table is empty.", "PROMOTION_GOLD_REQUIRED_TABLE_EMPTY"
                )
            current[table_name] = snapshot
            if table_name in MATERIALIZATION_TABLES:
                scoped_counts[table_name] = _single_count(reader, table_name, materialization_id)

        snapshots, revisions, statuses = _validate_snapshot_set(analytical, current)
        for table_name in QUALITY_TABLES:
            if table_name == "gold.quality_profiles":
                rows = _execute(
                    reader,
                    "SELECT DISTINCT source_revision_ids, status FROM gold.quality_profiles",
                ).to_pylist()
                for row in rows:
                    lineage = row.get("source_revision_ids")
                    status = row.get("status")
                    if (
                        not isinstance(lineage, (list, tuple))
                        or not lineage
                        or not isinstance(status, str)
                    ):
                        _source_job(
                            "Quality profile lineage is incomplete.",
                            "PROMOTION_QUALITY_LINEAGE_INVALID",
                        )
                    observed_revisions.update(str(item) for item in lineage if str(item).strip())
                    observed_statuses.add(status.casefold().strip())
            else:
                rows = _execute(
                    reader,
                    f"SELECT DISTINCT source_revision_id, quality_status FROM {table_name}",  # noqa: S608
                ).to_pylist()
                for row in rows:
                    revision = row.get("source_revision_id")
                    status = row.get("quality_status")
                    if not _safe_id(revision) or not isinstance(status, str) or not status.strip():
                        _source_job(
                            "Quality observation lineage is incomplete.",
                            "PROMOTION_QUALITY_LINEAGE_INVALID",
                        )
                    observed_revisions.add(revision)
                    observed_statuses.add(status.casefold().strip())
        if observed_revisions != set(revisions) or observed_statuses != set(statuses):
            _source_job(
                "Current quality lineage differs from old activation.",
                "PROMOTION_QUALITY_LINEAGE_DRIFT",
            )

        profile_rows = _execute(
            reader,
            "SELECT entity_id, review_status, source_revision_ids "
            "FROM gold.company_counterparty_entity_profiles WHERE materialization_id = ?",
            (materialization_id,),
        ).to_pylist()
        if (
            len(profile_rows) != 1
            or not _safe_id(profile_rows[0].get("entity_id"))
            or profile_rows[0].get("review_status") not in {"approved", "source_asserted"}
            or not isinstance(profile_rows[0].get("source_revision_ids"), (list, tuple))
            or not profile_rows[0]["source_revision_ids"]
        ):
            _source_job(
                "Retained Company profile is not releasable.", "PROMOTION_COMPANY_PROFILE_INVALID"
            )
        entity_id = profile_rows[0]["entity_id"]

        semantic_queries = {
            "candidates": (
                "SELECT review_status, promotion_status, auto_usable, source_revision_ids "
                "FROM gold.company_counterparty_match_candidates WHERE materialization_id = ?"
            ),
            "signals": (
                "SELECT review_status, source_revision_ids "
                "FROM gold.company_counterparty_review_signals WHERE materialization_id = ?"
            ),
            "lineage": (
                "SELECT source_revision_ids FROM gold.company_counterparty_composite_lineage "
                "WHERE materialization_id = ?"
            ),
        }
        for name, sql in semantic_queries.items():
            rows = _execute(reader, sql, (materialization_id,)).to_pylist()
            if (
                len(rows)
                != scoped_counts[
                    {
                        "candidates": "gold.company_counterparty_match_candidates",
                        "signals": "gold.company_counterparty_review_signals",
                        "lineage": "gold.company_counterparty_composite_lineage",
                    }[name]
                ]
            ):
                _source_job(
                    "Semantic read does not cover the retained materialization.",
                    "PROMOTION_SEMANTIC_READ_PARTIAL",
                )
            semantic_rows[name] = rows

    if not semantic_rows["lineage"]:
        _source_job(
            "The retained materialization has no composite lineage.",
            "PROMOTION_SEMANTIC_LINEAGE_MISSING",
        )
    for row in semantic_rows["candidates"]:
        if (
            row.get("review_status") != "review_required"
            or row.get("promotion_status") != "not_promoted"
            or row.get("auto_usable") is not False
        ):
            _reject(
                "A retained match candidate bypasses review.",
                "PROMOTION_CANDIDATE_SEMANTICS_INVALID",
            )
    for row in semantic_rows["signals"]:
        if row.get("review_status") != "review_required":
            _reject("A retained signal bypasses review.", "PROMOTION_SIGNAL_SEMANTICS_INVALID")
    for rows in semantic_rows.values():
        for row in rows:
            lineage = row.get("source_revision_ids")
            if (
                not isinstance(lineage, (list, tuple))
                or not lineage
                or not set(str(item) for item in lineage).issubset(observed_revisions)
            ):
                _source_job(
                    "Semantic lineage is missing from approved source evidence.",
                    "PROMOTION_SEMANTIC_LINEAGE_INVALID",
                )

    contract_hash = canonical_json_hash(
        [contracts[name].model_dump(mode="json") for name in GOLD_TABLES]
    )
    acceptance = {
        "status": "pass",
        "gold_contracts_sha256": contract_hash,
        "schema_compatibility": schema_acceptance,
        "gold_snapshots": [current[name].model_dump(mode="json") for name in GOLD_TABLES],
        "scoped_row_counts": dict(sorted(scoped_counts.items())),
        "semantics": {
            "candidate_count": len(semantic_rows["candidates"]),
            "signal_count": len(semantic_rows["signals"]),
            "lineage_count": len(semantic_rows["lineage"]),
            "review_required": True,
            "auto_usable": False,
            "projection_sha256": canonical_json_hash(semantic_rows),
        },
    }
    return acceptance, entity_id, snapshots, revisions, statuses


def _fresh_query_acceptance(
    state: PromotionState,
    *,
    entity_id: str,
    materialization_id: str,
    scoped_counts: Mapping[str, int],
) -> dict[str, Any]:
    registry = production_approved_query_registry()
    journey = registry.get_journey("company-counterparty")
    if (
        journey.status != "approved"
        or journey.source_readiness != "validated_source"
        or tuple(journey.required_query_ids) != COMPANY_QUERY_IDS
    ):
        _reject(
            "New runtime Company query journey is not approved.", "PROMOTION_QUERY_JOURNEY_INVALID"
        )
    audit = RecordingQueryAuditSink()
    query = QueryService(
        policy=SqlPolicy(),
        executor=LakeQueryExecutor(state.reader_factory),
        approved_views=(*production_curated_views(), *production_report_views()),
        audit_sink=audit,
        role_resolver=lambda _context: ("analyst",),
    )
    approved = ApprovedQueryService(registry.query_registry, query)
    context = ReadContext(
        trace_id=f"existing-evidence-query-acceptance:{state.release_id}",
        principal_id="existing-evidence-promotion",
        tenant_id="release-promotion",
        purpose_code="release",
    )
    results: dict[str, Any] = {}
    for query_id in COMPANY_QUERY_IDS:
        definition = registry.get(query_id)
        if (
            definition.approval_status != "approved"
            or definition.source_readiness != "validated_source"
        ):
            _reject("New runtime query is not source-approved.", "PROMOTION_QUERY_NOT_APPROVED")
        response = approved.execute_by_id(
            query_id,
            {"entity_id": entity_id, "materialization_id": materialization_id},
            context,
        )
        if (
            response.truncated
            or tuple(column.name for column in response.columns) != tuple(definition.result_columns)
            or not response.evidence
        ):
            _reject("Fresh approved query acceptance failed.", "PROMOTION_QUERY_ACCEPTANCE_INVALID")
        results[query_id] = {
            "query_sha256": response.query_hash.hex_digest,
            "result_sha256": response.result_hash.hex_digest,
            "row_count": response.row_count,
            "column_count": len(response.columns),
            "evidence_count": len(response.evidence),
            "truncated": False,
        }
    expected_counts = {
        "company-counterparty-financials-v1": scoped_counts[
            "gold.company_counterparty_financial_observations"
        ],
        "company-counterparty-procurement-v1": scoped_counts[
            "gold.company_counterparty_procurement_observations"
        ],
        "company-counterparty-profile-v1": 1,
        "company-counterparty-relationships-v1": scoped_counts[
            "gold.company_counterparty_entity_relationships"
        ],
        "company-counterparty-review-signals-v1": scoped_counts[
            "gold.company_counterparty_review_signals"
        ],
    }
    if any(results[name]["row_count"] != count for name, count in expected_counts.items()):
        _source_job(
            "Fresh queries do not cover retained Gold.", "PROMOTION_QUERY_GOLD_COUNT_MISMATCH"
        )
    if len(audit.events) != len(COMPANY_QUERY_IDS) or any(
        item.get("status") != "succeeded" for item in audit.events
    ):
        _reject("Fresh approved query audit is incomplete.", "PROMOTION_QUERY_AUDIT_INVALID")
    return {
        "status": "pass",
        "contains_rows": False,
        "query_count": len(results),
        "queries": results,
    }


def _fresh_dane_acceptance(
    old_evidence: Mapping[str, Any], profile_path: Path, geography_reference: Path
) -> tuple[dict[str, Any], dict[str, Any]]:
    provider = DaneMarketProfileProvider(profile_path)
    geography = DivipolaReferenceLoader().load_json(geography_reference)
    expected_revisions = sorted(
        {*provider.source_revision_ids, str(geography.version.source_revision_id)}
    )
    if (
        old_evidence.get("schema_version") != "1.0"
        or old_evidence.get("kind") != "geography_profile_provider"
        or old_evidence.get("access_class") != "PUBLIC"
        or old_evidence.get("raw_or_bronze") is not False
        or old_evidence.get("provider_version") != provider.provider_version
        or old_evidence.get("provider_artifact_sha256") != provider.artifact_sha256
        or old_evidence.get("geography_version_id") != provider.geography_version_id
        or provider.geography_version_id != geography.version.geography_version_id
        or sorted(str(item) for item in old_evidence.get("source_revision_ids", ()))
        != expected_revisions
    ):
        _source_job(
            "Retained DANE evidence does not match the new provider.",
            "PROMOTION_DANE_EVIDENCE_MISMATCH",
        )
    units = {unit.geography_id: unit for unit in geography.units}
    checks: dict[str, Any] = {}
    for geography_id in ("geo-divipola-05", "geo-divipola-05001"):
        unit = units.get(geography_id)
        if unit is None:
            _source_job("DANE acceptance geography is missing.", "PROMOTION_DANE_GEOGRAPHY_MISSING")
        metrics = tuple(provider(unit, None))
        if not metrics or any(not item.rows or not item.evidence for item in metrics):
            _source_job("DANE profile read is incomplete.", "PROMOTION_DANE_PROFILE_INCOMPLETE")
        metric_revisions = {
            str(evidence.source_revision_id)
            for metric in metrics
            for evidence in metric.evidence
            if evidence.source_revision_id is not None
        }
        if not metric_revisions or not metric_revisions.issubset(set(provider.source_revision_ids)):
            _source_job(
                "DANE profile lineage is invalid.", "PROMOTION_DANE_PROFILE_LINEAGE_INVALID"
            )
        checks[geography_id] = {
            "metric_count": len(metrics),
            "row_count": sum(len(item.rows) for item in metrics),
            "result_set_sha256": canonical_json_hash(
                [item.result_hash.hex_digest for item in metrics]
            ),
        }
    acceptance = {
        "status": "pass",
        "provider_version": provider.provider_version,
        "provider_artifact_sha256": provider.artifact_sha256,
        "geography_reference_sha256": _sha256(
            geography_reference, code="PROMOTION_DANE_GEOGRAPHY_INVALID"
        ),
        "source_revision_ids": expected_revisions,
        "profile_reads": checks,
    }
    evidence = {
        "schema_version": "1.0",
        "kind": "geography_profile_provider",
        "access_class": "PUBLIC",
        "raw_or_bronze": False,
        "provider_version": provider.provider_version,
        "provider_artifact_path": str(profile_path.resolve()),
        "provider_artifact_sha256": provider.artifact_sha256,
        "geography_version_id": provider.geography_version_id,
        "source_revision_ids": expected_revisions,
    }
    return acceptance, evidence


def _verify_unchanged(files: Mapping[Path, str]) -> None:
    for path, expected in files.items():
        if _sha256(path, code="PROMOTION_OLD_ARTIFACT_CHANGED") != expected:
            _reject(
                "Old activation evidence changed during promotion.",
                "PROMOTION_OLD_ARTIFACT_CHANGED",
            )


def _write_json_create(path: Path, payload: Mapping[str, Any]) -> str:
    encoded = canonical_json_dumps(payload).encode("utf-8")
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="wb", dir=destination.parent, prefix=f".{destination.name}.", delete=False
    ) as stream:
        temporary = Path(stream.name)
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.link(temporary, destination)
    except FileExistsError:
        _reject("New activation evidence already exists.", "PROMOTION_OUTPUT_EXISTS")
    finally:
        temporary.unlink(missing_ok=True)
    return hashlib.sha256(encoded).hexdigest()


def _validate_base_result(result: Any, release_id: str, root: Path) -> Path:
    if not isinstance(result, Mapping):
        _reject(
            "Release evidence service returned an invalid result.", "PROMOTION_STAGE_RESULT_INVALID"
        )
    manifest_path = root / "activation-manifest.json"
    if (
        result.get("status") != "promoted"
        or result.get("release_id") != release_id
        or result.get("manifest_path") != str(manifest_path.resolve())
        or not isinstance(result.get("manifest_sha256"), str)
        or HASH_PATTERN.fullmatch(result["manifest_sha256"]) is None
        or _sha256(manifest_path, code="PROMOTION_STAGE_MANIFEST_INVALID")
        != result["manifest_sha256"]
    ):
        _reject(
            "Release evidence service result does not match its files.",
            "PROMOTION_STAGE_RESULT_INVALID",
        )
    config = ActivationConfig.from_path(manifest_path)
    if config.release_id != release_id or {
        name for name, domain in config.domains.items() if domain.promoted
    } != {"analytical_query"}:
        _reject(
            "Release evidence service activated an unexpected domain.",
            "PROMOTION_STAGE_DOMAIN_INVALID",
        )
    artifact = config.domains["analytical_query"].evidence
    if len(artifact) != 1 or artifact[0].path.resolve().parent != root.resolve():
        _reject("Analytical evidence artifact path is invalid.", "PROMOTION_STAGE_ARTIFACT_INVALID")
    return manifest_path


def _promote_dane_create_only(
    *,
    base_manifest: Path,
    evidence_path: Path,
    profile_path: Path,
    geography_reference: Path,
    output: Path,
    release_id: str,
) -> dict[str, str]:
    temporary = output.parent / f".{output.name}.{os.getpid()}.candidate"
    if temporary.exists() or output.exists():
        _reject("New DANE activation output already exists.", "PROMOTION_OUTPUT_EXISTS")
    try:
        result = promote_dane_profile(
            existing_manifest=base_manifest,
            evidence_path=evidence_path,
            profile_path=profile_path,
            geography_reference=geography_reference,
            output=temporary,
            release_id=release_id,
        )
        try:
            os.link(temporary, output)
        except FileExistsError:
            _reject("New DANE activation output already exists.", "PROMOTION_OUTPUT_EXISTS")
    finally:
        temporary.unlink(missing_ok=True)
    result["manifest_path"] = str(output.resolve())
    result["manifest_sha256"] = _sha256(output, code="PROMOTION_DANE_MANIFEST_INVALID")
    return result


def promote_existing_evidence(
    *,
    old_manifest: Path,
    old_release: str,
    new_release: str,
    release_identity: Path,
    state: PromotionState,
    dane_profile: Path,
    geography_reference: Path,
) -> dict[str, Any]:
    """Validate retained evidence under a new runtime and create a new activation."""

    if (
        RELEASE_PATTERN.fullmatch(old_release) is None
        or RELEASE_PATTERN.fullmatch(new_release) is None
        or old_release == new_release
    ):
        _reject(
            "Old and new release IDs must be distinct sha-40 values.",
            "PROMOTION_RELEASE_ID_INVALID",
        )
    if state.release_id != new_release:
        _reject(
            "Promotion is not running in the exact new runtime.",
            "PROMOTION_RUNTIME_RELEASE_MISMATCH",
        )
    for directory, code in (
        (state.state_dir, "PROMOTION_STATE_DIR_INVALID"),
        (state.work_dir, "PROMOTION_WORK_DIR_INVALID"),
    ):
        if (
            not Path(directory).is_absolute()
            or not Path(directory).is_dir()
            or Path(directory).is_symlink()
        ):
            _reject("Promotion runtime directory is invalid.", code)
    evidence_root = state.work_dir / "release-evidence"
    if evidence_root.exists() and (evidence_root.is_symlink() or not evidence_root.is_dir()):
        _reject(
            "Release evidence root is invalid.",
            "PROMOTION_RELEASE_EVIDENCE_ROOT_INVALID",
        )
    new_root = evidence_root / new_release
    if new_root.exists() or new_root.is_symlink():
        _reject("New release evidence directory already exists.", "PROMOTION_OUTPUT_EXISTS")
    runner = getattr(state.promotion_service, "run_stage", None)
    if not callable(runner):
        _reject("Runtime release evidence service is unavailable.", "PROMOTION_STAGE_UNAVAILABLE")

    identity = _validate_release_identity(release_identity, new_release)
    old = _load_old_activation(old_manifest, old_release, state.work_dir)
    gold, entity_id, snapshots, revisions, statuses = _fresh_gold_acceptance(state, old.analytical)
    materialization_id = str(old.analytical["materialization_id"])
    queries = _fresh_query_acceptance(
        state,
        entity_id=entity_id,
        materialization_id=materialization_id,
        scoped_counts=gold["scoped_row_counts"],
    )
    dane, new_dane_evidence = _fresh_dane_acceptance(
        old.geography, dane_profile, geography_reference
    )
    checked_at = state.clock().astimezone(UTC).isoformat()
    acceptance = {
        "schema_version": "1.0",
        "kind": "existing_evidence_runtime_acceptance",
        "status": "pass",
        "checked_at": checked_at,
        "old_release_id": old_release,
        "new_release_id": new_release,
        "old_manifest_sha256": old.manifest_sha256,
        "release_identity_sha256": identity["receipt_sha256"],
        "context_tar_sha256": identity["context_tar_sha256"],
        "images_sha256": identity["images_sha256"],
        "source_fetch_performed": False,
        "gold": gold,
        "approved_queries": queries,
        "dane": dane,
    }
    _verify_unchanged(old.files)

    evidence_root.mkdir(parents=True, exist_ok=True)
    try:
        new_root.mkdir()
    except FileExistsError:
        _reject("New release evidence directory already exists.", "PROMOTION_OUTPUT_EXISTS")
    views = [item.model_dump(mode="json") for item in P15_APPROVED_VIEWS]
    stage_payload = {
        "pipeline_run_id": f"existing-evidence-promotion-{new_release}",
        "idempotency_key": f"existing-evidence-promotion:{new_release}",
        "trace_id": f"existing-evidence-promotion:{new_release}",
        "requested_by": "existing-evidence-promotion",
        "release_id": new_release,
        "domains": {
            "analytical_query": {
                "kind": "approved_view_registry",
                "views": views,
                "approved_view_registry_hash": canonical_json_hash(views),
                "source_revision_ids": revisions,
                "quality_statuses": statuses,
                "source_snapshots": snapshots,
                "materialization_id": materialization_id,
                "existing_evidence_promotion": acceptance,
            }
        },
    }
    stage_result = runner("release/evidence", stage_payload)
    base_manifest = _validate_base_result(stage_result, new_release, new_root)

    new_dane_evidence["existing_evidence_promotion"] = {
        "schema_version": "1.0",
        "status": "pass",
        "checked_at": checked_at,
        "old_release_id": old_release,
        "new_release_id": new_release,
        "old_evidence_sha256": next(
            digest
            for path, digest in old.files.items()
            if _read_object(path, code="PROMOTION_OLD_ARTIFACT_CHANGED").get("kind")
            == "geography_profile_provider"
        ),
        "release_identity_sha256": identity["receipt_sha256"],
        "profile_reads": dane["profile_reads"],
        "source_fetch_performed": False,
    }
    dane_evidence_path = new_root / "dane-market-profile-evidence.json"
    dane_evidence_hash = _write_json_create(dane_evidence_path, new_dane_evidence)
    final_manifest = new_root / "activation-manifest-with-dane.json"
    dane_result = _promote_dane_create_only(
        base_manifest=base_manifest,
        evidence_path=dane_evidence_path,
        profile_path=dane_profile,
        geography_reference=geography_reference,
        output=final_manifest,
        release_id=new_release,
    )
    final_config = ActivationConfig.from_path(final_manifest)
    if (
        final_config.release_id != new_release
        or {name for name, domain in final_config.domains.items() if domain.promoted}
        != PROMOTED_DOMAINS
    ):
        _reject("Final activation domain set is invalid.", "PROMOTION_FINAL_MANIFEST_INVALID")
    _verify_unchanged(old.files)
    return {
        "status": "promoted",
        "old_release_id": old_release,
        "new_release_id": new_release,
        "manifest_path": str(final_manifest.resolve()),
        "manifest_sha256": dane_result["manifest_sha256"],
        "analytical_manifest_sha256": stage_result["manifest_sha256"],
        "dane_evidence_sha256": dane_evidence_hash,
        "release_identity_sha256": identity["receipt_sha256"],
        "source_fetch_performed": False,
        "source_job_required": False,
        "approved_query_count": len(COMPANY_QUERY_IDS),
        "dane_profile_read_count": len(dane["profile_reads"]),
    }


def _runtime_state(*, new_release: str, state_dir: Path, work_dir: Path) -> PromotionState:
    environment_release = os.environ.get("CPDI_RELEASE_ID", "")
    environment_state = os.environ.get("CPDI_STATE_DIR", "")
    environment_work = os.environ.get("CPDI_WORK_DIR", "")
    if environment_release != new_release:
        _reject(
            "CPDI_RELEASE_ID is not the asserted new release.", "PROMOTION_RUNTIME_RELEASE_MISMATCH"
        )
    if environment_state != str(state_dir) or environment_work != str(work_dir):
        _reject(
            "Runtime state/work paths do not match CLI assertions.",
            "PROMOTION_RUNTIME_PATH_MISMATCH",
        )
    from cpdi_orchestration import load_configured_resources

    resources = load_configured_resources()
    runtime_runner = getattr(resources.metrics, "_runner", None)
    lake_contracts = getattr(runtime_runner, "lake_contracts", None)
    if not isinstance(lake_contracts, Mapping):
        _reject("New runtime lake contracts are unavailable.", "PROMOTION_GOLD_CONTRACT_MISSING")
    return PromotionState(
        release_id=new_release,
        state_dir=state_dir,
        work_dir=work_dir,
        reader_factory=resources.lake_reader_factory,
        lake_contracts=lake_contracts,
        promotion_service=resources.object_store,
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Validate retained Gold under an exact new runtime and create new activation evidence."
        )
    )
    parser.add_argument("--old-manifest", required=True, type=Path)
    parser.add_argument("--old-release", required=True)
    parser.add_argument("--new-release", required=True)
    parser.add_argument("--release-identity", required=True, type=Path)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument(
        "--dane-profile",
        type=Path,
        default=Path(
            "/app/releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz"
        ),
    )
    parser.add_argument(
        "--geography-reference",
        type=Path,
        default=Path(
            "/app/releases/native_stack_r1/data/geography/divipola-observed-2024-12-30.json"
        ),
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        state = _runtime_state(
            new_release=args.new_release,
            state_dir=args.state_dir,
            work_dir=args.work_dir,
        )
        result = promote_existing_evidence(
            old_manifest=args.old_manifest,
            old_release=args.old_release,
            new_release=args.new_release,
            release_identity=args.release_identity,
            state=state,
            dane_profile=args.dane_profile,
            geography_reference=args.geography_reference,
        )
    except NewSourceJobRequired as error:
        code = error.to_error_detail().code
        print(
            "CPDI_EXISTING_EVIDENCE_PROMOTION_RESULT:"
            + canonical_json_dumps(
                {
                    "status": "new_source_job_required",
                    "safe_code": code,
                    "source_job_required": True,
                }
            )
        )
        return 2
    except ContractViolation as error:
        code = error.to_error_detail().code
        print(
            "CPDI_EXISTING_EVIDENCE_PROMOTION_RESULT:"
            + canonical_json_dumps(
                {"status": "rejected", "safe_code": code, "source_job_required": False}
            )
        )
        return 1
    except Exception:
        print(
            "CPDI_EXISTING_EVIDENCE_PROMOTION_RESULT:"
            + canonical_json_dumps(
                {
                    "status": "rejected",
                    "safe_code": "PROMOTION_UNEXPECTED_FAILURE",
                    "source_job_required": False,
                }
            )
        )
        return 1
    print("CPDI_EXISTING_EVIDENCE_PROMOTION_RESULT:" + canonical_json_dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
