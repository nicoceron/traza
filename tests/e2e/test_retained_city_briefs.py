"""Isolated real retained GeoParquet, P05 ownership/recovery and P18 rendering."""

import io
import shutil
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

from apps.api.tests.conftest import api_bundle as api_bundle
from apps.api.tests.test_geo_routes import published_service
from pypdf import PdfReader
from tests.e2e.asgi_client import ASGIClient as TestClient

from cpdi_api import create_app
from cpdi_contracts import MutationContext, ReadContext, canonical_json_hash
from cpdi_contracts.geo_briefs import CreateCityBriefWorkRequest
from cpdi_contracts.source_operations import CapabilityDecisionCommand
from cpdi_contracts.workflows import (
    IssueWorkReport,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkScope,
)
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_reports import CaseReportExecution, CaseReportService


def ctx(actor, key):
    return MutationContext(
        trace_id="city-brief-test",
        tenant_id="tenant-a",
        principal_id=actor,
        purpose_code="isolated_test",
        idempotency_key=key,
    )


def setup(bundle, tmp_path):
    manifest, service = published_service(tmp_path)
    client = TestClient(
        create_app(
            bundle.settings.model_copy(update={"max_request_bytes": 60_000}),
            replace(bundle.services, city_geo=service),
        )
    )
    actor = client.get("/v1/me", headers=bundle.auth).json()["principal_id"]
    request = {
        "kind": "city",
        "title": "Análisis de dos lugares de prueba",
        "question": "¿Qué población censal se retuvo por selección?",
        "selections": [
            {
                "label": label,
                "layer_id": manifest.layer_id,
                "revision_id": manifest.revision_id,
                "circle": {"lon": lon, "lat": lat, "radius_m": "250"},
                "filters": {},
                "related_revisions": {},
            }
            for label, lon, lat in [
                ("Lugar A", "-74.0795", "4.6105"),
                ("Lugar B", "-74.05", "4.65"),
            ]
        ],
    }
    preview = client.post("/v1/geo-briefs/preview", json=request, headers=bundle.auth)
    assert preview.status_code == 200, preview.text
    command = CreateCityBriefWorkRequest(
        title=request["title"],
        city_brief=request,
        preview_sha256=preview.json()["sha256"],
        content=WorkContent(
            owner=actor,
            scope=WorkScope(question=request["question"], geography="Bogotá", as_of="2026-09-30"),
        ),
    ).model_dump(mode="json")
    return client, service, actor, preview.json(), command


def test_city_save_readback_replay_after_source_pruning_and_withdrawal(api_bundle, tmp_path):
    client, _service, _actor, preview, body = setup(api_bundle, tmp_path)
    headers = {**api_bundle.auth, "Idempotency-Key": str(uuid4())}
    response = client.post("/v1/geo-briefs", json=body, headers=headers)
    assert response.status_code == 201, response.text
    work = response.json()
    assert work["evidence"][0]["payload"] == preview
    assert (
        next(row for row in preview["comparison"] if row["name"] == "persons")["difference"]
        == "100.0"
    )
    # The accepted command and case remain readable without the retained geo files.
    shutil.rmtree(tmp_path / "geo")
    digest = canonical_json_hash({"action": "create", "body": body})
    assert (
        client.get(
            f"/v1/workflow-operations/{headers['Idempotency-Key']}?request_sha256={digest}",
            headers=api_bundle.auth,
        ).json()
        == work
    )
    assert client.post("/v1/geo-briefs", json=body, headers=headers).json() == work
    assert (
        client.get(f"/v1/workflows/{work['case_id']}?revision=1", headers=api_bundle.auth).json()
        == work
    )
    changed = {**body, "preview_sha256": "0" * 64}
    assert client.post("/v1/geo-briefs", json=changed, headers=headers).status_code == 409
    # Cross-tenant read still refuses; possession of source bytes/hash is not authority.
    with api_bundle.state.read(
        ReadContext(trace_id="foreign", tenant_id="tenant-b", principal_id="admin-b")
    ) as session:
        import pytest

        from cpdi_contracts import NotFound

        with pytest.raises(NotFound):
            session.workflows.get(
                work["case_id"],
                ReadContext(trace_id="foreign", tenant_id="tenant-b", principal_id="admin-b"),
                1,
            )


def test_changed_preview_and_mid_capture_withdrawal_leave_no_case(
    api_bundle, tmp_path, monkeypatch
):
    client, service, _actor, _preview, body = setup(api_bundle, tmp_path)
    bad = client.post(
        "/v1/geo-briefs",
        json={**body, "preview_sha256": "0" * 64},
        headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())},
    )
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "GEO_BRIEF_PREVIEW_CHANGED"
    original = service.retained_snapshot
    closed = False

    def close_after_io(selector):
        nonlocal closed
        snapshot = original(selector)
        if not closed:
            closed = True
            admin = ctx("admin-a", "withdraw-during-capture")
            with api_bundle.state.write(admin) as session:
                session.source_operations.decide(
                    "geo:bogota-census-2018",
                    CapabilityDecisionCommand(
                        action="withdraw",
                        reason="Isolated current authority withdrawal",
                        customer_message="Capa retirada en prueba aislada",
                    ),
                    admin,
                    gates=[],
                    index_sha256="a" * 64,
                )
        return snapshot

    monkeypatch.setattr(service, "retained_snapshot", close_after_io)
    denied = client.post(
        "/v1/geo-briefs", json=body, headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())}
    )
    assert denied.status_code == 503, denied.text
    assert client.get("/v1/workflows", headers=api_bundle.auth).json()["items"] == []


