"""Normal lifecycle API/P05/P03/P18 retention and post-I/O authority checks."""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from apps.api.tests.conftest import api_bundle as api_bundle
from apps.api.tests.test_operations_routes import client_for, relationship_case
from pydantic import SecretStr
from tests.e2e.asgi_client import ASGIClient as TestClient

from cpdi_api import OIDCConfiguration, create_app
from cpdi_contracts import MutationContext, ReadContext
from cpdi_contracts.workflows import IssueWorkReport, UpdateWorkRequest, WorkDecision
from cpdi_object_store import LocalFilesystemObjectStore, ReportArtifactPurgeStore
from cpdi_reports import (
    CaseReportExecution,
    CaseReportService,
    P05ReportStateGateway,
    ReportPublication,
    ReportReadService,
    ReportRetentionService,
)


class Clock:
    def now_utc(self):
        return datetime(2026, 8, 27, 12, tzinfo=UTC)


@pytest.fixture
def report_retention(api_bundle, tmp_path):
    work = relationship_case(api_bundle)
    context = MutationContext(
        trace_id="report-retention",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="report-retention-case",
    )
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Isolated report fixture"
    )
    with api_bundle.state.write(context) as session:
        work = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=1, content=content), context
        )
    context = context.model_copy(update={"idempotency_key": "report-retention-report"})
    with api_bundle.state.write(context) as session:
        pending = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=work.revision), context
        )
    api_bundle.state.register_internal_service("report-callback")
    store = LocalFilesystemObjectStore(tmp_path / "reports")
    executor = CaseReportService(
        api_bundle.state, CaseReportExecution(api_bundle.state, store, tmp_path / "pdf", Clock())
    )
    report = executor.run(
        str(pending.report_id),
        ReadContext(
            **context.model_dump(exclude={"idempotency_key", "expected_version", "reason"})
        ),
    )
    assert report.status == "ready_for_review"
    owner = ReportRetentionService(
        api_bundle.state,
        ReportArtifactPurgeStore(
            LocalFilesystemObjectStore(tmp_path / "reports", purgeable_prefixes=("reports/",))
        ),
        ReportPublication(api_bundle.state),
        store,
    )
    services = replace(
        api_bundle.services,
        report_retention=owner,
        case_reports=executor,
        reports=ReportReadService(P05ReportStateGateway(api_bundle.state), store),
        customer_identity=OIDCConfiguration(
            issuer="https://identity.example.test",
            client_id="isolated-test",
            client_secret=SecretStr("isolated-provider"),
            cookie_secret=SecretStr("x" * 32),
            public_origin="https://app.example.test",
            callback_url="https://app.example.test/v1/auth/callback",
        ),
    )
    client = TestClient(
        create_app(api_bundle.settings, services), base_url="https://api.example.test"
    )
    return SimpleNamespace(
        client=client,
        report=report,
        work=work,
        store=store,
        owner=owner,
        auth=client_for(api_bundle, "workspace_admin", "retention-api-manager"),
    )


def restrict(env):
    result = env.client.post(
        f"/v1/lifecycle/cases/{env.work.case_id}",
        json={
            "expected_version": 0,
            "access": "restricted",
            "retain_until": "2026-01-01T00:00:00Z",
            "reason": "The isolated report retention period ended.",
        },
        headers={**env.auth, "Idempotency-Key": "retention-api-restrict"},
    )
    assert result.status_code == 200, result.text


def test_retention_actual_family_admission_recovery_and_separate_removal(
    api_bundle, report_retention
):
    env = report_retention
    path = f"/v1/lifecycle/reports/{env.report.report_id}"
    assert env.client.get(path + "/retention-plan", headers=api_bundle.auth).status_code == 403
    assert (
        env.client.get(path + "/retention-plan?tenant_id=tenant-b", headers=env.auth).status_code
        == 400
    )
    restrict(env)
    listing = env.client.get(f"/v1/lifecycle/cases/{env.work.case_id}/reports", headers=env.auth)
    assert listing.status_code == 200 and listing.json()["items"][0]["report_id"] == str(
        env.report.report_id
    )
    plan = env.client.get(path + "/retention-plan", headers=env.auth)
    assert plan.status_code == 200 and not plan.json()["blockers"]
    body = {
        "plan_sha256": plan.json()["sha256"],
        "confirm_report_id": str(env.report.report_id),
        "reason": "Remove the exact isolated expired report artifacts.",
    }
    headers = {**env.auth, "Idempotency-Key": "retention-api-admit"}
    accepted = env.client.post(path + "/retire", json=body, headers=headers)
    assert accepted.status_code == 200, accepted.text
    receipt = accepted.json()
    assert "no-store" in accepted.headers["cache-control"]
    assert all(env.store.exists(a.object.key) for a in env.report.result.artifacts)
    assert env.client.post(path + "/retire", json=body, headers=headers).json() == receipt
    operation = (
        "/v1/lifecycle/report-operations/retention-api-admit?request_sha256="
        + receipt["request_sha256"]
    )
    assert env.client.get(operation, headers=env.auth).json() == receipt
    another = client_for(api_bundle, "workspace_admin", "different-retention-manager")
    assert env.client.get(operation, headers=another).status_code == 409
    status = "/v1/lifecycle/report-removals/" + receipt["sha256"]
    assert not env.client.get(status, headers=env.auth).json()["completed"]
    response = env.client.post(
        status + "/resume", json={}, headers={**env.auth, "Idempotency-Key": "retention-api-resume"}
    )
    assert response.status_code == 200 and response.json()["completed"], response.text
    assert not any(env.store.exists(a.object.key) for a in env.report.result.artifacts)
    assert env.client.get(status, headers=env.auth).json() == response.json()
    assert (
        env.client.post(
            status + "/resume",
            json={},
            headers={**env.auth, "Idempotency-Key": "retention-api-resume-2"},
        ).json()
        == response.json()
    )


