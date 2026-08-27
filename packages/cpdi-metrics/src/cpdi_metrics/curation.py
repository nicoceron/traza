"""Versioned Polars curated models that emit P06-owned ParsedBatch contracts."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping, Sequence

import polars as pl
import pyarrow as pa

from cpdi_contracts import (
    BatchLineage,
    Conflict,
    ContractViolation,
    CuratedBuildContext,
    HashRef,
    NotFound,
    ParsedBatch,
    TableContract,
    canonical_json_dumps,
)

SourceFrameLoader = Callable[[CuratedBuildContext], Mapping[str, pl.LazyFrame]]
CuratedTransform = Callable[
    [Mapping[str, pl.LazyFrame], CuratedBuildContext],
    pl.LazyFrame,
]


class CuratedModel:
    """One immutable, streaming-capable silver-to-gold transformation."""

    def __init__(
        self,
        *,
        model_id: str,
        version: str,
        output_contract: TableContract,
        source_loader: SourceFrameLoader,
        transform: CuratedTransform,
        batch_rows: int = 100_000,
    ) -> None:
        if output_contract.owner_package_id != "P15":
            raise ContractViolation(
                "Curated model output contract must be owned by P15.",
                code="CURATED_CONTRACT_OWNER_INVALID",
            )
        if output_contract.zone != "gold":
            raise ContractViolation(
                "Curated model may emit only gold contracts.",
                code="CURATED_CONTRACT_ZONE_INVALID",
            )
        if not 1_000 <= batch_rows <= 1_000_000:
            raise ContractViolation(
                "Curated batch size is outside the approved range.",
                code="CURATED_BATCH_SIZE_INVALID",
            )
        self.model_id = model_id
        self.version = version
        self.output_contract = output_contract
        self._source_loader = source_loader
        self._transform = transform
        self._batch_rows = batch_rows

    def build(self, context: CuratedBuildContext) -> Iterable[ParsedBatch]:
        if context.model_id != self.model_id or context.model_version != self.version:
            raise ContractViolation(
                "Curated build context targets another model version.",
                code="CURATED_CONTEXT_MISMATCH",
            )
        if context.target_contract != self.output_contract:
            raise ContractViolation(
                "Curated build target contract is not the registered output contract.",
                code="CURATED_TARGET_CONTRACT_MISMATCH",
            )
        if not context.source_snapshots or not context.source_revision_ids:
            raise ContractViolation(
                "Curated build requires pinned snapshots and source revisions.",
                code="CURATED_INPUTS_UNPINNED",
            )
        frames = self._source_loader(context)
        if not frames:
            raise ContractViolation(
                "Curated source loader returned no frames.", code="CURATED_SOURCE_EMPTY"
            )
        output = self._transform(frames, context).collect(engine="streaming")
        expected_columns = [item.name for item in self.output_contract.columns]
        if output.columns != expected_columns:
            raise ContractViolation(
                "Curated model output columns contradict its contract.",
                code="CURATED_OUTPUT_SCHEMA_MISMATCH",
            )
        arrow = output.to_arrow()
        batches = arrow.to_batches(max_chunksize=self._batch_rows)
        if not batches:
            batches = [
                pa.RecordBatch.from_arrays(
                    [pa.array([], type=field.type) for field in arrow.schema],
                    schema=arrow.schema,
                )
            ]
        primary_revision = str(sorted(context.source_revision_ids)[0])
        source_file_key = "snapshots/" + "+".join(
            sorted(item.snapshot_id for item in context.source_snapshots)
        )
        row_start = 0
        for batch in batches:
            row_end = row_start + batch.num_rows
            yield ParsedBatch(
                contract=self.output_contract,
                batch=batch,
                lineage=BatchLineage(
                    source_asset_id=f"curated:{self.model_id}",
                    source_revision_id=primary_revision,
                    source_file_key=source_file_key,
                    source_row_start=row_start,
                    source_row_end=row_end,
                    parser_id=f"cpdi-curated:{self.model_id}",
                    parser_version=self.version,
                    pipeline_run_id=context.pipeline_run_id,
                ),
            )
            row_start = row_end


class CuratedModelRegistry:
    def __init__(self, models: Sequence[CuratedModel]) -> None:
        self._models = {(item.model_id, item.version): item for item in models}
        if len(self._models) != len(models):
            raise Conflict("Curated model version is duplicated.", code="CURATED_MODEL_DUPLICATE")

    def get(self, model_id: str, version: str | None = None) -> CuratedModel:
        if version is not None:
            key = (model_id, version)
            if key not in self._models:
                raise NotFound("Curated model was not found.", code="CURATED_MODEL_NOT_FOUND")
            return self._models[key]
        candidates = [item for key, item in self._models.items() if key[0] == model_id]
        if not candidates:
            raise NotFound("Curated model was not found.", code="CURATED_MODEL_NOT_FOUND")
        return max(candidates, key=lambda item: item.version)

    def list(self) -> tuple[CuratedModel, ...]:
        return tuple(
            self._models[key] for key in sorted(self._models, key=lambda item: (item[0], item[1]))
        )

    def registry_hash(self) -> HashRef:
        payload = [
            {
                "model_id": item.model_id,
                "version": item.version,
                "output_contract": item.output_contract.model_dump(mode="json"),
            }
            for item in self.list()
        ]
        digest = hashlib.sha256(canonical_json_dumps(payload).encode()).hexdigest()
        return HashRef(hex_digest=digest)


__all__ = ["CuratedModel", "CuratedModelRegistry"]
