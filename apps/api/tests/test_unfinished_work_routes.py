"""Actual middleware/SQL owner reads with private cache policy and closed queries."""

from fastapi.testclient import TestClient
from test_review_queue_routes import context, issue, retained_work

from cpdi_contracts.workflows import IssueWorkReport, UpdateWorkRequest, WorkDecision


def report_fixture(bundle):
    work = retained_work(bundle)
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Isolated test review"
    )
    ctx = context(key="reportable-case")
    with bundle.state.write(ctx) as session:
        reviewed = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=1, content=content), ctx
        )
    ctx = context(key="pending-case-report")
    with bundle.state.write(ctx) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=reviewed.revision), ctx
        )
    return reviewed, report


def test_live_feed_exact_report_private_tenant_and_closed_queries(api_bundle):
    case, report = report_fixture(api_bundle)
    other = issue(api_bundle, "tenant-b", "admin-b", ["viewer"])
    with TestClient(api_bundle.public) as client:
        assert client.get("/v1/unfinished-work").status_code == 401
        response = client.get(
            "/v1/unfinished-work?kind=case_report&limit=1", headers=api_bundle.auth
        )
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store, private"
        row = response.json()["items"][0]
        assert row["case_id"] == case.case_id and row["work_sha256"] == case.sha256
        exact = f"/v1/workflows/{case.case_id}/reports/{report.report_id}"
        detail = client.get(exact, headers=api_bundle.auth)
        assert detail.status_code == 200, detail.text
        assert detail.json()["revision"] == case.revision
        assert detail.json()["state"]["report_id"] == report.report_id
        assert detail.headers["cache-control"] == "no-store, private"
        assert client.get(exact, headers=other).status_code == 404
        assert client.get("/v1/unfinished-work", headers=other).json()["items"] == []
        assert (
            client.get(
                f"/v1/workflows/wrong-case/reports/{report.report_id}", headers=api_bundle.auth
            ).status_code
            == 404
        )
        for query in [
            "limit=0",
            "limit=51",
            "kind=agent",
            "kind=case_report&kind=batch",
            "tenant_id=tenant-b",
            "cursor=x",
        ]:
            expected = 422 if query in {"limit=0", "limit=51", "kind=agent"} else 400
            assert (
                client.get("/v1/unfinished-work?" + query, headers=api_bundle.auth).status_code
                == expected
            )
        for path in [exact + "?version=1", "/v1/watches/unknown/occurrences/unknown?tenant=other"]:
            assert client.get(path, headers=api_bundle.auth).status_code == 400
        assert (
            client.get(
                "/v1/watches/unknown/occurrences/unknown", headers=api_bundle.auth
            ).status_code
            == 404
        )
