import pytest

from cpdi_source_socrata.number_literals import integer_literal


@pytest.mark.parametrize(
    ("literal", "digits"),
    [
        ("899999068", "899999068"),
        ("899999068.00", "899999068"),
        ("899999068.0", "899999068"),
        ("2025.000", "2025"),
        ("0111.00", "0111"),
        ("0", "0"),
    ],
)
def test_zero_fraction_is_dropped_and_digits_are_kept_as_written(literal, digits):
    assert integer_literal(literal) == digits


@pytest.mark.parametrize(
    "value",
    [
        "899999068.50",
        "899999068.01",
        "899999068.",
        ".00",
        "",
        "899999068,00",
        "899.999.068",
        "8.99999068E8",
        "+899999068",
        "-899999068",
        " 899999068",
        "899999068\n",
        "٨٩٩",  # Arabic-Indic digits are not ASCII digits
        899999068,
        899999068.0,
        None,
        True,
    ],
)
def test_anything_else_is_not_an_exact_integer(value):
    assert integer_literal(value) is None
