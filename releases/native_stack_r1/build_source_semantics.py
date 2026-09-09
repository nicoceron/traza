"""Publish reviewed scoped rules, separately from executable product projections.

Offline: validates pinned evidence and preserves the existing coverage counts.
Run as a module. Never marks an entire source or customer workflow approved.
"""

import argparse
import hashlib
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

from ops.runtime.source_semantics import validate_source_semantics

from cpdi_source_socrata import export_procurement_mappings, trm_mapping_contract
from cpdi_source_socrata.agricultural_semantics import (
    AGRICULTURAL_SOURCE_IDENTITY,
    agricultural_mapping_contract,
    validate_agricultural_metadata,
)
from releases.native_stack_r1.source_semantics_finance import export_ui_mappings
from releases.native_stack_r1.source_semantics_siep import export_mappings

DATA = Path(__file__).resolve().parent / "data"
TRM_EVIDENCE_SHA = "c103a1f4236d604fc1cee7154ec00a1ecd58a740309221a0fc968c1e43b6b157"
EVA_EVIDENCE_SHA = {
    "eva-metadata.json": "633ee9019ec88de34c83bbe3298dbec44abe5dde7d644e35b9b7649b0db67fdf",
    "eva-live-verification.json": (
        "5751f399fd10f6233aedec2f70034b67bf284f97376aeb9ce66ea97838de5dbd"
    ),
}
SOURCE_CONCEPTS = {
    "AgriculturalObservation": (
        "A source-reported municipal crop observation with explicit crop, physical state, "
        "cycle, area/production units and period basis; not demand, revenue or a company fact."
    ),
    "ExchangeRate": (
        "A source reference currency ratio per explicit validity interval; not a bank quote."
    ),
    "ReportingContext": (
        "Source filing, accounting framework and statement type; "
        "filing cutoff and observation period are distinct."
    ),
    "ReportedFinancialCell": (
        "A source-reported financial cell with unresolved concept, unit or period; "
        "not an approved monetary fact."
    ),
    "ExcludedSourceField": (
        "An explicitly excluded source column, not an implicit claim of unusable source data."
    ),
    "SourceIndicatorObservation": (
        "A source claim retaining test flags, dictionary codes and unresolved population/period "
        "context; not automatically a production statistic."
    ),
    "SupplierPlatformMembership": (
        "Existence of an exact supplier platform code in another source snapshot; "
        "not company identity or a contract-to-process edge."
    ),
    "CandidatePortfolioJoin": (
        "An unapproved contract-to-portfolio field pairing requiring namespace "
        "and partition-cardinality evidence."
    ),
    "RejectedProcessJoin": (
        "A recorded rejected identifier pairing; it must not produce business relationship edges."
    ),
}


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reviewed_mappings(data=DATA):
    evidence_path = data / "source-semantics/trm-evidence.json"
    if _sha(evidence_path) != TRM_EVIDENCE_SHA:
        raise ValueError("TRM_REVIEW_EVIDENCE_CHANGED")
    trm = {
        **trm_mapping_contract(),
        "status": "validated_source_scope",
        "reviewed_evidence": json.loads(evidence_path.read_text()),
        "reviewed_evidence_sha256": TRM_EVIDENCE_SHA,
    }
    finance = export_ui_mappings()
    siep = export_mappings(data / "source-foundation", data / "source-semantics/siep")
    for item in siep:
        # Both source messages are explicitly test-marked; one has invalid percentages.
        # Known source meanings are retained, not promoted to usable statistics.
        item["status"] = "blocked"
    procurement = export_procurement_mappings()
    statuses = {
        "executable_partition_guard": "validated_source_scope",
        "rejected_namespace_unproven": "rejected",
        "review_only": "review_only",
    }
    for item in procurement:
        item["status"] = statuses[item["status"]]
    agriculture_evidence = {}
    for name, expected in EVA_EVIDENCE_SHA.items():
        path = data / "source-semantics/agriculture" / name
        if _sha(path) != expected:
            raise ValueError("EVA_REVIEW_EVIDENCE_CHANGED")
        agriculture_evidence[name] = json.loads(path.read_text())
    validate_agricultural_metadata(
        agriculture_evidence["eva-metadata.json"]["metadata"],
        source_identity=AGRICULTURAL_SOURCE_IDENTITY,
    )
    agriculture = {
        **agricultural_mapping_contract(),
        "status": "validated_source_scope",
        "reviewed_evidence": agriculture_evidence,
        "reviewed_evidence_sha256": EVA_EVIDENCE_SHA,
    }
    rules = [trm, *finance, *siep, *procurement, agriculture]
    for item in rules:
        item.update(
            whole_resource_usable=False,
            current_source_verified=False,
            product_workflow_enabled=False,
        )
    rules.sort(key=lambda item: item["mapping_id"])
    validate_source_semantics({"source_semantic_contracts": rules})
    return rules


