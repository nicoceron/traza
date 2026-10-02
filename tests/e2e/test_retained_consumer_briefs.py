"""Isolated published excerpts through real API/P05/P18 ownership and restart."""

import io
import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from apps.api.tests.conftest import Clock, api_bundle as api_bundle
from pypdf import PdfReader
from tests.e2e.asgi_client import ASGIClient as TestClient

from cpdi_api import create_app
from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import CreateApiClientRequest, MutationContext, canonical_json_hash
from cpdi_contracts.consumer_briefs import (
    ConsumerCarePreview,
    ConsumerCareRequest,
    ConsumerCareSnapshot,
    CreateConsumerCareWorkRequest,
)
from cpdi_contracts.report_views import CreateReportDerivative, SelectReportFields
from cpdi_contracts.source_operations import CapabilityDecisionCommand
from cpdi_contracts.workflows import (
    IssueWorkReport,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkScope,
)
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_reports import CaseReportExecution, CaseReportService, RetainedReportService

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/surveys/enut-care-comparable.json"


def ctx(actor, key, tenant="tenant-a"):
    return MutationContext(
        trace_id="consumer-test",
        tenant_id=tenant,
        principal_id=actor,
        purpose_code="isolated_test",
        idempotency_key=key,
    )


class PublishedFixture:
    """Exact source excerpts only; real full-source replay has its own ops test."""

    def __init__(self):
        self.calls = 0
        self.available = True
        self.raw = json.loads(FIXTURE.read_text())

    def consumer_snapshot(self, request):
        assert self.available, "Retained source unexpectedly read after acceptance"
        self.calls += 1
        request = ConsumerCareRequest.model_validate(request)
        assert request.annex == self.raw["request"]["annex"]
        by_cell = {
            json.loads(raw)["source_locator"]["cell"]: raw
            for raw in self.raw["snapshot"]["cells_json"]
        }
        cells = [by_cell[cell] for cell in request.cells()]
        return ConsumerCareSnapshot(
            **(
                self.raw["snapshot"]
                | {"cells_json": cells, "cells_sha256": canonical_json_hash(cells)}
            )
        )


def setup(bundle):
    service = PublishedFixture()
    client = TestClient(
        create_app(
            bundle.settings.model_copy(update={"max_request_bytes": 60_000}),
            replace(bundle.services, survey_reads=service),
        )
    )
    actor = client.get("/v1/me", headers=bundle.auth).json()["principal_id"]
    request = service.raw["request"]
    response = client.post("/v1/consumer-briefs/preview", json=request, headers=bundle.auth)
    assert response.status_code == 200, response.text
    preview = ConsumerCarePreview.model_validate(response.json())
    body = CreateConsumerCareWorkRequest(
        title=request["title"],
        consumer_brief=request,
        preview_sha256=preview.sha256,
        content=WorkContent(
            owner=actor,
            scope=WorkScope(
                question=request["question"], geography=preview.annex_label, as_of="2026-10-02"
            ),
        ),
    ).model_dump(mode="json")
    return client, service, actor, preview, body


def test_lost_reply_replay_exact_operation_and_two_tenant_authority(api_bundle):
    client, service, _actor, preview, body = setup(api_bundle)
    headers = api_bundle.auth | {"Idempotency-Key": str(uuid4())}
    accepted = client.post("/v1/consumer-briefs", json=body, headers=headers)
    assert accepted.status_code == 201, accepted.text
    work = accepted.json()  # Simulate lost delivery after the server committed.
    service.available = False
    digest = canonical_json_hash({"action": "create", "body": body})
    operation = f"/v1/workflow-operations/{headers['Idempotency-Key']}?request_sha256={digest}"
    assert client.get(operation, headers=api_bundle.auth).json() == work
    assert client.post("/v1/consumer-briefs", json=body, headers=headers).json() == work
    assert (
        client.get(f"/v1/workflows/{work['case_id']}?revision=1", headers=api_bundle.auth).json()
        == work
    )
    assert service.calls == 2
    assert work["evidence"][0]["payload"] == preview.model_dump(mode="json")
    context = ctx("admin-b", "issue-foreign-consumer-client", "tenant-b")
    with api_bundle.state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-b", display_name="Foreign isolated actor", roles=["analyst"]
            ),
            context,
        )
    foreign = {"Authorization": f"Bearer {issued.bearer_token.get_secret_value()}"}
    for path in (
        operation,
        f"/v1/workflows/{work['case_id']}?revision=1",
        f"/v1/workflows/{work['case_id']}/source-impact?revision=1",
    ):
        assert client.get(path, headers=foreign).status_code in (403, 404)
    own_impact = client.get(
        f"/v1/workflows/{work['case_id']}/source-impact?revision=1", headers=api_bundle.auth
    )
    assert own_impact.status_code == 200, own_impact.text
    assert [row["capability_id"] for row in own_impact.json()["capabilities"]] == ["survey_reads"]
    assert not own_impact.json()["unassessed_evidence_ids"]
    assert service.calls == 2
    assert (
        client.post(
            "/v1/consumer-briefs", json=body | {"preview_sha256": "0" * 64}, headers=headers
        ).status_code
        == 409
    )
    service.available = True
    foreign_preview = client.post(
        "/v1/consumer-briefs/preview", json=body["consumer_brief"], headers=foreign
    )
    assert foreign_preview.status_code == 200, foreign_preview.text
    assert foreign_preview.json()["tenant_id"] == "tenant-b"
    assert foreign_preview.json()["principal_id"] != preview.principal_id