def test_city_report_renders_retained_units_method_and_unchanged_input_after_pruning(
    api_bundle, tmp_path
):
    client, _service, actor, preview, body = setup(api_bundle, tmp_path)
    response = client.post(
        "/v1/geo-briefs", json=body, headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())}
    )
    assert response.status_code == 201, response.text
    case = response.json()["case_id"]
    context = ctx(actor, "record-city-decision")
    with api_bundle.state.write(context) as session:
        work = session.workflows.get(case, context)
        content = work.content.model_copy(deep=True)
        content.decision = WorkDecision(
            disposition="needs_information",
            rationale="Solo contexto censal; falta evidencia comercial.",
        )
        work = session.workflows.update(
            case, UpdateWorkRequest(expected_revision=1, content=content), context
        )
    context = ctx(actor, "city-report")
    with api_bundle.state.write(context) as session:
        requested = session.workflows.request_report(
            case, IssueWorkReport(expected_revision=2), context
        )
    api_bundle.state.register_internal_service("report-callback")
    store = LocalFilesystemObjectStore(tmp_path / "report-objects")

    class Clock:
        def now_utc(self):
            return datetime(2026, 10, 2, 12, tzinfo=UTC)

    executor = CaseReportService(
        api_bundle.state, CaseReportExecution(api_bundle.state, store, tmp_path / "render", Clock())
    )
    shutil.rmtree(tmp_path / "geo")
    result = executor.run(str(requested.report_id), context)
    assert result.status == "ready_for_review", result.safe_error_code
    payloads = {}
    for artifact in result.result.artifacts:
        with store.open_reader(artifact.object) as reader:
            payloads[artifact.kind] = reader.read()
    assert set(payloads) == {"html", "pdf", "input_json", "evidence_json"}
    text = payloads["html"].decode()
    assert "100.0 personas" in text and "Personas" in text
    assert preview["sha256"] in text and "no es una estimación de demanda" in text
    pdf_text = "\n".join(
        page.extract_text() for page in PdfReader(io.BytesIO(payloads["pdf"])).pages
    )
    assert "100.0 personas" in pdf_text and "Censo" in pdf_text
    assert b"city-brief/1" in payloads["input_json"]


def test_preview_rechecks_current_principal_after_retained_io(api_bundle, tmp_path, monkeypatch):
    client, service, actor, _preview, body = setup(api_bundle, tmp_path)
    original = service.retained_snapshot
    revoked = False

    def revoke_after_io(selector):
        nonlocal revoked
        result = original(selector)
        if not revoked:
            revoked = True
            context = ctx("admin-a", "revoke-during-geo-preview")
            with api_bundle.state.write(context) as session:
                session.principals.revoke_api_client(actor, context)
        return result

    monkeypatch.setattr(service, "retained_snapshot", revoke_after_io)
    response = client.post(
        "/v1/geo-briefs/preview", json=body["city_brief"], headers=api_bundle.auth
    )
    assert response.status_code == 401, response.text


def test_city_commands_reject_unknown_or_repeated_queries(api_bundle, tmp_path):
    client, _service, _actor, _preview, body = setup(api_bundle, tmp_path)
    for query in ("?revision=1", "?revision=1&revision=1"):
        for path, command in (
            ("/v1/geo-briefs/preview", body["city_brief"]),
            ("/v1/geo-briefs", body),
        ):
            response = client.post(
                path + query,
                json=command,
                headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())},
            )
            assert response.status_code == 400, response.text
            assert response.json()["error"]["code"] == "QUERY_PARAMETER_INVALID"


def test_city_save_rechecks_withdrawal_at_final_write_admission(api_bundle, tmp_path, monkeypatch):
    client, _service, _actor, _preview, body = setup(api_bundle, tmp_path)
    key = str(uuid4())
    original_write = api_bundle.state.write
    withdrawn = False

    @contextmanager
    def close_before_final_write(context):
        nonlocal withdrawn
        if context.idempotency_key == key and not withdrawn:
            withdrawn = True
            admin = ctx("admin-a", "withdraw-at-final-city-admission")
            with original_write(admin) as session:
                session.source_operations.decide(
                    "geo:bogota-census-2018",
                    CapabilityDecisionCommand(
                        action="withdraw",
                        reason="Isolated withdrawal after the last read fence",
                        customer_message="Capa retirada en prueba aislada",
                    ),
                    admin,
                    gates=[],
                    index_sha256="b" * 64,
                )
        with original_write(context) as session:
            yield session

    monkeypatch.setattr(api_bundle.state, "write", close_before_final_write)
    response = client.post(
        "/v1/geo-briefs", json=body, headers={**api_bundle.auth, "Idempotency-Key": key}
    )
    assert withdrawn
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "CAPABILITY_WITHDRAWN"
    assert client.get("/v1/workflows", headers=api_bundle.auth).json()["items"] == []
    digest = canonical_json_hash({"action": "create", "body": body})
    receipt = client.get(
        f"/v1/workflow-operations/{key}?request_sha256={digest}", headers=api_bundle.auth
    )
    assert receipt.status_code == 404
    assert receipt.json()["error"]["code"] == "WORK_OPERATION_NOT_FOUND"
