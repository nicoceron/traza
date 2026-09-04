from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path

import pytest

from cpdi_contracts import ContractViolation, GeographyUnit
from cpdi_geography import DaneMarketProfileProvider

ROOT = Path(__file__).resolve().parents[3]
PROFILE = ROOT / "releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz"


def profile_payload() -> dict[str, object]:
    return json.loads(gzip.decompress(PROFILE.read_bytes()).decode("utf-8"))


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

    assert provider.provider_version == "dane-decision-backbone-2026-09-04-v2"
    assert len(provider.source_revision_ids) == 10
    assert set(results) == {
        "profile-dane-department-gdp-v2",
        "profile-dane-department-gdp-activity-v1",
        "profile-dane-department-population-v2",
        "profile-dane-department-cenu-v2",
        "profile-dane-department-poverty-v1",
        "profile-dane-department-capital-ipc-v1",
        "profile-dane-national-geih-comparator-v2",
        "profile-dane-national-ipc-series-v1",
        "profile-dane-national-ipc-snapshot-v1",
        "profile-dane-national-ipc-divisions-v1",
        "profile-dane-national-sipsa-pulse-v2",
    }
    assert results["profile-dane-department-gdp-v2"].rows[-1] == {
        "annual_real_growth_percent": 3.034,
        "chained_volume_cop_billions": 153878.807,
        "current_price_cop_billions": 277082.335,
        "current_price_per_capita_cop": 39992416.0,
        "period": "2025",
    }
    assert len(results["profile-dane-department-gdp-activity-v1"].rows) == 252
    assert results["profile-dane-department-population-v2"].rows[8]["total_population"] == 6963990
    assert results["profile-dane-department-cenu-v2"].rows[0]["business_unit_count"] == 250406
    assert (
        results["profile-dane-department-poverty-v1"].rows[-1]["monetary_poverty_percent"] == 19.2
    )
    assert (
        results["profile-dane-national-ipc-snapshot-v1"].rows[0]["annual_variation_percent"] == 6.03
    )
    assert (
        results["profile-dane-national-geih-comparator-v2"].rows[-1]["unemployment_rate_percent"]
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

    assert results["profile-dane-department-gdp-v2"].rows[-1]["period"] == "2024"
    assert results["profile-dane-department-population-v2"].rows[-1]["period"] == "2024"
    assert results["profile-dane-national-geih-comparator-v2"].rows[-1]["period"] == "2024-12"
    assert "profile-dane-national-sipsa-pulse-v2" not in results


def test_profile_as_of_excludes_later_cenu_product() -> None:
    provider = DaneMarketProfileProvider(PROFILE)
    results = {
        str(item.metric_version_id): item for item in provider(department(), date(2023, 12, 31))
    }

    assert "profile-dane-department-cenu-v2" not in results


def test_profile_serves_municipal_value_added_and_city_ipc() -> None:
    provider = DaneMarketProfileProvider(PROFILE)
    municipality = department().model_copy(
        update={"geography_id": "geo-divipola-05001", "code": "05001", "level": "municipality"}
    )
    results = {str(item.metric_version_id): item for item in provider(municipality, None)}
    assert len(results["profile-dane-municipality-value-added-v1"].rows) == 14
    assert results["profile-dane-municipality-value-added-v1"].rows[-1]["period"] == "2024"
    assert results["profile-dane-municipality-ipc-v1"].rows[-1]["period"] == "2026-07"


def test_profile_rejects_tampered_source_evidence(tmp_path: Path) -> None:
    payload = profile_payload()
    del payload["sources"]["labor_geih"]["body_sha256"]  # type: ignore[index]
    target = tmp_path / "profile.json"
    target.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ContractViolation) as error:
        DaneMarketProfileProvider(target)
    assert error.value.to_error_detail().code == "DANE_PROFILE_SOURCE_EVIDENCE_INVALID"


def test_profile_v2_serves_definition_driven_metrics_and_partial_coverage(tmp_path: Path) -> None:
    payload = profile_payload()
    payload["schema_version"] = "2.0"
    payload["provider_version"] = "dane-decision-backbone-test-v2"
    payload["sources"]["departmental_poverty"] = {
        **payload["sources"]["departmental_gdp"],
        "source_revision_id": "revision-departmental-poverty-test",
        "title": "Pobreza monetaria departamental",
        "url": "https://www.dane.gov.co/files/operations/poverty-test.xlsx",
    }
    payload["departments"]["05"]["poverty"] = [{"period": "2024", "monetary_poverty_percent": 24.1}]
    payload["municipalities"] = {
        "05001": {
            "name": "MEDELLÍN",
            "department_code": "05",
            "value_added": [{"period": "2024", "current_price_cop_billions": 98765.4}],
        }
    }
    payload["metric_definitions"] = [
        {
            "metric_version_id": "profile-dane-department-gdp-v2",
            "scope": "department",
            "data_path": ["gdp"],
            "required_coverage": True,
            "source_keys": ["departmental_gdp"],
            "warnings": ["Preliminary values are preserved."],
            "columns": [
                {
                    "name": "period",
                    "logical_type": "year",
                    "description": "Reference year.",
                },
                {
                    "name": "annual_real_growth_percent",
                    "logical_type": "decimal",
                    "description": "Real annual growth.",
                    "nullable": True,
                },
            ],
        },
        {
            "metric_version_id": "profile-dane-department-poverty-v1",
            "scope": "department",
            "data_path": ["poverty"],
            "required_coverage": False,
            "source_keys": ["departmental_poverty"],
            "warnings": ["Coverage follows the official publication."],
            "columns": [
                {
                    "name": "period",
                    "logical_type": "year",
                    "description": "Reference year.",
                },
                {
                    "name": "monetary_poverty_percent",
                    "logical_type": "decimal",
                    "description": "Monetary poverty incidence.",
                },
            ],
        },
        {
            "metric_version_id": "profile-dane-municipality-value-added-v1",
            "scope": "municipality",
            "data_path": ["value_added"],
            "required_coverage": True,
            "source_keys": ["departmental_gdp"],
            "warnings": ["Municipal value added is not departmental GDP."],
            "columns": [
                {
                    "name": "period",
                    "logical_type": "year",
                    "description": "Reference year.",
                },
                {
                    "name": "current_price_cop_billions",
                    "logical_type": "decimal",
                    "description": "Municipal value added.",
                },
            ],
        },
    ]
    target = tmp_path / "profile-v2.json"
    target.write_text(json.dumps(payload), encoding="utf-8")

    provider = DaneMarketProfileProvider(target)
    results = {str(item.metric_version_id): item for item in provider(department(), None)}

    assert set(results) == {
        "profile-dane-department-gdp-v2",
        "profile-dane-department-poverty-v1",
    }
    assert results["profile-dane-department-poverty-v1"].rows == [
        {"period": "2024", "monetary_poverty_percent": 24.1}
    ]
    assert len(provider.source_revision_ids) == 10

    municipality = department().model_copy(
        update={
            "geography_id": "geo-divipola-05001",
            "code": "05001",
            "name": "MEDELLÍN",
            "level": "municipality",
        }
    )
    municipal_results = {str(item.metric_version_id): item for item in provider(municipality, None)}
    assert set(municipal_results) == {"profile-dane-municipality-value-added-v1"}
    assert (
        municipal_results["profile-dane-municipality-value-added-v1"].rows[-1][
            "current_price_cop_billions"
        ]
        == 98765.4
    )
