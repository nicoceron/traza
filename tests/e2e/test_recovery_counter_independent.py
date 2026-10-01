"""Offline independent recovery review; failed assertions are fail-closed gaps.

Run with PYTHONDONTWRITEBYTECODE=1, -p no:cacheprovider and --basetemp below
artifacts/semantic-resolution-20260908/counter-review/. Source artifacts are read only.
"""

import copy
import gzip
import json
import subprocess
from pathlib import Path

import pytest
from ops.runtime.ontology_coverage import OntologyCoverage
from ops.runtime.source_recovery_summary import validate_current_recovery
from releases.native_stack_r1.source_foundation_acceptance import digest, rows
from releases.native_stack_r1.source_foundation_recovery_current import current_recovery_summary
from releases.native_stack_r1.source_foundation_terminal_bindings import bind_terminal_recovery
from releases.native_stack_r1.verify_source_gap_profiles import verify
from test_source_foundation_recovery_current import pin_history

from cpdi_contracts import ContractViolation

pytestmark = pytest.mark.retained_data("source-foundation")

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "releases/native_stack_r1/data/source-foundation"
OWNER = ("www.datos.gov.co:gw2d-7n7y", "fch_publ_tarifa_apl")
PROFILED = "non_null_values_profiled"
PENDING = "absent_in_bounded_sample"
ZERO = "source_native_zero_non_null_count"
EXPECTED = {
    PROFILED: 3141,
    ZERO: 966,
    "source_native_empty_non_null_query": 12,
    "field_not_in_live_schema": 8,
}


@pytest.fixture(scope="module")
def retained():
    manifest = json.loads((SOURCE / "manifest.json").read_text())
    evidence = json.loads((SOURCE / "terminal-recovery/recovery-evidence.json").read_text())
    field = next(
        row
        for row in rows(SOURCE / "field-ownership.jsonl.gz")
        if (row["source_identity"], row["source_field_key"]) == OWNER
    )
    return manifest, evidence, field


def terminal_only(evidence):
    """Retain the real field result, omitting unrelated resource enrichments."""
    evidence = copy.deepcopy(evidence)
    for run in evidence["runs"]:
        run["socrata_total_counts"] = []
        run["siep"] = []
    return evidence


def write_terminal(root, evidence):
    directory = root / "terminal-recovery"
    directory.mkdir(exist_ok=True)
    path = directory / "recovery-evidence.json"
    path.write_text(json.dumps(evidence))
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "version": "independent-terminal-fixture/1",
                "raw_rows_retained": False,
                "semantic_auto_promoted": False,
                "artifacts": {path.name: {"sha256": digest(path)}},
            }
        )
    )


def project(root, evidence, *, return_manifest=False):
    """Use the builder's actual verified binding and counter integration steps."""
    write_terminal(root, evidence)
    fields = {
        OWNER: {
            "source_identity": OWNER[0],
            "source_field_key": OWNER[1],
            "auto_usable": False,
            "evidence_kind": "declaration_only",
        }
    }
    old = [{"source_identity": OWNER[0], "source_field_key": OWNER[1], "status": PENDING}]
    historical = {"target_fields": 1, "field_statuses": {PENDING: 1}}
    bind_terminal_recovery(root, {}, fields)
    current = current_recovery_summary(old, fields, historical)
    path = root / "field-ownership.jsonl.gz"
    with gzip.open(path, "wt") as stream:
        stream.write(json.dumps(fields[OWNER]) + "\n")
    manifest = {
        "counts": {"missing_field_recovery": historical, "current_field_recovery": current},
        "artifacts": {path.name: {"sha256": digest(path)}},
    }
    pin_history(root, old, evidence, manifest)
    write_terminal(root, evidence)
    manifest["enrichment_manifest_sha256"] = {
        "terminal-recovery": digest(root / "terminal-recovery/manifest.json"),
    }
    validate_current_recovery(root, manifest)
    return manifest if return_manifest else current


