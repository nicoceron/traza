import pytest

from cpdi_contracts import ContractViolation
from cpdi_metrics import align_decision_context


def profile():
    return {
        "geography": {
            "code": "05",
            "scheme": "DIVIPOLA",
            "level": "department",
            "geography_version_id": "v1",
        },
        "metrics": [
            {
                "metric_version_id": "profile-dane-department-gdp-v2",
                "result_hash": {"algorithm": "sha256", "hex_digest": "a" * 64},
                "query_execution_id": "synthetic-full-series",
                "rows": [
                    {"period": "2023", "value": 1},
                    {"period": "2024", "value": 2},
                    {"period": "2025", "value": 3},
                ],
            }
        ],
    }


def test_aligns_exact_year_code_and_rejects_wrong_geographic_level():
    p = profile()
    r = align_decision_context(p, "05", 2024)
    assert len(r["metrics"][0]["rows"]) == 2
    assert len(p["metrics"][0]["rows"]) == 3
    with pytest.raises(ContractViolation):
        align_decision_context(p, "08", 2024)
    p["geography"]["level"] = "municipality"
    with pytest.raises(ContractViolation):
        align_decision_context(p, "05", 2024)


def test_national_context_and_duplicate_periods_are_not_local_facts():
    p = profile()
    p["metrics"].append(
        {
            "metric_version_id": "profile-dane-national-geih-comparator-v2",
            "rows": [{"period": "2024", "value": 100}],
        }
    )
    assert len(align_decision_context(p, "05", 2024)["metrics"]) == 1
    p["metrics"][0]["rows"].append({"period": "2024", "value": 300})
    with pytest.raises(ContractViolation):
        align_decision_context(p, "05", 2024)


def test_partial_context_lists_missing_periods_without_inventing_zero():
    p = profile()
    p["metrics"][0]["rows"] = [{"period": "2024", "value": 2}]
    result = align_decision_context(p, "05", 2024)
    assert result["status"] == "partial_context"
    assert result["missing_periods"]["profile-dane-department-gdp-v2"] == [2023]
    assert result["missing_periods"]["profile-dane-department-population-v2"] == [2023, 2024]
    assert result["metrics"][0]["rows"] == [{"period": "2024", "value": 2}]


def test_filtered_context_gets_its_own_hash_and_preserves_source_provenance():
    p = profile()
    result = align_decision_context(p, "05", 2024)
    projected = result["metrics"][0]
    assert projected["source_result_hash"] == p["metrics"][0]["result_hash"]
    assert projected["result_hash"] != projected["source_result_hash"]
    assert projected["source_query_execution_id"] == "synthetic-full-series"
    assert projected["query_execution_id"].startswith("decision-context-")
    assert projected == align_decision_context(p, "05", 2024)["metrics"][0]
    assert len(p["metrics"][0]["rows"]) == 3
