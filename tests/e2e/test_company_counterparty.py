"""Recorded organization-only Company 360 source-to-graph slice."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

from cpdi_orchestration import (
    BoundedSocrataResponse,
    CompanyCounterpartyRequest,
    QualityDecision,
    SourceEvidenceReceipt,
    SourceFetchRequest,
    load_activation_policy,
    run_company_counterparty,
)

ROOT = Path(__file__).resolve().parents[2]
ACTIVATION = ROOT / "releases" / "native_stack_r1" / "data" / "company-counterparty-activation.json"
LIVE_RECEIPT = (
    ROOT / "releases" / "native_stack_r1" / "company-counterparty-live-verification-2026-08-31.json"
)
ERROR_LEDGER = (
    ROOT / "releases" / "native_stack_r1" / "company-counterparty-error-ledger-2026-08-31.json"
)
IDENTIFIER_KEY = b"company-counterparty-e2e-key-32bytes"
RETRIEVED_AT = datetime(2026, 8, 30, 12, 0, tzinfo=UTC)

PROFILE = {
    ":id": "recorded-profile-1",
    "nit": "900111222",
    "raz_n_social": "Acme Colombia SAS",
    "regi_n": "Andina",
    "departamento_domicilio": "ANTIOQUIA",
    "ciudad_domicilio": "MEDELLIN",
    "ciiu": "6201",
    "macrosector": "SERVICIOS",
    "ingresos_operacionales": "1000.00",
    "ganancia_p_rdida": "100.00",
    "total_activos": "2000.00",
    "total_pasivos": "800.00",
    "total_patrimonio": "1200.00",
    "a_o_de_corte": "2024",
}

CONTRACT = {
    ":id": "recorded-contract-1",
    "nit_entidad": "899999999",
    "nombre_entidad": "Public Buyer",
    "departamento": "ANTIOQUIA",
    "ciudad": "MEDELLIN",
    "fecha_de_firma": "2024-04-02",
    "valor_del_contrato": "1000.00",
    "codigo_proveedor": "PROV-77",
    "proveedor_adjudicado": "Acme Colombia SAS",
    "estado_contrato": "Activo",
}

PROVIDER = {
    ":id": "recorded-provider-1",
    "codigo": "PROV-77",
    "nombre": "Acme Colombia SAS",
    "nit": "900.111.222",
    "es_entidad": "No",
    "es_grupo": "No",
    "esta_activa": "Si",
    "fecha_creacion": "2023-06-01",
    "codigo_categoria_principal": "8111",
    "descripcion_categoria_principal": "Servicios de tecnologia",
    "pais": "CO",
    "departamento": "ANTIOQUIA",
    "municipio": "MEDELLIN",
    "tipo_empresa": "Sociedad por acciones simplificada",
    "espyme": "Si",
}


def _response(
    dataset_id: str,
    asset_id: str,
    rows: list[dict[str, object]],
    scratch_root: Path,
) -> BoundedSocrataResponse:
    body = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    scratch_path = scratch_root / f"{dataset_id}.part"
    scratch_path.parent.mkdir(parents=True, exist_ok=True)
    scratch_path.write_bytes(body)
    return BoundedSocrataResponse(
        source_system_id="socrata-www-datos-gov-co",
        dataset_id=dataset_id,
        asset_id=asset_id,
        revision_id=f"revision-{dataset_id}",
        url=f"https://www.datos.gov.co/resource/{dataset_id}.json",
        status_code=200,
        content_type="application/json",
        body=body,
        rows=tuple(rows),
        retrieved_at=RETRIEVED_AT,
        page_count=1,
        scratch_paths=(scratch_path,),
    )


class RecordedReader:
    def __init__(self, responses: dict[str, BoundedSocrataResponse]) -> None:
        self.responses = responses
        self.requests: list[SourceFetchRequest] = []

    def fetch(self, request: SourceFetchRequest) -> BoundedSocrataResponse:
        self.requests.append(request)
        return self.responses[request.dataset_id]


class RecordedRawWriter:
    def __init__(self) -> None:
        self.manifests: list[dict[str, object]] = []

    def preserve(
        self,
        *,
        response: BoundedSocrataResponse,
        manifest: dict[str, object],
    ) -> str:
        self.manifests.append(manifest)
        return f"raw-{response.dataset_id}-{response.revision_id}"


class RecordedQualityGate:
    def evaluate(
        self,
        *,
        dataset_id: str,
        rows: tuple[dict[str, object], ...],
        source_receipt: SourceEvidenceReceipt,
    ) -> QualityDecision:
        assert rows
        assert source_receipt.dataset_id == dataset_id
        return QualityDecision(
            decision_id=f"quality-{dataset_id}",
            status="pass",
            rule_version="p13-recorded-company-counterparty-v1",
        )


def test_recorded_company_counterparty_source_to_graph_slice(tmp_path: Path) -> None:
    activation = load_activation_policy(ACTIVATION)
    scratch_root = tmp_path / "scratch"
    responses = {
        "6cat-2gcs": _response(
            "6cat-2gcs", "ast_f2a2edd78728dab80274b65d4bea7ccf", [PROFILE], scratch_root
        ),
        "qmzu-gj57": _response(
            "qmzu-gj57", "ast_39ec3b73d3689d6cde9c9bbbaa4a7d5a", [PROVIDER], scratch_root
        ),
        "jbjy-vk9h": _response(
            "jbjy-vk9h", "ast_f41a7c4aa3f7d32069591e3b937e219c", [CONTRACT], scratch_root
        ),
    }
    reader = RecordedReader(responses)
    raw_writer = RecordedRawWriter()
    result = run_company_counterparty(
        CompanyCounterpartyRequest(
            request_id="company-counterparty-e2e-0001",
            company_nit="900111222",
            period_start=date(2024, 1, 1),
            period_end=date(2024, 12, 31),
        ),
        activation=activation,
        source_reader=reader,
        raw_writer=raw_writer,
        quality_gate=RecordedQualityGate(),
        identifier_key=IDENTIFIER_KEY,
        scratch_root=scratch_root,
    )

    assert [request.dataset_id for request in reader.requests] == [
        "6cat-2gcs",
        "qmzu-gj57",
        "qmzu-gj57",
        "jbjy-vk9h",
    ]
    assert all(0 < request.max_rows <= 5000 for request in reader.requests)
    assert all(0 < request.max_bytes <= 25_000_000 for request in reader.requests)
    assert all(request.max_pages == 10 for request in reader.requests)
    assert len(raw_writer.manifests) == 4
    assert all(manifest["full_coverage_claimed"] is False for manifest in raw_writer.manifests)
    assert len(result.source_receipts) == 4
    assert len(result.graph.projection.records) == 2
    assert len(result.graph.projection.relationships) == 1
    assert result.graph.projection.relationships[0].relationship_type == (
        "SOURCE_PROCUREMENT_COUNTERPARTY"
    )
    assert result.graph.receipt.name_only_auto_merge is False
    assert result.graph.receipt.candidate_auto_usable is False
    assert result.graph.pattern_signals
    assert all(signal.review_status == "review_required" for signal in result.graph.pattern_signals)
    assert result.cleanup.status == "clean"
    assert not scratch_root.exists() or not list(scratch_root.iterdir())

    safe = json.dumps(result.to_safe_dict(identifier_key=IDENTIFIER_KEY), sort_keys=True)
    assert "900111222" not in safe
    assert "PROV-77" not in safe


def test_live_verification_is_secret_free_bounded_and_registry_reconciled() -> None:
    receipt = json.loads(LIVE_RECEIPT.read_text(encoding="utf-8"))
    registry = json.loads(
        (ROOT / "releases/native_stack_r1/registry_acceptance_receipt.json").read_text(
            encoding="utf-8"
        )
    )
    activation = json.loads(ACTIVATION.read_text(encoding="utf-8"))
    ledger = json.loads(ERROR_LEDGER.read_text(encoding="utf-8"))

    assert receipt["status"] == "pass"
    assert all(value is False for value in receipt["privacy"].values())
    # The Company 360 receipt is immutable evidence for its dated 8,391-asset
    # scan; the current catalog is allowed to add or withdraw assets afterward.
    assert receipt["catalog_scan"] == {
        "discovered_count": 8391,
        "terminal": True,
        "warning_codes": [],
    }
    assert (
        registry["counts"]["socrata_current"]
        == registry["counts"]["current_source_metadata_records"]
    )
    assert (
        registry["counts"]["socrata_current"] == registry["counts"]["current_exact_count_records"]
    )
    assert {item["dataset_id"] for item in receipt["sources"]} == {
        item["dataset_id"] for item in activation["assets"]
    }
    assert receipt["lane"]["source_receipt_count"] == len(receipt["sources"]) == 4
    assert receipt["lane"]["full_coverage_claimed"] is False
    assert receipt["graph"]["bridge_observation_count"] >= 1
    assert receipt["graph"]["relationship_count"] >= 1
    assert receipt["graph"]["candidate_auto_usable"] is False
    assert receipt["graph"]["name_only_auto_merge"] is False
    assert receipt["materialization"]["raw_evidence_persisted"] is True
    assert receipt["materialization"]["transient_silver_persisted"] is False
    assert receipt["materialization"]["atomic_commit_count"] == 10
    assert receipt["materialization"]["entity_current"]["rows_written"] >= 1
    assert receipt["materialization"]["entity_relationship"]["rows_written"] >= 1
    assert receipt["materialization"]["company_entity_profiles"]["rows_written"] >= 1
    assert receipt["materialization"]["company_entity_relationships"]["rows_written"] >= 1
    assert receipt["materialization"]["company_composite_lineage"]["rows_written"] >= 1
    assert receipt["approved_query_verification"]["status"] == "pass"
    assert receipt["approved_query_verification"]["contains_rows"] is False
    assert {
        query_id: item["row_count"]
        for query_id, item in receipt["approved_query_verification"]["queries"].items()
    } == {
        "company-counterparty-financials-v1": 5,
        "company-counterparty-procurement-v1": 2,
        "company-counterparty-profile-v1": 1,
        "company-counterparty-relationships-v1": 1,
        "company-counterparty-review-signals-v1": 2,
    }
    assert all(
        item["review_status"] == "review_required"
        for item in receipt["review_controls"]["pattern_signals"]
    )
    assert receipt["cleanup"]["status"] == "clean"
    assert receipt["cleanup"]["remaining_paths"] == 0
    assert ledger["contains_raw_values"] is False
    assert ledger["contains_credentials"] is False
    assert all(item["final_state"].startswith("resolved") for item in ledger["entries"])
    assert receipt["resolution_semantics"] == {
        "machine_disposition_coverage": "complete",
        "human_semantic_approval": "not_asserted",
        "full_historical_coverage": False,
        "candidates_and_signals_auto_usable": False,
    }
    serialized = json.dumps(receipt, sort_keys=True)
    assert "https://" not in serialized
    assert "900111222" not in serialized
