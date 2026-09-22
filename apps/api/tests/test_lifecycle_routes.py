"""Actual app middleware and P05 capabilities with isolated in-memory report bytes."""

import hashlib
from dataclasses import replace
from datetime import UTC, date, datetime
from http.cookies import SimpleCookie
from io import BytesIO

from fastapi.testclient import TestClient
from pydantic import SecretStr

from cpdi_api import create_app
from cpdi_api.identity_routes import OIDCConfiguration
from cpdi_api.lifecycle_routes import SHARE_COOKIE
from cpdi_contracts import (
    CreateApiClientRequest,
    HashRef,
    MutationContext,
    ObjectRef,
    ReportArtifact,
    ReportResult,
    canonical_json_hash,
)
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    IssueWorkReport,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkEvidence,
    WorkScope,
)


def issued_cookie(response):
    cookies = SimpleCookie(response.headers["set-cookie"])
    return cookies[SHARE_COOKIE].value


ORIGIN = "https://app.example.test"
NOW = datetime(2026, 8, 27, tzinfo=UTC)


def context(key, principal="admin-a"):
    return MutationContext(
        trace_id="lifecycle-test",
        tenant_id="tenant-a",
        principal_id=principal,
        purpose_code="isolated_test",
        idempotency_key=key,
    )


def setup(bundle):
    ctx = context("lifecycle-admin-client")
    with bundle.state.write(ctx) as session:
        client = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Isolated lifecycle", roles=["workspace_admin"]
            ),
            ctx,
        )
    payload = {"label": "Isolated source"}
    ctx = context("lifecycle-work-create")
    with bundle.state.write(ctx) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="relationship",
                title="Isolated review",
                candidate_ids=["company-candidate-" + "a" * 64],
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(
                        question="Review", geography="National", as_of=date(2026, 8, 27)
                    ),
                ),
            ),
            [
                WorkEvidence(
                    evidence_id="isolated",
                    kind="directory",
                    source_identity="test-only",
                    source_revision="test-r1",
                    observed_at=NOW,
                    complete=True,
                    payload=payload,
                    sha256=canonical_json_hash(payload),
                )
            ],
            ctx,
        )
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(disposition="needs_information", rationale="Source unavailable")
    ctx = context("lifecycle-work-review")
    with bundle.state.write(ctx) as session:
        work = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=1, content=content), ctx
        )
    ctx = context("lifecycle-report-issue")
    with bundle.state.write(ctx) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=work.revision), ctx
        )
    contents = b"%PDF-isolated-test"
    digest = HashRef(hex_digest=hashlib.sha256(contents).hexdigest())
    artifact = ReportArtifact(
        kind="pdf",
        object=ObjectRef(
            bucket="test",
            key="test/isolated.pdf",
            sha256=digest,
            size_bytes=len(contents),
            content_type="application/pdf",
        ),
        artifact_hash=digest,
    )
    ctx = context("lifecycle-report-complete", "dagster-callback")
    with bundle.state.write(ctx) as session:
        session.reports.complete(
            ReportResult(
                report_id=report.report_id,
                status="ready_for_review",
                input_hash=digest,
                artifacts=[artifact],
                warnings=[],
                completed_at=NOW,
            ),
            ctx,
        )
    bundle.reports.open_artifact = lambda *_: BytesIO(contents)
    config = OIDCConfiguration(
        issuer="https://identity.example.test",
        client_id="isolated-test",
        client_secret=SecretStr("isolated-provider"),
        cookie_secret=SecretStr("x" * 32),
        public_origin=ORIGIN,
        callback_url=ORIGIN + "/v1/auth/callback",
    )
    app = create_app(bundle.settings, replace(bundle.services, customer_identity=config))
    return (
        app,
        work,
        report,
        {"Authorization": "Bearer " + client.bearer_token.get_secret_value()},
        contents,
    )


