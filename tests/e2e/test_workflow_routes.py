"""Private API journeys against isolated SQLite and object storage."""

from dataclasses import replace
from datetime import UTC, datetime

from apps.api.tests.conftest import api_bundle as api_bundle
from tests.e2e.asgi_client import ASGIClient as TestClient

from cpdi_api import create_app
from cpdi_contracts.workflows import WorkContent, WorkScope

CANDIDATE = "company-candidate-" + "a" * 64


class Directory:
    calls = 0

    def lookup_candidate(self, candidate_id):
        self.calls += 1
        assert candidate_id == CANDIDATE
        return {
            "candidate_id": candidate_id,
            "name": "Isolated test subject",
            "nit_base": "test-private",
            "calculated_check_digit": "0",
            "revision_id": "isolated-r1",
            "observed_at": "2026-08-27T00:00:00Z",
        }


def setup(api_bundle):
    directory = Directory()
    services = replace(api_bundle.services, company_directory=directory)
    client = TestClient(create_app(api_bundle.settings, services))
    principal = client.get("/v1/me", headers=api_bundle.auth).json()["principal_id"]
    content = WorkContent(
        owner=principal,
        scope=WorkScope(question="Isolated review", geography="National", as_of="2026-08-27"),
    )
    body = {
        "kind": "relationship",
        "title": "Test workflow",
        "content": content.model_dump(mode="json"),
        "candidate_ids": [CANDIDATE],
    }
    return client, directory, body


def headers(api_bundle, key):
    return {**api_bundle.auth, "Idempotency-Key": key}


def test_create_source_resolution_replay_update_and_read(api_bundle):
    client, directory, body = setup(api_bundle)
    response = client.post(
        "/v1/workflows", json=body, headers=headers(api_bundle, "create-workflow-1")
    )
    assert response.status_code == 201, response.text
    work = response.json()
    assert "test-private" not in response.text
    replay = client.post(
        "/v1/workflows", json=body, headers=headers(api_bundle, "create-workflow-1")
    )
    assert replay.json() == work and directory.calls == 1
    work["content"]["decision"].update(
        disposition="needs_information", rationale="Required ownership source unavailable"
    )
    update = {"expected_revision": 1, "content": work["content"]}
    changed = client.post(
        f"/v1/workflows/{work['case_id']}",
        json=update,
        headers=headers(api_bundle, "update-workflow-1"),
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["revision"] == 2
    assert (
        client.get(f"/v1/workflows/{work['case_id']}?revision=1", headers=api_bundle.auth).json()[
            "content"
        ]["decision"]["disposition"]
        == "pending"
    )
    assert (
        client.post(
            f"/v1/workflows/{work['case_id']}",
            json=update,
            headers=headers(api_bundle, "update-workflow-2"),
        ).status_code
        == 409
    )
    assert (
        client.get("/v1/workflows?limit=1", headers=api_bundle.auth).json()["items"][0]["revision"]
        == 2
    )
    assert client.get(f"/v1/workflows/{work['case_id']}").status_code == 401


def test_client_cannot_supply_authoritative_evidence(api_bundle):
    client, directory, body = setup(api_bundle)
    body["evidence"] = [{"fake": "official"}]
    result = client.post(
        "/v1/workflows", json=body, headers=headers(api_bundle, "forged-workflow-1")
    )
    assert result.status_code == 422 and directory.calls == 0


def test_report_renders_retains_and_downloads_after_restart(api_bundle, tmp_path):
    from cpdi_object_store import LocalFilesystemObjectStore
    from cpdi_reports import (
        CaseReportExecution,
        CaseReportService,
        P05ReportStateGateway,
        ReportReadService,
    )

    class Clock:
        def now_utc(self):
            return datetime(2026, 8, 27, tzinfo=UTC)

    api_bundle.state.register_internal_service("report-callback")
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    executor = CaseReportExecution(api_bundle.state, store, tmp_path / "reports", Clock())
    services = replace(
        api_bundle.services,
        company_directory=Directory(),
        case_reports=CaseReportService(api_bundle.state, executor),
        reports=ReportReadService(P05ReportStateGateway(api_bundle.state), store),
    )
    client = TestClient(create_app(api_bundle.settings, services))
    _, _, body = setup(api_bundle)
    created = client.post(
        "/v1/workflows", json=body, headers=headers(api_bundle, "report-workflow-1")
    )
    assert created.status_code == 201, created.text
    work = created.json()
    work["content"]["decision"].update(
        disposition="needs_information", rationale="Ownership unknown; no clearance"
    )
    work["content"]["note"] = "<script>untrusted()</script>"
    saved = client.post(
        f"/v1/workflows/{work['case_id']}",
        json={"expected_revision": 1, "content": work["content"]},
        headers=headers(api_bundle, "report-review-001"),
    )
    assert saved.status_code == 200, saved.text
    queued = client.post(
        f"/v1/workflows/{work['case_id']}/reports",
        json={"expected_revision": 2},
        headers=headers(api_bundle, "report-request-1"),
    )
    assert queued.status_code == 202, queued.text
    report_id = queued.json()["report_id"]
    rendered = client.post(
        f"/v1/workflows/{work['case_id']}/reports/{report_id}/execute",
        json={},
        headers=headers(api_bundle, "report-execution-1"),
    )
    assert rendered.status_code == 200, rendered.text
    assert rendered.json()["status"] == "ready_for_review", rendered.text
    # Recompose the app/read service to prove there is no in-memory artifact dependency.
    reopened = TestClient(
        create_app(
            api_bundle.settings,
            replace(
                services,
                reports=ReportReadService(
                    P05ReportStateGateway(api_bundle.state),
                    LocalFilesystemObjectStore(tmp_path / "objects"),
                ),
            ),
        )
    )
    html = reopened.get(f"/v1/reports/{report_id}/artifacts/html", headers=api_bundle.auth)
    pdf = reopened.get(f"/v1/reports/{report_id}/artifacts/pdf", headers=api_bundle.auth)
    assert html.status_code == pdf.status_code == 200
    assert (
        "Ownership unknown" in html.text
        and "&lt;script&gt;" in html.text
        and "<script>" not in html.text
    )
    assert pdf.content.startswith(b"%PDF-")
    assert reopened.get(f"/v1/reports/{report_id}/artifacts/pdf").status_code == 401
    repeated = client.post(
        f"/v1/workflows/{work['case_id']}/reports/{report_id}/execute",
        json={},
        headers=headers(api_bundle, "report-execution-2"),
    )
    assert repeated.json() == rendered.json()
