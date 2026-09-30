"""P01 private-list invariants: identifiers, names, bounded evidence and policy selection."""

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts.policy import PolicyContent, preview_policy
from cpdi_contracts.private_lists import (
    EditEntry,
    EntryContent,
    MatchListRef,
    MatchSubject,
    PrivateListMatch,
    match_check_state,
    neutralize_cell,
    normalize_entry,
    normalize_identifier,
    propose_mapping,
)

TODAY = date(2026, 9, 30)


@pytest.mark.parametrize(
    ("raw", "value", "status", "errors"),
    [
        ("900123456", "900123456", "calculated_not_declared", []),
        ("900.123.456-8", "900123456", "declared_valid", []),
        ("900123456 - 8", "900123456", "declared_valid", []),
        ("900123456-7", None, None, ["ROW_DV_MISMATCH"]),
        ("9001234568", None, None, ["ROW_NIT_FORMAT"]),
        ("12345678", None, None, ["ROW_NIT_OUTSIDE_SCOPE"]),
        ("700123456", None, None, ["ROW_NIT_OUTSIDE_SCOPE"]),
        ("NIT 900", None, None, ["ROW_NIT_INVALID"]),
    ],
)
def test_nit_normalization_matches_the_directory_scope(raw, value, status, errors):
    identifier, found, _notes = normalize_identifier(raw)
    assert found == errors
    if value is None:
        assert identifier is None
    else:
        assert (identifier.value, identifier.check_digit_status) == (value, status)


def test_entry_names_reject_unsafe_repeated_or_separator_aliases():
    base = {"primary_name": "Empresa Uno", "category": "Fraude"}
    assert EntryContent(**base, aliases=["E1"]).aliases == ["E1"]
    for aliases in (["empresa uno"], ["E1", "e1"], ["AB|CD"], ["x"]):
        with pytest.raises(ValidationError):
            EntryContent(**base, aliases=aliases)
    with pytest.raises(ValidationError, match="TEXT_UNSAFE"):
        EntryContent(primary_name="Empresa\N{RIGHT-TO-LEFT OVERRIDE}Uno", category="Fraude")
    with pytest.raises(ValidationError):
        EntryContent(primary_name="1234", category="Fraude")


def test_row_normalization_reports_codes_not_content():
    content, errors, notes = normalize_entry(
        {
            "primary_name": ["'=Empresa"],
            "alias": ["AB | BC", "CD"],
            "category": [""],
            "valid_until": ["01/02/2027"],
        },
        TODAY,
        "General",
    )
    assert errors == [] and content.primary_name == "=Empresa"
    assert content.aliases == ["AB", "BC", "CD"] and content.valid_until == date(2027, 2, 1)
    assert set(notes) >= {"FORMULA_ESCAPE_REMOVED", "DEFAULT_CATEGORY_APPLIED"}
    _content, errors, _notes = normalize_entry(
        {"primary_name": ["Empresa", "Otra"], "valid_until": ["2027-13-01"]}, TODAY
    )
    assert errors == ["ROW_CATEGORY_REQUIRED", "ROW_FIELD_REPEATED", "ROW_VALID_UNTIL_INVALID"]


def test_mapping_proposal_and_formula_neutralization():
    assert propose_mapping(["NIT", "Razón Social", "Sigla", "Sigla", "Motivo", "Otro"]) == [
        "identifier",
        "primary_name",
        "alias",
        "alias",
        "category",
        "ignore",
    ]
    for value in ("=1+1", "+1", "-1", "@SUM(A1)", "\tx"):
        assert neutralize_cell(value) == ("'" + value, True)
    assert neutralize_cell("Empresa") == ("Empresa", False)
    with pytest.raises(ValidationError):
        EditEntry(expected_version=0, action="remove", reason="Sin identificador")


def _match(status, candidates=(), overdue=False, reason=None, version=1):
    return PrivateListMatch(
        subject=MatchSubject(
            subject_id="company-candidate-" + "a" * 64,
            name="Empresa",
            identifier_masked="******456",
            check_digit="8",
            check_digit_status="source_declared_checksum_valid",
        ),
        list=MatchListRef(
            list_id="plist_1",
            name="Lista",
            purpose_code="supplier_exclusion",
            list_revision=1,
            version=version,
            manifest_sha256="a" * 64 if version else None,
            active_entries=1,
            expired_entries_excluded=0,
            review_due_on=TODAY,
            review_overdue=overdue,
            retain_until=TODAY,
        ),
        status=status,
        reason=reason,
        candidates=list(candidates),
        truncated=False,
        not_checked=[],
        checked_at=datetime(2026, 9, 30, tzinfo=UTC),
        valid_until=None,
    )


def test_list_outcomes_are_never_a_clearance():
    assert match_check_state(_match("no_match_in_version")) == (
        "succeeded",
        "no_match_within_scope",
        True,
    )
    assert match_check_state(_match("no_match_in_version", overdue=True)) == (
        "partial",
        "stale",
        False,
    )
    unavailable = _match("unavailable", reason="PRIVATE_LIST_EMPTY_VERSION", version=0)
    assert match_check_state(unavailable) == ("failed", "unavailable", False)
    assert unavailable.clearance is False
    with pytest.raises(ValidationError):
        _match("exact_identifier_match")
    with pytest.raises(ValidationError):
        _match("unavailable")


def test_policy_selects_one_exact_private_list_per_check():
    check = {
        "check_id": "private-list-plist_1",
        "source_id": "plist_1",
        "label": "Lista privada del cliente",
        "requirement": "required",
        "collection": "private_list",
        "freshness_hours": 24,
        "rationale": "Requisito aislado",
    }
    base = {
        "name": "Política aislada",
        "purpose": "Prueba",
        "subject_type": "legal_entity",
        "jurisdiction": "Colombia",
        "change_reason": "Prueba",
    }
    preview = preview_policy(PolicyContent(**base, checks=[check]))
    assert preview.private_lists == ["plist_1"] and preview.readers == []
    assert "versión nueva" in preview.limitations[-1]
    with pytest.raises(ValidationError, match="CHECK_ID_MISMATCH"):
        PolicyContent(**base, checks=[{**check, "check_id": "private-list-other"}])
    with pytest.raises(ValidationError, match="POLICY_DUPLICATE"):
        PolicyContent(**base, checks=[check, {**check, "check_id": "private-list-plist_1"}])
    manual = {**check, "collection": "manual_evidence", "check_id": "manual-1"}
    assert len(preview_policy(PolicyContent(**base, checks=[manual])).limitations) == 4
