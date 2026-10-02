"""Isolated intake strings; no customer cases or source execution."""

import pytest
from pydantic import ValidationError

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.batch_intake import BatchFile, preview_batch_file
from cpdi_contracts.repeated_work import BatchInput, BatchRow, ExecuteBatch


def test_mapping_is_explicit_and_original_rows_and_duplicates_survive():
    source = BatchFile(
        csv_text='nombre;case_id\n"Texto; citado";case-a\n\nSegundo;case-b\nOtra;case-a\n',
        delimiter=";",
    )
    proposed = preview_batch_file(source)
    assert proposed.case_id_column == 1 and not proposed.mapping_confirmed
    assert proposed.blockers == ["BATCH_MAPPING_CONFIRMATION_REQUIRED"]
    confirmed = source.model_copy(update={"case_id_column": 1})
    preview = preview_batch_file(confirmed)
    assert preview.mapping_confirmed and not preview.blockers
    assert [(r.row_id, r.case_id, r.duplicate_of) for r in preview.rows] == [
        ("2", "case-a", None),
        ("4", "case-b", None),
        ("5", "case-a", "2"),
    ]
    assert preview.input_sha256 == canonical_json_hash(confirmed.model_dump(mode="json"))
    assert preview.input_sha256 != proposed.input_sha256


@pytest.mark.parametrize(
    "cell,code",
    [
        ("=IMPORTDATA(secret)", "BATCH_FORMULA_REJECTED"),
        (" +2", "BATCH_FORMULA_REJECTED"),
        ("@SUM(A1)", "BATCH_FORMULA_REJECTED"),
        ('"line\nbreak"', "BATCH_CELL_CONTROL_REJECTED"),
        ('"tab\tvalue"', "BATCH_CELL_CONTROL_REJECTED"),
    ],
)
def test_even_ignored_columns_cannot_hide_formulas_or_cell_controls(cell, code):
    preview = preview_batch_file(
        BatchFile(csv_text=f"case_id,nota\ncase-a,{cell}", case_id_column=0)
    )
    assert preview.rows[0].error == code
    assert preview.blockers == ["BATCH_IMPORT_INVALID_ROWS"]


@pytest.mark.parametrize(
    "unsafe", ["\x00", "\x85", "\u202e", "\u2066", "\ufeff", "\ufffd", "\ud800"]
)
def test_unsafe_encoding_rejects_the_whole_file(unsafe):
    with pytest.raises((ContractViolation, ValidationError)) as failure:
        preview_batch_file(BatchFile(csv_text=f"case_id\ncase{unsafe}-a", case_id_column=0))
    if isinstance(failure.value, ContractViolation):
        assert failure.value.to_error_detail().code == "BATCH_ENCODING_INVALID"
    else:
        assert failure.value.errors()[0]["type"] == "string_unicode"


def test_bounds_width_and_headerless_mapping_are_enforced():
    with pytest.raises(ContractViolation) as failure:
        preview_batch_file(BatchFile(csv_text="case_id\n" + "case-a\n" * 101, case_id_column=0))
    assert failure.value.to_error_detail().code == "BATCH_IMPORT_TOO_LARGE"
    with pytest.raises(ContractViolation):
        preview_batch_file(
            BatchFile(csv_text=",".join(["col"] * 21) + "\ncase-a", case_id_column=0)
        )
    with pytest.raises(ContractViolation):
        preview_batch_file(BatchFile(csv_text="case_id\n" + "x" * 1001, case_id_column=0))
    preview = preview_batch_file(
        BatchFile(csv_text="case-a,extra\ncase-b", has_header=False, case_id_column=0)
    )
    assert preview.rows[0].row_id == "1"
    assert preview.rows[1].error == "BATCH_ROW_WIDTH_INVALID"
    with pytest.raises(ContractViolation) as failure:
        preview_batch_file(BatchFile(csv_text='case_id\n"unclosed', case_id_column=0))
    assert failure.value.to_error_detail().code == "BATCH_CSV_INVALID"


def test_batch_input_revalidates_mapping_and_rows_without_changing_manual_hashes():
    raw = {
        "title": "Isolated",
        "policy_version": "v1",
        "rows": [{"row_id": "2", "case_id": "case-a"}],
    }
    assert BatchInput.model_validate(raw).model_dump(mode="json") == raw
    source = BatchFile(csv_text="case_id\ncase-a\n", case_id_column=0)
    confirmed = BatchInput(**raw, import_file=source)
    assert confirmed.import_file.csv_text.endswith("\n")
    with pytest.raises(ValidationError, match="BATCH_IMPORT_ROWS_MISMATCH"):
        BatchInput(
            **{**raw, "rows": [BatchRow(row_id="2", case_id="another-case")]}, import_file=source
        )
    with pytest.raises(ValidationError, match="BATCH_IMPORT_INVALID_ROWS"):
        BatchInput(**raw, import_file=source.model_copy(update={"case_id_column": None}))
    assert ExecuteBatch.model_validate({}).max_items == 10
    with pytest.raises(ValidationError):
        ExecuteBatch(max_items=11)
