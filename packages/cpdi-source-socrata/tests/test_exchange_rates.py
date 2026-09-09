import copy

import pytest

from cpdi_contracts import ContractViolation
from cpdi_source_socrata import normalize_trm_rates, trm_for_date, trm_mapping_contract


def row(start="2026-09-04", end="2026-09-06"):
    return {
        "valor": "4000.25",
        "unidad": "COP",
        "vigenciadesde": start + "T00:00:00.000",
        "vigenciahasta": end + "T00:00:00.000",
    }


def test_all_four_fields_mapped_with_exact_units_and_interval():
    data = [row()]
    original = copy.deepcopy(data)
    result = normalize_trm_rates(data)
    assert result[0]["cop_per_usd"] == "4000.25" and result[0]["scale"] == 1
    assert result[0]["base_currency"] == "USD" and result[0]["quote_currency"] == "COP"
    assert {f["source"] for f in trm_mapping_contract()["fields"]} == set(data[0])
    assert data == original and not trm_mapping_contract()["whole_resource_usable"]


@pytest.mark.parametrize("day", ["2026-09-04", "2026-09-05", "2026-09-06"])
def test_weekend_and_both_boundaries_reuse_one_interval(day):
    assert trm_for_date([row()], day)["valid_from"] == "2026-09-04"


@pytest.mark.parametrize(
    "field,value",
    [
        ("valor", None),
        ("valor", True),
        ("valor", 4000.25),
        ("valor", "0"),
        ("valor", "-2"),
        ("valor", "NaN"),
        ("valor", "Infinity"),
        ("valor", "4,000.25"),
        ("valor", "1e100"),
        ("unidad", "USD"),
        ("unidad", "cop"),
        ("unidad", None),
        ("vigenciadesde", "2026-09-04T01:00:00.000"),
        ("vigenciadesde", "2026-09-04T00:00:00Z"),
        ("vigenciadesde", "2026-02-30"),
        ("vigenciahasta", "2026-09-01"),
    ],
)
def test_invalid_source_semantics_fail_closed(field, value):
    item = row()
    item[field] = value
    with pytest.raises(ContractViolation):
        normalize_trm_rates([item])


def test_missing_extra_foreign_duplicate_overlapping_and_uncovered_scopes_rejected():
    missing = row()
    missing.pop("valor")
    extra = {**row(), "entity_name": "synthetic"}
    for data in ([missing], [extra], [row(), row()], [row(), row("2026-09-06", "2026-09-07")], []):
        with pytest.raises(ContractViolation):
            normalize_trm_rates(data)
    with pytest.raises(ContractViolation):
        normalize_trm_rates([row()], source_identity="different:source")
    with pytest.raises(ContractViolation):
        trm_for_date([row()], "2026-09-07")
    with pytest.raises(ContractViolation):
        trm_for_date([row()], "2026-09-04T00:00:00Z")


def test_gaps_not_filled_and_unsorted_nonoverlapping_intervals_valid():
    data = [row("2026-09-08", "2026-09-08"), row()]
    assert normalize_trm_rates(data)[0]["valid_from"] == "2026-09-04"
    with pytest.raises(ContractViolation):
        trm_for_date(data, "2026-09-07")
