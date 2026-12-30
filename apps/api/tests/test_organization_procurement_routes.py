"""Receipt-backed procurement route over isolated synthetic SECOP responses."""

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from ops.runtime.organization_reads import OrganizationReads
from tests.e2e.company_procurement_fixture import (
    CANDIDATE_ID,
    SYNTHETIC_NIT,
    ProcurementSource,
    SyntheticDirectory,
)

from cpdi_api import create_app

PATH = f"/v1/organizations/candidates/{CANDIDATE_ID}/procurement"


def _client(api_bundle, tmp_path, *, fetch=None, directory=None, reads=None):
    services = replace(
        api_bundle.services,
        company_directory=directory or SyntheticDirectory(),
        organization_reads=reads
        or OrganizationReads(tmp_path / "organizations", fetcher=fetch or ProcurementSource()),
    )
    return TestClient(create_app(api_bundle.settings, services))


def test_route_serves_the_bound_join_and_never_the_identifier(api_bundle, tmp_path):
    fetch = ProcurementSource()
    client = _client(api_bundle, tmp_path, fetch=fetch)
    assert client.get(f"{PATH}?year=2025").status_code == 401
    response = client.get(f"{PATH}?year=2025", headers=api_bundle.auth)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["directory_identity"]["candidate_id"] == CANDIDATE_ID
    assert body["registered_value"] == {
        "status": "computed",
        "amount": "4000900.5",
        "currency": "COP",
        "contracts": 3,
        "withheld_reasons": [],
    }
    assert body["revenue_inference"] is False and body["name_matching_used"] is False
    assert SYNTHETIC_NIT not in response.text and "70001" not in response.text
    assert len(fetch.calls) == 9


def test_route_parameters_are_closed_and_bounded(api_bundle, tmp_path):
    fetch = ProcurementSource()
    client = _client(api_bundle, tmp_path, fetch=fetch)
    future_year = datetime.now(ZoneInfo("America/Bogota")).year + 1
    for query in (
        "",
        "?year=2021",
        f"?year={future_year}",
        "?year=2025&year=2024",
        "?year=2025&limit=5",
    ):
        response = client.get(f"{PATH}{query}", headers=api_bundle.auth)
        assert response.status_code in {400, 422}, (query, response.text)
    other = "/v1/organizations/candidates/company-candidate-" + "a" * 64 + "/procurement?year=2025"
    assert client.get(other, headers=api_bundle.auth).status_code == 404
    assert not fetch.calls


def test_route_rejects_a_directory_returning_another_candidate(api_bundle, tmp_path):
    class Swapped(SyntheticDirectory):
        def lookup_candidate(self, candidate_id):
            swapped = "company-candidate-" + "b" * 64
            return {**super().lookup_candidate(candidate_id), "candidate_id": swapped}

    fetch = ProcurementSource()
    client = _client(api_bundle, tmp_path, fetch=fetch, directory=Swapped())
    response = client.get(f"{PATH}?year=2025", headers=api_bundle.auth)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "DIRECTORY_CANDIDATE_MISMATCH"
    assert not fetch.calls


def test_route_refuses_an_incoherent_producer_receipt(api_bundle, tmp_path):
    class Tampered:
        async def procurement(self, candidate, year):
            reads = OrganizationReads(tmp_path / "tampered", fetcher=ProcurementSource())
            result = await reads.procurement(candidate, year)
            result["registered_value"]["amount"] = "1"
            return result

    client = _client(api_bundle, tmp_path, reads=Tampered())
    response = client.get(f"{PATH}?year=2025", headers=api_bundle.auth)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ORGANIZATION_RESPONSE_INVALID"


def test_missing_services_fail_explicitly(api_bundle):
    client = TestClient(create_app(api_bundle.settings, api_bundle.services))
    response = client.get(f"{PATH}?year=2025", headers=api_bundle.auth)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ORGANIZATION_READS_DISABLED"
