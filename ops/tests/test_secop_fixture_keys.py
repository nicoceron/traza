"""The recorded 50-row samples of the six SECOP datasets through the key normalisers.

Each fixture was recorded with ``record-fixture`` through its definition's own
``$select``; excluded personal fields were never downloaded. Every standard key
the definition declares is normalised exactly as a build does, with the
reviewed DIVIPOLA reference.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from cpdi_geography import load_divipola_reference
from cpdi_lakehouse import (
    NIT_FORMS,
    DepartmentKey,
    KeyNormaliser,
    MunicipalityCodeKey,
    MunicipalityKey,
    NitKey,
    UnspscKey,
    UnspscListKey,
)
from cpdi_source_socrata import SECOP_TABLES, table_header

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures/sources/socrata/secop"
NORMALISER = KeyNormaliser(load_divipola_reference(ROOT))
TYPED = {
    "integer": "cpdi_integer",
    "number": "cpdi_number",
    "money": "cpdi_money",
    "boolean": "cpdi_boolean",
    "date": "cpdi_date",
    "local_timestamp": "cpdi_local_timestamp",
    "url": "cpdi_url",
}


def rows(definition) -> list[dict[str, str | None]]:
    with (FIXTURES / definition.table_id / "rows.csv").open(newline="", encoding="utf-8") as stream:
        reader = csv.reader(stream)
        header = next(reader)
        assert header == list(table_header(definition))
        return [
            {name: value or None for name, value in zip(header, row, strict=True)} for row in reader
        ]


def cleaned(definition, field: str, values):
    tokens = [token.lower() for token in definition.missing_tokens]
    use = next(item.use for item in definition.mapped() if item.source == field)
    tokens += [token.lower() for token in use.missing]
    return NORMALISER.apply("cpdi_clean", values, [tokens] * len(values))


@pytest.mark.parametrize("definition", SECOP_TABLES, ids=lambda item: item.table_id)
def test_fixture_is_fifty_live_rows_without_excluded_fields(definition):
    sample = rows(definition)
    assert len(sample) == 50
    assert not {item.source for item in definition.excluded()} & set(sample[0])
    metadata = json.loads((FIXTURES / definition.table_id / "metadata.json").read_text())
    assert metadata["id"] == definition.source.dataset_id


@pytest.mark.parametrize("definition", SECOP_TABLES, ids=lambda item: item.table_id)
def test_every_key_and_type_reads_the_live_spellings(definition):
    sample = rows(definition)
    for item in definition.mapped():
        use = item.use
        values = cleaned(definition, item.source, [row[item.source] for row in sample])
        present = [value for value in values if value is not None]
        if isinstance(use.key, NitKey):
            kinds = (
                cleaned(definition, use.key.kind_field, [row[use.key.kind_field] for row in sample])
                if use.key.kind_field
                else None
            )
            results = NORMALISER.nit(values, kinds)
            assert {result.form for result in results} <= set(NIT_FORMS)
            for result in results:
                if result.base is not None:
                    assert len(result.base) == 9 and result.base[0] in "89"
                    assert result.dv is not None and result.form in {"nit", "nit_dv"}
        elif isinstance(use.key, UnspscKey):
            codes = NORMALISER.apply("cpdi_unspsc", present)
            assert all(code is not None and len(code) == 8 for code in codes), item.source
        elif isinstance(use.key, UnspscListKey):
            for listed in NORMALISER.apply("cpdi_unspsc_list", present):
                assert all(len(code) == 8 and code.isdigit() for code in listed)
        elif isinstance(use.key, MunicipalityCodeKey):
            codes = NORMALISER.apply("cpdi_municipality_code", present)
            assert all(code is None or len(code) == 5 for code in codes)
        elif use.type == "month_date":
            years = [row[use.year_field] for row in sample]
            dates = NORMALISER.apply("cpdi_month_date", values, years)
            assert all(day is not None for day, value in zip(dates, values, strict=True) if value)
        elif use.type in TYPED:
            typed = NORMALISER.apply(TYPED[use.type], present)
            assert all(value is not None for value in typed), (definition.table_id, item.source)


@pytest.mark.parametrize(
    "definition",
    [
        item
        for item in SECOP_TABLES
        if any(isinstance(f.use.key, DepartmentKey) for f in item.mapped())
    ],
    ids=lambda item: item.table_id,
)
def test_buyer_and_supplier_places_resolve_to_divipola_codes(definition):
    sample = rows(definition)
    for item in definition.mapped():
        if not isinstance(item.use.key, MunicipalityKey):
            continue
        department = next(f for f in definition.mapped() if f.use.name == item.use.key.department)
        places = NORMALISER.places(
            [row[department.source] for row in sample],
            [row[item.source] for row in sample],
            missing=definition.missing_tokens,
        )
        labels = cleaned(definition, department.source, [row[department.source] for row in sample])
        colombian = [
            place
            for place, row, label in zip(places, sample, labels, strict=True)
            if row.get("pais", "CO") == "CO" and label is not None
        ]
        assert colombian, definition.table_id
        assert all(place.department_code for place in colombian)
