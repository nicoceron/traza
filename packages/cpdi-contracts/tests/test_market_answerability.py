"""Channel x evidence-class answerability: every cell is an explicit, closed decision."""

import copy

import pytest
from pydantic import ValidationError

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.buyer_intent import IndustryDeclaration
from cpdi_contracts.market_answerability import (
    CHANNELS,
    EVIDENCE_ORDER,
    MATRIX,
    ChannelAnswerability,
    MarketAnswerabilityCatalog,
    answerability_cell,
    channel_answerability,
    effective_channel,
    market_answerability_catalog,
    plan_answerability,
)

PUBLIC, HOUSEHOLDS, PRIVATE = "public_institutions", "households", "private_businesses"
TERRITORY = "markets_territory_profile"
BUILDER = "published_consumer_builder"
EXPECTED = {
    (PUBLIC, "published_procurement"): ("answerable", ["customers_procurement"], []),
    (PUBLIC, "published_incidence"): ("not_applicable", [], []),
    (PUBLIC, "published_expenditure"): ("not_applicable", [], []),
    (PUBLIC, "population_economic_context"): ("context_only", [TERRITORY], []),
    (PUBLIC, "sector_activity"): ("not_applicable", [], []),
    (PUBLIC, "customer_measurement"): ("not_connected", [], []),
    (PUBLIC, "scenario"): ("scenario_only", ["scenarios"], []),
    (HOUSEHOLDS, "published_procurement"): ("prohibited", [], []),
    (HOUSEHOLDS, "published_incidence"): (
        "answerable",
        [BUILDER],
        ["ECC", "ENLEC", "EGIT", "ECV", "Multipurpose", "ENTIC Hogares"],
    ),
    (HOUSEHOLDS, "published_expenditure"): ("answerable", [BUILDER], ["ENPH", "EGIT"]),
    (HOUSEHOLDS, "population_economic_context"): (
        "context_only",
        [TERRITORY, BUILDER],
        ["ENUT", "ECV"],
    ),
    (HOUSEHOLDS, "sector_activity"): ("not_applicable", [], []),
    (HOUSEHOLDS, "customer_measurement"): ("not_connected", [], []),
    (HOUSEHOLDS, "scenario"): ("scenario_only", ["scenarios"], []),
    (PRIVATE, "published_procurement"): ("prohibited", [], []),
    (PRIVATE, "published_incidence"): ("context_only", [BUILDER], ["EMICRON"]),
    (PRIVATE, "published_expenditure"): ("not_applicable", [], []),
    (PRIVATE, "population_economic_context"): (
        "context_only",
        [TERRITORY, BUILDER, "company_lookup"],
        ["EMICRON"],
    ),
    (PRIVATE, "sector_activity"): ("context_only", ["markets_sector_recipes"], []),
    (PRIVATE, "customer_measurement"): ("not_connected", [], []),
    (PRIVATE, "scenario"): ("scenario_only", ["scenarios"], []),
}


def test_matrix_covers_every_channel_and_evidence_class_exactly_once():
    assert set(EXPECTED) == {(c, e) for c in CHANNELS for e in EVIDENCE_ORDER}
    catalog = market_answerability_catalog()
    assert [item.buyer_channel for item in catalog.channels] == list(CHANNELS)
    for row in catalog.channels:
        assert [item.evidence_class for item in row.cells] == list(EVIDENCE_ORDER)


@pytest.mark.parametrize(("channel", "evidence"), sorted(EXPECTED))
def test_each_channel_and_evidence_class_cell(channel, evidence):
    status, routes, families = EXPECTED[(channel, evidence)]
    cell = answerability_cell(channel, evidence)
    assert (cell.status, cell.routes, cell.survey_families) == (status, routes, families)
    assert cell.statement
    if status in {"not_applicable", "prohibited", "not_connected"}:
        assert cell.routes == [] and cell.source_ids == []