def test_real_app_share_origin_cookie_download_revocation_and_private_boundary(api_bundle):
    app, work, report, auth, contents = setup(api_bundle)
    with TestClient(app, base_url=ORIGIN) as client:
        created = client.post(
            f"/v1/lifecycle/cases/{work.case_id}/shares",
            headers={**auth, "Idempotency-Key": "issue-shared-link"},
            json={
                "report_id": str(report.report_id),
                "expected_case_revision": work.revision,
                "title": "External review",
                "audience": "Intended reader",
                "rationale": "Authorized review of the full report",
                "artifact_kinds": ["pdf"],
                "expires_in_hours": 1,
                "full_report_acknowledged": True,
            },
        )
        assert created.status_code == 201, created.text
        secret = created.json()["token"]
        assert client.post("/v1/shared/exchange", json={"token": secret}).status_code == 403
        assert (
            client.post(
                "/v1/shared/exchange",
                json={"token": secret},
                headers={"Origin": "https://evil.test"},
            ).status_code
            == 403
        )
        exchanged = client.post(
            "/v1/shared/exchange", json={"token": secret}, headers={"Origin": ORIGIN}
        )
        assert exchanged.status_code == 200, exchanged.text
        assert {"tenant_id", "case_id", "report_id", "audience"}.isdisjoint(exchanged.json())
        cookie = issued_cookie(exchanged)
        assert cookie and secret != cookie
        assert all(
            flag in exchanged.headers["set-cookie"]
            for flag in ("Secure", "HttpOnly", "SameSite=lax")
        )
        headers = {"Cookie": f"{SHARE_COOKIE}={cookie}"}
        assert client.get("/v1/shared/session", headers=headers).status_code == 200
        assert client.get("/v1/cases", headers=headers).status_code == 401
        assert client.get("/v1/shared/artifacts/html", headers=headers).status_code == 404
        download = client.get("/v1/shared/artifacts/pdf", headers=headers)
        assert download.status_code == 200, download.text
        assert download.content == contents and set(
            download.headers["referrer-policy"].split(", ")
        ) == {"no-referrer"}
        assert download.headers["content-disposition"].startswith("attachment;")
        assert download.headers["cache-control"] == "no-store, private"
        assert client.post("/v1/shared/close", json={}, headers=headers).status_code == 403
        revoked = client.post(
            f"/v1/lifecycle/shares/{created.json()['share']['share_id']}/revoke",
            json={"reason": "The intended review has concluded"},
            headers={**auth, "Idempotency-Key": "revoke-shared-link"},
        )
        assert revoked.status_code == 200, revoked.text
        assert client.get("/v1/shared/artifacts/pdf", headers=headers).status_code == 401
        assert (
            client.post(
                "/v1/shared/close", json={}, headers={**headers, "Origin": ORIGIN}
            ).status_code
            == 200
        )
    schema = app.openapi()
    assert schema["paths"]["/v1/shared/session"]["get"]["security"] == [{"ReportShareSession": []}]


def test_artifact_bytes_verified_and_analyst_cannot_share(api_bundle):
    app, work, report, auth, _ = setup(api_bundle)
    body = {
        "report_id": str(report.report_id),
        "expected_case_revision": work.revision,
        "title": "Retained review",
        "audience": "Intended reviewer",
        "rationale": "Authorized report review",
        "artifact_kinds": ["pdf"],
        "full_report_acknowledged": True,
    }
    with TestClient(app, base_url=ORIGIN) as client:
        assert (
            client.post(
                f"/v1/lifecycle/cases/{work.case_id}/shares",
                json=body,
                headers={**api_bundle.auth, "Idempotency-Key": "denied-share"},
            ).status_code
            == 403
        )
        created = client.post(
            f"/v1/lifecycle/cases/{work.case_id}/shares",
            json=body,
            headers={**auth, "Idempotency-Key": "integrity-share"},
        )
        secret = created.json()["token"]
        exchanged = client.post(
            "/v1/shared/exchange", json={"token": secret}, headers={"Origin": ORIGIN}
        )
        headers = {"Cookie": f"{SHARE_COOKIE}={issued_cookie(exchanged)}"}
        api_bundle.reports.open_artifact = lambda *_: BytesIO(b"modified")
        result = client.get("/v1/shared/artifacts/pdf", headers=headers)
        assert (
            result.status_code == 503
            and result.json()["error"]["code"] == "SHARE_ARTIFACT_INTEGRITY"
        )
