import csv
import io

import pytest

from cpdi_contracts import ContractViolation
from cpdi_source_web.organization_screening import normalize_aliases, normalize_sdn, screen_name


def csv_bytes(rows):
    stream = io.StringIO()
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode()


def main_body():
    return csv_bytes(
        [
            ["1", "Synthetic Ácme S.A.", "-0-", "SYNTHETIC", *(["-0-"] * 7), "discarded remarks"],
            [
                "2",
                "Must not retain person",
                "individual",
                "SYNTHETIC",
                *(["-0-"] * 7),
                "private remarks",
            ],
            ["3", "Synthetic Vessel", "vessel", "SYNTHETIC", *(["-0-"] * 8)],
        ]
    )


def test_real_csv_positions_and_personal_fields_discarded():
    result = normalize_sdn(main_body())
    assert len(result["entries"]) == 1 and result["source_records"] == 3
    assert "remarks" not in str(result) and "person" not in str(result)


def test_aliases_use_listing_ids_not_names_and_candidates_are_not_clearance():
    result = normalize_sdn(main_body())
    aliases = normalize_aliases(
        csv_bytes(
            [
                ["1", "10", "aka", "Synthetic Trading", "discard"],
                ["2", "11", "aka", "Person Alias", "discard"],
            ]
        ),
        {"1"},
    )
    assert len(aliases["aliases"]) == 1
    matched = screen_name("synthetic trading", result, aliases)
    assert matched["status"] == "candidates_require_review"
    assert matched["candidates"][0]["listing_id"] == "1"
    assert not matched["clearance"] and not matched["auto_merge"]
    assert screen_name("Synthetic Acme S A", result, aliases)["candidates"]
    negative = screen_name("Different company", result, aliases)
    assert negative["status"] == "no_name_candidate_in_checked_scope"
    assert "ownership_50_percent_rule" in negative["not_checked"]


@pytest.mark.parametrize(
    "body", [b"<html>blocked</html>", b"", b"1,wrong,width", main_body() + main_body()]
)
def test_bad_or_empty_publications_never_count_as_negative(body):
    with pytest.raises(ContractViolation):
        normalize_sdn(body)


def test_missing_aliases_explicit():
    assert not screen_name("Synthetic", normalize_sdn(main_body()), None)["aliases_complete"]


def test_exact_terminal_dos_eof_only():
    assert normalize_sdn(main_body() + b"\x1a") == normalize_sdn(main_body())
    for malformed in (main_body() + b"\x1a\n1,broken", main_body() + b"\x1a\x1a"):
        with pytest.raises(ContractViolation):
            normalize_sdn(malformed)
