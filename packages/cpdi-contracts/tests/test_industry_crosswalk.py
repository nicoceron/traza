"""The retained CIIU crosswalk: official hierarchy, explicit review and fail-closed loading.

Declared codes below are real published CIIU classes used as isolated declarations; they
never establish that any buyer belongs to an industry.
"""

import copy
import json
from importlib.resources import files

import pytest
from pydantic import ValidationError

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.buyer_intent import IndustryDeclaration, IndustryUnknown
from cpdi_contracts.industry_crosswalk import (
    CROSSWALK_SHA256,
    RESOURCE,
    SUPPORTED_VERSION,
    IndustryCrosswalk,
    class_matches,
    load_industry_crosswalk,
    resolve_industry,
)


def raw():
    return json.loads(files("cpdi_contracts").joinpath(RESOURCE).read_text(encoding="utf-8"))


def resealed(value):
    body = {key: item for key, item in value.items() if key != "sha256"}
    return {**body, "sha256": canonical_json_hash(body)}


def declared(code, version=SUPPORTED_VERSION, scheme="CIIU"):
    return IndustryDeclaration(status="declared", scheme=scheme, version=version, code=code)


def test_retained_artifact_is_pinned_and_follows_the_published_hierarchy():
    crosswalk = load_industry_crosswalk()
    assert crosswalk.sha256 == CROSSWALK_SHA256
    assert crosswalk.source.counts == {"section": 21, "division": 88, "group": 246, "class": 502}
    nodes = {(item.level, item.code): item for item in crosswalk.nodes}
    # The detailed structure, not chapter 9's misprinted "51-56", places division 51.
    assert nodes[("division", "51")].parent == "H"
    assert sorted(
        code for (level, code), item in nodes.items() if level == "division" and item.parent == "I"
    ) == ["55", "56"]
    assert nodes[("class", "5511")].label == "Alojamiento en hoteles"
    assert nodes[("group", "551")].parent == "55"
    assert nodes[("class", "0111")].parent == "011"
    assert any("51-56" in quote for item in crosswalk.evidence for quote in item.quotes)


def test_tampering_with_the_artifact_fails_closed():
    value = raw()
    edited = copy.deepcopy(value)
    edited["nodes"][30]["label"] = "Etiqueta editada"
    with pytest.raises(ValidationError, match="CROSSWALK_HASH_MISMATCH"):
        IndustryCrosswalk.model_validate(edited)
    # A resealed edit is internally consistent but is not the reviewed, pinned version.
    assert IndustryCrosswalk.model_validate(resealed(edited)).sha256 != CROSSWALK_SHA256


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda value: value["relations"][-1].update(status="reviewed"), "RELATION_INVALID"),
        (lambda value: value["relations"][0].update(source_code="99"), "RELATION_INVALID"),
        (lambda value: value["relations"][0].update(evidence_ids=["absent"]), "EVIDENCE_UNKNOWN"),
        (lambda value: value["relations"].append(value["relations"][0]), "RELATION_INVALID"),
        (lambda value: value["nodes"][-1].update(parent="981"), "STRUCTURE_INVALID"),
        (lambda value: value["nodes"].pop(), "STRUCTURE_INVALID"),
        (lambda value: value["packs"][0].update(recipe_id=None), "PACK_INVALID"),
    ],
)
def test_unreviewed_or_inconsistent_relations_cannot_be_resealed_into_validity(mutate, code):
    value = raw()
    mutate(value)
    with pytest.raises(ValidationError, match=code):
        IndustryCrosswalk.model_validate(resealed(value))


def test_every_relation_carries_scheme_relation_status_and_evidence():
    crosswalk = load_industry_crosswalk()
    gdp = [item for item in crosswalk.relations if item.target_scheme == "DANE-PIB-ACTIVIDAD"]
    assert sorted(item.source_code for item in gdp) == list("ABCDEFGHIJKLMNOPQRST")
    assert all(item.status == "reviewed" and item.basis == "official_grouping" for item in gdp)
    by_section = {item.source_code: item for item in gdp}
    assert by_section["A"].relation == "exact" and by_section["A"].target_code == "A"
    assert by_section["H"].relation == "broader" and by_section["H"].target_code == "G+H+I"
    assert [item.source_code for item in crosswalk.unmapped] == ["U"]
    unspsc = [item for item in crosswalk.relations if item.target_scheme == "UNSPSC"]
    assert unspsc and all(
        item.status == "pending_review" and item.relation == "related" for item in unspsc
    )
    reviewed_packs = {
        item.target_code
        for item in crosswalk.relations
        if item.target_scheme == "CPDI-PAQUETE-SECTORIAL" and item.status == "reviewed"
    }
    assert reviewed_packs == {"tourism-register", "crop-supply"}


def test_no_class_inherits_an_exact_join_and_only_reviewed_runnable_packs_are_selected():
    packs = {item.code: item for item in load_industry_crosswalk().packs}
    items = class_matches()
    assert len(items) == 502
    for entry in items:
        for match in entry.matches:
            assert not match.authorizes_join
            assert match.selects_pack == (
                match.target_scheme == "CPDI-PAQUETE-SECTORIAL"
                and match.status == "reviewed"
                and packs[match.target_code].executable
            )
            if match.via_level != "class":
                assert match.relation in {"broader", "related"}


@pytest.mark.parametrize(
    ("industry", "status"),
    [
        (IndustryUnknown(status="unknown"), "unknown"),
        (declared("5511", scheme="ISIC"), "scheme_not_covered"),
        (declared("5511", version="Rev. 4 A.C. 2020"), "version_not_covered"),
        (declared("5511", version="Rev. 5 A.C."), "version_not_covered"),
        (declared("0000"), "code_not_in_classification"),
        (declared("5599"), "code_not_in_classification"),
    ],
)
def test_unsupported_declarations_select_nothing_and_say_why(industry, status):
    resolution = resolve_industry(industry)
    assert resolution.status == status
    assert resolution.path == [] and resolution.matches == [] and resolution.selected_packs == []
    assert resolution.reason


def test_declared_classes_select_reviewed_packs_and_only_suggest_unspsc():
    hotels = resolve_industry(declared("5511"))
    assert [item.code for item in hotels.path] == ["I", "55", "551", "5511"]
    assert hotels.selected_packs == ["tourism-register"]
    group = next(item for item in hotels.matches if item.target_scheme == "DANE-PIB-ACTIVIDAD")
    assert (group.target_code, group.relation, group.status) == ("G+H+I", "broader", "reviewed")

    assert resolve_industry(declared("0111")).selected_packs == ["crop-supply"]
    # Livestock is outside the EVA crop scope: no pack, never a guessed one.
    assert resolve_industry(declared("0141")).selected_packs == []

    building = resolve_industry(declared("4111"))
    assert building.selected_packs == []
    pending = {
        (item.target_scheme, item.target_code, item.status)
        for item in building.matches
        if item.status == "pending_review"
    }
    assert pending == {
        ("CPDI-PAQUETE-SECTORIAL", "construction", "pending_review"),
        ("UNSPSC", "72", "pending_review"),
    }
    assert not any(item.authorizes_join for item in building.matches)

    extraterritorial = resolve_industry(declared("9900"))
    assert extraterritorial.status == "resolved" and extraterritorial.matches == []
