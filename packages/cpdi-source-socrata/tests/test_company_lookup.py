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


# 6cat-2gcs returned "899999068"/"2024" until its 2026-09-16 update and
# "899999068.00"/"2025.00" since (checked 2026-10-03). Both are the same numbers.
@pytest.mark.parametrize("nit", ["899999068", "899999068.00", "899999068.0"])
@pytest.mark.parametrize("year", ["2025", "2025.00"])
def test_old_and_new_number_serialisation_give_the_same_observation(nit, year):
    row = {"nit": nit, "raz_n_social": "ECOPETROL S.A.", "a_o_de_corte": year}
    (observation,) = normalize_lookup([row])["observations"]
    assert observation["nit"] == "899999068"
    assert observation["source_year"] == 2025


@pytest.mark.parametrize(
    "nit",
    [
        "899999068.50",
        "899999068.01",
        "899999068.",
        ".00",
        "899999068,00",
        "8.99999068E8",
        "+899999068",
        " 899999068.00",
        "899.999.068",
        "099999068.00",
        "89999906.00",
        "8999990680.00",
    ],
)
def test_nit_with_a_fraction_or_other_shape_is_still_rejected(nit):
    with pytest.raises(ContractViolation) as caught:
        normalize_lookup([{"nit": nit, "raz_n_social": "ECOPETROL S.A."}])
    assert caught.value.to_error_detail().code == "LOOKUP_SOURCE_INVALID"


@pytest.mark.parametrize(
    "year", ["2025.50", "2025.01", "2025.", "2025,00", "2.025E3", "1999.00", "202.00", ""]
)
def test_year_with_a_fraction_or_other_shape_is_still_rejected(year):
    row = {"nit": "899999068.00", "raz_n_social": "ECOPETROL S.A.", "a_o_de_corte": year}
    with pytest.raises(ContractViolation) as caught:
        normalize_lookup([row])
    assert caught.value.to_error_detail().code == "LOOKUP_SOURCE_INVALID"
