import csv
import io

import pytest

from cpdi_contracts import ContractViolation
from cpdi_source_web.organization_screening import (
    UN_CONSOLIDATED_URL,
    UN_ORGANIZATION_VERSION,
    normalize_aliases,
    normalize_sdn,
    normalize_un_entities,
    screen_name,
    screen_un_name,
)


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


@pytest.fixture
def un_entities_body():
    return (
        """<?xml version="1.0" encoding="UTF-8"?>
<CONSOLIDATED_LIST dateGenerated="2026-09-04">
  <INDIVIDUALS>
    <INDIVIDUAL>
      <DATAID>999999</DATAID>
      <FIRST_NAME>Do Not Retain Person</FIRST_NAME>
      <COMMENTS1>private person details</COMMENTS1>
    </INDIVIDUAL>
  </INDIVIDUALS>
  <ENTITIES>
    <ENTITY>
      <DATAID>1001</DATAID>
      <VERSIONNUM>2</VERSIONNUM>
      <UN_LIST_TYPE>Security Council Consolidated List</UN_LIST_TYPE>
      <REFERENCE_NUMBER>QDe.001</REFERENCE_NUMBER>
      <LISTED_ON>2024-01-02</LISTED_ON>
      <FIRST_NAME>Synthetic Ácme S.A.</FIRST_NAME>
      <ENTITY_ALIAS>
        <QUALITY>Good</QUALITY>
        <ALIAS_NAME>Synthetic Trading</ALIAS_NAME>
      </ENTITY_ALIAS>
      <ENTITY_ALIAS>
        <TYPE>A.k.a.</TYPE>
        <ALIAS_NAME>Synthetic Market</ALIAS_NAME>
        <NOTE>source note is not a candidate field</NOTE>
      </ENTITY_ALIAS>
      <ENTITY_ALIAS><QUALITY/><ALIAS_NAME/></ENTITY_ALIAS>
      <LAST_DAY_UPDATED><VALUE>2026-08-01</VALUE></LAST_DAY_UPDATED>
      <ENTITY_ADDRESS><STREET>Do not retain address</STREET></ENTITY_ADDRESS>
      <COMMENTS1>Do not retain entity remarks</COMMENTS1>
    </ENTITY>
  </ENTITIES>
</CONSOLIDATED_LIST>"""
    ).encode()


@pytest.fixture
def un_projection(un_entities_body):
    return normalize_un_entities(un_entities_body)


def test_un_projection_is_organization_only_and_hash_bound(un_entities_body, un_projection):
    assert UN_CONSOLIDATED_URL == "https://scsanctions.un.org/resources/xml/en/consolidated.xml"
    assert un_projection["version"] == UN_ORGANIZATION_VERSION
    assert un_projection["source_version"] == "2026-09-04"
    assert un_projection["source_bytes"] == len(un_entities_body)
    assert len(un_projection["source_body_sha256"]) == 64
    assert len(un_projection["projection_sha256"]) == 64
    assert un_projection["entries"][0]["listing_id"] == "1001"
    assert un_projection["entries"][0]["source_key"] == "QDe.001"
    assert un_projection["aliases_checked"] == 2
    assert un_projection["strong_aliases_checked"] == 1
    assert "Do Not Retain Person" not in str(un_projection)
    assert "Do not retain entity remarks" not in str(un_projection)
    assert "Do not retain address" not in str(un_projection)


def test_un_retains_noncalendar_source_date_token_without_coercion(un_entities_body):
    body = un_entities_body.replace(
        b"<LISTED_ON>2024-01-02</LISTED_ON>", b"<LISTED_ON>2014-02-30</LISTED_ON>"
    )
    projection = normalize_un_entities(body)
    assert projection["entries"][0]["listed_on"] == "2014-02-30"


def test_un_xsd_date_with_timezone_preserves_entity_and_source_token(un_entities_body):
    body = un_entities_body.replace(
        b"<LISTED_ON>2024-01-02</LISTED_ON>", b"<LISTED_ON>2024-01-02-05:00</LISTED_ON>"
    )
    projection = normalize_un_entities(body)
    assert projection["entries"][0]["listed_on"] == "2024-01-02-05:00"
    assert projection["source_records_rejected"] == 0
    assert projection["coverage"] == "complete"


def test_un_mixed_entity_schema_is_explicitly_partial(un_entities_body):
    malformed = b"""
      <ENTITY><DATAID>1002</DATAID><VERSIONNUM>1</VERSIONNUM>
      <REFERENCE_NUMBER>QDe.002</REFERENCE_NUMBER><UN_LIST_TYPE>DPRK</UN_LIST_TYPE>
      <LISTED_ON>2024-01-02</LISTED_ON>
    </ENTITY>"""
    body = un_entities_body.replace(b"</ENTITIES>", malformed + b"</ENTITIES>")
    projection = normalize_un_entities(body)
    assert projection["coverage"] == "partial"
    assert projection["source_status"] == "partial"
    assert projection["aliases_complete"] is False
    assert projection["source_records_seen"] == 2
    assert projection["source_records_rejected"] == 1
    assert projection["errors"] == ["UN_ENTITY_SCHEMA_PARTIAL"]
    primary = screen_un_name("Synthetic Acme S A", projection)
    assert primary["status"] == "matched"
    assert primary["primary_organizations_checked"] == 1
    assert primary["strong_aliases_checked"] == 1
    assert primary["candidates"][0]["method"] == "normalized_primary_name"
    assert primary["errors"] == ["UN_ENTITY_SCHEMA_PARTIAL"]

    strong = screen_un_name("Synthetic Trading", projection)
    assert strong["status"] == "matched"
    assert strong["strong_aliases_checked"] == 1
    assert strong["candidates"][0]["method"] == "normalized_strong_alias"
    assert strong["errors"] == ["UN_ENTITY_SCHEMA_PARTIAL"]

    absent = screen_un_name("Different Organization", projection)
    assert absent["status"] == "ambiguous"
    assert absent["candidates"] == []
    assert absent["errors"] == ["UN_ENTITY_SCHEMA_PARTIAL"]


