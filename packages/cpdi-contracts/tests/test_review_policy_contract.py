import pytest

from cpdi_contracts.policy import PolicyContent, preview_policy


def content():
    return {
        "name": "Isolated policy",
        "purpose": "Isolated test purpose",
        "subject_type": "legal_entity",
        "jurisdiction": "Colombia",
        "change_reason": "Initial test rule",
        "checks": [
            {
                "check_id": "source-OFAC_SDN",
                "source_id": "OFAC_SDN",
                "label": "Test list",
                "requirement": "required",
                "collection": "existing_reader",
                "freshness_hours": 24,
                "rationale": "Only a test requirement",
            }
        ],
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("freshness_hours", 0),
        ("freshness_hours", 8761),
        ("source_id", "UNCONNECTED"),
        ("check_id", "manual-list"),
    ],
)
def test_policy_rejects_invalid_reader_and_freshness(field, value):
    payload = content()
    payload["checks"][0][field] = value
    with pytest.raises(ValueError):
        PolicyContent.model_validate(payload)


def test_policy_requires_distinct_rules_and_independent_review():
    payload = content()
    payload["checks"] *= 2
    with pytest.raises(ValueError, match="DUPLICATE_CHECK"):
        PolicyContent.model_validate(payload)
    payload = content()
    payload["checks"][0]["requirement"] = "not_applicable"
    assert preview_policy(PolicyContent.model_validate(payload)).required_checks == []
    for field, value in [("independent_reviewer", False), ("risk_probability", 0.01)]:
        with pytest.raises(ValueError):
            PolicyContent.model_validate({**content(), field: value})


def test_manual_source_can_be_required_without_claiming_connected_reader():
    payload = content()
    payload["checks"][0].update(
        check_id="manual-ownership", source_id="customer-declaration", collection="manual_evidence"
    )
    preview = preview_policy(PolicyContent.model_validate(payload))
    assert preview.manual_requirements == ["manual-ownership"]
    assert not preview.readers
    assert "no ejecuta fuentes" in preview.limitations[0]
