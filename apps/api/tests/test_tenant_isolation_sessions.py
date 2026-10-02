"""Normal P05 membership/session revocation, distinct from external OIDC acceptance."""

from dataclasses import replace
from uuid import uuid4

from fastapi.testclient import TestClient
from tenant_isolation_support import ORIGIN, assert_refused, context, private_rows, work
from test_report_views import retained

from cpdi_api import create_app
from cpdi_api.identity_routes import SESSION_COOKIE, OIDCConfiguration
from cpdi_contracts import ReadContext, canonical_json_hash
from cpdi_contracts.identity import InviteMember, UpdateMember, VerifiedIdentity
from cpdi_reports import P05ReportStateGateway, ReportReadService, RetainedReportService

__all__ = ["retained"]


def login(bundle, tenant, admin, claims, invitation=None):
    if invitation is None:
        ctx = context(tenant, admin)
        with bundle.state.write(ctx) as session:
            invitation = session.identity.invite(
                InviteMember(email=claims.email, role="analyst"), ctx
            )
    token = invitation.token.get_secret_value()
    with bundle.state.read(ReadContext(trace_id="isolation-login")) as session:
        target = session.identity.login_target(claims, invite_token=token, tenant_id=tenant)
    ctx = context(tenant, target.principal_id)
    with bundle.state.write(ctx) as session:
        return session.identity.complete_login(claims, ctx, invite_token=token, tenant_id=tenant)


def test_same_provider_subject_two_memberships_session_logout_and_membership_revocation(
    api_bundle, retained
):
    other = work(api_bundle)
    claims = VerifiedIdentity(
        issuer="https://identity.example.test",
        subject="same-isolated-subject",
        email="isolation@example.test",
        email_verified=True,
    )
    first = login(api_bundle, "tenant-a", "admin-a", claims)
    second = login(api_bundle, "tenant-b", "admin-b", claims)
    config = OIDCConfiguration(
        issuer=claims.issuer,
        client_id="isolated-client",
        client_secret="isolated-secret",  # noqa: S106
        cookie_secret="isolated-cookie-secret-" * 3,
        public_origin=ORIGIN,
        callback_url=ORIGIN + "/v1/auth/callback",
    )
    services = replace(
        api_bundle.services,
        customer_identity=config,
        reports=ReportReadService(P05ReportStateGateway(api_bundle.state), retained.store),
        report_views=RetainedReportService(api_bundle.state, retained.store),
    )
    app = create_app(
        api_bundle.settings.model_copy(
            update={"max_request_bytes": 262144, "cors_allowed_origins": [ORIGIN]}
        ),
        services,
    )
    with TestClient(app, base_url=ORIGIN) as client:

        def headers(value):
            return {
                "Cookie": f"{SESSION_COOKIE}={value.token.get_secret_value()}",
                "Origin": ORIGIN,
                "X-CSRF-Token": value.csrf_token.get_secret_value(),
            }

        a, b = headers(first), headers(second)
        assert first.principal_id != second.principal_id
        assert client.get("/v1/me", headers=a).json()["tenant_id"] == "tenant-a"
        assert client.get("/v1/me", headers=b).json()["tenant_id"] == "tenant-b"
        assert client.get(f"/v1/workflows/{other.case_id}", headers=b).status_code == 200
        case = retained.work.case_id
        body = {
            "expected_revision": retained.work.revision,
            "content": {
                **retained.work.content.model_dump(mode="json"),
                "note": "private-canary-tenant-a",
            },
        }
        key = str(uuid4())
        response = client.post(
            f"/v1/workflows/{case}", headers={**a, "Idempotency-Key": key}, json=body
        )
        assert response.status_code == 200, response.text
        digest = canonical_json_hash({"action": f"update:{case}", "body": body})
        paths = [
            f"/v1/workflows/{case}",
            f"/v1/workflows/{case}/history",
            f"/v1/workflow-operations/{key}?request_sha256={digest}",
            f"/v1/reports/{retained.report.report_id}",
            f"{retained.base}/view?version={retained.report.version}",
            *[
                f"/v1/reports/{retained.report.report_id}/artifacts/{kind}"
                for kind in ("input_json", "evidence_json", "html", "pdf")
            ],
        ]
        before = private_rows(api_bundle.state)
        for path in paths:
            assert client.get(path, headers=a).status_code == 200, path
            assert_refused(client.get(path, headers=b), path)
        assert private_rows(api_bundle.state) == before
        assert client.post("/v1/auth/logout", headers=b, json={}).status_code == 200
        assert client.get(f"/v1/workflows/{other.case_id}", headers=b).status_code == 401
        assert client.get(paths[0], headers=a).status_code == 200
        ctx = context("tenant-a", "admin-a")
        with api_bundle.state.write(ctx) as session:
            session.identity.update_member(
                first.principal_id,
                UpdateMember(role="analyst", active=False, expected_version=1),
                ctx,
            )
        before = private_rows(api_bundle.state)
        for path in paths:
            response = client.get(path, headers=a)
            assert (
                response.status_code == 401
                and response.json()["error"]["code"] == "SESSION_INVALID"
            ), path
        assert (
            client.post(
                f"/v1/workflows/{case}", json=body, headers={**a, "Idempotency-Key": key}
            ).status_code
            == 401
        )
        assert private_rows(api_bundle.state) == before
