from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

import pytest
from ops.runtime.promote_dane_profile import promote

from cpdi_api import ActivationConfig
from cpdi_contracts import ContractViolation

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz"
EVIDENCE = ROOT / "releases/native_stack_r1/data/dane-market-profile-evidence.json"
GEOGRAPHY = ROOT / "releases/native_stack_r1/data/geography/divipola-observed-2024-12-30.json"


def manifest(tmp_path: Path, release_id: str = "sha-test") -> Path:
    path = tmp_path / "activation.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "release_id": release_id,
                "domains": {
                    "analytical_query": {"status": "disabled"},
                    "metric_execution": {"status": "disabled"},
                    "document_search": {"status": "disabled"},
                    "geography_profiles": {"status": "disabled"},
                    "report_drafts": {"status": "disabled"},
                    "agent": {"status": "disabled"},
                },
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return path


def test_promotion_adds_only_hash_bound_geography_domain(tmp_path: Path) -> None:
    source = manifest(tmp_path)
    output = tmp_path / "activation-with-dane.json"
    result = promote(
        existing_manifest=source,
        evidence_path=EVIDENCE,
        profile_path=PROFILE,
        geography_reference=GEOGRAPHY,
        output=output,
        release_id="sha-test",
    )

    config = ActivationConfig.from_path(output)
    assert config.domains["geography_profiles"].promoted
    assert not config.domains["analytical_query"].promoted
    assert result["provider_artifact_sha256"] == hashlib.sha256(PROFILE.read_bytes()).hexdigest()
    assert result["manifest_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()


def test_promotion_rejects_profile_bytes_that_do_not_match_evidence(tmp_path: Path) -> None:
    source = manifest(tmp_path)
    tampered = tmp_path / "profile.json"
    payload = json.loads(gzip.decompress(PROFILE.read_bytes()).decode("utf-8"))
    payload["departments"]["05"]["gdp"][-1]["annual_real_growth_percent"] = 999
    tampered.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ContractViolation) as error:
        promote(
            existing_manifest=source,
            evidence_path=EVIDENCE,
            profile_path=tampered,
            geography_reference=GEOGRAPHY,
            output=tmp_path / "out.json",
            release_id="sha-test",
        )
    assert error.value.to_error_detail().code == "DANE_PROMOTION_EVIDENCE_MISMATCH"


def test_promotion_rejects_release_mismatch(tmp_path: Path) -> None:
    with pytest.raises(ContractViolation) as error:
        promote(
            existing_manifest=manifest(tmp_path, "sha-old"),
            evidence_path=EVIDENCE,
            profile_path=PROFILE,
            geography_reference=GEOGRAPHY,
            output=tmp_path / "out.json",
            release_id="sha-new",
        )
    assert error.value.to_error_detail().code == "DANE_PROMOTION_RELEASE_MISMATCH"
