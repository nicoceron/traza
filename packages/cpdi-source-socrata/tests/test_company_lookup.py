import pytest

from cpdi_contracts import ContractViolation
from cpdi_source_socrata.company_lookup import lookup_query, normalize_lookup


def test_name_search_escapes_literals_and_never_changes_fields_or_bounds():
    query = dict(lookup_query("name", "O'Brian SAS"))
    assert query["$where"] == "upper(raz_n_social) like '%O''BRIAN SAS%'"
    assert query["$limit"] == "101"
    assert "representante" not in query["$select"]


@pytest.mark.parametrize(
    "kind,value",
    [
        ("nit", "012345678"),
        ("nit", "900123456-9"),
        ("nit", "900.123.456"),
        ("sql", "abc"),
        ("name", "%"),
        ("name", "ABC_OR_1=1"),
        ("name", "a"),
    ],
)
def test_invalid_scope_fails_closed(kind, value):
    with pytest.raises(ContractViolation):
        lookup_query(kind, value)


def test_no_name_only_identity_collapse_or_missing_company_claim():
    rows = [
        {"nit": "900123456", "raz_n_social": name, "a_o_de_corte": "2024"}
        for name in ("First Name SAS", "Different Name SAS")
    ]
    result = normalize_lookup(rows)
    assert len(result["observations"]) == 2
    assert not result["auto_merge"]
    assert normalize_lookup([])["coverage"] == "supersoc_publication_only_not_all_companies"


@pytest.mark.parametrize(
    "row",
    [
        {"nit": "900123456", "raz_n_social": "Synthetic", "email": "private"},
        {"nit": 900123456, "raz_n_social": "Synthetic"},
        {"nit": "900123456", "raz_n_social": "Synthetic", "a_o_de_corte": "yesterday"},
    ],
)
def test_drift_and_extra_columns_rejected(row):
    with pytest.raises(ContractViolation):
        normalize_lookup([row])


def test_bound_never_misrepresented_as_complete():
    result = normalize_lookup([{"nit": "900123456", "raz_n_social": "Synthetic"}] * 101)
    assert result["truncated"] and result["source_rows"] == 101