def test_actual_historical_reconciliation_and_runtime(retained, tmp_path):
    manifest, _, _ = retained
    paths = [
        SOURCE / "manifest.json",
        SOURCE / "field-ownership.jsonl.gz",
        SOURCE / "terminal-recovery/recovery-evidence.json",
    ]
    before = {str(path): digest(path) for path in paths}
    verified = verify(SOURCE, tmp_path / "historical-verification")
    historical = verified["counts"]
    assert historical["field_statuses"] == {**EXPECTED, PROFILED: 3140, PENDING: 1}
    assert historical == manifest["counts"]["missing_field_recovery"]
    fields = {
        (row["source_identity"], row["source_field_key"]): row
        for row in rows(SOURCE / "field-ownership.jsonl.gz")
    }
    current = current_recovery_summary(
        list(rows(tmp_path / "historical-verification/target-field-dispositions.jsonl.gz")),
        fields,
        historical,
    )
    assert current == manifest["counts"]["current_field_recovery"]
    assert current["field_statuses"] == EXPECTED
    assert current["corrected_fields"] == 1
    assert current["target_fields"] == 4127
    validate_current_recovery(SOURCE, manifest)
    served = OntologyCoverage._foundation_summary(SOURCE)
    assert served["current_field_recovery"] == current
    assert served["first_layer_complete"] is False
    assert {str(path): digest(path) for path in paths} == before


def test_real_terminal_binding_and_duplicate_runs_count_once(retained, tmp_path):
    evidence = terminal_only(retained[1])
    evidence["runs"].append(copy.deepcopy(evidence["runs"][-1]))
    current = project(tmp_path, evidence)
    assert current["field_statuses"] == {PROFILED: 1}
    assert current["corrected_fields"] == 1


def test_real_presence_only_flags_cannot_count_values(retained, tmp_path):
    evidence = terminal_only(retained[1])
    evidence["runs"] = evidence["runs"][:2]
    # The retained native-count run itself says non_null_values_observed=true;
    # its count-specific recovery_status must still prevent value promotion.
    assert evidence["runs"][-1]["socrata_field"]["non_null_values_observed"] is True
    assert project(tmp_path, evidence)["field_statuses"] == {PENDING: 1}


@pytest.mark.parametrize(
    "mutation",
    [
        "foreign_query",
        "foreign_url",
        "presence_relabelled_as_profile",
        "impossible_row_count",
    ],
)
def test_builder_and_runtime_reject_semantically_forged_receipts(retained, tmp_path, mutation):
    evidence = terminal_only(retained[1])
    for run in evidence["runs"]:
        result = run.get("socrata_field") or {}
        if result.get("recovery_status") != "exact_field_observed":
            continue
        for receipt in result["observations"]:
            if receipt.get("parser_status") != "success":
                continue
            if mutation == "foreign_query":
                receipt["query"] = [["$query", "SELECT `foreign_field` LIMIT 3"]]
            elif mutation == "foreign_url":
                receipt["request_url"] = "https://www.datos.gov.co/resource/abcd-1234.json"
                receipt["final_url"] = receipt["request_url"]
            elif mutation == "presence_relabelled_as_profile":
                count_receipt = evidence["runs"][1]["socrata_field"]["observations"][-1]
                receipt.clear()
                receipt.update(copy.deepcopy(count_receipt))
                receipt["parsed"].update(
                    {
                        "field_non_null_count": 3,
                        "observed_type_counts": {"string": 3},
                        "response_row_count": 3,
                    }
                )
            else:
                receipt["parsed"]["response_row_count"] = 0
    with pytest.raises(ValueError):
        project(tmp_path, evidence)


def test_projection_rejects_binding_value_owned_by_foreign_field(retained):
    field = copy.deepcopy(retained[2])
    field["source_field_key"] = "foreign_field"
    old = [{"source_identity": OWNER[0], "source_field_key": OWNER[1], "status": PENDING}]
    with pytest.raises(ValueError):
        current_recovery_summary(
            old, {OWNER: field}, {"target_fields": 1, "field_statuses": {PENDING: 1}}
        )


