"""Shared bounded Arrow emission helpers."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

import pyarrow as pa

from cpdi_contracts import BatchLineage, ContractViolation, LocalArtifact, ParsedBatch, ParserPlan
from cpdi_parsers.models import ParseMetrics
from cpdi_parsers.normalization import normalize_record_batch


class BaseParser:
    parser_version = "1.0.0"
    parser_id = "base"
    supported_media_types: frozenset[str] = frozenset()
    supported_extensions: frozenset[str] = frozenset()

    def __init__(self) -> None:
        self.metrics = ParseMetrics()

    def _reset_metrics(self) -> None:
        self.metrics = ParseMetrics()

    @staticmethod
    def _required_option(plan: ParserPlan, name: str) -> str:
        value = plan.format_options.get(name)
        if not isinstance(value, str) or not value:
            raise ContractViolation(
                f"Parser plan is missing {name}.", code="PARSER_LINEAGE_OPTION_MISSING"
            )
        return value

    def _lineage(
        self,
        artifact: LocalArtifact,
        plan: ParserPlan,
        start: int,
        end: int,
    ) -> BatchLineage:
        return BatchLineage(
            source_asset_id=self._required_option(plan, "source_asset_id"),
            source_revision_id=self._required_option(plan, "source_revision_id"),
            source_file_key=artifact.object_ref.key.root,
            source_row_start=start,
            source_row_end=end,
            parser_id=self.parser_id,
            parser_version=self.parser_version,
            pipeline_run_id=self._required_option(plan, "pipeline_run_id"),
        )

    def _emit(
        self,
        artifact: LocalArtifact,
        plan: ParserPlan,
        batches: Iterable[pa.RecordBatch],
    ) -> Iterator[ParsedBatch]:
        emitted = 0
        maximum = plan.max_rows
        for incoming in batches:
            if maximum is not None and emitted >= maximum:
                break
            batch, collision = normalize_record_batch(incoming)
            if collision and "COLUMN_NAME_COLLISION" not in self.metrics.warning_codes:
                self.metrics.warning_codes.append("COLUMN_NAME_COLLISION")
            if maximum is not None and batch.num_rows > maximum - emitted:
                batch = batch.slice(0, maximum - emitted)
            offset = 0
            while offset < batch.num_rows:
                bounded = batch.slice(offset, min(plan.batch_rows, batch.num_rows - offset))
                start = emitted
                emitted += bounded.num_rows
                self.metrics.rows_seen += bounded.num_rows
                self.metrics.rows_emitted += bounded.num_rows
                yield ParsedBatch(
                    contract=plan.table_contract,
                    batch=bounded,
                    lineage=self._lineage(artifact, plan, start, emitted - 1),
                )
                offset += bounded.num_rows


__all__ = ["BaseParser"]
