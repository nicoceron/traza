"""Route authorization and retained-input binding against isolated SQLite/P18 artifacts."""

import hashlib
import io
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_operations_routes import client_for, relationship_case

from cpdi_api import create_app
from cpdi_contracts import HashRef, MutationContext, ObjectRef, ReadContext
from cpdi_contracts.workflows import IssueWorkReport, UpdateWorkRequest, WorkDecision
from cpdi_reports import CaseReportExecution, CaseReportService, RetainedReportService


class IsolatedArtifacts:
    """Object-store port for route tests; P18 tests exercise actual local P03 separately."""

    def __init__(self):
        self.objects = {}

    def put_file(self, path, key, metadata):
        content = path.read_bytes()
        self.objects[key.root] = content
        return ObjectRef(
            bucket="isolated",
            key=key,
            size_bytes=len(content),
            content_type=metadata.content_type,
            sha256=HashRef(hex_digest=hashlib.sha256(content).hexdigest()),
        )

    def open_reader(self, ref):
        return io.BytesIO(self.objects[ref.key.root])


class Clock:
    def now_utc(self):
        return datetime(2026, 8, 27, 12, tzinfo=UTC)


@pytest.fixture
def retained(api_bundle, tmp_path):
    work = relationship_case(api_bundle)
    context = MutationContext(
        trace_id="report-test",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="report-test-update",
    )
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Isolated request only"
    )
    with api_bundle.state.write(context) as session:
        work = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=1, content=content), context
        )
    context = context.model_copy(update={"idempotency_key": "original-report"})
    with api_bundle.state.write(context) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=work.revision), context
        )
    api_bundle.state.register_internal_service("report-callback")
    store = IsolatedArtifacts()
    execute = CaseReportService(
        api_bundle.state, CaseReportExecution(api_bundle.state, store, tmp_path / "pdf", Clock())
    )
    report = execute.run(
        str(report.report_id),
        ReadContext(
            trace_id="report-run", principal_id="admin-a", tenant_id="tenant-a", purpose_code="test"
        ),
    )
    assert report.status == "ready_for_review", report.safe_error_code
    services = replace(
        api_bundle.services,
        report_views=RetainedReportService(api_bundle.state, store),
        case_reports=execute,
    )
    client = TestClient(
        create_app(api_bundle.settings, services), base_url="https://api.example.test"
    )
    return SimpleNamespace(
        client=client,
        work=work,
        report=report,
        store=store,
        base=f"/v1/workflows/{work.case_id}/reports/{report.report_id}",
        body={
            "parent_version": report.version,
            "parent_input_sha256": report.result.input_hash.hex_digest,
            "field_ids": ["scope.question"],
        },
    )


def test_retained_routes_require_authorization_and_exact_version(api_bundle, retained):
    client, path = retained.client, retained.base + f"/view?version={retained.report.version}"
    assert client.get(path).status_code == 401
    response = client.get(path, headers=api_bundle.auth)
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["binding"]["input_sha256"] == retained.report.result.input_hash.hex_digest
    assert value["binding"]["case_revision"] == retained.work.revision
    assert (
        client.get(retained.base + "/view?version=999", headers=api_bundle.auth).status_code == 409
    )
    steward = client_for(api_bundle, "data_steward", "report-steward")
    assert client.get(path, headers=steward).status_code == 403
    assert (
        client.get(
            path.replace(retained.work.case_id, "foreign-case"), headers=api_bundle.auth
        ).status_code
        == 404
    )


@pytest.mark.parametrize(
    "suffix",
    ["", "?version=-1", "?version=head", "?version=1&version=2", "?version=1&tenant_id=tenant-b"],
)
def test_view_rejects_missing_or_ambiguous_version(api_bundle, retained, suffix):
    result = retained.client.get(retained.base + "/view" + suffix, headers=api_bundle.auth)
    assert result.status_code in {400, 422}, result.text


def test_preview_creation_and_receipt_recovery_are_exact_actor_bound(api_bundle, retained):
    client = retained.client
    result = client.post(
        retained.base + "/redaction-preview", json=retained.body, headers=api_bundle.auth
    )
    assert result.status_code == 200, result.text
    preview = result.json()
    assert [value["field_id"] for value in preview["fields"]] == ["scope.question"]
    with api_bundle.state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM report_derivative").fetchone()[0] == 0
    body = {**retained.body, "preview_sha256": preview["sha256"]}
    path = retained.base + "/derivatives"
    assert client.post(path, json=body, headers=api_bundle.auth).status_code == 400
    headers = {**api_bundle.auth, "Idempotency-Key": "route-derivative-0001"}
    created = client.post(path, json=body, headers=headers)
    assert created.status_code == 201, created.text
    receipt = created.json()
    assert client.post(path, json=body, headers=headers).json() == receipt
    direct = client.get(f"/v1/report-derivatives/{receipt['report_id']}", headers=api_bundle.auth)
    assert direct.status_code == 200 and direct.json() == receipt
    operation = (
        "/v1/report-derivative-operations/route-derivative-0001"
        f"?request_sha256={receipt['request_sha256']}"
    )
    assert client.get(operation, headers=api_bundle.auth).json() == receipt
    other = client_for(api_bundle, "analyst", "different-report-actor")
    assert client.get(operation, headers=other).status_code == 409
    assert (
        client.get(operation + "&request_sha256=" + "a" * 64, headers=api_bundle.auth).status_code
        == 400
    )
    changed = client.post(path, json={**body, "field_ids": ["note"]}, headers=headers)
    assert changed.status_code == 409
    with api_bundle.state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM report_derivative").fetchone()[0] == 1


def test_rejected_preview_has_no_receipt_and_cannot_render_or_fetch(api_bundle, retained):
    import uuid

    from cpdi_contracts.report_views import CreateReportDerivative, derivative_request_hash

    key = str(uuid.uuid4())
    body = {**retained.body, "preview_sha256": "a" * 64}
    result = retained.client.post(
        retained.base + "/derivatives",
        json=body,
        headers={**api_bundle.auth, "Idempotency-Key": key},
    )
    assert result.status_code == 409, result.text
    assert result.json()["error"]["code"] == "REPORT_REDACTION_PREVIEW_CHANGED"
    digest = derivative_request_hash(
        retained.work.case_id,
        str(retained.report.report_id),
        CreateReportDerivative.model_validate(body),
    )
    absent = retained.client.get(
        f"/v1/report-derivative-operations/{key}?request_sha256={digest}", headers=api_bundle.auth
    )
    assert absent.status_code == 404
    assert absent.json()["error"]["code"] == "REPORT_DERIVATIVE_OPERATION_NOT_FOUND"
    with api_bundle.state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM report_derivative").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM work_report").fetchone()[0] == 1


def test_bounded_reader_rejects_corrupt_original_without_returning_a_newer_head(
    api_bundle, retained
):
    artifact = next(
        value for value in retained.report.result.artifacts if value.kind == "input_json"
    )
    retained.store.objects[artifact.object.key.root] += b"corrupt"
    result = retained.client.get(
        retained.base + f"/view?version={retained.report.version}", headers=api_bundle.auth
    )
    assert result.status_code != 200
    assert result.json()["error"]["code"] == "REPORT_INPUT_ARTIFACT_INVALID"
