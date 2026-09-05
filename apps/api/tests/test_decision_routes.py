from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cpdi_api import create_app
from cpdi_contracts import DependencyUnavailable


class Reads:
    def catalog(self):
        return {"recipes": []}

    async def read(self, recipe, department, year):
        return {"recipe": recipe, "department": department, "year": year}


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