@pytest.mark.parametrize("mode", ["withdraw", "revoke"])
def test_final_write_rechecks_current_authority_and_retains_no_case(api_bundle, monkeypatch, mode):
    client, _service, actor, _preview, body = setup(api_bundle)
    key = str(uuid4())
    original_write = api_bundle.state.write
    changed = False

    @contextmanager
    def intervene(context):
        nonlocal changed
        if context.idempotency_key == key and not changed:
            changed = True
            admin = ctx("admin-a", "current-authority-at-write")
            with original_write(admin) as session:
                if mode == "revoke":
                    session.principals.revoke_api_client(actor, admin)
                else:
                    session.source_operations.decide(
                        "survey_reads",
                        CapabilityDecisionCommand(
                            action="withdraw",
                            reason="Isolated final write fence",
                            customer_message="Fuente retirada en prueba",
                        ),
                        admin,
                        gates=[],
                        index_sha256="a" * 64,
                    )
        with original_write(context) as session:
            yield session

    monkeypatch.setattr(api_bundle.state, "write", intervene)
    response = client.post(
        "/v1/consumer-briefs", json=body, headers=api_bundle.auth | {"Idempotency-Key": key}
    )
    assert changed and response.status_code == (401 if mode == "revoke" else 503), response.text
    with api_bundle.state.read(ctx("admin-a", "inspect-empty")) as session:
        assert session.workflows.list(ctx("admin-a", "inspect-empty")).items == []


def test_changed_preview_and_unsupported_filters_do_not_create_case(api_bundle):
    client, _service, _actor, _preview, body = setup(api_bundle)
    response = client.post(
        "/v1/consumer-briefs",
        json=body | {"preview_sha256": "0" * 64},
        headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
    )
    assert (
        response.status_code == 409
        and response.json()["error"]["code"] == "CONSUMER_BRIEF_PREVIEW_CHANGED"
    )
    for path, command in (
        ("/v1/consumer-briefs/preview", body["consumer_brief"]),
        ("/v1/consumer-briefs", body),
    ):
        assert (
            client.post(
                path + "?municipality=11001",
                json=command,
                headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
            ).status_code
            == 400
        )
    assert client.get("/v1/workflows", headers=api_bundle.auth).json()["items"] == []


def test_new_producer_revision_after_review_is_not_accepted_as_the_old_preview(api_bundle):
    client, service, _actor, preview, body = setup(api_bundle)
    # A consistent new retained publication envelope must still require review.
    service.raw["snapshot"]["indicator_revision"] = "e" * 64
    fresh = client.post(
        "/v1/consumer-briefs/preview", json=body["consumer_brief"], headers=api_bundle.auth
    )
    assert fresh.status_code == 200 and fresh.json()["sha256"] != preview.sha256
    response = client.post(
        "/v1/consumer-briefs",
        json=body,
        headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
    )
    assert (
        response.status_code == 409
        and response.json()["error"]["code"] == "CONSUMER_BRIEF_PREVIEW_CHANGED"
    )
    assert client.get("/v1/workflows", headers=api_bundle.auth).json()["items"] == []


def test_generic_workflow_commands_cannot_manufacture_or_rewrite_source_evidence(api_bundle):
    client, service, _actor, _preview, body = setup(api_bundle)
    saved = client.post(
        "/v1/consumer-briefs",
        json=body,
        headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
    )
    assert saved.status_code == 201, saved.text
    work = saved.json()
    service.available = False
    fake = dict(work["evidence"][0])
    fake.update(source_identity="invented:provider", complete=False)
    fake["payload"] = {"schema_version": "consumer-care-brief/1", "invented": True}
    fake["sha256"] = canonical_json_hash(fake["payload"])
    generic = {
        key: value for key, value in body.items() if key not in ("consumer_brief", "preview_sha256")
    }
    for change in (
        {"evidence": [fake]},
        {"payload": fake["payload"]},
        {"source_identity": "invented"},
        {"complete": True},
    ):
        create = client.post(
            "/v1/workflows",
            json=generic | change,
            headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
        )
        update = client.post(
            f"/v1/workflows/{work['case_id']}",
            json={"expected_revision": 1, "content": work["content"]} | change,
            headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
        )
        assert create.status_code in (400, 422), create.text
        assert update.status_code in (400, 422), update.text
    assert (
        client.get(f"/v1/workflows/{work['case_id']}?revision=1", headers=api_bundle.auth).json()
        == work
    )
    assert len(client.get("/v1/workflows", headers=api_bundle.auth).json()["items"]) == 1
    assert service.calls == 2


