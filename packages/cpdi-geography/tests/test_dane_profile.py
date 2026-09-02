from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from cpdi_contracts import ContractViolation, GeographyUnit
from cpdi_geography import DaneMarketProfileProvider

ROOT = Path(__file__).resolve().parents[3]
PROFILE = ROOT / "releases/native_stack_r1/data/dane-market-profile-2026-09-02.json"


def department(code: str = "05") -> GeographyUnit:
    return GeographyUnit(
        geography_id=f"geo-divipola-{code}",
        scheme="DIVIPOLA",
        code=code,
        name="ANTIOQUIA",
        level="department",
        parent_geography_id=None,
        valid_from=None,
        valid_to=None,
        geography_version_id="divipola-observed-2024-12-30",
    )


def test_release_profile_serves_source_pinned_department_and_national_comparators() -> None:
    provider = DaneMarketProfileProvider(PROFILE)
    results = {str(item.metric_version_id): item for item in provider(department(), None)}

    assert provider.provider_version == "dane-market-profile-2026-09-02-v1"
    assert len(provider.source_revision_ids) == 5
    assert set(results) == {
        "profile-dane-department-gdp-v1",
        "profile-dane-department-population-v1",
        "profile-dane-department-cenu-v1",
        "profile-dane-national-geih-comparator-v1",
        "profile-dane-national-sipsa-pulse-v1",
    }
    assert results["profile-dane-department-gdp-v1"].rows[-1] == {
        "annual_real_growth_percent": 3.034,
        "chained_volume_cop_billions": 153878.807,
        "current_price_cop_billions": 277082.335,
        "current_price_per_capita_cop": 39992416.0,
        "period": "2025",
    }
    assert results["profile-dane-department-population-v1"].rows[8]["total_population"] == 6963990
    assert results["profile-dane-department-cenu-v1"].rows[0]["business_unit_count"] == 250406
    assert (
        results["profile-dane-national-geih-comparator-v1"].rows[-1]["unemployment_rate_percent"]
        == 8.105
    )
    assert all(result.evidence for result in results.values())
    assert all(
        evidence.source_revision_id in provider.source_revision_ids
        for result in results.values()
        for evidence in result.evidence
    )


def test_profile_as_of_bounds_every_time_series() -> None:
    provider = DaneMarketProfileProvider(PROFILE)
    results = {
        str(item.metric_version_id): item for item in provider(department(), date(2024, 12, 31))
    }

    assert results["profile-dane-department-gdp-v1"].rows[-1]["period"] == "2024"
    assert results["profile-dane-department-population-v1"].rows[-1]["period"] == "2024"
    assert results["profile-dane-national-geih-comparator-v1"].rows[-1]["period"] == "2024-12"
    assert "profile-dane-national-sipsa-pulse-v1" not in results


def test_profile_as_of_excludes_later_cenu_product() -> None:
    provider = DaneMarketProfileProvider(PROFILE)
    results = {
        str(item.metric_version_id): item for item in provider(department(), date(2023, 12, 31))
    }

    assert "profile-dane-department-cenu-v1" not in results


def test_profile_returns_no_metrics_for_a_municipality() -> None:
    provider = DaneMarketProfileProvider(PROFILE)
    municipality = department().model_copy(
        update={"geography_id": "geo-divipola-05001", "code": "05001", "level": "municipality"}
    )
    assert provider(municipality, None) == ()


def test_profile_rejects_a_tampered_source_set(tmp_path: Path) -> None:
    payload = json.loads(PROFILE.read_text(encoding="utf-8"))
    del payload["sources"]["labor_geih"]
    target = tmp_path / "profile.json"
    target.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ContractViolation) as error:
        DaneMarketProfileProvider(target)
    assert error.value.to_error_detail().code == "DANE_PROFILE_SOURCE_SET_INVALID"
