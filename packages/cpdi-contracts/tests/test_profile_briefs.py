"""Closed DANE profile registry, explicit requests and tamper-evident retained packs.

The fixture is the exact real Bogotá/Arauca capture, regenerated and compared by
the release-integration reconciliation test; no statistic here is synthetic.
"""

import json
from copy import deepcopy
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.profile_briefs import (
    DIFFERENCE_UNITS,
    FIELD_LABELS,
    PROFILE_LIMITATIONS,
    PROJECTIONS,
    STATE_LABELS,
    STATUS_LABELS,
    UNIT_LABELS,
    Availability,
    CreateProfileBriefWorkRequest,
    ProfileBrief,
    ProfileBriefRequest,
    ProfileGroupSnapshot,
    ProfileSnapshot,
    ProjectionId,
    ValueStatus,
    profile_rows,
)
from cpdi_contracts.workflows import WorkContent, WorkScope

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/geography/dane-profile-brief-pair.json"


def payload():
    return json.loads(FIXTURE.read_text())


def rehash(value):
    value["sha256"] = canonical_json_hash({k: v for k, v in value.items() if k != "sha256"})
    return value


def test_registry_literals_and_labels_are_one_closed_set():
    assert list(PROJECTIONS) == list(get_args(ProjectionId))
    assert set(STATUS_LABELS) == set(get_args(ValueStatus))
    assert set(STATE_LABELS) == set(get_args(Availability))
    assert set(DIFFERENCE_UNITS) == set(UNIT_LABELS)
    assert {field for spec in PROJECTIONS.values() for field in spec.fields} == set(FIELD_LABELS)
    assert sum(spec.scope == "national" for spec in PROJECTIONS.values()) == 5
    assert all(spec.context for spec in PROJECTIONS.values() if spec.scope == "national")


def test_real_pair_validates_and_keeps_national_context_once():
    brief = ProfileBrief.model_validate(payload())
    assert [item.catalog.geography.code for item in brief.snapshots] == ["11", "81"]
    assert [item.projection_id for item in brief.national_context] == [
        "profile-dane-national-ipc-snapshot-v1",
        "profile-dane-national-sipsa-pulse-v2",
    ]
    assert all(
        PROJECTIONS[group.projection_id].scope == "department"
        for item in brief.snapshots
        for group in item.groups
    )
    assert brief.limitations == PROFILE_LIMITATIONS
    sipsa = brief.national_context[1].supplement()
    assert sipsa["comparable_product_count"] == 254 and "unweighted" in sipsa["method"]


def tamper_definition(value):
    group = value["snapshots"][0]["groups"][0]
    group["definition_json"] = group["definition_json"].replace("2025pr", "2025")


def tamper_meaning(value):
    group = value["national_context"][0]
    group["meaning_json"] = group["meaning_json"].replace("national", "department", 1)


def tamper_row_value(value):
    group = value["snapshots"][0]["groups"][0]
    row = json.loads(group["rows_json"][-1])
    row["current_price_cop_billions"] = 1.0
    group["rows_json"][-1] = json.dumps(row, sort_keys=True, separators=(",", ":"))
    group["rows_sha256"] = canonical_json_hash(group["rows_json"])


def drop_selected_row(value):
    group = value["snapshots"][0]["groups"][0]
    group["rows_json"].pop()
    group["rows_sha256"] = canonical_json_hash(group["rows_json"])


def tamper_supplement(value):
    group = value["national_context"][1]
    method = json.loads(group["supplement_json"])
    method["comparable_product_count"] = 12
    group["supplement_json"] = json.dumps(method, sort_keys=True, separators=(",", ":"))


def move_national_context(value):
    value["snapshots"][0]["groups"].append(value["national_context"].pop(0))


def change_limitations(value):
    value["limitations"] = value["limitations"][:-1]


def change_artifact(value):
    value["snapshots"][1]["catalog"]["artifact_sha256"] = "0" * 64


def change_difference(value):
    value["rows"][0]["values"][0]["difference"] = "0"


