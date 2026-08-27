"""Delimited, JSON, Parquet, and spreadsheet parser families."""

from __future__ import annotations

import csv
import json
import zipfile
from collections.abc import Iterator
from pathlib import Path

import fastexcel
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.json as pajson
import pyarrow.parquet as pq

from cpdi_contracts import (
    LocalArtifact,
    ParsedBatch,
    ParseInspection,
    ParserPlan,
    UnsupportedResource,
)
from cpdi_parsers.base import BaseParser


def _prefix(path: Path, size: int = 8192) -> bytes:
    with path.open("rb") as stream:
        return stream.read(size)


def _extension(artifact: LocalArtifact) -> str:
    return Path(artifact.filename).suffix.casefold()


def _looks_ndjson(prefix: bytes) -> bool:
    lines = [line.strip() for line in prefix.splitlines() if line.strip()][:3]
    if len(lines) < 2:
        return False
    try:
        return all(isinstance(json.loads(line), dict) for line in lines)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False


class DelimitedTextParser(BaseParser):
    parser_id = "delimited-text"
    supported_media_types = frozenset(
        {"text/csv", "text/tab-separated-values", "text/plain", "application/csv"}
    )
    supported_extensions = frozenset({".csv", ".tsv", ".txt"})

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        prefix = _prefix(artifact.local_path)
        if b"\x00" in prefix:
            confidence = 0.0
        else:
            confidence = 0.45 if _extension(artifact) in self.supported_extensions else 0.0
            try:
                sample = prefix.decode("utf-8-sig")
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
                if dialect.delimiter in {",", ";", "\t", "|"} and "\n" in sample:
                    confidence = 0.9
            except (UnicodeDecodeError, csv.Error):
                pass
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=confidence,
            detected_media_type=artifact.media_type or "text/csv",
            detected_encoding="utf-8",
        )

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        self._reset_metrics()
        options = plan.format_options
        delimiter = options.get("delimiter")
        if not isinstance(delimiter, str) or len(delimiter) != 1:
            delimiter = "\t" if _extension(artifact) == ".tsv" else ","
        encoding = plan.encoding or "utf-8"

        def invalid_row(_row) -> str:
            self.metrics.rows_seen += 1
            self.metrics.rows_quarantined += 1
            return "skip"

        parse_options = pacsv.ParseOptions(
            delimiter=delimiter,
            invalid_row_handler=None if plan.strict else invalid_row,
        )
        read_options = pacsv.ReadOptions(
            block_size=max(64 * 1024, min(plan.batch_rows * 128, 8 * 1024 * 1024)),
            encoding=encoding,
            use_threads=False,
        )
        try:
            reader = pacsv.open_csv(
                artifact.local_path,
                read_options=read_options,
                parse_options=parse_options,
            )
            yield from self._emit(artifact, plan, reader)
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as error:
            raise UnsupportedResource(
                "Delimited source could not be parsed.", code="CSV_INVALID"
            ) from error
        if self.metrics.rows_quarantined:
            self.metrics.warning_codes.append("MALFORMED_ROWS_QUARANTINED")


class JsonParser(BaseParser):
    parser_id = "json"
    supported_media_types = frozenset(
        {"application/json", "application/x-ndjson", "application/ndjson"}
    )
    supported_extensions = frozenset({".json", ".jsonl", ".ndjson"})

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        prefix = _prefix(artifact.local_path).lstrip()
        confidence = 0.0
        if _looks_ndjson(prefix):
            confidence = 0.92
        elif prefix[:1] in {b"{", b"["}:
            confidence = 0.82
        elif _extension(artifact) in self.supported_extensions:
            confidence = 0.4
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=confidence,
            detected_media_type=artifact.media_type or "application/json",
            detected_encoding="utf-8",
        )

    @staticmethod
    def _regular_batches(artifact: LocalArtifact, plan: ParserPlan) -> Iterator[pa.RecordBatch]:
        try:
            with artifact.local_path.open("r", encoding=plan.encoding or "utf-8") as stream:
                payload = json.load(stream)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise UnsupportedResource(
                "JSON source could not be parsed.", code="JSON_INVALID"
            ) from error
        if isinstance(payload, list):
            rows = payload
        elif isinstance(payload, dict) and isinstance(payload.get("data"), list):
            rows = payload["data"]
        elif isinstance(payload, dict):
            rows = [payload]
        else:
            raise UnsupportedResource(
                "JSON root is not record-shaped.", code="JSON_ROOT_UNSUPPORTED"
            )
        if not all(isinstance(row, dict) for row in rows):
            raise UnsupportedResource("JSON rows are not objects.", code="JSON_ROWS_UNSUPPORTED")
        table = pa.Table.from_pylist(rows)
        yield from table.to_batches(max_chunksize=plan.batch_rows)

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        self._reset_metrics()
        prefix = _prefix(artifact.local_path)
        try:
            if _looks_ndjson(prefix) or _extension(artifact) in {".jsonl", ".ndjson"}:
                reader = pajson.open_json(
                    artifact.local_path,
                    read_options=pajson.ReadOptions(
                        block_size=max(64 * 1024, min(plan.batch_rows * 256, 8 * 1024 * 1024)),
                        use_threads=False,
                    ),
                )
                yield from self._emit(artifact, plan, reader)
            else:
                yield from self._emit(artifact, plan, self._regular_batches(artifact, plan))
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as error:
            raise UnsupportedResource(
                "JSON source could not be parsed.", code="JSON_INVALID"
            ) from error


