from __future__ import annotations

import unittest

from pilot.audit_socrata import classify_scalar, merge_retry_result, profile_rows, score_profile


class ScalarClassificationTests(unittest.TestCase):
    def test_codes_are_not_numbers(self) -> None:
        self.assertEqual(classify_scalar("05001"), "digit_code")

    def test_pii_and_temporal_signals(self) -> None:
        self.assertEqual(classify_scalar("person@example.org"), "email")
        self.assertEqual(classify_scalar("2025-01-02"), "date")
        self.assertEqual(classify_scalar("2024"), "year")


class ValueProfileTests(unittest.TestCase):
    def test_value_evidence_finds_geo_time_and_measure_without_field_names(self) -> None:
        rows = [
            {"x": "05001", "y": "2023", "z": str(number)}
            for number in range(10, 20)
        ]
        references = {
            "municipality_code": {"05001"},
            "department_code": set(),
            "population_center_code": set(),
            "department_name": set(),
            "municipality_name": set(),
            "population_center_name": set(),
        }
        profile = profile_rows(rows, references)
        self.assertIn("territorial_metric_analysis", profile["capabilities"])
        self.assertIn("time_series_analysis", profile["capabilities"])

    def test_score_never_auto_approves(self) -> None:
        profile = {
            "sample_row_count": 100,
            "observed_field_count": 5,
            "capability_evidence_counts": {"numeric_measure": 2, "temporal_dimension": 1},
            "pii_risk_counts": {},
        }
        result = score_profile(10000, 100, profile, True)
        self.assertFalse(result["auto_approve"])

    def test_retry_cannot_erase_prior_successful_sample(self) -> None:
        profile = {
            "sample_row_count": 100,
            "observed_field_count": 3,
            "capability_evidence_counts": {},
            "pii_risk_counts": {},
        }
        previous = {
            "status": "partial",
            "retrieved_at": "old",
            "row_count": None,
            "sample_response_sha256": "a" * 64,
            "request_policy": {"sample_size": 100},
            "count_request": {"ok": False, "attempts": [{"attempt": 1}]},
            "sample_request": {"ok": True, "attempts": [{"attempt": 1}], "response_sha256": "a" * 64},
            "value_profile": profile,
        }
        retry = {
            "status": "error",
            "retrieved_at": "new",
            "row_count": None,
            "sample_response_sha256": None,
            "count_request": {"ok": False, "attempts": [{"attempt": 1}]},
            "sample_request": {"ok": False, "attempts": [{"attempt": 1}]},
            "value_profile": {},
        }
        merged = merge_retry_result(previous, retry)
        self.assertEqual(merged["status"], "partial")
        self.assertEqual(merged["sample_response_sha256"], "a" * 64)
        self.assertEqual(merged["value_profile"]["sample_row_count"], 100)


if __name__ == "__main__":
    unittest.main()
