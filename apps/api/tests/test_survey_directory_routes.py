"""Authentication and bounded routing tests. Doubles are confined to this test module."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from cpdi_api import create_app


@pytest.mark.parametrize(
    "path",
    [
        "/v1/organizations/discover?query=example",
        "/v1/surveys",
        "/v1/surveys/691",
        "/v1/surveys/691/indicators",
        "/v1/survey-briefs",
    ],
)
def test_reads_require_auth_and_explicit_service(api_bundle, path):
    client = TestClient(api_bundle.public)
    assert client.get(path).status_code == 401
    response = client.get(path, headers=api_bundle.auth)
    assert response.status_code == 503
    assert response.json()["error"]["code"].endswith("DISABLED")


class _Reads:
    def __init__(self):
        self.calls = []

    def search(self, query, family, offset, limit):
        self.calls.append([query, family, offset, limit])
        return {
            "version": "survey-discovery/1",
            "registry_revision": "a" * 64,
            "items": [],
            "total": 0,
            "offset": offset,
            "limit": limit,
            "families": [],
            "anda_study_count": 0,
        }

    def get(self, study_id, query, offset, limit):
        self.calls.append([study_id, query, offset, limit])
        return {
            "version": "survey-discovery/1",
            "registry_revision": "a" * 64,
            "study": {
                "study_id": study_id,
                "title": "Isolated route fixture",
                "family": None,
                "study_url": "https://microdatos.dane.gov.co/index.php/catalog/691",
                "variable_count": 0,
                "indicator_count": 0,
                "record_type": "anda_study",
                "semantic_approved": False,
                "access_status": "metadata_only",
                "source_observed_at": None,
            },
            "variables": [],
            "total": 0,
            "offset": offset,
            "limit": limit,
        }

    def indicators(self, study_id, offset, limit, query=""):
        self.calls.append([study_id, offset, limit, query])
        return {
            "version": "survey-indicators/1",
            "study_id": study_id,
            "items": [],
            "total": 0,
            "offset": offset,
            "limit": limit,
            "status": "not_materialized",
            "source_revisions": {},
            "limitations": [],
        }

    def discover(self, query, limit):
        return {"args": [query, limit]}


def test_closed_bounded_routes(api_bundle):
    services = replace(api_bundle.services, survey_reads=_Reads(), company_directory=_Reads())
    client = TestClient(create_app(api_bundle.settings, services))
    headers = api_bundle.auth
    response = client.get("/v1/surveys?query=lectura&family=ECC&limit=3", headers=headers)
    assert response.status_code == 200
    assert services.survey_reads.calls[-1] == ["lectura", "ECC", 0, 3]
    assert client.get("/v1/surveys/691?offset=2", headers=headers).status_code == 200
    assert services.survey_reads.calls[-1] == ["691", "", 2, 100]
    assert client.get("/v1/surveys/691/indicators", headers=headers).status_code == 200
    assert services.survey_reads.calls[-1] == ["691", 0, 100, ""]
    assert client.get("/v1/organizations/discover?query=abc", headers=headers).json()["args"] == [
        "abc",
        20,
    ]
    for path in (
        "/v1/surveys?limit=101",
        "/v1/surveys?offset=-1",
        "/v1/surveys/x",
        "/v1/surveys/691/indicators?limit=0",
        "/v1/organizations/discover?query=x",
        "/v1/organizations/discover?query=abc&limit=21",
    ):
        assert client.get(path, headers=headers).status_code == 422
    for path in (
        "/v1/surveys?sql=1",
        "/v1/surveys/691?url=https://example.org",
        "/v1/organizations/discover?query=abc&refresh=true",
    ):
        assert client.get(path, headers=headers).status_code in (400, 422)
