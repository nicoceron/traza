"""Every key normaliser rule, including the edge cases the SECOP sources publish."""

from __future__ import annotations

import datetime as dt
import unicodedata
from decimal import Decimal

import pytest

from cpdi_contracts import ContractViolation
from cpdi_lakehouse import NATURAL_PERSON_KINDS, DivipolaReference, KeyNormaliser

NORMALISER = KeyNormaliser()
DIAN = (41, 37, 29, 23, 19, 17, 13, 7, 3)


def dian_check_digit(base: str) -> str:
    """Independent statement of the DIAN modulus-11 rule for these tests."""

    remainder = sum(int(n) * w for n, w in zip(base, DIAN, strict=True)) % 11
    return str(remainder if remainder < 2 else 11 - remainder)


def nit(value, kind=None):
    return NORMALISER.nit([value], [kind])[0]


@pytest.mark.parametrize(
    "base", ["899999001", "800197268", "900123456", "860001022", "890905211", "999999999"]
)
def test_check_digit_follows_the_dian_algorithm(base):
    assert NORMALISER.apply("cpdi_nit_check_digit", [base]) == [dian_check_digit(base)]


def test_check_digit_only_for_the_corporate_shape():
    assert NORMALISER.apply("cpdi_nit_check_digit", ["123456789", "79912345", None]) == [
        None,
        None,
        None,
    ]


def test_bare_corporate_base_is_claimed_with_computed_digit():
    result = nit("899999001")
    assert (result.base, result.form, result.digits) == ("899999001", "nit", "899999001")
    assert result.dv == dian_check_digit("899999001")


def test_base_with_verified_digit_without_hyphen_is_claimed():
    dv = dian_check_digit("805026438")
    result = nit("805026438" + dv)
    assert (result.base, result.dv, result.form) == ("805026438", dv, "nit_dv")


@pytest.mark.parametrize("spelling", ["900.123.456-{dv}", "900123456-{dv}", " 900 123 456 - {dv} "])
def test_hyphenated_and_dotted_spellings_verify(spelling):
    dv = dian_check_digit("900123456")
    result = nit(spelling.format(dv=dv))
    assert (result.base, result.dv, result.form) == ("900123456", dv, "nit_dv")


def test_wrong_check_digit_makes_no_claim():
    wrong = str((int(dian_check_digit("900123456")) + 1) % 10)
    for value in ("900123456-" + wrong, "900123456" + wrong):
        result = nit(value)
        assert (result.base, result.dv, result.form) == (None, None, "dv_mismatch")
        assert result.digits == "900123456" + wrong


def test_decimal_zero_fraction_from_number_columns_is_dropped():
    assert nit("899999068.00").base == "899999068"
    assert nit("899999068.0").base == "899999068"


def test_short_base_with_hyphen_is_not_read_as_a_nine_digit_nit():
    # 80012345-6 is an 8-digit base plus a digit, not the NIT 800123456.
    result = nit("80012345-6")
    assert (result.base, result.form) == (None, "other_id")


@pytest.mark.parametrize("value", ["1005035680", "11207379", "123", "AB123456", "1020304050-1"])
def test_other_identifiers_keep_digits_without_a_claim(value):
    result = nit(value)
    assert (result.base, result.dv, result.form) == (None, None, "other_id")
    assert result.digits == "".join(c for c in value if c.isdigit())


@pytest.mark.parametrize("value", [None, "", "   ", "-", "N/A"])
def test_missing_values(value):
    result = nit(value)
    assert (result.base, result.form, result.digits) == (None, "missing", None)


@pytest.mark.parametrize(
    "kind", ["Cédula de Ciudadanía", "PERSONA NATURAL COLOMBIANA", "Pasaporte"]
)
def test_natural_person_documents_are_never_claimed(kind):
    result = nit("899999001", kind)
    assert (result.base, result.form, result.digits) == (None, "other_id", "899999001")


def test_nit_kind_and_unknown_kinds_follow_the_shape_rules():
    assert nit("899999001", "NIT").form == "nit"
    assert nit("899999001", "Otro").form == "nit"
    assert nit("899999001", "No Definido").form == "nit"


