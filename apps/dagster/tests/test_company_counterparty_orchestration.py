from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from cpdi_contracts import ContractViolation
from cpdi_orchestration.company_counterparty import (
    BoundedSocrataResponse,
    CompanyCounterpartyActivation,
    CompanyCounterpartyRequest,
    QualityDecision,
    SourceEvidenceReceipt,
    SourceFetchRequest,
    load_activation_policy,
    run_company_counterparty,
)

ROOT = Path(__file__).resolve().parents[3]
ACTIVATION_PATH = (
    ROOT / "releases" / "native_stack_r1" / "data" / "company-counterparty-activation.json"
)
KEY = b"company-counterparty-runtime-key-32bytes"
OBSERVED_AT = datetime(2026, 8, 30, 12, 0, tzinfo=UTC)
SOURCE_UPDATED_AT = datetime(2026, 8, 29, 12, 0, tzinfo=UTC)
ASSET_IDS = {
    "6cat-2gcs": "ast_f2a2edd78728dab80274b65d4bea7ccf",
    "qmzu-gj57": "ast_39ec3b73d3689d6cde9c9bbbaa4a7d5a",
    "jbjy-vk9h": "ast_f41a7c4aa3f7d32069591e3b937e219c",
}


def _profile_row() -> dict[str, object]:
    return {
        ":id": "profile-record-1",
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


def _procurement_row() -> dict[str, object]:
    return {
        ":id": "contract-record-1",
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


def _provider_registry_row() -> dict[str, object]:
    return {
        ":id": "provider-record-1",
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
        retrieved_at=OBSERVED_AT,
        source_updated_at=SOURCE_UPDATED_AT,
        page_count=1,
        scratch_paths=(scratch_path,),
    )


class RecordedReader:
    def __init__(self, responses: dict[str, BoundedSocrataResponse], events: list[str]) -> None:
        self.responses = responses
        self.events = events
        self.requests: list[SourceFetchRequest] = []

    def fetch(self, request: SourceFetchRequest) -> BoundedSocrataResponse:
        self.events.append(f"fetch:{request.dataset_id}")
        self.requests.append(request)
        return self.responses[request.dataset_id]


class SequencedReader(RecordedReader):
    def __init__(
        self,
        responses: dict[str, BoundedSocrataResponse],
        events: list[str],
        sequences: dict[str, list[BoundedSocrataResponse]],
    ) -> None:
        super().__init__(responses, events)
        self.sequences = {dataset_id: list(items) for dataset_id, items in sequences.items()}

    def fetch(self, request: SourceFetchRequest) -> BoundedSocrataResponse:
        self.events.append(f"fetch:{request.dataset_id}")
        self.requests.append(request)
        sequence = self.sequences.get(request.dataset_id)
        if sequence:
            return sequence.pop(0)
        return self.responses[request.dataset_id]


class RecordingRawWriter:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.commits: list[tuple[str, str, bytes, dict[str, object]]] = []

    def preserve(
        self,
        *,
        response: BoundedSocrataResponse,
        manifest: dict[str, object],
    ) -> str:
        self.events.append(f"raw:{response.dataset_id}")
        self.commits.append((response.dataset_id, response.revision_id, response.body, manifest))
        return f"raw-commit-{response.dataset_id}-{response.revision_id}"


class PassQualityGate:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def evaluate(
        self,
        *,
        dataset_id: str,
        rows: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        source_receipt: SourceEvidenceReceipt,
    ) -> QualityDecision:
        self.events.append(f"quality:{dataset_id}")
        assert rows
        assert source_receipt.revision_id == f"revision-{dataset_id}"
        return QualityDecision(
            decision_id=f"quality-{dataset_id}",
            status="pass",
            rule_version="p13-recorded-company-fixture-v1",
        )


class EmptyProfileQualityGate(PassQualityGate):
    def evaluate(
        self,
        *,
        dataset_id: str,
        rows: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        source_receipt: SourceEvidenceReceipt,
    ) -> QualityDecision:
        if dataset_id == "6cat-2gcs" and not rows:
            self.events.append(f"quality:{dataset_id}")
            assert source_receipt.revision_id == f"revision-{dataset_id}"
            return QualityDecision(
                decision_id="quality-6cat-2gcs-empty",
                status="warning",
                rule_version="p13-recorded-company-fixture-v1",
                reason_codes=("bounded_lookup_returned_no_rows",),
            )
        return super().evaluate(
            dataset_id=dataset_id,
            rows=rows,
            source_receipt=source_receipt,
        )


class FailBridgeQualityGate(PassQualityGate):
    def evaluate(
        self,
        *,
        dataset_id: str,
        rows: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        source_receipt: SourceEvidenceReceipt,
    ) -> QualityDecision:
        super().evaluate(dataset_id=dataset_id, rows=rows, source_receipt=source_receipt)
        if dataset_id == "jbjy-vk9h":
            return QualityDecision(
                decision_id="quality-jbjy-failed",
                status="fail",
                rule_version="p13-recorded-company-fixture-v1",
                reason_codes=("fixture_quality_failure",),
            )
        return QualityDecision(
            decision_id=f"quality-{dataset_id}",
            status="pass",
            rule_version="p13-recorded-company-fixture-v1",
        )


def _run(
    tmp_path: Path,
    *,
    quality_gate: PassQualityGate | None = None,
    profile_rows: list[dict[str, object]] | None = None,
    provider_reverse_rows: list[dict[str, object]] | None = None,
    contract_rows: list[dict[str, object]] | None = None,
):
    activation = load_activation_policy(ACTIVATION_PATH)
    scratch_root = tmp_path / "scratch"
    responses = {
        "6cat-2gcs": _response(
            "6cat-2gcs",
            ASSET_IDS["6cat-2gcs"],
            [_profile_row()] if profile_rows is None else profile_rows,
            scratch_root,
        ),
        "qmzu-gj57": _response(
            "qmzu-gj57", ASSET_IDS["qmzu-gj57"], [_provider_registry_row()], scratch_root
        ),
        "jbjy-vk9h": _response(
            "jbjy-vk9h",
            ASSET_IDS["jbjy-vk9h"],
            contract_rows or [_procurement_row()],
            scratch_root,
        ),
    }
    events: list[str] = []
    if provider_reverse_rows is None:
        reader = RecordedReader(responses, events)
    else:
        reverse_response = _response(
            "qmzu-gj57",
            ASSET_IDS["qmzu-gj57"],
            provider_reverse_rows,
            scratch_root,
        )
        reader = SequencedReader(
            responses,
            events,
            {"qmzu-gj57": [responses["qmzu-gj57"], reverse_response]},
        )
    writer = RecordingRawWriter(events)
    gate = quality_gate or PassQualityGate(events)
    result = run_company_counterparty(
        CompanyCounterpartyRequest(
            request_id="company-counterparty-recorded-0001",
            company_nit="900111222",
            period_start=datetime(2024, 1, 1, tzinfo=UTC).date(),
            period_end=datetime(2024, 12, 31, tzinfo=UTC).date(),
            max_pages=1,
        ),
        activation=activation,
        source_reader=reader,
        raw_writer=writer,
        quality_gate=gate,
        identifier_key=KEY,
        scratch_root=scratch_root,
    )
    return result, reader, writer, events, scratch_root


def test_activation_and_plan_are_allowlisted_and_bounded() -> None:
    activation = load_activation_policy(ACTIVATION_PATH)

    assert activation.host == "www.datos.gov.co"
    assert activation.max_rows == 5000
    assert activation.max_bytes == 25_000_000
    assert activation.max_pages == 10
    assert activation.max_provider_codes == 20
    assert activation.host_policy_id == "socrata-www-datos-gov-co-v1"
    assert activation.allow_name_only_auto_merge is False
    assert activation.raw_or_bronze_public_api is False
    assert activation.pattern_signal_status == "review_required"


@pytest.mark.parametrize(
    "mutation",
    ["role", "dataset", "asset", "table", "filter", "date", "source_url"],
)
def test_activation_rejects_noncanonical_asset_bindings(mutation: str) -> None:
    mapping = json.loads(ACTIVATION_PATH.read_text(encoding="utf-8"))
    assets = mapping["assets"]
    if mutation == "role":
        assets[0]["role"], assets[1]["role"] = assets[1]["role"], assets[0]["role"]
    elif mutation == "dataset":
        assets[0]["dataset_id"], assets[1]["dataset_id"] = (
            assets[1]["dataset_id"],
            assets[0]["dataset_id"],
        )
    elif mutation == "asset":
        assets[0]["asset_id"], assets[1]["asset_id"] = (
            assets[1]["asset_id"],
            assets[0]["asset_id"],
        )
    elif mutation == "table":
        assets[0]["table_name"], assets[1]["table_name"] = (
            assets[1]["table_name"],
            assets[0]["table_name"],
        )
    elif mutation == "filter":
        assets[0]["filter_field"], assets[2]["filter_field"] = (
            assets[2]["filter_field"],
            assets[0]["filter_field"],
        )
    elif mutation == "date":
        assets[0]["date_field"], assets[2]["date_field"] = (
            assets[2]["date_field"],
            assets[0]["date_field"],
        )
        assets[0]["date_encoding"], assets[2]["date_encoding"] = (
            assets[2]["date_encoding"],
            assets[0]["date_encoding"],
        )
    else:
        assets[0]["source_url"], assets[1]["source_url"] = (
            assets[1]["source_url"],
            assets[0]["source_url"],
        )

    with pytest.raises(ContractViolation) as captured:
        CompanyCounterpartyActivation.from_mapping(mapping)

    assert captured.value.to_error_detail().code in {
        "COMPANY_COUNTERPARTY_ACTIVATION_BINDING",
        "COMPANY_COUNTERPARTY_ACTIVATION_ASSETS",
    }


def test_activation_rejects_host_policy_substitution() -> None:
    mapping = json.loads(ACTIVATION_PATH.read_text(encoding="utf-8"))
    mapping["host_policy_id"] = "socrata-www-datos-gov-co-untrusted"

    with pytest.raises(ContractViolation) as captured:
        CompanyCounterpartyActivation.from_mapping(mapping)

    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_HOST_POLICY"


def test_recorded_sources_normalize_before_exact_graph_and_clean_scratch(tmp_path: Path) -> None:
    result, reader, writer, events, scratch_root = _run(tmp_path)

    assert [item.dataset_id for item in reader.requests] == [
        "6cat-2gcs",
        "qmzu-gj57",
        "qmzu-gj57",
        "jbjy-vk9h",
    ]
    assert reader.requests[0].filters[0].field == "nit"
    assert all(item.max_pages == 1 for item in reader.requests)
    assert reader.requests[0].filters[0].operator == "eq"
    assert reader.requests[0].filters[0].value == "900111222"
    assert reader.requests[1].filters[0].field == "nit"
    assert reader.requests[1].filters[0].operator == "normalized_nit_eq"
    assert reader.requests[1].filters[0].value == "900111222"
    assert reader.requests[2].filters[0].field == "codigo"
    assert reader.requests[2].filters[0].operator == "eq"
    assert reader.requests[2].filters[0].value == "PROV-77"
    assert reader.requests[3].filters[0].field == "codigo_proveedor"
    assert reader.requests[3].filters[0].operator == "eq"
    assert reader.requests[3].filters[0].value == "PROV-77"
    assert events == [
        "fetch:6cat-2gcs",
        "raw:6cat-2gcs",
        "quality:6cat-2gcs",
        "fetch:qmzu-gj57",
        "raw:qmzu-gj57",
        "quality:qmzu-gj57",
        "fetch:qmzu-gj57",
        "raw:qmzu-gj57",
        "quality:qmzu-gj57",
        "fetch:jbjy-vk9h",
        "raw:jbjy-vk9h",
        "quality:jbjy-vk9h",
    ]
    assert [item[0] for item in writer.commits] == [
        "6cat-2gcs",
        "qmzu-gj57",
        "qmzu-gj57",
        "jbjy-vk9h",
    ]
    assert all(item[3]["full_coverage_claimed"] is False for item in writer.commits)
    assert all(
        item[3]["source_updated_at"] == SOURCE_UPDATED_AT.isoformat() for item in writer.commits
    )

    assert len(result.source_receipts) == 4
    assert all(item.source_updated_at == SOURCE_UPDATED_AT for item in result.source_receipts)
    assert all(item.body_sha256 and item.manifest_hash for item in result.source_receipts)
    assert len(result.graph.projection.records) == 2
    assert len(result.graph.projection.relationships) == 1
    assert result.graph.projection.relationships[0].relationship_type == (
        "SOURCE_PROCUREMENT_COUNTERPARTY"
    )
    assert result.graph.receipt.name_only_auto_merge is False
    assert result.graph.receipt.candidate_auto_usable is False
    assert all(item.review_status == "review_required" for item in result.graph.pattern_signals)
    assert result.cleanup.status == "clean"
    assert not list(scratch_root.iterdir())
    assert len(result.plan.requests) == 4
    assert len(result.plan.to_dict()["requests"]) == 4
    assert len(result.receipt.to_dict()["source_receipt_ids"]) == 4

    safe = json.dumps(result.to_safe_dict(identifier_key=KEY), sort_keys=True)
    assert "900111222" not in safe
    assert "PROV-77" not in safe


def test_exact_provider_identity_survives_missing_supersociedades_profile(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    result, _reader, _writer, _events, scratch_root = _run(
        tmp_path,
        profile_rows=[],
        quality_gate=EmptyProfileQualityGate(events),
    )

    assert result.graph.receipt.company_row_count == 0
    assert result.graph.receipt.provider_registry_row_count == 2
    assert result.graph.receipt.bridge_count == 1
    assert len(result.graph.projection.records) == 2
    assert len(result.graph.projection.relationships) == 1
    assert {signal.reason_code for signal in result.graph.pattern_signals} >= {
        "supersociedades_profile_not_observed"
    }
    assert all(signal.review_status == "review_required" for signal in result.graph.pattern_signals)
    assert result.cleanup.status == "clean"
    assert not list(scratch_root.iterdir())

    safe = json.dumps(result.to_safe_dict(identifier_key=KEY), sort_keys=True)
    assert "900111222" not in safe
    assert "PROV-77" not in safe


def test_replaying_same_recorded_revisions_is_idempotent(tmp_path: Path) -> None:
    first, *_ = _run(tmp_path / "first")
    second, *_ = _run(tmp_path / "second")

    assert first.receipt.run_id == second.receipt.run_id
    assert first.receipt.receipt_hash == second.receipt.receipt_hash
    assert first.graph.receipt.receipt_hash == second.graph.receipt.receipt_hash
    assert [item.body_sha256 for item in first.source_receipts] == [
        item.body_sha256 for item in second.source_receipts
    ]


def test_quality_failure_cleans_registered_scratch_and_does_not_make_graph(tmp_path: Path) -> None:
    with pytest.raises(ContractViolation) as captured:
        _run(tmp_path, quality_gate=FailBridgeQualityGate([]))

    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_QUALITY_NOT_RELEASABLE"
    scratch_root = tmp_path / "scratch"
    assert scratch_root.is_dir()
    assert not list(scratch_root.iterdir())


def test_response_host_fails_closed(tmp_path: Path) -> None:
    activation = load_activation_policy(ACTIVATION_PATH)
    response = replace(
        _response(
            "6cat-2gcs",
            ASSET_IDS["6cat-2gcs"],
            [_profile_row()],
            tmp_path / "scratch",
        ),
        url="https://example.invalid/resource/6cat-2gcs.json",
    )
    reader = RecordedReader({"6cat-2gcs": response, "jbjy-vk9h": response}, [])
    with pytest.raises(ContractViolation) as captured:
        run_company_counterparty(
            CompanyCounterpartyRequest(
                request_id="company-counterparty-recorded-0002",
                company_nit="900111222",
                period_start=datetime(2024, 1, 1).date(),
                period_end=datetime(2024, 12, 31).date(),
            ),
            activation=activation,
            source_reader=reader,
            raw_writer=RecordingRawWriter([]),
            quality_gate=PassQualityGate([]),
            identifier_key=KEY,
            scratch_root=tmp_path / "scratch",
        )
    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_SOURCE_URL"


def test_response_personal_columns_fail_closed(tmp_path: Path) -> None:
    activation = load_activation_policy(ACTIVATION_PATH)
    response = _response(
        "6cat-2gcs",
        ASSET_IDS["6cat-2gcs"],
        [{**_profile_row(), "correo": "not-retained"}],
        tmp_path / "scratch",
    )
    reader = RecordedReader({"6cat-2gcs": response, "jbjy-vk9h": response}, [])
    with pytest.raises(ContractViolation) as captured:
        run_company_counterparty(
            CompanyCounterpartyRequest(
                request_id="company-counterparty-recorded-0003",
                company_nit="900111222",
                period_start=datetime(2024, 1, 1).date(),
                period_end=datetime(2024, 12, 31).date(),
            ),
            activation=activation,
            source_reader=reader,
            raw_writer=RecordingRawWriter([]),
            quality_gate=PassQualityGate([]),
            identifier_key=KEY,
            scratch_root=tmp_path / "scratch",
        )
    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_PERSONAL_FIELD"


def test_response_rows_are_raw_preserved_before_filter_mismatch_is_rejected(tmp_path: Path) -> None:
    activation = load_activation_policy(ACTIVATION_PATH)
    scratch_root = tmp_path / "scratch"
    events: list[str] = []
    wrong_profile = _response(
        "6cat-2gcs",
        ASSET_IDS["6cat-2gcs"],
        [{**_profile_row(), "nit": "899999999"}],
        scratch_root,
    )
    reader = RecordedReader({"6cat-2gcs": wrong_profile}, events)
    writer = RecordingRawWriter(events)

    with pytest.raises(ContractViolation) as captured:
        run_company_counterparty(
            CompanyCounterpartyRequest(
                request_id="company-counterparty-filter-mismatch-0001",
                company_nit="900111222",
                period_start=datetime(2024, 1, 1).date(),
                period_end=datetime(2024, 12, 31).date(),
            ),
            activation=activation,
            source_reader=reader,
            raw_writer=writer,
            quality_gate=PassQualityGate(events),
            identifier_key=KEY,
            scratch_root=scratch_root,
        )

    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_SOURCE_FILTER_MISMATCH"
    assert events == ["fetch:6cat-2gcs", "raw:6cat-2gcs"]
    assert [item[0] for item in writer.commits] == ["6cat-2gcs"]
    assert not list(scratch_root.iterdir())


def test_reverse_provider_response_is_exactly_code_verified_after_raw_preservation(
    tmp_path: Path,
) -> None:
    wrong_reverse = {**_provider_registry_row(), "codigo": "OTHER-88", ":id": "provider-record-2"}

    with pytest.raises(ContractViolation) as captured:
        _run(tmp_path, provider_reverse_rows=[wrong_reverse])

    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_SOURCE_FILTER_MISMATCH"
    scratch_root = tmp_path / "scratch"
    assert not (scratch_root / "qmzu-gj57.part").exists()


def test_reverse_provider_rows_surface_bounded_nit_collision_without_raw_identifiers(
    tmp_path: Path,
) -> None:
    other_assignment = {
        **_provider_registry_row(),
        ":id": "provider-record-2",
        "nit": "899999888",
        "nombre": "Other Provider",
    }
    with pytest.raises(ContractViolation) as captured:
        _run(
            tmp_path,
            provider_reverse_rows=[_provider_registry_row(), other_assignment],
        )

    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_PROVIDER_CODE_COLLISION"
    assert "PROV-77" not in str(captured.value)
    assert "899999888" not in str(captured.value)
    scratch_root = tmp_path / "scratch"
    assert not list(scratch_root.iterdir())


@pytest.mark.parametrize(
    ("date_literal", "error_code"),
    [
        ("2025-01-01", "COMPANY_COUNTERPARTY_SOURCE_FILTER_MISMATCH"),
        ("2024-04-02garbage", "COMPANY_COUNTERPARTY_SOURCE_DATE_INVALID"),
    ],
)
def test_contract_rows_are_date_verified_after_raw_preservation(
    tmp_path: Path,
    date_literal: str,
    error_code: str,
) -> None:
    wrong_contract = {**_procurement_row(), "fecha_de_firma": date_literal}

    with pytest.raises(ContractViolation) as captured:
        _run(tmp_path, contract_rows=[wrong_contract])

    assert captured.value.to_error_detail().code == error_code
    assert not list((tmp_path / "scratch").iterdir())
