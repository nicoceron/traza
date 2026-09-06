import gzip
import hashlib
import json
from pathlib import Path

from cpdi_contracts import canonical_json_hash

DATA = Path(__file__).resolve().parents[2] / "releases/native_stack_r1/data"


def read_rows(path):
    with gzip.open(path, "rt") as stream:
        return [json.loads(line) for line in stream]


def test_full_inventory_exact_identity_and_review_gates():
    rows = read_rows(DATA / "ontology-coverage.jsonl.gz")
    socrata = read_rows(DATA / "socrata-public-metadata-registry.jsonl.gz")
    external = read_rows(DATA / "external-metadata-registry.jsonl.gz")
    expected = {f"www.datos.gov.co:{r['external_id']}" for r in socrata}
    expected.update(f"{r['source_system_id']}:{r['external_id']}" for r in external)
    assert len(rows) == len(expected) == 22_120
    assert {r["source_identity"] for r in rows} == expected
    assert all(r["review_required"] and not r["historical_candidates_auto_usable"] for r in rows)
    mappings = json.loads((DATA / "ontology-mappings.json").read_text())
    by_id = {r["source_identity"]: r for r in mappings["mappings"]}
    assert len(by_id) == 4
    assert all(Path(r["implementation"]).is_file() for r in by_id.values())
    assert all(bool(r["mapping_ids"]) == (r["source_identity"] in by_id) for r in rows)


def test_supplemental_receipts_are_not_semantic_approval():
    folder = DATA / "supplemental-presence-20260905"
    manifest = json.loads((folder / "manifest.json").read_text())
    rows = read_rows(folder / "presence-receipts.jsonl.gz")
    for name, digest in manifest["artifacts"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest
    assert {r["dataset_id"] for r in rows} == set(manifest["dataset_ids"])
    assert len(rows) == 7 and manifest["final_failures"] == 0
    ontology = {
        r["external_id"]: r
        for r in read_rows(DATA / "ontology-coverage.jsonl.gz")
        if r["source_identity"].startswith("www.datos.gov.co:")
    }
    for receipt in rows:
        mapped = ontology[receipt["dataset_id"]]
        assert mapped["access_presence_receipt_sha256"] == canonical_json_hash(receipt)
        assert mapped["access_presence_total_rows"] == receipt["total_rows"]
        assert mapped["inspection_status"] == "not_profiled"
        assert not mapped["mapping_ids"]
    assert json.loads((folder / "errors.json").read_text())["intermediate_retry_attempts"] is None
