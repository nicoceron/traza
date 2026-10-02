"""Private transport contract; lifecycle/storage integration is exercised by P22 tests."""

from dataclasses import replace

from fastapi.testclient import TestClient
from test_operations_routes import client_for

from cpdi_api import create_app
from cpdi_contracts import Conflict


class RecordingBoundary:
    def __init__(self):
        self.calls = []

    def page(self, context, *, before, limit):
        self.calls.append(("page", context, before, limit))
        return {
            "head": {
                "projection": "supersoc-company-directory/1",
                "version": 0,
                "current_generation_id": None,
                "previous_generation_id": None,
                "receipt_sha256": None,
            },
            "items": [],
            "next_before": None,
        }

    def stage_retained(self, context):
        self.calls.append(("stage", context))
        raise Conflict(
            "Isolated refusal; no source storage is composed.",
            code="SOURCE_GENERATION_FILE_INVALID",
        )


def test_current_source_role_query_bounds_and_closed_stage_body(api_bundle):
    boundary = RecordingBoundary()
    client = TestClient(
        create_app(api_bundle.settings, replace(api_bundle.services, source_generations=boundary))
    )
    steward = client_for(api_bundle, "data_steward", "source-generation-steward")
    admin = client_for(api_bundle, "workspace_admin", "source-generation-admin")
    assert client.get("/v1/source-generations", headers=admin).status_code == 403
    assert client.get("/v1/source-generations", headers=api_bundle.auth).status_code == 403
    assert client.get("/v1/source-generations").status_code == 401
    assert boundary.calls == []
    response = client.get("/v1/source-generations?limit=3", headers=steward)
    assert response.status_code == 200 and response.json()["head"]["version"] == 0
    assert boundary.calls[0][1].tenant_id == "tenant-a"
    assert boundary.calls[0][1].purpose_code == "source_operations"
    assert boundary.calls[0][2:] == (None, 3)
    for suffix in (
        "?limit=51",
        "?before=../../file",
        "?url=https://example.test",
        "?limit=3&limit=4",
    ):
        assert client.get("/v1/source-generations" + suffix, headers=steward).status_code in {
            400,
            422,
        }
    assert len(boundary.calls) == 1
    target = "/v1/source-generations/stage-retained"
    assert client.post(target, json={}, headers=steward).status_code == 400
    headers = {**steward, "Idempotency-Key": "retained-copy-001"}
    assert (
        client.post(target, json={"url": "https://example.test"}, headers=headers).status_code
        == 422
    )
    assert client.post(target, json={"path": "/etc/passwd"}, headers=headers).status_code == 422
    assert len(boundary.calls) == 1
    assert client.post(target, json={}, headers=headers).status_code == 409
    assert boundary.calls[-1][1].idempotency_key == "retained-copy-001"
