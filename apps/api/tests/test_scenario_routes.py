"""Isolated scenario cases: no generated records are used in live acceptance."""

import copy
import json
from pathlib import Path

from fastapi.testclient import TestClient

from cpdi_api import create_app
from cpdi_contracts.workflows import CreateScenarioWorkRequest, WorkContent, WorkScope


def scenario():
    vectors = Path(__file__).parents[2] / "web/tests/scenarios.fixture.json"
    return json.loads(vectors.read_text())["paint"]["request"]


def test_scenario_save_replay_and_readback(api_bundle):
    client = TestClient(
        create_app(
            api_bundle.settings.model_copy(update={"max_request_bytes": 60_000}),
            api_bundle.services,
        )
    )
    request = scenario()
    assert client.post("/v1/scenarios/evaluate", json=request).status_code == 401
    preview = client.post("/v1/scenarios/evaluate", json=request, headers=api_bundle.auth)
    assert preview.status_code == 200, preview.text
    assert preview.json()["result"] == "44"
    principal = client.get("/v1/me", headers=api_bundle.auth).json()
    body = CreateScenarioWorkRequest(
        title=request["title"],
        scenario=request,
        content=WorkContent(
            owner=principal["principal_id"],
            scope=WorkScope(
                question=request["scope"]["question"],
                geography=request["scope"]["geography"],
                as_of=request["scope"]["as_of"],
            ),
        ),
    ).model_dump(mode="json")
    headers = {**api_bundle.auth, "Idempotency-Key": "scenario-save-0001"}
    saved = client.post("/v1/scenarios", json=body, headers=headers)
    assert saved.status_code == 201, saved.text
    work = saved.json()
    assert work["evidence"][0]["payload"] == preview.json()
    assert client.post("/v1/scenarios", json=body, headers=headers).json() == work
    assert client.get(f"/v1/workflows/{work['case_id']}", headers=headers).json() == work
    altered = copy.deepcopy(body)
    altered["scenario"]["inputs"]["area"]["value"] = "200"
    assert client.post("/v1/scenarios", json=altered, headers=headers).status_code == 409
    altered["content"]["scope"]["geography"] = "Another scope"
    assert client.post("/v1/scenarios", json=altered, headers=headers).status_code == 422


def test_scenario_missing_or_invalid_values_block_preview(api_bundle):
    client = TestClient(
        create_app(
            api_bundle.settings.model_copy(update={"max_request_bytes": 60_000}),
            api_bundle.services,
        )
    )
    request = scenario()
    request["inputs"]["area"]["value"] = ""
    assert (
        client.post("/v1/scenarios/evaluate", json=request, headers=api_bundle.auth).status_code
        == 422
    )
    assert (
        client.post(
            "/v1/scenarios/evaluate", json={"template": "household"}, headers=api_bundle.auth
        ).status_code
        == 422
    )
