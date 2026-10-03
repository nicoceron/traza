"""Strict bounded delimited-text intake shared by private product workflows."""

import csv
import io
import re

from cpdi_contracts import ContractViolation

UNSAFE_TEXT = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u2028\u2029"
    r"\u202a-\u202e\u2060-\u2069\ufeff\ufffd\ud800-\udfff]"
)
# Leading characters a spreadsheet may evaluate as a formula (OWASP CSV injection).
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def neutralize_cell(value: str) -> tuple[str, bool]:
    """OWASP CSV-injection guard: a leading formula trigger is exported as text."""
    if value.startswith(FORMULA_PREFIXES):
        return "'" + value, True
    return value, False


def read_delimited_text(
    text: str,
    delimiter: str,
    has_header: bool,
    *,
    max_bytes: int,
    max_rows: int,
    max_columns: int = 20,
    max_cell_characters: int = 1000,
    error_prefix: str,
) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Strict bounded parse; an unsafe encoding rejects the whole file, never a guess."""
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise ContractViolation(
            "The file is not valid UTF-8 text.", code=f"{error_prefix}_ENCODING_INVALID"
        ) from None
    if size > max_bytes:
        raise ContractViolation(
            "The file exceeds its byte limit.", code=f"{error_prefix}_IMPORT_TOO_LARGE"
        )
    text = text.removeprefix("\N{ZERO WIDTH NO-BREAK SPACE}")
    unsafe = UNSAFE_TEXT.search(text)
    if unsafe:
        raise ContractViolation(
            "The file contains unsafe or undecodable characters.",
            code=f"{error_prefix}_ENCODING_INVALID",
            details={"line": text.count("\n", 0, unsafe.start()) + 1},
        )
    rows = []
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        for ordinal, cells in enumerate(reader, 1):
            if not any(cell.strip() for cell in cells):
                continue
            if len(cells) > max_columns or any(len(cell) > max_cell_characters for cell in cells):
                raise ContractViolation(
                    "A row exceeds the column or cell bound.",
                    code=f"{error_prefix}_IMPORT_SHAPE_INVALID",
                    details={"row": ordinal},
                )
            rows.append((ordinal, cells))
            if len(rows) > max_rows + int(has_header):
                raise ContractViolation(
                    "The file exceeds its row limit.", code=f"{error_prefix}_IMPORT_TOO_LARGE"
                )
    except csv.Error:
        raise ContractViolation(
            "The file is not valid delimited text.", code=f"{error_prefix}_CSV_INVALID"
        ) from None
    if not rows:
        raise ContractViolation("The file has no rows.", code=f"{error_prefix}_IMPORT_EMPTY")
    width = len(rows[0][1])
    headers = [" ".join(v.split())[:120] for v in rows[0][1]] if has_header else []
    return headers or [f"Columna {i + 1}" for i in range(width)], rows[int(has_header) :]
