"""Two actual tenant principals against retained P05/P18 report and receipt owners."""

from dataclasses import replace

from fastapi.testclient import TestClient
from tenant_isolation_support import (
    ORIGIN,
    call,
    credentials,
    read_pair,
    work,
    write_pair,
)
from test_report_views import retained

from cpdi_api import create_app
from cpdi_api.identity_routes import OIDCConfiguration
from cpdi_contracts import canonical_json_hash
from cpdi_reports import P05ReportStateGateway, ReportReadService, RetainedReportService

__all__ = ["retained"]


def test_exact_report_artifacts_derivatives_lifecycle_and_operation_ids(api_bundle, retained):
    owner = credentials(api_bundle, "tenant-a", "admin-a")
    foreign = credentials(api_bundle, "tenant-b", "admin-b")
    other = work(api_bundle)
    configuration = OIDCConfiguration(
        issuer="https://identity.example.test",
        client_id="isolated-client",
        client_secret="isolated-secret",  # noqa: S106
        cookie_secret="isolated-cookie-secret-" * 3,
        public_origin=ORIGIN,
        callback_url=ORIGIN + "/v1/auth/callback",
    )
    services = replace(
        api_bundle.services,
        reports=ReportReadService(P05ReportStateGateway(api_bundle.state), retained.store),
        report_views=RetainedReportService(api_bundle.state, retained.store),
        customer_identity=configuration,
    )
    settings = api_bundle.settings.model_copy(
        update={"max_request_bytes": 262144, "cors_allowed_origins": [ORIGIN]}
    )
    with TestClient(create_app(settings, services), base_url=ORIGIN) as client:
        client.isolation_state = api_bundle.state
        assert client.get("/v1/me", headers=foreign).json()["tenant_id"] == "tenant-b"
        assert client.get(f"/v1/workflows/{other.case_id}", headers=foreign).status_code == 200
        case = retained.work.case_id
        report = str(retained.report.report_id)
        base = f"/v1/workflows/{case}/reports/{report}"
        for operation_id, path, params in (
            ("cases.get", f"/v1/cases/{case}", None),
            ("workflows.get", f"/v1/workflows/{case}", {"revision": retained.work.revision}),
            ("workflows.history", f"/v1/workflows/{case}/history", None),
            ("workflows.readiness", f"/v1/workflows/{case}/readiness", None),
            ("workflows.reports.list", f"/v1/workflows/{case}/reports", None),
            ("workflows.report", base, None),
            ("reports.get", f"/v1/reports/{report}", None),
            ("workflows.reports.view", base + "/view", {"version": retained.report.version}),
            ("lifecycle.get", f"/v1/lifecycle/cases/{case}", None),
            ("lifecycle.retention_plan", f"/v1/lifecycle/cases/{case}/retention-plan", None),
        ):
            read_pair(client, operation_id, path, owner, foreign, params=params)
        for artifact in retained.report.result.artifacts:
            response = read_pair(
                client,
                "reports.artifact",
                f"/v1/reports/{report}/artifacts/{artifact.kind}",
                owner,
                foreign,
            )
            assert response.content == retained.store.objects[artifact.object.key.root]
            # An ETag is not authority to obtain even an existence-confirming 304.
            denied = client.get(
                f"/v1/reports/{report}/artifacts/{artifact.kind}",
                headers={**foreign, "If-None-Match": response.headers["etag"]},
            )
            assert denied.status_code == 404, denied.text
        preview = write_pair(
            client,
            "workflows.reports.redaction_preview",
            base + "/redaction-preview",
            owner,
            foreign,
            body=retained.body,
        ).json()
        body = {**retained.body, "preview_sha256": preview["sha256"]}
        derivative = write_pair(
            client,
            "workflows.reports.derivative_create",
            base + "/derivatives",
            owner,
            foreign,
            body=body,
            key="isolation-derivative",
            status=201,
        ).json()
        read_pair(
            client,
            "reports.derivative_get",
            f"/v1/report-derivatives/{derivative['report_id']}",
            owner,
            foreign,
        )
        read_pair(
            client,
            "reports.derivative_reconcile",
            "/v1/report-derivative-operations/isolation-derivative",
            owner,
            foreign,
            params={"request_sha256": derivative["request_sha256"]},
        )
        share = write_pair(
            client,
            "lifecycle.share_create",
            f"/v1/lifecycle/cases/{case}/shares",
            owner,
            foreign,
            key="isolation-share",
            status=201,
            body={
                "report_id": report,
                "expected_case_revision": retained.work.revision,
                "expected_report_version": retained.report.version,
                "title": "private-canary-tenant-a",
                "audience": "Isolated authorized recipient",
                "rationale": "Explicit isolated full report review",
                "artifact_kinds": ["pdf", "html"],
                "expires_in_hours": 1,
                "full_report_acknowledged": True,
            },
        ).json()["share"]
        for operation_id, path in (
            ("lifecycle.shares", f"/v1/lifecycle/cases/{case}/shares"),
            ("lifecycle.share_get", f"/v1/lifecycle/shares/{share['share_id']}"),
        ):
            read_pair(client, operation_id, path, owner, foreign)
        write_pair(
            client,
            "lifecycle.share_revoke",
            f"/v1/lifecycle/shares/{share['share_id']}/revoke",
            owner,
            foreign,
            body={"reason": "Isolated review is concluded"},
            key="isolation-revoke",
        )
        read_pair(
            client,
            "lifecycle.operation",
            "/v1/lifecycle/operations/isolation-revoke",
            owner,
            foreign,
        )
        held = write_pair(
            client,
            "lifecycle.hold",
            f"/v1/lifecycle/cases/{case}/holds",
            owner,
            foreign,
            body={"expected_version": 0, "reason": "private-canary-tenant-a test hold"},
        ).json()
        write_pair(
            client,
            "lifecycle.hold_release",
            f"/v1/lifecycle/cases/{case}/holds/{held['holds'][0]['hold_id']}/release",
            owner,
            foreign,
            body={"expected_version": held["version"], "reason": "Isolated hold release only"},
        )
        update = {
            "expected_revision": retained.work.revision,
            "content": retained.work.content.model_dump(mode="json"),
        }
        update["content"]["note"] = "private-canary-tenant-a"
        changed = write_pair(
            client,
            "workflows.update",
            f"/v1/workflows/{case}",
            owner,
            foreign,
            body=update,
            key="isolation-work-update",
        ).json()
        digest = canonical_json_hash({"action": f"update:{case}", "body": update})
        read_pair(
            client,
            "workflows.operation",
            "/v1/workflow-operations/isolation-work-update",
            owner,
            foreign,
            params={"request_sha256": digest},
        )
        # Historical report remains bound to the old immutable revision after a new head.
        old = read_pair(
            client,
            "workflows.reports.view",
            base + "/view",
            owner,
            foreign,
            params={"version": retained.report.version},
        ).json()
        assert old["binding"]["case_revision"] < changed["revision"]
        # A foreign case substituted beside a valid report ID also fails for its owner.
        response = call(
            client, "workflows.report", f"/v1/workflows/{other.case_id}/reports/{report}", owner
        )
        assert response.status_code == 404, response.text
