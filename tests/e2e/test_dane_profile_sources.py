"""Reconcile the reviewed registry with the exact retained DANE release projection."""

import gzip
import hashlib
import json
import os
from datetime import date
from urllib.parse import urlsplit

import pytest
from tests.e2e.dane_profile_stack import (
    ARTIFACT,
    FIXTURE,
    MAPPINGS,
    copied_artifact,
    fixture_brief,
    fixture_text,
    geometry,
    index,
    payload,
    read_context,
    references,
)

from cpdi_contracts import ContractViolation, DependencyUnavailable, canonical_json_dumps
from cpdi_contracts.profile_briefs import (
    PROFILE_ARTIFACT_SHA256,
    PROFILE_GEOGRAPHY_VERSION,
    PROFILE_PROVIDER_VERSION,
    PROJECTIONS,
    text_sha256,
)

SOURCE_KEYS = {
    "departmental_gdp",
    "departmental_gdp_activity",
    "municipal_value_added",
    "population_projections",
    "cenu_business_units",
    "departmental_poverty",
    "labor_geih",
    "ipc_city_series",
    "ipc_snapshot",
    "sipsa_wholesale",
}
ROWS = {
    "profile-dane-department-gdp-v2": 693,
    "profile-dane-department-gdp-activity-v1": 8316,
    "profile-dane-department-population-v2": 1089,
    "profile-dane-department-cenu-v2": 33,
    "profile-dane-department-poverty-v1": 120,
    "profile-dane-department-capital-ipc-v1": 2578,
    "profile-dane-municipality-value-added-v1": 15708,
    "profile-dane-municipality-ipc-v1": 2578,
    "profile-dane-national-geih-comparator-v2": 307,
    "profile-dane-national-ipc-series-v1": 115,
    "profile-dane-national-ipc-snapshot-v1": 1,
    "profile-dane-national-ipc-divisions-v1": 12,
    "profile-dane-national-sipsa-pulse-v2": 12,
}
LOCATOR_KEYS = {
    "source_key",
    "exact_locator_resource_ids",
    "locator_match_proves_revision_identity",
}
UNPUBLISHED_POVERTY = {"81", "85", "86", "88", "91", "94", "95", "97", "99"}
NO_CAPITAL_IPC = {"25", "81", "85", "86", "91", "94", "95", "97", "99"}


def rows(root, path):
    for part in path:
        root = root.get(part, {}) if isinstance(root, dict) else {}
    return [root] if isinstance(root, dict) and root else root if isinstance(root, list) else []


def test_artifact_definitions_extensions_and_sources_reconcile_exactly():
    data = ARTIFACT.read_bytes()
    assert hashlib.sha256(data).hexdigest() == PROFILE_ARTIFACT_SHA256
    assert len(data) == 427_651
    release = payload()
    assert (release["schema_version"], release["access_class"], release["raw_or_bronze"]) == (
        "2.0",
        "PUBLIC",
        False,
    )
    assert release["provider_version"] == PROFILE_PROVIDER_VERSION
    assert release["geography_version_id"] == PROFILE_GEOGRAPHY_VERSION
    definitions = {item["metric_version_id"]: item for item in release["metric_definitions"]}
    assert list(definitions) == list(PROJECTIONS)
    plain = json.loads(gzip.decompress(data))
    exact = {item["metric_version_id"]: item for item in plain["metric_definitions"]}
    extensions = {
        entry["metric_version_id"]: entry
        for entry in MAPPINGS["source_extensions"]
        if entry["mapping_id"].startswith("dane-aggregate:")
    }
    assert list(extensions) == list(PROJECTIONS)
    for key, spec in PROJECTIONS.items():
        meaning = extensions[key]
        assert text_sha256(canonical_json_dumps(exact[key])) == spec.definition_sha256
        assert text_sha256(canonical_json_dumps(meaning)) == spec.meaning_sha256
        assert meaning["mapping_id"] == f"dane-aggregate:{key}"
        assert meaning["source_identity"] == f"dane-backbone:{key}"
        assert (
            meaning["state"] == "executable_pinned_aggregate_projection_not_whole_source_approval"
        )
        assert meaning["whole_resource_usable"] is False
        assert meaning["current_source_verified"] is False
        assert meaning["provider_artifact_sha256"] == PROFILE_ARTIFACT_SHA256
        assert spec.fields == tuple(
            item["source"] for item in meaning["fields"] if item["measure_identity"] is not None
        )
        assert (meaning["serving_scope"], definitions[key]["scope"]) == (spec.scope, spec.scope)
    assert [entry["metric_version_id"] for entry in index().profile_contracts()] == list(
        PROJECTIONS
    )
    # Ten source inputs serve thirteen projections; each retains its recorded metadata.
    assert set(release["sources"]) == SOURCE_KEYS
    for name, source in release["sources"].items():
        url = urlsplit(source["url"])
        assert url.scheme == "https" and url.hostname.endswith("dane.gov.co")
        assert source["retrieved_on"] == "2026-09-04"
        assert len(source["body_sha256"]) == 64 and source["source_revision_id"]
        bound = [
            item
            for entry in extensions.values()
            for item in entry["sources"]
            if item["source_key"] == name
        ]
        assert bound and all(
            {key: value for key, value in item.items() if key not in LOCATOR_KEYS}
            == plain["sources"][name]
            for item in bound
        )


