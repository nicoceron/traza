"""Published selections through real private API, P05 receipts and report ownership."""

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
from cpdi_contracts.published_consumer import (
    FAMILIES,
    LIMITATIONS,
    SCOPE_LABEL,
    CreatePublishedWorkRequest,
    PublishedBrief,
    PublishedBriefRequest,
    PublishedCatalog,
    PublishedCell,
    PublishedSnapshot,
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

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/surveys/published-consumer-cells.json"


def context(actor, key, tenant="tenant-a"):
    return MutationContext(
        trace_id="published-test",
        tenant_id=tenant,
        principal_id=actor,
        purpose_code="isolated_test",
        idempotency_key=key,
    )


class SourceExcerpts:
    """Exact source excerpts; complete real registry replay is tested by P22."""

    def __init__(self):
        self.calls = 0
        self.available = True
        self.cells = [
            PublishedCell.from_record(row)
            for row in (json.loads(text) for text in json.loads(FIXTURE.read_text())["cells_json"])
        ]
        self.sources = {
            "survey-discovery": "b" * 64,
            "survey-indicators": "c" * 64,
            "household-indicators": "d" * 64,
        }

    def published_snapshot(self, request):
        assert self.available, "Source read after retained acceptance"
        self.calls += 1
        assert request.cells == [cell.selection for cell in self.cells]
        return PublishedSnapshot(
            registry_revision=request.registry_revision,
            source_revisions=self.sources,
            cells=self.cells,
        )

    def published_catalog(self, query):
        assert self.available
        found = [cell for cell in self.cells if cell.record()["family"] == query.family]
        body = dict(
            schema_version="published-consumer-catalog/1",
            request=query.model_dump(mode="json"),
            registry_revision="a" * 64,
            source_revisions=self.sources,
            families=[
                {
                    "family": family,
                    "count": sum(cell.record()["family"] == family for cell in self.cells),
                }
                for family in FAMILIES
            ],
            questions=[],
            periods=[],
            domains=[],
            cohorts=[],
            items=[
                cell.model_dump(mode="json")
                for cell in found[query.offset : query.offset + query.limit]
            ],
            total=len(found),
            status="published_estimates" if found else "not_materialized",
            limitations=LIMITATIONS,
        )
        return PublishedCatalog(**body, sha256=canonical_json_hash(body))


def setup(bundle):
    source = SourceExcerpts()
    client = TestClient(
        create_app(
            bundle.settings.model_copy(update={"max_request_bytes": 60000}),
            replace(bundle.services, survey_reads=source),
        )
    )
    actor = client.get("/v1/me", headers=bundle.auth).json()["principal_id"]
    request = PublishedBriefRequest(
        title="Selección de consumo",
        question="Contexto de los dominios publicados",
        registry_revision="a" * 64,
        cells=[cell.selection for cell in source.cells],
    )
    response = client.post(
        "/v1/published-consumer-briefs/preview",
        json=request.model_dump(mode="json"),
        headers=bundle.auth,
    )
    assert response.status_code == 200, response.text
    preview = PublishedBrief.model_validate(response.json())
    command = CreatePublishedWorkRequest(
        title=request.title,
        published_brief=request,
        preview_sha256=preview.sha256,
        content=WorkContent(
            owner=actor,
            scope=WorkScope(question=request.question, geography=SCOPE_LABEL, as_of="2026-10-02"),
        ),
    ).model_dump(mode="json")
    return client, source, actor, preview, command


def test_lost_reply_cross_tenant_immutable_replay_and_generic_injection(api_bundle):
    client, source, _actor, preview, command = setup(api_bundle)
    headers = api_bundle.auth | {"Idempotency-Key": str(uuid4())}
    response = client.post("/v1/published-consumer-briefs", json=command, headers=headers)
    assert response.status_code == 201, response.text
    work = response.json()
    source.available = False
    digest = canonical_json_hash({"action": "create", "body": command})
    operation = f"/v1/workflow-operations/{headers['Idempotency-Key']}?request_sha256={digest}"
    assert client.get(operation, headers=api_bundle.auth).json() == work
    assert (
        client.post("/v1/published-consumer-briefs", json=command, headers=headers).json() == work
    )
    assert work["evidence"][0]["payload"] == preview.model_dump(mode="json")
    impact = client.get(
        f"/v1/workflows/{work['case_id']}/source-impact?revision=1", headers=api_bundle.auth
    )
    assert impact.status_code == 200
    assert [row["capability_id"] for row in impact.json()["capabilities"]] == ["survey_reads"]
    foreign_context = context("admin-b", "foreign-published", "tenant-b")
    with api_bundle.state.write(foreign_context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-b", display_name="Foreign published fixture", roles=["analyst"]
            ),
            foreign_context,
        )
    foreign = {"Authorization": f"Bearer {issued.bearer_token.get_secret_value()}"}
    for path in (operation, f"/v1/workflows/{work['case_id']}?revision=1"):
        assert client.get(path, headers=foreign).status_code in (403, 404)
    generic = {
        key: value
        for key, value in command.items()
        if key not in ("published_brief", "preview_sha256")
    }
    for extra in (
        {"evidence": work["evidence"]},
        {"complete": True},
        {"source_identity": "invented"},
        {"payload": preview.model_dump(mode="json")},
    ):
        auth = api_bundle.auth | {"Idempotency-Key": str(uuid4())}
        assert client.post("/v1/workflows", json=generic | extra, headers=auth).status_code in (
            400,
            422,
        )
        assert client.post(
            f"/v1/workflows/{work['case_id']}",
            json={"expected_revision": 1, "content": work["content"]} | extra,
            headers=auth,
        ).status_code in (400, 422)
    assert source.calls == 2


