"""Published ENUT scope, denominator and canonical-cell constraints."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from cpdi_contracts import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.consumer_briefs import ConsumerCarePreview, ConsumerCareRequest

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures/surveys"


def fixture(name="comparable"):
    return json.loads((FIXTURES / f"enut-care-{name}.json").read_text())


def rehash(value):
    value["snapshot"]["cells_sha256"] = canonical_json_hash(value["snapshot"]["cells_json"])
    value["sha256"] = canonical_json_hash({k: v for k, v in value.items() if k != "sha256"})
    return value


def test_exact_published_domains_are_separate_and_null_participants_stay_unknown():
    comparable = ConsumerCarePreview.model_validate(fixture())
    expanded = ConsumerCarePreview.model_validate(fixture("eight-regions"))
    first, second = comparable.snapshot.records(), expanded.snapshot.records()
    assert [row.value for row in first] == [10.2, 7.9, 12.4, 97, 89, 102]
    assert [row.value for row in second] == [10.2, 7.8, 12.5, 97, 89, 102]
    assert first[0].denominator.published_value == 44014.456
    assert second[0].denominator.published_value == 45274.338
    assert all(row.denominator.published_value is None for row in first[3:] + second[3:])
    assert [row.published_value for row in first[3:]] == ["1:37", "1:29", "1:42"]
    assert all(row.confidence_interval.level == 0.95 for row in first + second)
    assert canonical_json_dumps(comparable) == canonical_json_dumps(fixture())


@pytest.mark.parametrize(
    "change",
    [
        {"geography": "municipality"},
        {"period": "2025"},
        {"cohorts": []},
        {"cohorts": ["Total", "Total"]},
        {"cohorts": ["Niños"]},
        {"topic": "childcare-demand"},
        {"municipality": "11001"},
        {"annex": "all"},
        {"question": " "},
    ],
)
def test_unsupported_scope_is_not_silently_projected(change):
    with pytest.raises(ValueError):
        ConsumerCareRequest.model_validate(fixture()["request"] | change)


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_sha256", "0" * 64),
        ("population", "Niños menores de cinco años"),
        ("published_value", "1:38"),
        ("value", 97.1),
        ("value", True),
        ("geographic_scope", "eight_regions_2024_2025"),
        (
            "denominator",
            {
                "kind": "participants",
                "label": "Invented count",
                "published_value": 100,
                "source_cell": "B13",
                "unit": "thousand_persons",
            },
        ),
    ],
)
def test_rehashed_but_semantically_changed_duration_refused(field, value):
    brief = fixture()
    row = json.loads(brief["snapshot"]["cells_json"][3])
    row[field] = value
    brief["snapshot"]["cells_json"][3] = canonical_json_dumps(row)
    with pytest.raises(ValueError):
        ConsumerCarePreview.model_validate(rehash(brief))


@pytest.mark.parametrize("mode", ["missing", "duplicate", "reorder", "scope", "interval", "hash"])
def test_coverage_and_exact_byte_binding(mode):
    brief = deepcopy(fixture())
    cells = brief["snapshot"]["cells_json"]
    if mode == "missing":
        cells.pop()
    elif mode == "duplicate":
        cells[-1] = cells[0]
    elif mode == "reorder":
        cells.reverse()
    elif mode == "scope":
        brief["request"]["annex"] = "eight_regions_2024_2025"
    elif mode == "interval":
        row = json.loads(cells[0])
        row["confidence_interval"]["upper"] = 101
        cells[0] = canonical_json_dumps(row)
    else:
        cells[0] = cells[0].replace("10.2", "10.3")
    if mode != "hash":
        rehash(brief)
    with pytest.raises(ValueError):
        ConsumerCarePreview.model_validate(brief)