def test_geography_codes_and_all_row_occurrences_reconcile():
    release = payload()
    units = {item.geography_id: item for item in references().all_units()}
    assert len(release["departments"]) == 33 and len(release["municipalities"]) == 1122
    for code in release["departments"]:
        assert units[f"geo-divipola-{code}"].level == "department"
    for code, item in release["municipalities"].items():
        unit = units[f"geo-divipola-{code}"]
        assert unit.level == "municipality"
        assert unit.parent_geography_id == f"geo-divipola-{item['department_code']}"
    counted = {}
    for definition in release["metric_definitions"]:
        scope = definition["scope"]
        roots = (
            [release["national"]]
            if scope == "national"
            else release["departments" if scope == "department" else "municipalities"].values()
        )
        counted[definition["metric_version_id"]] = sum(
            len(rows(root, definition["data_path"])) for root in roots
        )
    assert counted == ROWS
    assert sum(counted.values()) == 31_562


def test_optional_gaps_and_period_specific_absences_are_preserved():
    release = payload()
    departments, municipalities = release["departments"], release["municipalities"]
    assert {
        code for code, item in departments.items() if not item.get("poverty")
    } == UNPUBLISHED_POVERTY
    assert {
        code for code, item in departments.items() if not item.get("capital_city_ipc")
    } == NO_CAPITAL_IPC
    assert sum(bool(item.get("ipc")) for item in municipalities.values()) == 24
    for item in departments.values():
        first = min(item["gdp"], key=lambda row: row["period"])
        assert first["period"] == "2005" and "annual_real_growth_percent" not in first
        assert all(
            "annual_real_growth_percent" in row for row in item["gdp"] if row["period"] != "2005"
        )
        for row in item["population"]:
            components = {"urban_population", "rural_population"} & set(row)
            assert (components == set()) == (row["period"] >= "2046")
        codes = sorted({row["activity_code"] for row in item["gdp_by_activity"]})
        assert codes == ["A", "B", "C", "D+E", "F", "G+H+I", "J", "K", "L", "M+N", "O+P+Q", "R+S+T"]
    composition = {
        "primary_activity_cop_billions",
        "secondary_activity_cop_billions",
        "tertiary_activity_cop_billions",
        "department_value_added_share_percent",
    }
    for item in municipalities.values():
        for row in item["value_added"]:
            assert composition & set(row) == (composition if row["period"] == "2024" else set())
    pulse = release["national"]["sipsa_market_pulse"]
    assert len(pulse["signals"]) == 12
    assert {(row["previous_period"], row["latest_period"]) for row in pulse["signals"]} == {
        ("2025-11", "2025-12")
    }
    assert {key for key in pulse if key != "signals"} == {
        "comparable_product_count",
        "latest_observation_count",
        "latest_period",
        "method",
        "unit_caveat",
    }
    assert pulse["comparable_product_count"] == 254


