import copy
import gzip
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from ops.runtime.source_recovery_summary import validate_current_recovery
from releases.native_stack_r1.source_foundation_recovery_current import current_recovery_summary
from releases.native_stack_r1.source_foundation_terminal_recovery import (
    _request,
    _socrata_field_profile,
)

from cpdi_contracts import canonical_json_hash, fetch_request_fingerprint


def inputs():
    request = _request(
        source_system_id="socrata-www-datos-gov-co",
        asset_id="terminal-recovery:socrata-field:abcd-1234:date:query_non_null_rows",
        url="https://www.datos.gov.co/resource/abcd-1234.json",
        query=[("$query", "SELECT :id, `date` WHERE `date` IS NOT NULL ORDER BY :id ASC LIMIT 3")],
        headers={"Accept": "application/json"},
        host_policy_id="socrata-www-datos-gov-co-terminal-recovery-v1",
        expected_content_types=["application/json"],
        alternative_id="query_non_null_rows",
    )
    receipt = {
        "parser_status": "success",
        "status_code": 200,
        "observed_at": "2026-09-08T04:18:33+00:00",
        "parsed": _socrata_field_profile(b'[{"date":"a"},{"date":"b"},{"date":"c"}]', "date"),
        "method": "GET",
        "request_url": str(request.url),
        "final_url": str(request.url),
        "query": [list(pair) for pair in request.query],
        "request_sha256": fetch_request_fingerprint(request).hex_digest,
        "alternative_id": "query_non_null_rows",
        "target_key": "socrata-field:abcd-1234:date",
        "response_body_sha256": "a" * 64,
        "response_hashes": {"body_sha256": "a" * 64},
        "response_bytes": 40,
    }
    digest = canonical_json_hash(receipt)
    owner = ("www.datos.gov.co:abcd-1234", "date")
    field = {
        "source_identity": owner[0],
        "source_field_key": owner[1],
        "live_non_null_values_observed": 3,
        "evidence_kind": "live_bounded_field_profile",
        "live_observed_type_counts": {"string": 3},
        "live_sample_occurrences": 3,
        "auto_usable": False,
        "terminal_profile_observed_at": receipt["observed_at"],
        "binding_evidence_sha256": digest,
        "evidence_refs": [
            {
                "artifact": "terminal-recovery/recovery-evidence.json",
                "source_identity": owner[0],
                "record_sha256": digest,
            }
        ],
    }
    old = [
        {
            "source_identity": owner[0],
            "source_field_key": owner[1],
            "status": "absent_in_bounded_sample",
        }
    ]
    counts = {"target_fields": 1, "field_statuses": {"absent_in_bounded_sample": 1}}
    return old, {owner: field}, counts, receipt


def test_exact_value_profile_updates_current_count_without_rewriting_history():
    old, fields, counts, _ = inputs()
    before = copy.deepcopy((old, fields, counts))
    actual = current_recovery_summary(old, fields, counts)
    assert actual["field_statuses"] == {"non_null_values_profiled": 1}
    assert actual["historical_field_statuses"] == {"absent_in_bounded_sample": 1}
    assert actual["corrected_fields"] == 1 and not actual["semantic_auto_promoted"]
    assert (old, fields, counts) == before


def test_presence_only_never_changes_current_profile_count():
    old, fields, counts, _ = inputs()
    field = next(iter(fields.values()))
    field.pop("terminal_profile_observed_at")
    field["evidence_kind"] = "live_bounded_presence_only"
    field["live_non_null_values_observed"] = 0
    actual = current_recovery_summary(old, fields, counts)
    assert actual["field_statuses"] == counts["field_statuses"] and not actual["corrections"]


@pytest.mark.parametrize(
    "mutation", ["duplicate", "missing_owner", "count", "types", "ref", "historical"]
)
def test_invalid_owner_or_evidence_rejected(mutation):
    old, fields, counts, _ = inputs()
    field = next(iter(fields.values()))
    if mutation == "duplicate":
        old.append(old[0])
    if mutation == "missing_owner":
        fields.clear()
    if mutation == "count":
        field["live_non_null_values_observed"] = True
    if mutation == "types":
        field["live_observed_type_counts"] = {"string": 2}
    if mutation == "ref":
        field["evidence_refs"] = []
    if mutation == "historical":
        counts["target_fields"] = 2
    with pytest.raises(ValueError, match="CURRENT_RECOVERY"):
        current_recovery_summary(old, fields, counts)