def test_restart_then_report_reads_exact_revision_without_any_source_service(api_bundle, tmp_path):
    client, service, actor, preview, body = setup(api_bundle)
    saved = client.post(
        "/v1/consumer-briefs",
        json=body,
        headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
    )
    assert saved.status_code == 201, saved.text
    work = saved.json()
    service.available = False
    clock = Clock()
    clock.value += timedelta(minutes=1)

    class Ids:
        def new_uuid(self):
            return str(uuid4())

    restarted = SQLiteApplicationState(
        tmp_path / "app.sqlite", clock=clock, id_factory=Ids(), pepper_file=tmp_path / "pepper"
    )
    restarted.initialize()
    # The new application has no survey capability, yet exact retained reads work.
    restarted_client = TestClient(
        create_app(
            api_bundle.settings,
            replace(api_bundle.services, application_state=restarted, survey_reads=None),
        )
    )
    assert (
        restarted_client.get(
            f"/v1/workflows/{work['case_id']}?revision=1", headers=api_bundle.auth
        ).json()
        == work
    )
    context = ctx(actor, "record-care-decision")
    with restarted.write(context) as session:
        retained = session.workflows.get(work["case_id"], context, 1)
        content = retained.content.model_copy(deep=True)
        content.decision = WorkDecision(
            disposition="needs_information",
            rationale="Contexto publicado; falta investigación de demanda específica.",
        )
        session.workflows.update(
            work["case_id"], UpdateWorkRequest(expected_revision=1, content=content), context
        )
    context = ctx(actor, "care-report")
    with restarted.write(context) as session:
        requested = session.workflows.request_report(
            work["case_id"], IssueWorkReport(expected_revision=2), context
        )
    restarted.register_internal_service("report-callback")
    store = LocalFilesystemObjectStore(tmp_path / "report-objects")

    class ReportClock:
        def now_utc(self):
            return datetime(2026, 10, 2, 12, tzinfo=UTC)

    executor = CaseReportService(
        restarted, CaseReportExecution(restarted, store, tmp_path / "render", ReportClock())
    )
    result = executor.run(str(requested.report_id), context)
    assert result.status == "ready_for_review", result.safe_error_code
    payloads = {}
    for artifact in result.result.artifacts:
        with store.open_reader(artifact.object) as reader:
            payloads[artifact.kind] = reader.read()
    html = payloads["html"].decode()
    pdf = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(payloads["pdf"])).pages)
    # PDF layout inserts line breaks within appendix prose; preserve all content.
    pdf = " ".join(pdf.split())
    for output in (html, pdf):
        assert "97 minutos por participante" in output
        assert "Número de participantes no publicado" in output
        assert "44014.456 miles de personas" in output
        assert "1:37 hh:mm" in output and "10.2 %" in output
        assert "9.9 a 10.6 %" in output
        assert "94 a 100 minutos por participante y día" in output
    assert preview.sha256 in html
    assert b"consumer-care-brief/1" in payloads["input_json"]
    # A selected-field derivative retains the complete source group, including
    # unknown participant counts and every original cell/limitation, after restart.
    views = RetainedReportService(restarted, store)
    field_id = f"evidence:{work['evidence'][0]['evidence_id']}"
    selection = SelectReportFields(
        parent_version=result.version,
        parent_input_sha256=result.result.input_hash.hex_digest,
        field_ids=[field_id],
    )
    excerpt = views.preview(work["case_id"], str(result.report_id), selection, context)
    assert excerpt.fields[0].value["payload"] == preview.model_dump(mode="json")
    derivative_context = ctx(actor, "care-derivative")
    receipt = views.create(
        work["case_id"],
        str(result.report_id),
        CreateReportDerivative(**selection.model_dump(), preview_sha256=excerpt.sha256),
        derivative_context,
    )
    derived = executor.run(receipt.report_id, derivative_context)
    assert derived.status == "ready_for_review", derived.safe_error_code
    reopened = RetainedReportService(restarted, store).view(
        work["case_id"], receipt.report_id, derived.version, context
    )
    assert reopened.fields[0].value["payload"] == preview.model_dump(mode="json")
    for artifact in result.result.artifacts:
        with store.open_reader(artifact.object) as reader:
            assert reader.read() == payloads[artifact.kind]
    assert service.calls == 2