class ParquetParser(BaseParser):
    parser_id = "parquet"
    supported_media_types = frozenset({"application/vnd.apache.parquet", "application/parquet"})
    supported_extensions = frozenset({".parquet", ".pq"})

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        prefix = _prefix(artifact.local_path, 4)
        confidence = (
            0.99
            if prefix == b"PAR1"
            else 0.4
            if _extension(artifact) in self.supported_extensions
            else 0.0
        )
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=confidence,
            detected_media_type=artifact.media_type or "application/vnd.apache.parquet",
            detected_encoding=None,
        )

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        self._reset_metrics()
        try:
            parquet = pq.ParquetFile(artifact.local_path)
            yield from self._emit(
                artifact,
                plan,
                parquet.iter_batches(batch_size=plan.batch_rows, use_threads=False),
            )
        except (OSError, pa.ArrowInvalid) as error:
            raise UnsupportedResource(
                "Parquet source could not be parsed.", code="PARQUET_INVALID"
            ) from error


def _contains_formula(path: Path) -> bool:
    if not zipfile.is_zipfile(path):
        return False
    with zipfile.ZipFile(path) as archive:
        targets = [
            info
            for info in archive.infolist()
            if info.filename.startswith("xl/worksheets/") or info.filename == "content.xml"
        ]
        for info in targets:
            with archive.open(info) as stream:
                carry = b""
                while chunk := stream.read(64 * 1024):
                    value = carry + chunk
                    if b"<f" in value or b"table:formula=" in value:
                        return True
                    carry = value[-32:]
    return False


class SpreadsheetParser(BaseParser):
    parser_id = "spreadsheet"
    supported_media_types = frozenset(
        {
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.oasis.opendocument.spreadsheet",
        }
    )
    supported_extensions = frozenset({".xlsx", ".xlsb", ".xls", ".ods"})

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        try:
            reader = fastexcel.read_excel(artifact.local_path)
            sheets = list(reader.sheet_names)
            confidence = 0.98
            warnings = (
                ["FORMULAS_USE_CACHED_VALUES"] if _contains_formula(artifact.local_path) else []
            )
        except Exception:
            sheets = []
            warnings = ["SPREADSHEET_INVENTORY_FAILED"]
            confidence = 0.35 if _extension(artifact) in self.supported_extensions else 0.0
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=confidence,
            detected_media_type=artifact.media_type,
            detected_encoding=None,
            sheet_names=sheets,
            warning_codes=warnings,
        )

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        self._reset_metrics()
        try:
            reader = fastexcel.read_excel(artifact.local_path)
            selected = plan.selected_sheets or list(reader.sheet_names[:1])
            missing = sorted(set(selected).difference(reader.sheet_names))
            if missing:
                raise UnsupportedResource(
                    "A selected spreadsheet sheet does not exist.", code="SHEET_NOT_FOUND"
                )
            if _contains_formula(artifact.local_path):
                self.metrics.warning_codes.append("FORMULAS_USE_CACHED_VALUES")
            for sheet_name in selected:
                sheet = reader.load_sheet(
                    sheet_name,
                    n_rows=plan.max_rows,
                    dtype_coercion="strict" if plan.strict else "coerce",
                )
                batch, errors = sheet.to_arrow_with_errors()
                if errors is not None:
                    error_count = len(errors.errors)
                    self.metrics.rows_quarantined += error_count
                    if error_count:
                        self.metrics.warning_codes.append("SPREADSHEET_CELLS_COERCED")
                sheet_array = pa.array([sheet_name] * batch.num_rows, type=pa.string())
                batch = batch.append_column("__cpdi_sheet_name", sheet_array)
                yield from self._emit(artifact, plan, [batch])
        except UnsupportedResource:
            raise
        except Exception as error:
            raise UnsupportedResource(
                "Spreadsheet source could not be parsed.", code="SPREADSHEET_INVALID"
            ) from error


__all__ = ["DelimitedTextParser", "JsonParser", "ParquetParser", "SpreadsheetParser"]
