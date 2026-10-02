"""A bounded CSV may select existing private case IDs, never infer identities."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.tabular_intake import read_delimited_text

MAX_BATCH_FILE_BYTES = 128 * 1024


class BatchFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    csv_text: str = Field(min_length=1, max_length=MAX_BATCH_FILE_BYTES)
    delimiter: Literal[",", ";", "\t"] = ","
    has_header: bool = True
    case_id_column: Annotated[int, Field(ge=0, lt=20)] | None = None


class BatchFileColumn(BaseModel):
    index: int
    header: str
    samples: list[str]


class BatchFileRow(BaseModel):
    row_id: str
    case_id: str
    error: str | None = None
    duplicate_of: str | None = None


class BatchFilePreview(BaseModel):
    input_sha256: str
    file_bytes: int
    columns: list[BatchFileColumn]
    case_id_column: int | None
    mapping_confirmed: bool
    rows: list[BatchFileRow]
    blockers: list[str]


def preview_batch_file(body: BatchFile) -> BatchFilePreview:
    headers, parsed = read_delimited_text(
        body.csv_text,
        body.delimiter,
        body.has_header,
        max_bytes=MAX_BATCH_FILE_BYTES,
        max_rows=100,
        error_prefix="BATCH",
    )
    column = body.case_id_column
    if column is not None and column >= len(headers):
        raise ContractViolation("Select an existing column.", code="BATCH_MAPPING_INVALID")
    if column is None and body.has_header:
        aliases = {"case_id", "case id", "id caso", "id de caso", "id del caso", "caso"}
        matches = [index for index, header in enumerate(headers) if header.casefold() in aliases]
        column = matches[0] if len(matches) == 1 else None
    rows, seen = [], {}
    for ordinal, cells in parsed:
        raw = cells[column] if column is not None and column < len(cells) else ""
        value = raw.strip()
        error = None
        if len(cells) != len(headers):
            error = "BATCH_ROW_WIDTH_INVALID"
        elif any(cell.lstrip().startswith(("=", "+", "-", "@")) for cell in cells):
            error = "BATCH_FORMULA_REJECTED"
        elif any(any(char in cell for char in "\t\r\n") for cell in cells):
            error = "BATCH_CELL_CONTROL_REJECTED"
        elif column is None:
            error = "BATCH_MAPPING_REQUIRED"
        elif re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}", value) is None:
            error = "BATCH_CASE_ID_INVALID"
        duplicate = seen.get(value) if not error else None
        if not error and value not in seen:
            seen[value] = str(ordinal)
        rows.append(
            BatchFileRow(row_id=str(ordinal), case_id=value, error=error, duplicate_of=duplicate)
        )
    blockers = []
    if body.case_id_column is None:
        blockers.append("BATCH_MAPPING_CONFIRMATION_REQUIRED")
    if not rows:
        blockers.append("BATCH_IMPORT_EMPTY")
    if any(row.error for row in rows):
        blockers.append("BATCH_IMPORT_INVALID_ROWS")
    return BatchFilePreview(
        input_sha256=canonical_json_hash(body.model_dump(mode="json")),
        file_bytes=len(body.csv_text.encode("utf-8")),
        columns=[
            BatchFileColumn(
                index=index,
                header=header,
                samples=[cells[index] for _, cells in parsed[:3] if index < len(cells)],
            )
            for index, header in enumerate(headers)
        ],
        case_id_column=column,
        mapping_confirmed=body.case_id_column is not None,
        rows=rows,
        blockers=blockers,
    )