def test_every_natural_person_kind_is_folded():
    for kind in NATURAL_PERSON_KINDS:
        assert unicodedata.normalize("NFKD", kind).isascii() and kind == kind.lower()


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("V1.31162800", "31162800"),
        ("v1.31162800", "31162800"),
        ("84131500", "84131500"),
        ("V180111600", "80111600"),
        (" V1.80111620 ", "80111620"),
        ("UNSPECIFIED", None),
        ("1234567", None),
        ("012345678", None),
        ("V1.01234567", None),
        ("V2.31162800", None),
        ("31162800.0", None),
        (None, None),
    ],
)
def test_unspsc_codes(value, code):
    assert NORMALISER.apply("cpdi_unspsc", [value]) == [code]


def test_unspsc_lists_keep_readable_codes_once_sorted():
    value = "V180111700, V180111600, V180111600, V1423119, "
    assert NORMALISER.apply("cpdi_unspsc_list", [value]) == [["80111600", "80111700"]]
    assert NORMALISER.apply("cpdi_unspsc_list_unreadable", [value]) == [1]
    assert NORMALISER.apply("cpdi_unspsc_list", [None]) == [None]
    assert NORMALISER.apply("cpdi_unspsc_list", ["80111600;80161500;80111600"]) == [
        ["80111600", "80161500"]
    ]


def test_clean_trims_and_drops_declared_missing_tokens():
    tokens = [["no definido", "unspecified"]] * 5
    values = ["  No definido ", "NO DEFINIDO", "\xa0Florida", "UNSPECIFIED", "  "]
    assert NORMALISER.apply("cpdi_clean", values, tokens) == [None, None, "Florida", None, None]


def python_normalized_name(value: str) -> str:
    """The rule of cpdi_contracts.private_lists.normalized_name, restated."""

    folded = unicodedata.normalize("NFKD", value).casefold()
    return " ".join(
        "".join(c if c.isalnum() else " " for c in folded if not unicodedata.combining(c)).split()
    )


@pytest.mark.parametrize(
    "value",
    [
        "BOGOTÁ, D.C.",
        "Distrito Capital de Bogotá",
        "SAN JOSÉ DE CÚCUTA",
        "ARCHIPIÉLAGO DE SAN ANDRÉS, PROVIDENCIA Y SANTA CATALINA",
        "NARIÑO",
        "GÜICÁN DE LA SIERRA",
        "BOYACa",
        "\xa0FLORIDA",
        "Piendamó - Tunía",
    ],
)
def test_name_folding_matches_the_python_rule(value):
    assert NORMALISER.apply("cpdi_norm_name", [value]) == [python_normalized_name(value)]


def test_dates_and_bogota_wall_clock_timestamps():
    values = [
        "2026-09-01T00:00:00.000",
        "2026-01-31 18:07:34.0133978",
        "2026-02-30T00:00:00.000",
        "01/02/2026",
        None,
    ]
    assert NORMALISER.apply("cpdi_date", values) == [
        dt.date(2026, 9, 1),
        dt.date(2026, 1, 31),
        None,
        None,
        None,
    ]
    assert NORMALISER.apply("cpdi_local_timestamp", values[:2]) == [
        dt.datetime(2026, 9, 1),
        dt.datetime(2026, 1, 31, 18, 7, 34, 13397),
    ]


def test_numbers_money_booleans_and_urls():
    assert NORMALISER.apply("cpdi_integer", ["3", "3.0", "-7", "3.5", "x", "9" * 19]) == [
        3,
        3,
        -7,
        None,
        None,
        None,
    ]
    assert NORMALISER.apply("cpdi_money", ["5900000000", "12.346", "1e5", "1" * 17]) == [
        Decimal("5900000000.00"),
        Decimal("12.35"),
        None,
        None,
    ]
    assert NORMALISER.apply("cpdi_number", ["1.5", "2e3", "-"]) == [1.5, 2000.0, None]
    assert NORMALISER.apply("cpdi_boolean", ["Si", "Sí", "NO", "true", "Quizás"]) == [
        True,
        True,
        False,
        True,
        None,
    ]
    assert NORMALISER.apply(
        "cpdi_url", ["https://community.secop.gov.co/x?a=1", "javascript:alert(1)", "www.x.co"]
    ) == ["https://community.secop.gov.co/x?a=1", None, None]