def pin_history(root, old, evidence, manifest):
    """Supply the same independent-ledger pin chain as the retained release."""
    old = copy.deepcopy(old)
    for row in old:
        row.setdefault("original_field_record_sha256", canonical_json_hash(row))
    history = root / "gap-verification"
    history.mkdir(exist_ok=True)
    path = history / "target-field-dispositions.jsonl.gz"
    with gzip.open(path, "wt") as stream:
        for row in old:
            stream.write(json.dumps(row) + "\n")
    file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    parents = {}
    for row in old:
        parents.setdefault(row["source_identity"], []).append(
            {
                "source_field_key": row["source_field_key"],
                "field_record_sha256": row["original_field_record_sha256"],
            }
        )
    assignment_dir = root / "gap-profiles"
    assignment_dir.mkdir(exist_ok=True)
    assignment = assignment_dir / "assignment.json"
    assignment.write_text(json.dumps({"parents": parents, "target_field_count": len(old)}))
    assignment_hash = hashlib.sha256(assignment.read_bytes()).hexdigest()
    (history / "manifest.json").write_text(
        json.dumps(
            {
                "version": "source-foundation-gap-verification/1",
                "status": "pass",
                "raw_rows_retained": False,
                "semantic_auto_promoted": False,
                "component_manifest_sha256": {},
                "assignment_file_sha256": assignment_hash,
                "artifacts": {path.name: {"sha256": file_hash, "records": len(old)}},
            }
        )
    )
    evidence.setdefault("assignment", {})["source_artifacts"] = [
        {
            "path": (
                "releases/native_stack_r1/data/source-foundation/gap-verification/"
                "target-field-dispositions.jsonl.gz"
            ),
            "sha256": file_hash,
        }
    ]
    manifest["component_manifest_sha256"] = {}
    manifest["recovery_input_sha256"] = {"gap-profiles/assignment.json": assignment_hash}


def fixture(root):
    old, fields, counts, receipt = inputs()
    current = current_recovery_summary(old, fields, counts)
    path = root / "field-ownership.jsonl.gz"
    with gzip.open(path, "wt") as stream:
        for field in fields.values():
            stream.write(json.dumps(field) + "\n")
    directory = root / "terminal-recovery"
    directory.mkdir()
    evidence = {
        "assignment": {
            "socrata_field_target": {
                "source_identity": old[0]["source_identity"],
                "source_field_key": "date",
                "dataset_id": "abcd-1234",
            }
        },
        "runs": [
            {
                "socrata_field": {
                    "source_identity": old[0]["source_identity"],
                    "dataset_id": "abcd-1234",
                    "source_field_key": "date",
                    "exact_recovered": True,
                    "non_null_values_observed": True,
                    "recovery_status": "exact_field_observed",
                    "observations": [receipt],
                }
            }
        ],
    }
    manifest = {
        "counts": {"missing_field_recovery": counts, "current_field_recovery": current},
        "artifacts": {path.name: {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}},
    }
    pin_history(root, old, evidence, manifest)
    evidence_path = directory / "recovery-evidence.json"
    evidence_path.write_text(json.dumps(evidence))
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "artifacts": {
                    evidence_path.name: {
                        "sha256": hashlib.sha256(evidence_path.read_bytes()).hexdigest()
                    }
                }
            }
        )
    )
    manifest["enrichment_manifest_sha256"] = {
        "terminal-recovery": hashlib.sha256((directory / "manifest.json").read_bytes()).hexdigest(),
    }
    return manifest


def test_api_reconciles_counters_to_exact_field_and_terminal_receipt(tmp_path):
    manifest = fixture(tmp_path)
    validate_current_recovery(tmp_path, manifest)


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate",
        "count",
        "status",
        "owner",
        "date",
        "hash",
        "scope",
        "promotion",
        "fields_changed",
        "terminal_changed",
    ],
)
def test_api_rejects_tampered_current_projection(tmp_path, mutation):
    manifest = fixture(tmp_path)
    current = manifest["counts"]["current_field_recovery"]
    if mutation == "duplicate":
        current["corrections"].append(copy.deepcopy(current["corrections"][0]))
        current["corrected_fields"] = 2
    if mutation == "count":
        current["field_statuses"]["non_null_values_profiled"] = True
    if mutation == "status":
        current["field_statuses"] = {"absent_in_bounded_sample": 1}
    if mutation == "owner":
        current["corrections"][0]["source_field_key"] = "another"
    if mutation == "date":
        current["corrections"][0]["observed_at"] = "2026-09-09T00:00:00Z"
    if mutation == "hash":
        current["corrections"][0]["record_sha256"] = "0" * 64
    if mutation == "scope":
        current["scope"] = "current_source"
    if mutation == "promotion":
        current["semantic_auto_promoted"] = True
    if mutation == "fields_changed":
        (tmp_path / "field-ownership.jsonl.gz").write_bytes(b"bad")
    if mutation == "terminal_changed":
        (tmp_path / "terminal-recovery/recovery-evidence.json").write_text("{}")
    with pytest.raises(ValueError, match="CURRENT_RECOVERY"):
        validate_current_recovery(tmp_path, manifest)


