from __future__ import annotations

import gzip
import json
import tempfile
import unittest
from pathlib import Path

from pilot.build_ontology import build_rows


class OntologyPromotionTests(unittest.TestCase):
    def test_candidates_are_review_only(self) -> None:
        audit = {
            "audit_version": 1,
            "dataset_id": "abcd-1234",
            "status": "ok",
            "retrieved_at": "2026-08-26T00:00:00Z",
            "row_count": 1000,
            "sample_response_sha256": "a" * 64,
            "request_policy": {"sample_size": 100},
            "source_claims": {"metadata_topics": [{"topic": "health"}]},
            "value_profile": {
                "sample_row_count": 100,
                "pii_risk_counts": {},
                "capabilities": ["time_series_analysis"],
                "capability_evidence_counts": {"temporal_dimension": 1, "numeric_measure": 2},
            },
            "utility_assessment": {"score": 70, "tier": "promote_for_materialization_review"},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audit_path = root / "audit.jsonl.gz"
            reference_dir = root / "reference"
            reference_dir.mkdir()
            with gzip.open(audit_path, "wt", encoding="utf-8") as handle:
                handle.write(json.dumps(audit) + "\n")
            rows = build_rows(audit_path, reference_dir)
        candidates = [row for row in rows["objects"] if row[1] == "MetricSeriesCandidate"]
        self.assertEqual(len(candidates), 1)
        self.assertFalse(candidates[0][6])
        topic_assertion = next(row for row in rows["assertions"] if row[2] == "topic_claim")
        self.assertEqual(topic_assertion[4], "source_claim")
        self.assertFalse(topic_assertion[6])


if __name__ == "__main__":
    unittest.main()