def test_real_descriptors_cover_department_and_municipality_without_substitution(tmp_path):
    service = geometry(tmp_path)
    contracts = index().profile_contracts()
    department = service.profile_catalog("geo-divipola-11", None, contracts, read_context())
    assert len(department.groups) == 11
    assert sum(len(group.observations) for group in department.groups) == 874
    assert (
        sum(
            len(group.observations)
            for group in department.groups
            if group.serving_scope == "national"
        )
        == 447
    )
    sipsa = department.group("profile-dane-national-sipsa-pulse-v2")
    assert len(sipsa.dimensions) == 12 and sipsa.periods == ["2025-12"]
    assert (
        department.group("profile-dane-national-sipsa-pulse-v2").statistical_scope
        == "matched_markets_not_national_estimate"
    )
    assert (
        department.group("profile-dane-department-capital-ipc-v1").statistical_scope
        == "municipality"
    )
    city = service.profile_catalog("geo-divipola-11001", None, contracts, read_context())
    assert len(city.groups) == 7
    assert sum(len(group.observations) for group in city.groups) == 576
    envigado = service.profile_catalog("geo-divipola-05266", None, contracts, read_context())
    assert envigado.group("profile-dane-municipality-ipc-v1").observations == []
    # The ordinary observation-period cutoff; no later period is offered or captured.
    cut = service.profile_catalog("geo-divipola-05", date(2024, 12, 31), contracts, read_context())
    assert cut.group("profile-dane-department-gdp-v2").periods[-1] == "2024"
    assert cut.group("profile-dane-national-geih-comparator-v2").periods[-1] == "2024-12"
    assert cut.group("profile-dane-national-sipsa-pulse-v2").observations == []
    assert cut.group("profile-dane-department-cenu-v2").periods == ["2024"]
    assert (
        cut.sha256
        != service.profile_catalog("geo-divipola-05", None, contracts, read_context()).sha256
    )
    with pytest.raises(ContractViolation):
        service.profile_catalog("geo-divipola-05001001", None, contracts, read_context())


def test_committed_brief_fixture_is_the_exact_real_capture(tmp_path):
    """Client and report fixtures are this capture; on drift a reviewable candidate is kept."""

    text = fixture_text(fixture_brief(tmp_path))
    if not FIXTURE.exists() or FIXTURE.read_text() != text:
        (tmp_path / FIXTURE.name).write_text(text)
        pytest.fail(f"{FIXTURE.name} differs from the real capture; candidate in {tmp_path}")


def test_replaced_linked_or_unreviewed_artifact_refuses_every_capture(tmp_path):
    contracts = index().profile_contracts()
    artifact = copied_artifact(tmp_path / "data")
    service = geometry(tmp_path, artifact)
    assert service.profile_proof(contracts)["artifact_sha256"] == PROFILE_ARTIFACT_SHA256
    # Equal JSON with different compressed bytes is a different, unreviewed artifact.
    artifact.write_bytes(gzip.compress(gzip.decompress(ARTIFACT.read_bytes()), compresslevel=1))
    with pytest.raises(DependencyUnavailable) as replaced:
        service.profile_catalog("geo-divipola-05", None, contracts, read_context())
    assert replaced.value.to_error_detail().code == "PROFILE_BRIEF_SOURCE_UNAVAILABLE"
    with pytest.raises(DependencyUnavailable):
        geometry(tmp_path / "recompressed", artifact).profile_proof(contracts)
    linked = copied_artifact(tmp_path / "linked")
    service = geometry(tmp_path / "link-service", linked)
    original = tmp_path / "original.json.gz"
    linked.rename(original)
    os.symlink(original, linked)
    with pytest.raises(DependencyUnavailable):
        service.profile_catalog("geo-divipola-05", None, contracts, read_context())
    changed = [dict(item) for item in contracts]
    changed[0] = {**changed[0], "warnings": [*changed[0]["warnings"], "Unreviewed note"]}
    with pytest.raises(DependencyUnavailable):
        geometry(tmp_path / "meaning").profile_catalog(
            "geo-divipola-05", None, changed, read_context()
        )
    with pytest.raises(DependencyUnavailable):
        geometry(tmp_path / "partial").profile_catalog(
            "geo-divipola-05", None, contracts[:-1], read_context()
        )