def test_channel_verdicts_never_present_procurement_as_other_demand():
    assert channel_answerability(PUBLIC).verdict == "answerable"
    assert channel_answerability(PUBLIC).reason == ""
    households = channel_answerability(HOUSEHOLDS)
    assert households.verdict == "routed_to_published_consumer"
    assert "SECOP" in households.reason
    private = channel_answerability(PRIVATE)
    assert private.verdict == "not_answerable_with_current_sources"
    assert "Ninguna fuente conectada" in private.reason
    for channel in (HOUSEHOLDS, PRIVATE):
        assert all(
            "customers_procurement" not in cell.routes
            for cell in channel_answerability(channel).cells
        )


@pytest.mark.parametrize(
    ("channel", "index", "update", "code"),
    [
        (
            HOUSEHOLDS,
            0,
            {"status": "answerable", "routes": ["customers_procurement"]},
            "PROCUREMENT",
        ),
        (PRIVATE, 0, {"status": "context_only", "routes": ["company_lookup"]}, "PROCUREMENT"),
        (PUBLIC, 0, {"status": "prohibited", "routes": []}, "PROCUREMENT"),
        (PUBLIC, 3, {"routes": ["customers_procurement"]}, "PROCUREMENT_ROUTE"),
        (HOUSEHOLDS, 4, {"routes": ["markets_sector_recipes"]}, "CELL_INVALID"),
        (HOUSEHOLDS, 1, {"routes": [TERRITORY]}, "CELL_INVALID"),
        (PRIVATE, 1, {"status": "answerable"}, "VERDICT_INVALID"),
    ],
)
def test_an_inconsistent_matrix_cannot_be_constructed(channel, index, update, code):
    row = copy.deepcopy(next(item for item in MATRIX if item["buyer_channel"] == channel))
    row["cells"][index].update(update)
    with pytest.raises(ValidationError, match=code):
        ChannelAnswerability.model_validate(row)
    incomplete = copy.deepcopy(next(item for item in MATRIX if item["buyer_channel"] == channel))
    incomplete["cells"].pop()
    with pytest.raises(ValidationError):
        ChannelAnswerability.model_validate(incomplete)


def test_catalog_is_hash_sealed_and_carries_the_crosswalk_for_local_resolution():
    catalog = market_answerability_catalog()
    value = catalog.model_dump(mode="json")
    assert value["sha256"] == canonical_json_hash({k: v for k, v in value.items() if k != "sha256"})
    assert len(value["industry"]["classes"]) == 502
    tampered = copy.deepcopy(value)
    tampered["channels"][1]["summary"] = "Demanda de hogares en SECOP"
    with pytest.raises(ValidationError, match="ANSWERABILITY_HASH_MISMATCH"):
        MarketAnswerabilityCatalog.model_validate(tampered)


def test_population_implies_channel_and_a_conflict_is_refused():
    assert effective_channel("persons", None) == HOUSEHOLDS
    assert effective_channel("micro_businesses", None) == PRIVATE
    assert effective_channel("territory", PUBLIC) == PUBLIC
    assert effective_channel(None, None) is None
    with pytest.raises(ValueError, match="POPULATION_CHANNEL_MISMATCH"):
        effective_channel("households", PUBLIC)


def test_plan_answerability_binds_cells_and_industry_resolution():
    plan = plan_answerability(
        "registered_companies",
        None,
        IndustryDeclaration(
            status="declared", scheme="CIIU", version="Rev. 4 A.C. 2022", code="5511"
        ),
    )
    assert plan.buyer_channel == PRIVATE
    assert plan.verdict == "not_answerable_with_current_sources"
    assert [item.evidence_class for item in plan.cells] == list(EVIDENCE_ORDER)
    assert plan.industry.selected_packs == ["tourism-register"]
    territory = plan_answerability("territory", None, None)
    assert territory.buyer_channel is None and territory.cells == [] and territory.industry is None
