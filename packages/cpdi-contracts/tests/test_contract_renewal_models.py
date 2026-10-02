"""Versioned calendar hypothesis from a declared isolated contract fixture."""

import json
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.renewal_reviews import (
    ContractRevalidation,
    RenewalReview,
    RenewalReviewPreview,
    RenewalReviewRequest,
    evaluate_renewal,
)
from cpdi_contracts.report_views import ReportField, SelectReportFields
from cpdi_contracts.workflows import WorkContent

FIXTURE = Path(__file__).parents[3] / "fixtures/opportunities/contract-renewal-review.json"


def values():
    return json.loads(FIXTURE.read_text())


def test_shared_fixture_exact_contract_proof_and_rule_recomputation():
    raw = values()
    proof = ContractRevalidation.model_validate(raw["proof"])
    request = RenewalReviewRequest.model_validate(raw["request"])
    preview = RenewalReviewPreview.build(
        request, proof, tenant_id="tenant-test", principal_id="actor-test", case_id="case-test"
    )
    assert preview.model_dump(mode="json") == raw["preview"]
    assert RenewalReview.model_validate(raw["review"]).preview == preview
    assert preview.evaluation.days_to_published_end == 29
    assert preview.evaluation.opening == "not_established"
    assert preview.evaluation.renewal == "unconfirmed"


@pytest.mark.parametrize(
    ("planning", "horizon", "reason", "days"),
    [
        ("2026-10-31", 1, "end_in_window", 0),
        ("2026-10-01", 30, "end_in_window", 30),
        ("2026-10-01", 29, "end_after_window", 30),
        ("2026-11-01", 30, "end_before_window", -1),
    ],
)
def test_explicit_calendar_boundaries(planning, horizon, reason, days):
    row = ContractRevalidation.model_validate(values()["proof"]).row
    result = evaluate_renewal(row, date.fromisoformat(planning), horizon)
    assert result.reason == reason
    assert result.days_to_published_end == days
    assert result.opening == "not_established" and result.renewal == "unconfirmed"


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("end_date", None, "end_missing"),
        ("end_date", "2026-02-30T00:00:00", "end_invalid"),
        ("end_date", "2026-10-31T00:00:00Z", "end_invalid"),
        ("end_date", "2026-10-31", "end_invalid"),
        ("end_date", "2026-10-31T24:00:00", "end_invalid"),
        ("reference_date", None, "signature_missing"),
        ("reference_date", "sin confirmar", "signature_invalid"),
        ("reference_date", "2027-01-01T00:00:00", "end_before_signature"),
        ("source_status", None, "status_missing"),
        ("source_status", "   ", "status_missing"),
    ],
)
def test_no_positive_hypothesis_from_unknown_or_contradictory_dates(field, value, reason):
    row = ContractRevalidation.model_validate(values()["proof"]).row.model_copy(
        update={field: value}
    )
    result = evaluate_renewal(row, date(2026, 10, 2), 30)
    assert result.outcome == "insufficient_evidence"
    assert result.reason == reason and result.days_to_published_end is None


@pytest.mark.parametrize(
    "status", ["Cancelado", "Liquidado", "En ejecución", "Estado futuro no mapeado"]
)
def test_status_is_literal_and_never_an_opening_or_validity_enum(status):
    row = ContractRevalidation.model_validate(values()["proof"]).row.model_copy(
        update={"source_status": status}
    )
    result = evaluate_renewal(row, date(2026, 10, 2), 30)
    assert result.outcome == "review_potential_renewal"
    assert result.opening == "not_established" and result.renewal == "unconfirmed"


@pytest.mark.parametrize(
    "field,value",
    [
        ("planning_date", 1790899200),
        ("planning_date", "2026-10-02T00:00:00Z"),
        ("planning_date", "2026-02-30"),
        ("horizon_days", True),
        ("horizon_days", "30"),
        ("horizon_days", 0),
        ("horizon_days", 3661),
    ],
)
def test_planning_inputs_are_explicit_closed_and_bounded(field, value):
    raw = values()["request"]
    raw[field] = value
    with pytest.raises(ValidationError):
        RenewalReviewRequest.model_validate(raw)


@pytest.mark.parametrize("mutation", ["row", "identity", "proof", "source", "rule", "limitations"])
def test_outer_rehash_cannot_hide_invalid_inner_evidence_or_rule(mutation):
    raw = deepcopy(values()["preview"])
    if mutation == "row":
        raw["proof"]["row"]["end_date"] = "2026-10-03T00:00:00"
    elif mutation == "identity":
        raw["proof"]["identity"]["buyer_name"] = "Other buyer"
    elif mutation == "proof":
        raw["proof"]["proof_id"] = "cr-" + "0" * 64
    elif mutation == "source":
        raw["proof"]["responses"][1]["url"] = "https://example.test/contract"
    elif mutation == "rule":
        raw["evaluation"]["days_to_published_end"] = 1
    else:
        raw["limitations"] = ["Omitted limits"]
    raw["sha256"] = canonical_json_hash({k: v for k, v in raw.items() if k != "sha256"})
    with pytest.raises(ValidationError):
        RenewalReviewPreview.model_validate(raw)


def test_absent_optional_reviews_preserve_legacy_work_content_serialization():
    legacy = WorkContent(
        owner="actor-test",
        scope={"question": "Isolated", "geography": "Colombia", "as_of": "2026-10-02"},
    )
    assert "renewal_reviews" not in legacy.model_dump(mode="json")
    assert (
        legacy.model_dump_json()
        == legacy.model_copy(update={"renewal_reviews": []}).model_dump_json()
    )


def test_retained_report_selects_only_the_complete_renewal_group():
    record = values()["review"]
    field = ReportField(
        field_id="renewal_reviews",
        label="Unconfirmed renewal planning",
        value=[record],
        context="Complete historical proof, declared rule, author and limitations.",
    )
    selection = SelectReportFields(
        parent_version=3, parent_input_sha256="a" * 64, field_ids=[field.field_id]
    )
    assert field.value == [record]
    assert selection.field_ids == ["renewal_reviews"]
    for partial in ("renewal_reviews.outcome", "renewal_reviews:0", "renewal_reviews_fake"):
        with pytest.raises(ValidationError):
            SelectReportFields(
                parent_version=3, parent_input_sha256="a" * 64, field_ids=[partial]
            )
        with pytest.raises(ValidationError):
            ReportField.model_validate({**field.model_dump(), "field_id": partial})