@pytest.mark.parametrize(
    "tamper",
    [
        tamper_definition,
        tamper_meaning,
        tamper_row_value,
        drop_selected_row,
        tamper_supplement,
        move_national_context,
        change_limitations,
        change_artifact,
        change_difference,
    ],
)
def test_changed_pack_is_refused_even_with_recomputed_hashes(tamper):
    value = deepcopy(payload())
    tamper(value)
    with pytest.raises(ValidationError):
        ProfileBrief.model_validate(rehash(value))


def request():
    return payload()["request"]


@pytest.mark.parametrize(
    "change",
    [
        lambda value: value["groups"].reverse(),
        lambda value: value["groups"][0]["periods"].reverse(),
        lambda value: value["groups"][0]["fields"].reverse(),
        lambda value: value["groups"][0].update(fields=[]),
        lambda value: value["groups"][1].update(dimensions=[]),
        lambda value: value["groups"][0].update(dimensions=["A"]),
        lambda value: value["groups"].append(dict(value["groups"][0])),
        lambda value: value["selections"][1].update(geography_id="geo-divipola-11001"),
        lambda value: value["selections"][1].update(
            geography_id=value["selections"][0]["geography_id"]
        ),
        lambda value: value["selections"][1].update(label=value["selections"][0]["label"]),
        lambda value: value["selections"][1].update(as_of="2024-12-31"),
        lambda value: value["groups"].append(
            {
                "projection_id": "profile-dane-municipality-ipc-v1",
                "fields": ["monthly_variation_percent"],
                "periods": ["2026-07"],
                "dimensions": [],
            }
        ),
    ],
)
def test_requests_are_explicit_canonical_and_single_level(change):
    value = deepcopy(request())
    ProfileBriefRequest.model_validate(value)
    change(value)
    with pytest.raises(ValidationError):
        ProfileBriefRequest.model_validate(value)


def test_work_request_binds_title_question_and_excludes_other_market_inputs():
    value = request()
    content = WorkContent(
        owner="test-actor",
        scope=WorkScope(
            question=value["question"], geography="BOGOTÁ, D.C. (11)", as_of="2026-10-02"
        ),
    ).model_dump(mode="json")
    base = {
        "kind": "market",
        "title": value["title"],
        "content": content,
        "profile_brief": value,
        "preview_sha256": payload()["sha256"],
    }
    CreateProfileBriefWorkRequest.model_validate(base)
    for change in ({"title": "Otro"}, {"market_query": "cafe"}, {"market_family": "x"}):
        with pytest.raises(ValidationError):
            CreateProfileBriefWorkRequest.model_validate({**base, **change})
    with pytest.raises(ValidationError):
        CreateProfileBriefWorkRequest.model_validate({**base, "kind": "relationship"})


def test_cenu_counts_are_not_differenced_across_a_different_denominator_basis():
    """A published B row on another projection year is retained, never subtracted."""

    brief = ProfileBrief.model_validate(payload())
    cenu = next(row for row in brief.rows if row.projection_id.endswith("cenu-v2"))
    assert {value.status for value in cenu.values} == {"comparable"}
    right = brief.snapshots[1]
    group = next(item for item in right.groups if item.projection_id.endswith("cenu-v2"))
    record = json.loads(group.rows_json[0])
    record["population_denominator_period"] = "2023"
    rows = [json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))]
    changed = ProfileGroupSnapshot(
        **{**group.model_dump(), "rows_json": rows, "rows_sha256": canonical_json_hash(rows)}
    )
    snapshot = ProfileSnapshot(
        selector=right.selector,
        catalog=right.catalog,
        groups=[changed if item is group else item for item in right.groups],
    )
    rows = profile_rows(brief.request, [brief.snapshots[0], snapshot], brief.national_context)
    changed_cenu = next(row for row in rows if row.projection_id.endswith("cenu-v2"))
    assert [(value.status, value.difference) for value in changed_cenu.values] == [
        ("different_basis", None),
        ("different_basis", None),
    ]
    assert all(value.right is not None for value in changed_cenu.values)
