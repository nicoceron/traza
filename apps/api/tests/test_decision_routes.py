import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cpdi_api import create_app
from cpdi_contracts import DependencyUnavailable


class Reads:
    @staticmethod
    def result():
        path = Path(__file__).resolve().parents[2] / "web-contract/fixtures/decision-result-v3.json"
        return json.loads(path.read_text())

    def catalog(self):
        result = self.result()
        return {
            "version": "decision-reads/4",
            "recipes": [result["recipe"]],
            "departments": [result["department"]],
            "retention": {
                "cache_seconds": 21600,
                "scratch_seconds": 0,
                "evidence": "immutable_aggregate_responses_and_results",
            },
            "not_implemented": [],
        }

    async def read(self, recipe, department, year):
        return self.result()


def unavailable(*args):
    raise DependencyUnavailable("Context not connected", code="CONTEXT_NOT_CONNECTED")


def test_decision_reads_require_auth_and_remain_get_only(api_bundle):
    services = replace(
        api_bundle.services,
        decision_reads=Reads(),
        geometry=SimpleNamespace(build_profile=unavailable),
    )
    with TestClient(create_app(api_bundle.settings, services)) as client:
        assert client.get("/v1/decisions").status_code == 401
        response = client.get("/v1/decisions", headers=api_bundle.auth)
        assert response.status_code == 200
        assert (
            client.post("/v1/decisions/crop-supply", headers=api_bundle.auth, json={}).status_code
            == 405
        )
        response = client.get(
            "/v1/decisions/crop-supply?department=05&year=2024", headers=api_bundle.auth
        )
        assert response.status_code == 200
        assert response.json()["territory_context"]["status"] == "unavailable"


@pytest.mark.parametrize(
    "query",
    [
        "department=05&year=2024&sql=SELECT1",
        "department=05&department=08&year=2024",
        "department=05&year=2030",
        "department=anything&year=2024",
    ],
)
def test_unexpected_or_repeated_parameters_fail_closed(api_bundle, query):
    services = replace(api_bundle.services, decision_reads=Reads())
    with TestClient(create_app(api_bundle.settings, services)) as client:
        assert client.get(
            f"/v1/decisions/crop-supply?{query}", headers=api_bundle.auth
        ).status_code in {400, 422}


def test_unconfigured_decision_domain_is_not_fake_success(api_bundle):
    with TestClient(api_bundle.public) as client:
        assert client.get("/v1/decisions", headers=api_bundle.auth).status_code == 503


@pytest.mark.parametrize(
    "corruption", ["pii", "scope", "receipt", "nonfinite", "row_kind", "unit", "dataset"]
)
def test_invalid_producer_results_fail_closed_without_leaking_values(api_bundle, corruption):
    class InvalidReads(Reads):
        async def read(self, recipe, department, year):
            result = self.result()
            if corruption == "pii":
                result["rows"][0]["email"] = "private-synthetic-value"
            elif corruption == "scope":
                result["department"]["code"] = "08"
            elif corruption == "receipt":
                result["evidence"][0]["group_count"] = 999
            elif corruption == "nonfinite":
                result["rows"][0]["production_tonnes"] = float("inf")
            elif corruption == "unit":
                result["recipe"]["units"]["production_tonnes"] = "kilograms"
            elif corruption == "dataset":
                result["recipe"]["dataset_id"] = "aaaa-bbbb"
            else:
                result["rows"][0]["kind"] = "public-contracts"
            return result

    services = replace(
        api_bundle.services,
        decision_reads=InvalidReads(),
        geometry=SimpleNamespace(build_profile=unavailable),
    )
    with TestClient(create_app(api_bundle.settings, services)) as client:
        response = client.get(
            "/v1/decisions/crop-supply?department=05&year=2024", headers=api_bundle.auth
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "DECISION_RESPONSE_INVALID"
        assert "private-synthetic-value" not in response.text


def test_gated_decision_and_organization_wrappers_forward_close():
    import asyncio

    from cpdi_api.capability_gate import GatedDecisionReads, GatedOrganizationReads

    closed = {"org": False, "dec": False}

    class FakeOrg:
        async def close(self):
            closed["org"] = True

    class FakeDec:
        async def close(self):
            closed["dec"] = True

    class DummyGate:
        def require(self, _cap):
            pass

    async def _run():
        await GatedOrganizationReads(FakeOrg(), DummyGate()).close()
        await GatedDecisionReads(FakeDec(), DummyGate()).close()

    asyncio.run(_run())
    assert closed == {"org": True, "dec": True}
