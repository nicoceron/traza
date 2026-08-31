"""Object-store preparation, parser planning, execution, and summaries."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path

import pyarrow as pa

from cpdi_contracts import (
    ContractViolation,
    HashRef,
    IntegrityFailure,
    JsonValue,
    LocalArtifact,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    ParsedBatch,
    ParserPlan,
    ParseSummary,
    RunContext,
    TableContract,
)
from cpdi_object_store import ObjectStore
from cpdi_parsers.models import ParseExecutionState, ParseMetrics
from cpdi_parsers.registry import ParserRegistry


def _schema_hash(schema: pa.Schema) -> HashRef:
    payload = {
        "fields": [
            {"name": field.name, "nullable": field.nullable, "type": str(field.type)}
            for field in schema
        ]
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return HashRef(hex_digest=hashlib.sha256(canonical).hexdigest())


def _remove_local_file(path: Path) -> None:
    if path.is_file() or path.is_symlink():
        path.unlink(missing_ok=True)


class ParseService:
    def __init__(
        self,
        registry: ParserRegistry,
        object_store: ObjectStore,
        *,
        quarantine_workspace: Path,
    ) -> None:
        self._registry = registry
        self._store = object_store
        self._quarantine_workspace = Path(quarantine_workspace).resolve(strict=False)
        self._quarantine_workspace.mkdir(parents=True, exist_ok=True)
        self._last_state: ParseExecutionState | None = None
        self._contract_versions: dict[str, str] = {}

    @property
    def last_execution_state(self) -> ParseExecutionState | None:
        return self._last_state

    def prepare(self, object_ref: ObjectRef, workspace: Path) -> LocalArtifact:
        workspace = Path(workspace).resolve(strict=False)
        workspace.mkdir(parents=True, exist_ok=True)
        filename = Path(object_ref.key.root).name
        suffix = Path(filename).suffix
        destination = workspace / f"{object_ref.sha256.hex_digest}{suffix}"
        try:
            self._store.download(object_ref, destination)
            if not destination.is_file() or destination.is_symlink():
                raise IntegrityFailure(
                    "Prepared parser artifact is unsafe.", code="LOCAL_ARTIFACT_UNSAFE"
                )
            return LocalArtifact(
                object_ref=object_ref,
                local_path=destination,
                filename=filename,
                media_type=object_ref.content_type,
                size_bytes=object_ref.size_bytes,
                sha256=object_ref.sha256,
            )
        except BaseException:
            _remove_local_file(destination)
            raise

    def plan(
        self,
        artifact: LocalArtifact,
        table_contract: TableContract,
        options: Mapping[str, JsonValue],
    ) -> ParserPlan:
        try:
            return self._plan(artifact, table_contract, options)
        except BaseException:
            _remove_local_file(artifact.local_path)
            raise

    def _plan(
        self,
        artifact: LocalArtifact,
        table_contract: TableContract,
        options: Mapping[str, JsonValue],
    ) -> ParserPlan:
        hint = options.get("parser_hint")
        if hint is not None and not isinstance(hint, str):
            raise ContractViolation("Parser hint must be a string.", code="PARSER_HINT_INVALID")
        selection = self._registry.select(artifact, hint)
        format_options = dict(options)
        format_options["parser_id"] = selection.parser_id
        selected_sheets = format_options.pop("selected_sheets", [])
        selected_members = format_options.pop("selected_members", [])
        if not isinstance(selected_sheets, list) or not all(
            isinstance(item, str) for item in selected_sheets
        ):
            raise ContractViolation("Selected sheets are invalid.", code="SHEET_SELECTION_INVALID")
        if not isinstance(selected_members, list) or not all(
            isinstance(item, str) for item in selected_members
        ):
            raise ContractViolation(
                "Selected members are invalid.", code="MEMBER_SELECTION_INVALID"
            )
        encoding = format_options.pop("encoding", selection.inspection.detected_encoding)
        batch_rows = int(format_options.pop("batch_rows", 50_000))
        max_rows = format_options.pop("max_rows", None)
        strict = bool(format_options.pop("strict", True))
        self._contract_versions[str(table_contract.contract_id)] = table_contract.contract_version
        return ParserPlan(
            table_contract=table_contract,
            selected_members=selected_members,
            selected_sheets=selected_sheets,
            encoding=str(encoding) if encoding is not None else None,
            format_options=format_options,
            batch_rows=batch_rows,
            max_rows=int(max_rows) if max_rows is not None else None,
            strict=strict,
        )

    def _quarantine_receipt(
        self,
        artifact: LocalArtifact,
        parser_id: str,
        revision_id: str,
        metrics: ParseMetrics,
    ) -> ObjectRef | None:
        if not metrics.rows_quarantined:
            return None
        payload = {
            "contract_version": "1.0",
            "input_hash": artifact.sha256.model_dump(mode="json"),
            "parser_id": parser_id,
            "rows_quarantined": metrics.rows_quarantined,
            "warning_codes": sorted(set(metrics.warning_codes)),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        digest = hashlib.sha256(encoded).hexdigest()
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=".cpdi-quarantine-", dir=self._quarantine_workspace, delete=False
            ) as stream:
                temporary = Path(stream.name)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            return self._store.put_file(
                temporary,
                ObjectKey(f"quarantine/{revision_id}/{digest}.json"),
                ObjectMetadata(content_type="application/json"),
            )
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def parse(
        self,
        artifact: LocalArtifact,
        plan: ParserPlan,
        context: RunContext,
    ) -> Iterator[ParsedBatch]:
        try:
            yield from self._parse(artifact, plan, context)
        finally:
            _remove_local_file(artifact.local_path)

    def _parse(
        self,
        artifact: LocalArtifact,
        plan: ParserPlan,
        context: RunContext,
    ) -> Iterator[ParsedBatch]:
        if context.dry_run:
            raise ContractViolation(
                "A dry-run context cannot parse artifacts.", code="DRY_RUN_PARSE"
            )
        hasher = hashlib.sha256()
        with artifact.local_path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                hasher.update(chunk)
        digest = hasher.hexdigest()
        if digest != artifact.sha256.hex_digest:
            raise IntegrityFailure(
                "Prepared parser artifact changed.", code="LOCAL_ARTIFACT_INTEGRITY"
            )
        parser_id = plan.format_options.get("parser_id")
        if not isinstance(parser_id, str):
            raise ContractViolation(
                "Parser plan has no selected parser.", code="PARSER_NOT_SELECTED"
            )
        source_revision_id = plan.format_options.get("source_revision_id")
        source_asset_id = plan.format_options.get("source_asset_id")
        if not isinstance(source_revision_id, str) or not isinstance(source_asset_id, str):
            raise ContractViolation(
                "Parser lineage is incomplete.", code="PARSER_LINEAGE_OPTION_MISSING"
            )
        parser = self._registry.get(parser_id)
        options = dict(plan.format_options)
        options["pipeline_run_id"] = str(context.pipeline_run_id)
        execution_plan = plan.model_copy(update={"format_options": options})
        schemas: list[HashRef] = []
        emitted_rows = 0
        try:
            for parsed in parser.parse(artifact, execution_plan):
                if parsed.batch.num_rows > plan.batch_rows:
                    raise ContractViolation(
                        "Parser emitted an oversized batch.", code="BATCH_TOO_LARGE"
                    )
                current_hash = _schema_hash(parsed.batch.schema)
                if schemas and current_hash != schemas[0]:
                    raise ContractViolation(
                        "Parser schema drifted within one run.", code="SCHEMA_DRIFT"
                    )
                schemas.append(current_hash)
                emitted_rows += parsed.batch.num_rows
                yield parsed
        finally:
            metrics = getattr(parser, "metrics", ParseMetrics())
            quarantine = self._quarantine_receipt(artifact, parser_id, source_revision_id, metrics)
            warnings = sorted(set(metrics.warning_codes))
            schema_hash = schemas[0] if schemas else _schema_hash(pa.schema([]))
            self._last_state = ParseExecutionState(
                parser_id=parser_id,
                parser_version=getattr(parser, "parser_version", "unknown"),
                source_revision_id=source_revision_id,
                input_hash=artifact.sha256,
                table_contract_id=str(plan.table_contract.contract_id),
                rows_seen=max(metrics.rows_seen, emitted_rows + metrics.rows_quarantined),
                rows_emitted=emitted_rows,
                rows_quarantined=metrics.rows_quarantined,
                schema_hash=schema_hash,
                warning_codes=warnings,
                quarantine_objects=[quarantine] if quarantine is not None else [],
            )

    def summarize(self, emitted: ParseExecutionState) -> ParseSummary:
        try:
            version = self._contract_versions[str(emitted.table_contract_id)]
        except KeyError:
            raise ContractViolation(
                "Table contract version is unavailable for summary.",
                code="CONTRACT_VERSION_MISSING",
            ) from None
        return ParseSummary(
            parser_id=emitted.parser_id,
            parser_version=emitted.parser_version,
            source_revision_id=emitted.source_revision_id,
            input_hash=emitted.input_hash,
            table_contract_id=emitted.table_contract_id,
            table_contract_version=version,
            rows_seen=emitted.rows_seen,
            rows_emitted=emitted.rows_emitted,
            rows_quarantined=emitted.rows_quarantined,
            schema_hash=emitted.schema_hash,
            warning_codes=emitted.warning_codes,
            quarantine_objects=emitted.quarantine_objects,
        )


__all__ = ["ParseService"]