def test_un_primary_positive_retains_source_identity_and_evidence(un_projection):
    result = screen_un_name("Synthetic Acme S A", un_projection)
    candidate = result["candidates"][0]
    assert result["status"] == "matched"
    assert result["primary_organizations_checked"] == 1
    assert result["strong_aliases_checked"] == 1
    assert result["aliases_complete"] is True
    assert candidate["listing_id"] == "1001"
    assert candidate["source_key"] == "QDe.001"
    assert candidate["method"] == "normalized_primary_name"
    assert candidate["listed_on"] == "2024-01-02"
    assert candidate["last_day_updated"] == ["2026-08-01"]
    assert candidate["source_identity"]["source_key"] == "QDe.001"
    assert candidate["matching_evidence"]["identity_confirmation"] is False
    assert candidate["identity_status"] == "source_observation_not_canonical"
    assert result["clearance"] is False and result["auto_merge"] is False
    evidence = result["evidence"][0]
    assert evidence["source_version"] == "2026-09-04"
    assert evidence["source_body_sha256"] == un_projection["source_body_sha256"]
    assert evidence["projection_sha256"] == un_projection["projection_sha256"]


def test_un_explicit_good_alias_is_strong_and_unqualified_alias_is_not(un_projection):
    strong = screen_un_name("Synthetic Trading", un_projection)
    assert strong["status"] == "matched"
    assert strong["candidates"][0]["method"] == "normalized_strong_alias"
    assert strong["candidates"][0]["alias_quality"] == "Good"

    unqualified = screen_un_name("Synthetic Market", un_projection)
    assert unqualified["status"] == "no_match"
    assert unqualified["candidates"] == []
    assert unqualified["strong_aliases_checked"] == 1
    assert "UN_alias_quality_not_explicitly_strong" in unqualified["not_checked"]
    assert "alias_method_normalized_un_aka" in unqualified["not_checked"]
    assert unqualified["alias_methods_not_checked"] == ["normalized_un_aka"]

    narrowed = screen_un_name("Synthetic Market", un_projection, strong_aliases_only=True)
    assert narrowed["status"] == "no_match"
    assert narrowed["candidates"] == []
    assert "weak_unqualified_aliases" in narrowed["not_checked"]


def test_un_negative_is_no_match_in_complete_projection(un_projection):
    result = screen_un_name("Different Organization", un_projection)
    assert result["status"] == "no_match"
    assert result["underlying_status"] == "no_match"
    assert result["candidates"] == []
    assert result["primary_organizations_checked"] == 1
    assert result["aliases_complete"] is True


def test_un_unavailable_is_explicit_and_has_no_evidence():
    result = screen_un_name(
        "Synthetic Organization",
        {"source_status": "unavailable", "errors": ["UN_HTTP_TIMEOUT"]},
    )
    assert result["status"] == "unavailable"
    assert result["errors"] == ["UN_HTTP_TIMEOUT"]
    assert result["evidence"] == []
    assert result["candidates"] == []
    assert result["primary_organizations_checked"] == 0
    assert result["clearance"] is False and result["auto_merge"] is False


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"<html><body>blocked</body></html>",
        b"<CONSOLIDATED_LIST><ENTITIES><ENTITY></ENTITY></ENTITIES>",
        b"<WRONG_ROOT><ENTITIES /></WRONG_ROOT>",
        b"<!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///private/persons'>]>"
        b"<CONSOLIDATED_LIST><ENTITIES /></CONSOLIDATED_LIST>",
    ],
)
def test_un_malformed_or_wrong_html_never_counts_as_no_match(body):
    with pytest.raises(ContractViolation):
        normalize_un_entities(body)


def test_un_partial_source_is_inconclusive_for_a_negative(un_projection):
    partial = {**un_projection, "coverage": "partial", "aliases_complete": False}
    result = screen_un_name("Different Organization", partial)
    assert result["status"] == "ambiguous"
    assert result["underlying_status"] == "ambiguous"
    assert result["candidates"] == []
    assert result["aliases_complete"] is False
    assert "source_partial_coverage" in result["not_checked"]
    partial_alias = screen_un_name("Synthetic Trading", partial)
    assert partial_alias["status"] == "matched"
    assert partial_alias["candidates"][0]["method"] == "normalized_strong_alias"
    assert partial_alias["strong_aliases_checked"] == 1
    assert partial_alias["alias_methods_not_checked"] == ["normalized_un_aka"]

    explicit_partial = {**un_projection, "source_status": "partial"}
    assert screen_un_name("Different Organization", explicit_partial)["status"] == "ambiguous"


def test_un_cached_stale_preserves_match_outcome_and_source_receipts(un_projection):
    stale = {
        **un_projection,
        "source_status": "stale",
        "cache_status": "stale",
        "retrieved_at": "2026-09-07T12:00:00+00:00",
    }
    result = screen_un_name("Synthetic Acme S A", stale)
    assert result["status"] == "stale"
    assert result["underlying_status"] == "matched"
    assert result["candidates"][0]["source_key"] == "QDe.001"
    assert result["evidence"][0]["cache_status"] == "stale"
    assert result["evidence"][0]["retrieved_at"] == "2026-09-07T12:00:00+00:00"
    assert result["evidence"][0]["source_body_sha256"] == un_projection["source_body_sha256"]
