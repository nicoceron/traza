from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/kubernetes/reconcile_company_counterparty.py"


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("reconcile_company_counterparty", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _commit(table: str, rows: int, revision_ids: list[str]) -> dict[str, object]:
    return {
        "commit_id": f"commit-{table.replace('.', '-')}",
        "target_table": table,
        "snapshot_id": "snapshot-1",
        "rows_written": rows,
        "files_written": 1 if rows else 0,
        "schema_hash": "a" * 64,
        "source_revision_ids": revision_ids,
    }


def _receipt() -> dict[str, object]:
    revisions = ["revision-profile", "revision-provider", "revision-contract"]
    materialization = {
        "materialization_id": "company-counterparty-run-test",
        "entity_ids": ["entity-test"],
        "atomic_commit_count": 10,
        "raw_evidence_persisted": True,
        "transient_silver_persisted": False,
        "financial_observation_count": 0,
        "procurement_observation_count": 0,
        "review_signal_count": 3,
        "entity_match_candidate_count": 0,
        "composite_lineage_count": 7,
        "entity_commit": _commit("gold.entity_current", 1, revisions),
        "relationship_commit": _commit("gold.entity_relationship", 0, revisions),
        "quality_profile_commit": _commit("gold.quality_profiles", 1, revisions),
        "company_entity_profile_commit": _commit(
            "gold.company_counterparty_entity_profiles", 1, revisions
        ),
        "company_entity_relationship_commit": _commit(
            "gold.company_counterparty_entity_relationships", 0, revisions
        ),
        "entity_match_candidate_commit": _commit(
            "gold.company_counterparty_match_candidates", 0, revisions
        ),
        "financial_observation_commit": _commit(
            "gold.company_counterparty_financial_observations", 0, ["revision-profile"]
        ),
        "procurement_observation_commit": _commit(
            "gold.company_counterparty_procurement_observations", 0, ["revision-contract"]
        ),
        "review_signal_commit": _commit("gold.company_counterparty_review_signals", 3, revisions),
        "composite_lineage_commit": _commit(
            "gold.company_counterparty_composite_lineage", 7, revisions
        ),
    }
    sources = [
        {
            "source_system_id": "socrata-www-datos-gov-co",
            "dataset_id": dataset_id,
            "asset_id": f"asset-{index}",
            "revision_id": revision_id,
            "url": f"https://www.datos.gov.co/resource/{dataset_id}.json",
            "retrieved_at": "2026-09-01T00:00:00+00:00",
            "source_updated_at": None,
            "freshness": {"status": "unknown"},
            "body_sha256": "b" * 64,
            "row_hash": "c" * 64,
            "manifest_hash": "d" * 64,
            "raw_commit_id": f"raw-{index}",
            "row_count": row_count,
            "byte_count": 2,
            "page_count": 1,
            "coverage_state": "bounded",
            "full_coverage_claimed": False,
            "evidence_id": f"evidence-{index}",
            "revision_evidence_id": f"revision-evidence-{index}",
        }
        for index, (dataset_id, revision_id, row_count) in enumerate(
            (
                ("6cat-2gcs", "revision-profile", 0),
                ("qmzu-gj57", "revision-provider", 1),
                ("jbjy-vk9h", "revision-contract", 0),
            )
        )
    ]
    return {
        "status": "complete",
        "receipt": {"status": "complete", "receipt_hash": "e" * 64},
        "source_receipts": sources,
        "graph_receipt": {
            "company_row_count": 0,
            "provider_registry_row_count": 1,
            "procurement_row_count": 0,
            "bridge_count": 1,
            "relationship_count": 0,
            "candidate_count": 0,
            "candidate_auto_usable": False,
            "name_only_auto_merge": False,
            "projection_hash": "f" * 64,
            "candidate_result_hash": "1" * 64,
            "receipt_hash": "2" * 64,
        },
        "materialization": materialization,
        "normalization_issues": [],
        "pattern_signals": [
            {
                "signal_type": "company_profile_not_observed",
                "reason_code": "supersociedades_profile_not_observed",
                "review_status": "review_required",
                "rule_id": "company_counterparty.company_profile_presence",
                "rule_version": "1.1.0",
            },
            {
                "signal_type": "procurement_contracts_not_observed",
                "reason_code": "bounded_contract_query_returned_no_rows",
                "review_status": "review_required",
                "rule_id": "company_counterparty.procurement_presence",
                "rule_version": "1.1.0",
            },
        ],
        "cleanup": {
            "status": "clean",
            "tracked_paths": [],
            "removed_paths": [],
            "remaining_paths": [],
            "receipt_hash": "3" * 64,
        },
    }


def _queries() -> dict[str, object]:
    module = _module()
    return {
        "status": "pass",
        "contains_rows": False,
        "queries": {
            query_id: {
                "query_hash": "4" * 64,
                "row_count": 1 if query_id == "company-counterparty-profile-v1" else 0,
                "column_count": 3,
                "evidence_count": 1,
                "truncated": False,
            }
            for query_id in module.QUERY_IDS
        },
    }


def test_provider_only_receipt_is_reconciled_without_literal_bridge_rows() -> None:
    module = _module()
    evidence = module.build_evidence(
        _receipt(),
        release_id="sha-" + "5" * 40,
        query_verification=_queries(),
        checked_at=datetime(2026, 9, 1, tzinfo=UTC),
    )

    assert evidence["status"] == "pass"
    assert evidence["materialization"]["company_financial_observations"]["rows_written"] == 0
    assert (
        evidence["approved_query_verification"]["queries"]["company-counterparty-financials-v1"][
            "row_count"
        ]
        == 0
    )
    encoded = json.dumps(evidence, sort_keys=True)
    assert "bridge_rows" not in encoded
    assert '"company_nit":' not in encoded


def test_unexplained_zero_financial_snapshot_is_rejected() -> None:
    module = _module()
    receipt = _receipt()
    receipt["pattern_signals"] = [receipt["pattern_signals"][1]]

    with pytest.raises(module.ReconciliationError, match="FINANCIAL_ABSENCE_NOT_EXPLAINED"):
        module.build_evidence(
            receipt,
            release_id="sha-" + "5" * 40,
            query_verification=_queries(),
            checked_at=datetime(2026, 9, 1, tzinfo=UTC),
        )


def test_counts_only_procurement_join_receipt_is_carried_into_evidence() -> None:
    module = _module()
    receipt = _receipt()
    join = {
        "join_id": "secop2-company-provider-bridge/1",
        "provider_registry_rows": 1,
        "provider_rows_without_code": 0,
        "provider_codes": 1,
        "provider_codes_without_contracts": 1,
        "provider_code_collisions": "fail_closed",
        "contract_rows": 0,
        "matched_contract_rows": 0,
        "unmatched_contract_rows": {},
        "max_contract_rows_per_code": 0,
        "matched_buyers": 0,
        "contract_identifier_check": "not_selected_by_lane",
        "period_start": "2024-01-01",
        "period_end_inclusive": "2024-12-31",
        "period_verified": True,
    }
    receipt["graph_receipt"]["procurement_join"] = join
    evidence = module.build_evidence(
        receipt,
        release_id="sha-" + "5" * 40,
        query_verification=_queries(),
        checked_at=datetime(2026, 9, 1, tzinfo=UTC),
    )
    assert evidence["graph"]["procurement_join"] == join
