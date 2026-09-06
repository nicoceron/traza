from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient
from ops.runtime.ontology_coverage import OntologyCoverage

from cpdi_api import create_app


def test_me_requires_real_bearer_and_exposes_no_secret(api_bundle):
    api_fixture = api_bundle
    client = TestClient(api_fixture.public)
    assert client.get("/v1/me").status_code == 401
    response = client.get("/v1/me", headers=api_fixture.auth)
    assert response.status_code == 200
    assert response.json()["tenant_id"] == "tenant-a"
    assert api_fixture.token not in response.text


def test_missing_source_service_fails_explicitly(api_bundle):
    api_fixture = api_bundle
    client = TestClient(api_fixture.public)
    for path in (
        "/v1/organizations/lookup?kind=name&value=Synthetic",
        "/v1/organizations/screening?name=Synthetic",
        "/v1/ontology",
    ):
        assert client.get(path).status_code == 401
        response = client.get(path, headers=api_fixture.auth)
        assert response.status_code == 503
        assert response.json()["error"]["code"].endswith("DISABLED")


def test_real_coverage_receipt_and_page_are_authenticated_and_bounded(api_bundle):
    api_fixture = api_bundle
    data = Path(__file__).resolve().parents[3] / "releases/native_stack_r1/data"
    service = OntologyCoverage(data)
    services = replace(api_fixture.services, ontology_coverage=service)
    client = TestClient(create_app(api_fixture.settings, services))
    result = client.get("/v1/ontology", headers=api_fixture.auth)
    assert result.status_code == 200 and result.json()["records"] == 22_120
    page = client.get(
        "/v1/ontology/datasets?status=needs_review&limit=2", headers=api_fixture.auth
    ).json()
    assert len(page["items"]) == 2 and page["next_offset"] == 2
    assert all(not row["historical_candidates_auto_usable"] for row in page["items"])
    assert (
        client.get("/v1/ontology/datasets?limit=101", headers=api_fixture.auth).status_code == 422
    )