def build(data=DATA):
    path = data / "ontology-mappings.json"
    manifest_path = data / "ontology-coverage-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if _sha(path) != manifest["mapping_sha256"]:
        raise ValueError("EXISTING_ONTOLOGY_HASH_MISMATCH")
    mappings = json.loads(path.read_text())
    original = path.read_bytes()
    rules = reviewed_mappings(data)
    mappings["source_semantic_contracts"] = rules
    # Correct the existing product projection's period claim, not just its UI.
    # Exact EVA metadata distinguishes transient harvests from planting cohorts
    # starting in 2022. Preserve crop cycle/state; do not infer a sales period.
    eva = [m for m in mappings["mappings"] if m["source_identity"] == "www.datos.gov.co:uejq-wxrr"]
    if len(eva) != 1 or eva[0]["mapping_id"] not in {"eva-crop-supply/1", "eva-crop-supply/2"}:
        raise ValueError("EVA_PROJECTION_IDENTITY_CHANGED")
    eva[0]["mapping_id"] = "eva-crop-supply/2"
    eva[0]["grain"] = (
        "department and EVA reference year, crop code/name, physical state and cycle; "
        "transient-crop harvested area, production and yield use effective harvests from "
        "2022, versus planting cohorts before 2022; no cross-cycle/state summation"
    )
    year = [f for f in eva[0]["fields"] if f["source"] == "a_o"]
    if len(year) != 1:
        raise ValueError("EVA_PERIOD_FIELD_CHANGED")
    year[0]["rule"] = (
        "EVA reference year, not sale date; preserve crop cycle and the 2022 transient "
        "harvest-methodology break; do not infer permanent-crop period meaning"
    )
    for identifier, meaning in SOURCE_CONCEPTS.items():
        existing = [c for c in mappings["concepts"] if c["id"] == identifier]
        if existing and existing != [{"id": identifier, "meaning": meaning}]:
            raise ValueError("SOURCE_CONCEPT_MEANING_CHANGED")
        if not existing:
            mappings["concepts"].append({"id": identifier, "meaning": meaning})
    payload = (json.dumps(mappings, ensure_ascii=False, indent=2) + "\n").encode()
    # This is a generated view of reviewed rules, not a rewrite of historical receipts.
    manifest["mapping_sha256"] = hashlib.sha256(payload).hexdigest()
    # Same staged publication/rollback protocol as source_foundation_dane_contracts.
    # Intermediate readers fail closed on hashes; this is not a live deployment.
    with tempfile.TemporaryDirectory(prefix=".source-semantics-", dir=data) as temporary:
        stage = Path(temporary)
        (stage / path.name).write_bytes(payload)
        (stage / manifest_path.name).write_text(json.dumps(manifest, indent=2) + "\n")
        rollback = stage / "original-mappings.json"
        rollback.write_bytes(original)
        os.replace(stage / path.name, path)
        try:
            os.replace(stage / manifest_path.name, manifest_path)
        except OSError:
            os.replace(rollback, path)
            raise
    return {
        "source_contract_records": len(rules),
        "exact_source_identities": len({r["source_identity"] for r in rules}),
        "field_mapping_occurrences": sum(len(r["fields"]) for r in rules),
        "statuses": dict(Counter(r["status"] for r in rules)),
        "mapping_sha256": manifest["mapping_sha256"],
        "product_projection_count_unchanged": True,
        "product_projection_revisions": {"eva-crop-supply": "2"},
        "whole_source_approvals_added": 0,
        "network_requests": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    print(json.dumps(build(parser.parse_args().data), indent=2))
