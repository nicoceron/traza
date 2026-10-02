"""Private declaration contracts; test codes do not establish real industry membership."""

from datetime import date

import pytest
from pydantic import ValidationError

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.buyer_intent import BuyerCommercialContext
from cpdi_contracts.opportunities import SaveOpportunityRequest
from cpdi_contracts.workflows import WorkScope


def commercial_context():
    return {
        "schema_version": "buyer-intent/1",
        "buyer_channel": "public_institutions",
        "buyer_industry": {
            "status": "declared",
            "scheme": "CIIU",
            "version": "isolated-test",
            "code": "0000",
        },
    }


def intent(**updates):
    return {
        "snapshot_id": "bd-" + "a" * 64,
        "observation_ids": ["bo-" + "b" * 64],
        "title": "Isolated test selection",
        "offering_kind": "service",
        "specification": "Private requirement",
        "note": "",
        **updates,
    }


def test_legacy_intent_and_scope_do_not_gain_null_fields_or_change_hashes():
    legacy = intent()
    assert SaveOpportunityRequest.model_validate(legacy).model_dump(mode="json") == legacy
    assert canonical_json_hash(
        SaveOpportunityRequest.model_validate(legacy)
    ) == canonical_json_hash(legacy)
    scope = WorkScope(question="Test", geography="National", as_of=date(2026, 10, 2))
    assert "commercial_context" not in scope.model_dump(mode="json")
    assert WorkScope.model_validate_json(scope.model_dump_json()) == scope


def test_declared_and_unknown_industries_are_distinct_from_offering():
    declared = SaveOpportunityRequest.model_validate(
        intent(commercial_context=commercial_context())
    )
    assert declared.offering_kind == "service"
    assert declared.commercial_context.buyer_industry.scheme == "CIIU"
    unknown = commercial_context() | {"buyer_industry": {"status": "unknown"}}
    assert BuyerCommercialContext.model_validate(unknown).model_dump(mode="json") == unknown
    assert canonical_json_hash(declared) != canonical_json_hash(intent(commercial_context=unknown))


@pytest.mark.parametrize(
    "industry",
    [
        {"status": "unknown", "code": "0000"},
        {"status": "declared", "scheme": "CIIU", "code": "0000"},
        {"status": "declared", "scheme": "UNSPSC", "version": "test", "code": "0000"},
        {"status": "declared", "scheme": "CIIU", "version": "test", "code": "00"},
    ],
)
def test_industry_needs_its_own_supported_scheme_version_and_code(industry):
    with pytest.raises(ValidationError):
        BuyerCommercialContext.model_validate(commercial_context() | {"buyer_industry": industry})


@pytest.mark.parametrize("channel", ["private_businesses", "households"])
def test_public_source_evidence_cannot_be_saved_as_another_buyer_channel(channel):
    context = commercial_context() | {"buyer_channel": channel}
    assert BuyerCommercialContext.model_validate(context).buyer_channel == channel
    with pytest.raises(ValidationError, match="BUYER_CHANNEL_UNSUPPORTED"):
        SaveOpportunityRequest.model_validate(intent(commercial_context=context))