def test_changed_source_envelope_after_preview_refuses_save(api_bundle):
    client, source, _actor, _preview, command = setup(api_bundle)
    source.sources["household-indicators"] = "e" * 64
    response = client.post(
        "/v1/published-consumer-briefs",
        json=command,
        headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 409, response.text
    assert client.get("/v1/workflows", headers=api_bundle.auth).json()["items"] == []


def test_catalog_is_private_and_accepts_only_the_closed_published_scope(api_bundle):
    client, _source, _actor, _preview, _command = setup(api_bundle)
    path = "/v1/published-consumer-briefs/catalog"
    assert client.post(path, json={"family": "ECC"}).status_code in (401, 403)
    result = client.post(path, json={"family": "ECC"}, headers=api_bundle.auth)
    assert result.status_code == 200, result.text
    page = PublishedCatalog.model_validate(result.json())
    assert page.request.family == "ECC" and page.items[0].record()["family"] == "ECC"
    for invalid in ({"family": "invented"}, {"family": "ECC", "municipality": "11001"}):
        assert client.post(path, json=invalid, headers=api_bundle.auth).status_code in (400, 422)
    assert (
        client.post(
            path + "?municipality=11001", json={"family": "ECC"}, headers=api_bundle.auth
        ).status_code
        == 400
    )


@pytest.mark.parametrize("mode", ["withdraw", "revoke"])
def test_current_authority_is_checked_inside_final_writer(api_bundle, monkeypatch, mode):
    client, _source, actor, _preview, command = setup(api_bundle)
    key = str(uuid4())
    original = api_bundle.state.write
    changed = False

    @contextmanager
    def intervene(current):
        nonlocal changed
        if current.idempotency_key == key and not changed:
            changed = True
            admin = context("admin-a", "published-authority-fence")
            with original(admin) as session:
                if mode == "revoke":
                    session.principals.revoke_api_client(actor, admin)
                else:
                    session.source_operations.decide(
                        "survey_reads",
                        CapabilityDecisionCommand(
                            action="withdraw",
                            reason="Isolated test",
                            customer_message="Fuente no disponible",
                        ),
                        admin,
                        gates=[],
                        index_sha256="a" * 64,
                    )
        with original(current) as session:
            yield session

    monkeypatch.setattr(api_bundle.state, "write", intervene)
    response = client.post(
        "/v1/published-consumer-briefs",
        json=command,
        headers=api_bundle.auth | {"Idempotency-Key": key},
    )
    assert response.status_code in (401, 403, 503), response.text
    with api_bundle.state.read(context("admin-a", "inspect-published-fence")) as session:
        assert session.workflows.list(context("admin-a", "inspect-published-fence")).items == []


def test_restart_report_and_complete_derivative_without_source(api_bundle, tmp_path):
    client, source, actor, preview, command = setup(api_bundle)
    response = client.post(
        "/v1/published-consumer-briefs",
        json=command,
        headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 201, response.text
    work = response.json()
    source.available = False
    clock = Clock()
    clock.value += timedelta(minutes=1)

    class Ids:
        def new_uuid(self):
            return str(uuid4())

    state = SQLiteApplicationState(
        tmp_path / "app.sqlite", clock=clock, id_factory=Ids(), pepper_file=tmp_path / "pepper"
    )
    state.initialize()
    read = TestClient(
        create_app(
            api_bundle.settings,
            replace(api_bundle.services, application_state=state, survey_reads=None),
        )
    )
    assert (
        read.get(f"/v1/workflows/{work['case_id']}?revision=1", headers=api_bundle.auth).json()
        == work
    )
    mutation = context(actor, "published-decision")
    with state.write(mutation) as session:
        retained = session.workflows.get(work["case_id"], mutation, 1)
        content = retained.content.model_copy(deep=True)
        content.decision = WorkDecision(
            disposition="needs_information",
            rationale="Celdas independientes; demanda no establecida.",
        )
        session.workflows.update(
            work["case_id"], UpdateWorkRequest(expected_revision=1, content=content), mutation
        )
    mutation = context(actor, "published-report")
    with state.write(mutation) as session:
        requested = session.workflows.request_report(
            work["case_id"], IssueWorkReport(expected_revision=2), mutation
        )
    state.register_internal_service("report-callback")
    store = LocalFilesystemObjectStore(tmp_path / "report-objects")

    class ReportClock:
        def now_utc(self):
            return datetime(2026, 10, 2, 12, tzinfo=UTC)

    executor = CaseReportService(
        state, CaseReportExecution(state, store, tmp_path / "render", ReportClock())
    )
    result = executor.run(str(requested.report_id), mutation)
    assert result.status == "ready_for_review", result.safe_error_code
    payloads = {}
    for artifact in result.result.artifacts:
        with store.open_reader(artifact.object) as stream:
            payloads[artifact.kind] = stream.read()
    html = payloads["html"].decode()
    pdf = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(payloads["pdf"])).pages)
    for output in (html, pdf):
        text = " ".join(output.split())
        for family in (
            "ECC",
            "ENUT",
            "ENLEC",
            "ENPH",
            "ENTIC Hogares",
            "ECV",
            "EGIT",
            "EMICRON",
            "Multipurpose",
        ):
            assert family in text
        assert "511 minutos por participante" in text
        assert "miles de COP por hogar adquirente" in text
        assert "no constituye una comparación" in text
    assert preview.sha256 in html
    assert b"published-consumer-brief/1" in payloads["input_json"]
    views = RetainedReportService(state, store)
    selection = SelectReportFields(
        parent_version=result.version,
        parent_input_sha256=result.result.input_hash.hex_digest,
        field_ids=[f"evidence:{work['evidence'][0]['evidence_id']}"],
    )
    excerpt = views.preview(work["case_id"], str(result.report_id), selection, mutation)
    assert excerpt.fields[0].value["payload"] == preview.model_dump(mode="json")
    derivative_context = context(actor, "published-derivative")
    receipt = views.create(
        work["case_id"],
        str(result.report_id),
        CreateReportDerivative(**selection.model_dump(), preview_sha256=excerpt.sha256),
        derivative_context,
    )
    derived = executor.run(receipt.report_id, derivative_context)
    assert derived.status == "ready_for_review", derived.safe_error_code
    reopened = RetainedReportService(state, store).view(
        work["case_id"], receipt.report_id, derived.version, mutation
    )
    assert reopened.fields[0].value["payload"] == preview.model_dump(mode="json")
    for artifact in result.result.artifacts:
        with store.open_reader(artifact.object) as stream:
            assert stream.read() == payloads[artifact.kind]
    assert source.calls == 2
