from __future__ import annotations

import pytest

from cpdi_contracts import ContractViolation
from cpdi_parsers import default_parser_registry
from cpdi_source_web import OFFICIAL_ENDPOINT_PROFILES, FederatedResourceClassifier


def test_every_materializable_official_profile_uses_a_registered_parser_id() -> None:
    registry = default_parser_registry()
    for profile in OFFICIAL_ENDPOINT_PROFILES:
        if profile.parser_hint is not None:
            assert registry.get(profile.parser_hint).parser_id == profile.parser_hint


@pytest.mark.parametrize("suffix", ["csv", "xlsx", "zip", "json", "xml", "pdf", "parquet"])
def test_dane_attachment_classifier_emits_only_registered_parser_ids(suffix: str) -> None:
    decision = FederatedResourceClassifier().classify(
        f"https://www.dane.gov.co/files/fixture.{suffix}"
    )
    assert decision.parser_hint is not None
    assert default_parser_registry().get(decision.parser_hint).parser_id == decision.parser_hint


def test_legacy_xlsx_alias_is_not_silently_added_to_the_parser_registry() -> None:
    with pytest.raises(ContractViolation) as error:
        default_parser_registry().get("xlsx")
    assert error.value.to_error_detail().code == "PARSER_NOT_FOUND"
