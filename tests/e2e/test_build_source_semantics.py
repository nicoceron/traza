import hashlib
import json
from copy import deepcopy

import pytest
from releases.native_stack_r1 import build_source_semantics as module
from releases.native_stack_r1.build_source_semantics import (
    DATA,
    SOURCE_CONCEPTS,
    reviewed_mappings,
)


@pytest.mark.retained_data("source-foundation")
def test_actual_review_exports_are_scoped_and_do_not_enable_workflows():
    rules = reviewed_mappings()
    assert len(rules) == 14
    assert len({r["source_identity"] for r in rules}) == 9
    assert sum(len(r["fields"]) for r in rules) == 85
    assert all(r["product_workflow_enabled"] is False for r in rules)
    assert all(r["whole_resource_usable"] is False for r in rules)
    assert all(r["status"] == "blocked" for r in rules if "siep-recovered" in r["mapping_id"])
    assert all(r["status"] == "blocked" for r in rules if "finance" in r["mapping_id"])
    assert len([r for r in rules if r["status"] == "validated_source_scope"]) == 5
    agriculture = next(
        r for r in rules if r["mapping_id"] == "upra-eva-municipal-crop-observation/1"
    )
    assert len(agriculture["fields"]) == 18
    assert agriculture["whole_resource_usable"] is False


@pytest.mark.retained_data("source-foundation")
def test_source_contract_targets_have_explicit_concepts():
    product = json.loads((DATA / "ontology-mappings.json").read_text())
    concepts = set(SOURCE_CONCEPTS) | {c["id"] for c in product["concepts"]}
    for rule in reviewed_mappings():
        for field in rule["fields"]:
            assert field["target"].split(".")[0] in concepts


@pytest.mark.retained_data("source-foundation")
def test_exports_are_isolated_and_evidence_is_retained_without_raw_rows():
    rules = reviewed_mappings()
    original = deepcopy(rules)
    rules[0]["fields"].clear()
    assert reviewed_mappings() == original
    trm = next(r for r in original if r["mapping_id"].startswith("superfinanciera-trm"))
    evidence = trm["reviewed_evidence"]
    assert evidence["count_before"] == evidence["records_validated"] == evidence["count_after"]
    assert evidence["raw_rows_retained"] is False
    assert evidence["atomic_snapshot_proven"] is False


def test_publication_failure_restores_original_mapping(tmp_path, monkeypatch):
    # Exercise rollback with the retained valid ontology, including the required
    # exact EVA projection, rather than failing its pre-publication validation.
    mappings = json.loads((DATA / "ontology-mappings.json").read_text())
    original = json.dumps(mappings).encode()
    path = tmp_path / "ontology-mappings.json"
    path.write_bytes(original)
    manifest = json.loads((DATA / "ontology-coverage-manifest.json").read_text())
    manifest["mapping_sha256"] = hashlib.sha256(original).hexdigest()
    manifest_path = tmp_path / "ontology-coverage-manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    # This fault-injection case tests publication/rollback, not input rereview.
    # Keep actual retained reviewed rules; the separate review tests enforce
    # current source-evidence hashes and must still fail closed on input drift.
    retained_rules = deepcopy(mappings["source_semantic_contracts"])
    monkeypatch.setattr(module, "reviewed_mappings", lambda data: deepcopy(retained_rules))
    replace = module.os.replace
    publications = []

    def fail_manifest(source, target):
        publications.append(target)
        if target == manifest_path:
            # The new mapping really was published before manifest publication
            # failed; the assertions below must exercise its rollback.
            assert path.read_bytes() != original
            assert (
                json.loads(source.read_text())["mapping_sha256"]
                == hashlib.sha256(path.read_bytes()).hexdigest()
            )
            raise OSError("synthetic publication failure")
        replace(source, target)

    monkeypatch.setattr(module.os, "replace", fail_manifest)
    with pytest.raises(OSError, match="synthetic publication failure"):
        module.build(tmp_path)
    assert path.read_bytes() == original
    assert json.loads(manifest_path.read_text()) == manifest
    assert publications == [path, manifest_path, path]