@pytest.mark.parametrize("mutation", ["duplicate", "unknown_owner", "tampered_hash"])
def test_runtime_rejects_simple_projection_tampering(retained, mutation):
    manifest = copy.deepcopy(retained[0])
    current = manifest["counts"]["current_field_recovery"]
    if mutation == "duplicate":
        current["corrections"].append(copy.deepcopy(current["corrections"][0]))
        current["corrected_fields"] = 2
    elif mutation == "unknown_owner":
        current["corrections"][0]["source_field_key"] = "foreign_field"
    else:
        current["corrections"][0]["record_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        validate_current_recovery(SOURCE, manifest)


@pytest.mark.parametrize("mutation", ["field_bytes", "terminal_bytes"])
def test_runtime_rejects_artifact_bytes_changed_after_hashing(retained, tmp_path, mutation):
    evidence = terminal_only(retained[1])
    manifest = project(tmp_path, evidence, return_manifest=True)
    if mutation == "field_bytes":
        (tmp_path / "field-ownership.jsonl.gz").write_bytes(b"tampered")
    else:
        (tmp_path / "terminal-recovery/recovery-evidence.json").write_text("{}")
    with pytest.raises(ValueError, match=r"CURRENT_RECOVERY_(FIELD|TERMINAL)_HASH_INVALID"):
        validate_current_recovery(tmp_path, manifest)


@pytest.mark.parametrize("mutation", ["inflate_history", "erase_corrections"])
def test_full_runtime_rejects_forged_historical_counts(retained, monkeypatch, mutation):
    manifest = copy.deepcopy(retained[0])
    current = manifest["counts"]["current_field_recovery"]
    historical = manifest["counts"]["missing_field_recovery"]
    if mutation == "inflate_history":
        historical["field_statuses"][PROFILED] += 1
        historical["field_statuses"][ZERO] -= 1
        current["historical_field_statuses"] = copy.deepcopy(historical["field_statuses"])
        current["field_statuses"][PROFILED] += 1
        current["field_statuses"][ZERO] -= 1
        assert current["field_statuses"][PROFILED] == 3142
    else:
        historical["field_statuses"] = {PROFILED: 4127}
        current.update(
            field_statuses={PROFILED: 4127},
            historical_field_statuses={PROFILED: 4127},
            corrections=[],
            corrected_fields=0,
        )
    read = Path.read_text

    def changed_manifest(path, *args, **kwargs):
        if path == SOURCE / "manifest.json":
            return json.dumps(manifest)
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", changed_manifest)
    with pytest.raises(ContractViolation):
        OntologyCoverage._foundation_summary(SOURCE)


def test_full_runtime_rejects_stale_historical_rollback(retained, monkeypatch):
    manifest = copy.deepcopy(retained[0])
    current = manifest["counts"]["current_field_recovery"]
    current.update(
        field_statuses=copy.deepcopy(current["historical_field_statuses"]),
        corrections=[],
        corrected_fields=0,
    )
    read = Path.read_text

    def changed_manifest(path, *args, **kwargs):
        return (
            json.dumps(manifest)
            if path == SOURCE / "manifest.json"
            else read(path, *args, **kwargs)
        )

    monkeypatch.setattr(Path, "read_text", changed_manifest)
    with pytest.raises(ContractViolation):
        OntologyCoverage._foundation_summary(SOURCE)


@pytest.mark.parametrize("mutation", ["duplicate", "historical_mismatch", "target_mismatch"])
def test_web_schema_rejects_inconsistent_recovery(retained, mutation):
    counts = retained[0]["counts"]
    payload = {"available": True, "accounting_validation": "pass", **copy.deepcopy(counts)}
    current = payload["current_field_recovery"]
    if mutation == "duplicate":
        current["corrections"].append(copy.deepcopy(current["corrections"][0]))
        current["corrected_fields"] = 2
    elif mutation == "historical_mismatch":
        payload["missing_field_recovery"]["field_statuses"][PROFILED] += 1
        payload["missing_field_recovery"]["field_statuses"][ZERO] -= 1
    else:
        payload["missing_field_recovery"]["field_statuses"][ZERO] += 1
        payload["missing_field_recovery"]["target_fields"] += 1
    # TypeScript's installed transpileModule API executes the real schema in memory.
    # No build, package installation, generated modules, or network access.
    script = r"""
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const ts = require('typescript');
const filename = path.resolve('src/source-foundation.ts');
const compiled = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}
}).outputText;
const loaded = new Module(filename);
loaded.filename = filename;
loaded.paths = Module._nodeModulePaths(path.dirname(filename));
loaded._compile(compiled, filename);
const result = loaded.exports.foundationSchema.safeParse(JSON.parse(fs.readFileSync(0, 'utf8')));
process.stdout.write(JSON.stringify({accepted: result.success}));
"""
    result = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT / "apps/web",
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=True,
    )
    assert json.loads(result.stdout)["accepted"] is False