def repin_terminal(root, manifest, evidence):
    path = root / "terminal-recovery/recovery-evidence.json"
    path.write_text(json.dumps(evidence))
    terminal_path = path.parent / "manifest.json"
    terminal = json.loads(terminal_path.read_text())
    terminal["artifacts"][path.name]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    terminal_path.write_text(json.dumps(terminal))
    manifest["enrichment_manifest_sha256"]["terminal-recovery"] = hashlib.sha256(
        terminal_path.read_bytes()
    ).hexdigest()


@pytest.mark.parametrize("mutation", ["query", "url", "fingerprint", "presence", "rows"])
def test_runtime_itself_rejects_rehashed_semantic_receipt_forgery(tmp_path, mutation):
    manifest = fixture(tmp_path)
    validate_current_recovery(tmp_path, manifest)
    evidence = json.loads((tmp_path / "terminal-recovery/recovery-evidence.json").read_text())
    receipt = evidence["runs"][0]["socrata_field"]["observations"][0]
    if mutation == "query":
        receipt["query"] = [["$query", "SELECT `foreign_field` LIMIT 3"]]
    elif mutation == "url":
        receipt["request_url"] = "https://www.datos.gov.co/resource/zzzz-9999.json"
    elif mutation == "fingerprint":
        receipt["request_sha256"] = "f" * 64
    elif mutation == "presence":
        receipt["parsed"]["evidence_kind"] = "exact_field_non_null_count"
    else:
        receipt["parsed"]["response_row_count"] = 0
    record_hash = canonical_json_hash(receipt)
    manifest["counts"]["current_field_recovery"]["corrections"][0]["record_sha256"] = record_hash
    field_path = tmp_path / "field-ownership.jsonl.gz"
    with gzip.open(field_path, "rt") as stream:
        field = json.loads(stream.read())
    field["binding_evidence_sha256"] = record_hash
    field["evidence_refs"][0]["record_sha256"] = record_hash
    with gzip.open(field_path, "wt") as stream:
        stream.write(json.dumps(field) + "\n")
    manifest["artifacts"][field_path.name]["sha256"] = hashlib.sha256(
        field_path.read_bytes()
    ).hexdigest()
    repin_terminal(tmp_path, manifest, evidence)
    with pytest.raises(ValueError, match=r"CURRENT_RECOVERY_PROFILE_(QUERY|HASH|COUNTS)_INVALID"):
        validate_current_recovery(tmp_path, manifest)


def test_runtime_rejects_rehashed_historical_ledger_without_assignment_pin(tmp_path):
    manifest = fixture(tmp_path)
    path = tmp_path / "gap-verification/target-field-dispositions.jsonl.gz"
    with gzip.open(path, "rt") as stream:
        row = json.loads(stream.read())
    row["status"] = "non_null_values_profiled"
    with gzip.open(path, "wt") as stream:
        stream.write(json.dumps(row) + "\n")
    verification_path = path.parent / "manifest.json"
    verification = json.loads(verification_path.read_text())
    verification["artifacts"][path.name]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    verification_path.write_text(json.dumps(verification))
    with pytest.raises(ValueError, match="CURRENT_RECOVERY_HISTORICAL_HASH_INVALID"):
        validate_current_recovery(tmp_path, manifest)


def test_runtime_rejects_missing_current_projection_with_retained_correction(tmp_path):
    manifest = fixture(tmp_path)
    del manifest["counts"]["current_field_recovery"]
    with pytest.raises(ValueError, match="CURRENT_RECOVERY_PROJECTION_MISSING"):
        validate_current_recovery(tmp_path, manifest)


def test_runtime_rejects_stale_binding_when_newer_retained_receipt_exists(tmp_path):
    manifest = fixture(tmp_path)
    evidence = json.loads((tmp_path / "terminal-recovery/recovery-evidence.json").read_text())
    newer = copy.deepcopy(evidence["runs"][0])
    newer["socrata_field"]["observations"][0]["observed_at"] = "2026-09-09T04:18:33+00:00"
    # Out-of-order storage cannot make the original, last-listed receipt current.
    evidence["runs"].insert(0, newer)
    repin_terminal(tmp_path, manifest, evidence)
    with pytest.raises(ValueError, match="CURRENT_RECOVERY_FIELD_BINDING_INVALID"):
        validate_current_recovery(tmp_path, manifest)


def test_runtime_import_does_not_require_release_or_build_modules():
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            "import sys; import ops.runtime.source_recovery_summary; "
            "assert not any(name.split('.')[0] in {'releases', 'cpdi_ingest', 'cpdi_parsers'} "
            "for name in sys.modules)",
        ],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
    )
