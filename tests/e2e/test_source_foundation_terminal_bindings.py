import json
from pathlib import Path

import pytest
from releases.native_stack_r1.source_foundation_terminal_bindings import (
    bind_verified_terminal_records,
)

pytestmark = pytest.mark.retained_data("source-foundation")


def fixtures():
    root = Path(__file__).resolve().parents[2]
    evidence = json.loads(
        (
            root
            / "releases/native_stack_r1/data/source-foundation/terminal-recovery"
            / "recovery-evidence.json"
        ).read_text()
    )
    identities = [
        "www.datos.gov.co:" + key for key in ("8kpz-m6cc", "emau-zp5d", "endg-udcv", "gw2d-7n7y")
    ]
    identities += [
        "dane_siep_sdmx:dataset_id:DANE:" + name + ":1.0"
        for name in ("M_DEUE_EA_GEO", "M_DEUE_EA_TS_CIIU")
    ]
    resources = {
        key: {"current_revision_verified": False, "whole_resource_usable": False}
        for key in identities
    }
    fields = {
        ("www.datos.gov.co:gw2d-7n7y", "fch_publ_tarifa_apl"): {
            "auto_usable": False,
            "evidence_refs": [{"artifact": "original-evidence"}],
        }
    }
    return evidence, resources, fields


def test_recovery_is_bound_to_exact_resources_without_approval():
    evidence, resources, fields = fixtures()
    original = json.dumps(evidence, sort_keys=True)
    bind_verified_terminal_records(evidence, resources, fields)
    assert resources["www.datos.gov.co:gw2d-7n7y"]["row_count_observation"]["row_count"] == 93989182
    field = fields["www.datos.gov.co:gw2d-7n7y", "fch_publ_tarifa_apl"]
    assert field["live_non_null_values_observed"] == 3
    assert field["evidence_kind"] == "live_bounded_field_profile"
    assert field["evidence_refs"][0] == {"artifact": "original-evidence"}
    assert field["auto_usable"] is False
    assert all(
        not r["whole_resource_usable"] and not r["current_revision_verified"]
        for r in resources.values()
    )
    assert json.dumps(evidence, sort_keys=True) == original
    refs = len(field["evidence_refs"])
    bind_verified_terminal_records(evidence, resources, fields)
    assert len(field["evidence_refs"]) == refs


def test_foreign_identity_is_rejected():
    evidence, resources, fields = fixtures()
    del resources["www.datos.gov.co:8kpz-m6cc"]
    with pytest.raises(ValueError, match="OWNER_MISMATCH"):
        bind_verified_terminal_records(evidence, resources, fields)