def test_download_rechecks_case_authority_after_object_io(
    api_bundle, report_retention, monkeypatch
):
    env = report_retention
    original = env.store.open_reader

    def read_then_restrict(reference):
        reader = original(reference)
        restrict(env)
        return reader

    monkeypatch.setattr(env.store, "open_reader", read_then_restrict)
    result = env.client.get(f"/v1/reports/{env.report.report_id}/artifacts/pdf", headers=env.auth)
    assert result.status_code == 404, result.text
    assert b"%PDF" not in result.content


@pytest.mark.parametrize("shared", [False, True])
def test_download_after_admission_and_case_reopen_is_still_permanently_unavailable(
    api_bundle, report_retention, monkeypatch, shared
):
    from apps.api.tests.test_lifecycle_routes import ORIGIN, issued_cookie

    SHARE_COOKIE = "__Host-cpdi-share"
    from cpdi_contracts.lifecycle import LifecycleCommand
    from cpdi_contracts.report_retention import RetireReportFamily

    env = report_retention
    path = f"/v1/reports/{env.report.report_id}/artifacts/pdf"
    headers = env.auth
    if shared:
        created = env.client.post(
            f"/v1/lifecycle/cases/{env.work.case_id}/shares",
            json={
                "report_id": str(env.report.report_id),
                "expected_case_revision": env.work.revision,
                "title": "Isolated shared report",
                "audience": "Synthetic reader",
                "rationale": "Authorized isolated review",
                "artifact_kinds": ["pdf"],
                "full_report_acknowledged": True,
            },
            headers={**env.auth, "Idempotency-Key": "retention-share"},
        )
        assert created.status_code == 201, created.text
        exchanged = env.client.post(
            "/v1/shared/exchange",
            json={"token": created.json()["token"]},
            headers={"Origin": ORIGIN},
        )
        assert exchanged.status_code == 200, exchanged.text
        path, headers = (
            "/v1/shared/artifacts/pdf",
            {"Cookie": f"{SHARE_COOKIE}={issued_cookie(exchanged)}"},
        )
    original = env.store.open_reader
    triggered = False

    def read_then_admit(reference):
        nonlocal triggered
        reader = original(reference)
        if triggered:
            return reader
        triggered = True
        restrict(env)
        reads = ReadContext(
            trace_id="retention-race",
            principal_id="admin-a",
            tenant_id="tenant-a",
            purpose_code="test",
        )
        plan = env.owner.plan(str(env.report.report_id), reads)
        ctx = MutationContext(
            trace_id="retention-race",
            principal_id="admin-a",
            tenant_id="tenant-a",
            purpose_code="test",
            idempotency_key="race-removal-admission",
        )
        env.owner.retire(
            str(env.report.report_id),
            RetireReportFamily(
                plan_sha256=plan.sha256,
                confirm_report_id=str(env.report.report_id),
                reason="Remove this isolated exact family.",
            ),
            ctx,
        )
        ctx = ctx.model_copy(update={"idempotency_key": "race-reopen-case"})
        with api_bundle.state.write(ctx) as session:
            session.lifecycle.update(
                env.work.case_id,
                LifecycleCommand(
                    expected_version=1,
                    access="active",
                    retain_until=None,
                    reason="Reopen only the case metadata.",
                ),
                ctx,
            )
        return reader

    monkeypatch.setattr(env.store, "open_reader", read_then_admit)
    result = env.client.get(path, headers=headers)
    assert triggered and result.status_code in {401, 404}, result.text
    assert b"%PDF" not in result.content