def test_plan_month_names_become_the_first_day_with_the_plan_year():
    months = ["Abril", "SEPTIEMBRE", "setiembre", "Diciembre", "Mayo ", "Primavera", "Abril"]
    years = ["2026", "2025", "2025", "2024", "2026", "2026", None]
    assert NORMALISER.apply("cpdi_month_date", months, years) == [
        dt.date(2026, 4, 1),
        dt.date(2025, 9, 1),
        dt.date(2025, 9, 1),
        dt.date(2024, 12, 1),
        dt.date(2026, 5, 1),
        None,
        None,
    ]


def test_municipality_code_inside_location_text():
    assert NORMALISER.apply("cpdi_municipality_code", ["CO-MET-50001", "CO-DC-11001", "CO"]) == [
        "50001",
        "11001",
        None,
    ]


def reference(**changes) -> DivipolaReference:
    values = {
        "version": "test",
        "sha256": "0" * 64,
        "departments": (("05", "ANTIOQUIA"), ("11", "BOGOTÁ, D.C."), ("76", "VALLE DEL CAUCA")),
        "municipalities": (
            ("05001", "MEDELLÍN"),
            ("05664", "SAN PEDRO DE LOS MILAGROS"),
            ("05665", "SAN PEDRO DE URABÁ"),
            ("11001", "BOGOTÁ, D.C."),
            ("76001", "SANTIAGO DE CALI"),
            ("76111", "GUADALAJARA DE BUGA"),
        ),
        "department_aliases": (("Distrito Capital de Bogotá", "11"),),
        "municipality_aliases": (("Cali", "76001"), ("Bogotá", "11001")),
    }
    return DivipolaReference(**{**values, **changes})


def test_places_resolve_by_exact_folded_name_and_reviewed_aliases():
    places = KeyNormaliser(reference()).places(
        ["Antioquia", "Distrito Capital de Bogotá", "VALLE DEL CAUCA", "Valle", "No Definido"],
        ["Medellín", "Bogotá", "Cali", "Cali", "No Definido"],
    )
    assert [(p.department_code, p.municipality_code) for p in places] == [
        ("05", "05001"),
        ("11", "11001"),
        ("76", "76001"),
        (None, None),  # "Valle" is not a reviewed spelling; never guessed.
        (None, None),
    ]


def test_missing_department_falls_back_only_to_nationally_unique_names():
    places = KeyNormaliser(reference()).places(
        ["No Definido", None, "Florida", "Antioquia"],
        ["Cali", "Medellín", "Cali", "San Pedro"],
    )
    assert [(p.department_code, p.municipality_code) for p in places] == [
        ("76", "76001"),
        ("05", "05001"),
        (None, None),  # A present but unresolved department never falls back.
        ("05", None),  # San Pedro names two municipalities; it stays unmatched.
    ]


def test_an_alias_that_collides_with_another_code_fails_closed():
    with pytest.raises(ContractViolation) as failure:
        KeyNormaliser(reference(municipality_aliases=(("Medellín", "05664"),))).places(
            ["Antioquia"], ["Medellín"]
        )
    assert failure.value.to_error_detail().code == "TABLE_DIVIPOLA_REFERENCE_INVALID"


def test_reference_rejects_codes_outside_its_departments():
    with pytest.raises(ContractViolation):
        reference(municipalities=(("99001", "X"),))


def test_unknown_macro_is_refused():
    with pytest.raises(ContractViolation) as failure:
        NORMALISER.apply("read_csv", ["/etc/passwd"])
    assert failure.value.to_error_detail().code == "TABLE_NORMALISER_UNKNOWN"
