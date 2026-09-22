"""Independent lifecycle review: revocation races and capabilities fail closed."""

from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from test_lifecycle_routes import ORIGIN, context, issued_cookie, setup

from cpdi_api.lifecycle_routes import SHARE_COOKIE
from cpdi_contracts.lifecycle import LifecycleCommand, OffboardWorkspace


def shared_client(bundle):
    app, work, report, auth, contents = setup(bundle)
    client = TestClient(app, base_url=ORIGIN)
    created = client.post(
        f"/v1/lifecycle/cases/{work.case_id}/shares",
        headers={**auth, "Idempotency-Key": "security-review-share"},
        json={
            "report_id": str(report.report_id),
            "expected_case_revision": work.revision,
            "title": "Isolated review",
            "audience": "Authorized recipient",
            "rationale": "Review of this full retained report",
            "artifact_kinds": ["pdf"],
            "expires_in_hours": 1,
            "full_report_acknowledged": True,
        },
    )
    assert created.status_code == 201, created.text
    share = created.json()
    exchange = client.post(
        "/v1/shared/exchange", json={"token": share["token"]}, headers={"Origin": ORIGIN}
    )
    assert exchange.status_code == 200, exchange.text
    cookie = issued_cookie(exchange)
    return client, work, share, cookie, contents


@pytest.mark.parametrize("cause", ["share", "grantor", "restriction", "offboarding"])
def test_revocation_during_object_read_prevents_bytes_leaving_api(api_bundle, cause):
    client, work, created, cookie, contents = shared_client(api_bundle)
    closed = []

    class RevokingReader(BytesIO):
        applied = False

        def read(self, size=-1):
            if not self.applied:
                self.applied = True
                ctx = context("revoke-during-object-read")
                with api_bundle.state.write(ctx) as session:
                    if cause == "share":
                        session.lifecycle.revoke_share(
                            created["share"]["share_id"], "Review no longer authorized", ctx
                        )
                    elif cause == "grantor":
                        session.principals.revoke_api_client(created["share"]["created_by"], ctx)
                    elif cause == "restriction":
                        session.lifecycle.update(
                            work.case_id,
                            LifecycleCommand(
                                expected_version=0,
                                access="restricted",
                                retain_until=None,
                                reason="Access revoked during retained read",
                            ),
                            ctx,
                        )
                    else:
                        session.lifecycle.offboard(
                            OffboardWorkspace(
                                confirm_tenant_id="tenant-a", reason="Organization access withdrawn"
                            ),
                            ctx,
                        )
            return super().read(size)

        def close(self):
            closed.append(True)
            super().close()

    api_bundle.reports.open_artifact = lambda *_: RevokingReader(contents)
    response = client.get(
        "/v1/shared/artifacts/pdf", headers={"Cookie": f"{SHARE_COOKIE}={cookie}"}
    )
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "SHARE_UNAVAILABLE"
    assert contents not in response.content and closed == [True]


def test_shared_cookie_is_not_a_workspace_credential_and_close_revokes_it(api_bundle):
    client, _, created, cookie, _ = shared_client(api_bundle)
    for credential in (
        {"Authorization": "Bearer " + created["token"]},
        {"Authorization": "Bearer " + cookie},
        {"Cookie": "__Host-cpdi-session=" + cookie},
        {"Cookie": f"{SHARE_COOKIE}={cookie}"},
    ):
        assert client.get("/v1/cases", headers=credential).status_code == 401
        assert client.get("/v1/workflows", headers=credential).status_code == 401
    headers = {"Cookie": f"{SHARE_COOKIE}={cookie}", "Origin": ORIGIN}
    assert client.post("/v1/shared/close", json={}, headers=headers).status_code == 200
    assert client.get("/v1/shared/session", headers=headers).status_code == 401
    assert client.get("/v1/shared/artifacts/pdf", headers=headers).status_code == 401


def test_unending_artifact_stream_is_bounded_and_closed(api_bundle):
    client, _, _, cookie, _ = shared_client(api_bundle)
    observed = {"bytes": 0, "closed": False}

    class EndlessReader:
        def read(self, size):
            assert 0 < size <= 65_536
            observed["bytes"] += size
            return b"x" * size

        def close(self):
            observed["closed"] = True

    api_bundle.reports.open_artifact = lambda *_: EndlessReader()
    response = client.get(
        "/v1/shared/artifacts/pdf", headers={"Cookie": f"{SHARE_COOKIE}={cookie}"}
    )
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "SHARE_ARTIFACT_INTEGRITY"
    assert observed == {"bytes": 25_000_001, "closed": True}


def test_lifecycle_binding_never_crosses_tenant_even_for_workspace_admin(api_bundle):
    from cpdi_contracts import CreateApiClientRequest

    client, work, created, _, _ = shared_client(api_bundle)
    ctx = context("other-workspace-admin", "admin-b").model_copy(update={"tenant_id": "tenant-b"})
    with api_bundle.state.write(ctx) as session:
        other = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-b",
                display_name="Other isolated tenant",
                roles=["workspace_admin"],
            ),
            ctx,
        )
    headers = {"Authorization": "Bearer " + other.bearer_token.get_secret_value()}

    def retained_report(report_id, read_context):
        with api_bundle.state.read(read_context) as session:
            return session.reports.get(report_id, read_context)

    api_bundle.reports.get = retained_report
    for path in (
        f"/v1/cases/{work.case_id}",
        f"/v1/workflows/{work.case_id}",
        f"/v1/reports/{created['share']['report_id']}",
        f"/v1/lifecycle/cases/{work.case_id}",
        f"/v1/lifecycle/cases/{work.case_id}/shares",
        f"/v1/lifecycle/cases/{work.case_id}/retention-plan",
    ):
        assert client.get(path, headers=headers).status_code == 404
    response = client.post(
        f"/v1/lifecycle/shares/{created['share']['share_id']}/revoke",
        json={"reason": "Unauthorized cross-tenant command"},
        headers={**headers, "Idempotency-Key": "cross-tenant-revoke"},
    )
    assert response.status_code == 404
