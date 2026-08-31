from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from cpdi_contracts import ContractViolation, RunContext
from cpdi_orchestration.company_counterparty import (
    CompanyCounterpartyRequest,
    SourceEvidenceReceipt,
    SourceFetchRequest,
    SourceFilter,
    build_company_counterparty_plan,
    load_activation_policy,
)
from cpdi_orchestration.company_counterparty_cli import _identifier
from cpdi_orchestration.runtime import _ManagedCompanySourceAdapter, _P13CompanyQualityGate

ROOT = Path(__file__).resolve().parents[3]
ACTIVATION = ROOT / "releases" / "native_stack_r1" / "data" / "company-counterparty-activation.json"


def _context() -> RunContext:
    return RunContext(
        trace_id="company-test",
        pipeline_run_id="company-test-run",
        package_id="P21",
        idempotency_key="company-test:0001",
        requested_by="pytest",
    )


def _receipt(dataset_id: str) -> SourceEvidenceReceipt:
    return SourceEvidenceReceipt(
        source_system_id="socrata-www-datos-gov-co",
        dataset_id=dataset_id,
        asset_id="ast_f2a2edd78728dab80274b65d4bea7ccf",
        revision_id=f"rev-{dataset_id}",
        url=f"https://www.datos.gov.co/resource/{dataset_id}.json",
        retrieved_at=datetime(2026, 8, 30, tzinfo=UTC),
        body_sha256="a" * 64,
        row_hash="b" * 64,
        manifest_hash="c" * 64,
        raw_commit_id="raw-object",
        row_count=1,
        byte_count=100,
        page_count=1,
        coverage_state="bounded",
        full_coverage_claimed=False,
        evidence_id="evidence-manifest",
        revision_evidence_id="evidence-revision",
    )


def test_company_plan_receipt_contains_no_identifier_or_filter_values() -> None:
    plan = build_company_counterparty_plan(
        CompanyCounterpartyRequest(
            request_id="company-test-request",
            company_nit="900.111.222",
            period_start=date(2024, 1, 1),
            period_end=date(2024, 12, 31),
        ),
        load_activation_policy(ACTIVATION),
    )

    receipt = json.dumps(plan.to_dict(), sort_keys=True)
    assert "900111222" not in receipt
    assert "900.111.222" not in receipt
    assert '"value"' not in receipt


def test_managed_filter_uses_typed_normalized_digits_expression() -> None:
    request = SourceFetchRequest(
        source_system_id="socrata-www-datos-gov-co",
        host_policy_id="socrata-www-datos-gov-co-v1",
        dataset_id="qmzu-gj57",
        asset_id="ast_39ec3b73d3689d6cde9c9bbbaa4a7d5a",
        url="https://www.datos.gov.co/resource/qmzu-gj57.json",
        columns=(":id", "nit"),
        filters=(SourceFilter("nit", "normalized_nit_eq", "900111222"),),
        max_rows=100,
        max_bytes=1_000_000,
        max_pages=1,
        idempotency_key="company-filter-test",
    )

    filters = _ManagedCompanySourceAdapter._filters(request)
    assert filters[0].to_soql() == (
        "replace(replace(replace(nit, '.', ''), '-', ''), ' ', '') = '900111222'"
    )


def test_p13_company_gate_passes_unique_required_normalized_values() -> None:
    decision = _P13CompanyQualityGate(_context()).evaluate(
        dataset_id="qmzu-gj57",
        rows=(
            {
                "source_dataset_id": "qmzu-gj57",
                "source_row_id": "row-1",
                "organization_id": "900111222",
                "counterparty_id": "provider-1",
                "counterparty_name": "Example SAS",
            },
        ),
        source_receipt=_receipt("qmzu-gj57"),
    )

    assert decision.status == "pass"
    assert decision.rule_version == "P13.company-counterparty.v1"


def test_p13_company_gate_blocks_duplicate_source_identity() -> None:
    row = {
        "source_dataset_id": "qmzu-gj57",
        "source_row_id": "row-1",
        "organization_id": "900111222",
        "counterparty_id": "provider-1",
        "counterparty_name": "Example SAS",
    }
    decision = _P13CompanyQualityGate(_context()).evaluate(
        dataset_id="qmzu-gj57",
        rows=(row, row),
        source_receipt=_receipt("qmzu-gj57"),
    )

    assert decision.status == "fail"
    assert decision.reason_codes == ("P13.company-counterparty.qmzu-gj57.unique_source_rows",)


def test_identifier_file_must_be_private_and_absolute(tmp_path: Path) -> None:
    path = tmp_path / "nit"
    path.write_text("900111222\n", encoding="ascii")
    path.chmod(0o600)
    assert _identifier(path) == "900111222"

    path.chmod(0o644)
    with pytest.raises(ContractViolation) as captured:
        _identifier(path)
    assert captured.value.to_error_detail().code == ("COMPANY_COUNTERPARTY_IDENTIFIER_FILE_INVALID")
