"""Discovery and snapshot transaction runners."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cpdi_catalog_state import SQLiteCatalogState
from cpdi_contracts import (
    Clock,
    ContractViolation,
    CoverageBucket,
    DiscoveryRequest,
    DiscoveryRunResult,
    EvidenceRef,
    RunContext,
    SnapshotRunResult,
    SourceAsset,
    SourceRevisionSummary,
    canonical_json_dumps,
)
from cpdi_ingest.http import ManagedHttpClient
from cpdi_ingest.raw import RawPreservationService


def _safe_code(error: Exception) -> str:
    code = getattr(error, "code", None)
    return str(code or type(error).__name__).upper()[:100]


_REQUEST_BODY_METADATA_KEYS = frozenset(
    {"query_values", "json_body", "json_body_sha256", "json_body_size_bytes"}
)


def _redact_request_body_metadata(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _redact_request_body_metadata(item)
            for key, item in value.items()
            if key not in _REQUEST_BODY_METADATA_KEYS
        }
    if isinstance(value, list):
        return [_redact_request_body_metadata(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_request_body_metadata(item) for item in value)
    return value


def _snapshot_metadata(asset: SourceAsset) -> bytes:
    """Serialize catalog metadata without persisting an endpoint request body."""
    source_metadata = _redact_request_body_metadata(asset.source_metadata)
    return canonical_json_dumps(source_metadata).encode("utf-8")


def _is_reconciliation_count_part(part: Any) -> bool:
    return part.part_id == "reconciliation-count" or part.part_id.startswith(
        "reconciliation-count-"
    )


def _validate_snapshot_execution_shape(plan: Any) -> None:
    """Reject plans whose correctness cannot be represented by P07 yet.

    ``SnapshotRunResult`` currently exposes one usable revision.  Fetching a
    multi-part dataset and returning only its final page would silently lose
    data, while accepting declared row counts without a parser-backed
    reconciliation would make the count assertion meaningless.  Both shapes
    therefore fail before network or state mutation.
    """

    data_parts = tuple(part for part in plan.parts if part.role == "data")
    if plan.mode != "metadata_only" and not data_parts:
        raise ContractViolation(
            "A data snapshot with no rows requires an explicit stale-row reconciliation.",
            code="SNAPSHOT_ZERO_ROW_RECONCILIATION_REQUIRED",
        )
    if len(data_parts) > 1:
        raise ContractViolation(
            "A multi-part data snapshot requires plural revision orchestration.",
            code="SNAPSHOT_MULTIPART_DATA_UNSUPPORTED",
        )
    count_parts = tuple(part for part in plan.parts if _is_reconciliation_count_part(part))
    if count_parts:
        json_data_parts = tuple(
            part
            for part in data_parts
            if part.parser_hint == "json"
            and "application/json" in part.request.expected_content_types
        )
        if len(count_parts) != 1 or len(json_data_parts) != 1:
            raise ContractViolation(
                "Count reconciliation supports exactly one count and one JSON data part.",
                code="SNAPSHOT_COUNT_RECONCILIATION_REQUIRED",
            )
    elif any(part.expected_record_count is not None for part in data_parts):
        raise ContractViolation(
            "Declared source record counts require parser-backed reconciliation.",
            code="SNAPSHOT_COUNT_RECONCILIATION_REQUIRED",
        )


def _count_observation(path: Path) -> int:
    """Read a bounded Socrata count response without exposing its raw value."""

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
            raise ValueError("count response shape")
        raw_count = payload[0].get("count")
        if isinstance(raw_count, bool):
            raise ValueError("boolean count")
        if isinstance(raw_count, int):
            count = raw_count
        elif isinstance(raw_count, str) and raw_count.isascii() and raw_count.isdigit():
            count = int(raw_count)
        else:
            raise ValueError("count value")
        if count < 0:
            raise ValueError("negative count")
        return count
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
        raise ContractViolation(
            "The source count response was not a strict non-negative integer observation.",
            code="SNAPSHOT_COUNT_OBSERVATION_INVALID",
        ) from error


def _json_array_record_count(path: Path) -> int:
    """Count a top-level JSON array incrementally, retaining at most one item."""

    decoder = json.JSONDecoder()
    buffer = ""
    position = 0
    eof = False

    try:
        with path.open("r", encoding="utf-8") as stream:

            def fill() -> None:
                nonlocal buffer, position, eof
                if position:
                    buffer = buffer[position:]
                    position = 0
                chunk = stream.read(65_536)
                if chunk:
                    buffer += chunk
                else:
                    eof = True

            def skip_space() -> None:
                nonlocal position
                while True:
                    while position < len(buffer) and buffer[position].isspace():
                        position += 1
                    if position < len(buffer) or eof:
                        return
                    fill()

            fill()
            skip_space()
            if position >= len(buffer) or buffer[position] != "[":
                raise ValueError("top-level value is not an array")
            position += 1
            count = 0

            skip_space()
            if position < len(buffer) and buffer[position] == "]":
                position += 1
            else:
                while True:
                    while True:
                        try:
                            _, end = decoder.raw_decode(buffer, position)
                            position = end
                            break
                        except json.JSONDecodeError:
                            if eof:
                                raise
                            fill()
                    count += 1
                    skip_space()
                    if position >= len(buffer):
                        raise ValueError("unterminated array")
                    delimiter = buffer[position]
                    position += 1
                    if delimiter == "]":
                        break
                    if delimiter != ",":
                        raise ValueError("invalid array delimiter")
                    skip_space()

            skip_space()
            if not eof:
                fill()
                skip_space()
            if position != len(buffer):
                raise ValueError("trailing JSON content")
            return count
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
        raise ContractViolation(
            "The source data response was not a valid top-level JSON array.",
            code="SNAPSHOT_DATA_COUNT_INVALID",
        ) from error


class DiscoveryRunner:
    def __init__(self, catalog: SQLiteCatalogState, *, clock: Clock) -> None:
        self._catalog = catalog
        self._clock = clock

    async def run(
        self, discoverer, request: DiscoveryRequest, context: RunContext
    ) -> DiscoveryRunResult:
        if context.dry_run:
            raise ContractViolation(
                "A dry-run context cannot mutate discovery state.", code="DRY_RUN_WRITE"
            )
        if discoverer.descriptor.source_system_id != request.source_system_id:
            raise ContractViolation(
                "Discoverer source does not match request.", code="SOURCE_MISMATCH"
            )
        with self._catalog.write(context) as state:
            scan = state.scans.begin_scan(
                request.source_system_id,
                discoverer.descriptor.connector_version,
                self._clock.now_utc(),
            )
        effective_request = request.model_copy(update={"scan_run_id": scan.scan_run_id})
        batches = 0
        discovered = 0
        next_cursor = request.cursor
        terminal = False
        warnings: list[str] = []
        try:
            async for batch in discoverer.discover(effective_request):
                batches += 1
                if discovered + len(batch.items) > request.max_items:
                    raise ContractViolation(
                        "Discovery emitted more resources than the request limit.",
                        code="DISCOVERY_LIMIT_EXCEEDED",
                    )
                with self._catalog.write(context) as state:
                    for resource in batch.items:
                        state.scans.record_observation(scan.scan_run_id, resource)
                        state.assets.upsert_discovered(resource, scan.scan_run_id)
                discovered += len(batch.items)
                next_cursor = batch.next_cursor
                terminal = batch.terminal
                if terminal:
                    break
        except Exception as error:
            code = _safe_code(error)
            with self._catalog.write(context) as state:
                state.scans.record_terminal_exception(
                    scan.scan_run_id,
                    code,
                    "Discovery terminated safely.",
                    request.seed,
                )
            warnings.append(code)
            terminal = False

        counts = CoverageBucket(
            dimensions={"source_system_id": str(request.source_system_id)},
            discovered=discovered,
            classified=discovered,
            inaccessible=0,
            unresolved=0,
        )
        with self._catalog.write(context) as state:
            completed = state.scans.finish_scan(scan.scan_run_id, counts, self._clock.now_utc())
        return DiscoveryRunResult(
            scan=completed,
            batches=batches,
            discovered_count=discovered,
            next_cursor=next_cursor,
            terminal=terminal,
            evidence=[],
            warnings=warnings,
        )


class SnapshotRunner:
    def __init__(
        self,
        http: ManagedHttpClient,
        raw_preservation: RawPreservationService,
        catalog: SQLiteCatalogState,
    ) -> None:
        self._http = http
        self._raw = raw_preservation
        self._catalog = catalog

    async def run(
        self,
        planner,
        interpreter,
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
        context: RunContext,
    ) -> SnapshotRunResult:
        plan = planner.plan_snapshot(asset, previous)
        if plan.asset_id != asset.asset_id:
            raise ContractViolation(
                "Snapshot plan does not match asset.", code="SNAPSHOT_ASSET_MISMATCH"
            )
        if not plan.parts:
            raise ContractViolation("Snapshot plan has no fetch parts.", code="SNAPSHOT_EMPTY_PLAN")
        _validate_snapshot_execution_shape(plan)

        final_preserved = None
        final_revision = None
        evidence: list[EvidenceRef] = []
        warnings = list(plan.warnings)
        metadata = _snapshot_metadata(asset)
        count_observation: int | None = None
        data_observation: int | None = None
        has_count_reconciliation = any(_is_reconciliation_count_part(part) for part in plan.parts)
        spool_paths: set[Path] = set()
        try:
            for part in plan.parts:
                fetched = await self._http.fetch(part.request, context)
                spool_paths.add(Path(fetched.local_spool_path))
                if fetched.classification in {"maintenance_html", "error_body", "unsupported"}:
                    if part.required:
                        raise ContractViolation(
                            "A required snapshot part was not usable.",
                            code=f"FETCH_{fetched.classification.upper()}",
                        )
                    warnings.append(f"OPTIONAL_{part.part_id}_{fetched.classification}".upper())
                    fetched.local_spool_path.unlink(missing_ok=True)
                    continue
                observation_error: ContractViolation | None = None
                try:
                    if _is_reconciliation_count_part(part):
                        count_observation = _count_observation(fetched.local_spool_path)
                    elif has_count_reconciliation and part.role == "data":
                        data_observation = _json_array_record_count(fetched.local_spool_path)
                except ContractViolation as error:
                    # Preserve and register the offending body before failing so
                    # operators can audit the source response without a checkpoint.
                    observation_error = error
                preserved = self._raw.preserve(part.request, fetched, metadata, context)
                with self._catalog.write(context) as state:
                    revision = state.revisions.register_raw_revision(preserved.manifest)
                final_preserved = preserved
                final_revision = revision
                evidence.append(
                    EvidenceRef(
                        evidence_id=f"manifest-{revision.revision_id}",
                        evidence_type="source_manifest",
                        object_id=str(preserved.manifest_ref.key.root),
                        source_revision_id=revision.revision_id,
                        label=f"Raw source manifest for {part.part_id}",
                        access_class=asset.access_class,
                        as_of=revision.retrieved_at,
                        uri=f"object://{preserved.manifest_ref.bucket}/{preserved.manifest_ref.key.root}",
                    )
                )
                if observation_error is not None:
                    raise observation_error
        finally:
            for spool in spool_paths:
                if spool.is_file() or spool.is_symlink():
                    spool.unlink(missing_ok=True)

        if final_preserved is None or final_revision is None:
            raise ContractViolation(
                "Snapshot produced no committed revision.", code="SNAPSHOT_NO_REVISION"
            )
        if has_count_reconciliation:
            if count_observation is None or data_observation is None:
                raise ContractViolation(
                    "Snapshot count and data observations were not both available.",
                    code="SNAPSHOT_COUNT_RECONCILIATION_INCOMPLETE",
                )
            if count_observation != data_observation:
                raise ContractViolation(
                    "Snapshot source count did not match the JSON data record count.",
                    code="SNAPSHOT_COUNT_MISMATCH",
                )
            warnings.append("SNAPSHOT_COUNT_RECONCILED")
        interpretation = interpreter.interpret(final_preserved.manifest)
        if interpretation.revision_id != final_revision.revision_id:
            raise ContractViolation(
                "Source interpretation revision does not match commit.",
                code="INTERPRETATION_REVISION_MISMATCH",
            )

        checkpoint = None
        with self._catalog.write(context) as state:
            if plan.replacement_suspected and previous is not None:
                state.revisions.record_source_replacement(
                    asset.asset_id,
                    previous.revision_id,
                    final_revision.revision_id,
                    evidence,
                )
            if plan.checkpoint_candidate is not None:
                current = state.checkpoints.get(
                    asset.source_system_id,
                    asset.asset_id,
                    plan.checkpoint_candidate.kind,
                )
                checkpoint = state.checkpoints.compare_and_set(
                    asset.source_system_id,
                    asset.asset_id,
                    plan.checkpoint_candidate.kind,
                    current.version if current is not None else None,
                    plan.checkpoint_candidate,
                    final_revision.revision_id,
                )

        status = "metadata_only" if plan.mode == "metadata_only" else "created"
        if previous is not None and previous.body_hash == final_revision.body_hash:
            status = "unchanged"
        return SnapshotRunResult(
            asset_id=asset.asset_id,
            revision=final_revision,
            interpretation=interpretation,
            checkpoint=checkpoint,
            status=status,
            evidence=evidence,
            warnings=warnings,
        )


__all__ = ["DiscoveryRunner", "SnapshotRunner"]
