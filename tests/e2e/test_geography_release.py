from __future__ import annotations

import hashlib
import json
from pathlib import Path

from cpdi_geography import DivipolaReferenceLoader

ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / "releases" / "native_stack_r1" / "data" / "geography"


def test_real_geography_reference_matches_release_manifest() -> None:
    reference_path = RELEASE / "divipola-observed-2024-12-30.json"
    manifest = json.loads((RELEASE / "manifest.json").read_text(encoding="utf-8"))
    reference = json.loads(reference_path.read_text(encoding="utf-8"))
    bundle = DivipolaReferenceLoader().load_json(reference_path)

    assert (
        hashlib.sha256(
            json.dumps(reference, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()
        == manifest["reference_sha256"]
    )
    assert len(bundle.units) == manifest["unit_count"] == 9316
    assert manifest["level_counts"] == {
        "department": 33,
        "municipality": 1122,
        "populated_center": 8161,
    }
    assert bundle.version.source_revision_id == manifest["source_revision_id"]
    assert bundle.version.boundary_object is None
    assert manifest["automatic_geometry_claim"] is False
    assert manifest["review_issues"] == [
        {
            "code": "27099",
            "issue_type": "ACCENT_OR_ORTHOGRAPHY_VARIANT",
            "level": "municipality",
            "preferred_source_value": "BOJAYÁ",
            "related_source_value": "BOJAYA",
        }
    ]


def test_real_geography_reference_preserves_hierarchy_and_leading_zeroes() -> None:
    bundle = DivipolaReferenceLoader().load_json(RELEASE / "divipola-observed-2024-12-30.json")
    by_code = {item.code: item for item in bundle.units}

    assert by_code["05"].name == "ANTIOQUIA"
    assert by_code["05001"].parent_geography_id == by_code["05"].geography_id
    assert by_code["05001000"].parent_geography_id == by_code["05001"].geography_id
    assert all(item.code.isdigit() for item in bundle.units)
