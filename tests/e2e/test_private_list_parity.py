"""Private-list normalization must agree exactly with the directory and screening code."""

import random

from cpdi_contracts.private_lists import nit_check_digit, normalized_name
from cpdi_source_socrata.company_directory import check_digit as directory_check_digit
from cpdi_source_web.organization_screening import normalized_name as screening_name


def test_check_digit_matches_directory_for_the_corporate_scope():
    generator = random.Random(20260930)  # noqa: S311 - deterministic test sample
    bases = ["800000000", "899999999", "900000000", "999999999"] + [
        str(generator.randrange(800_000_000, 1_000_000_000)) for _ in range(5_000)
    ]
    for base in bases:
        assert nit_check_digit(base) == directory_check_digit(base)


def test_name_normalization_matches_organization_screening():
    samples = [
        "Empresa Colombiana de Petróleos S.A.",
        "ÁLVAREZ & CÍA. LTDA",
        "  Ñandú  S.A.S. ",
        "Café-Ábaco (Bogotá)",
        "\N{LATIN SMALL LIGATURE FI}nanzas \N{FULLWIDTH LATIN CAPITAL LETTER S}A.S.",
        "straße GmbH",
    ]
    for sample in samples:
        assert normalized_name(sample) == screening_name(sample)
