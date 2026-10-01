"""Actual retained-publication integration; corruption controls stay in tests."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from ops.runtime.survey_briefs import SurveyBriefReads
from ops.runtime.survey_reads import SurveyReads
from pydantic import ValidationError

from cpdi_api import create_app
from cpdi_api.survey_brief_models import SurveyBrief
from cpdi_contracts import canonical_json_hash

pytestmark = pytest.mark.retained_data("survey-discovery")


@pytest.fixture(scope="module")
def brief_service():
    root = Path(__file__).resolve().parents[3] / "releases/native_stack_r1/data"
    return SurveyBriefReads(SurveyReads(root))


def test_real_published_brief_and_closed_route(api_bundle, brief_service):
    client = TestClient(
        create_app(api_bundle.settings, replace(api_bundle.services, survey_briefs=brief_service))
    )
    result = client.get("/v1/survey-briefs", headers=api_bundle.auth)
    assert result.status_code == 200
    body = result.json()
    assert body["total"] == 12 and len(body["items"]) == 12
    assert body["status"] == "published_context"
    assert {row["family"] for row in body["items"]} == {"ECV", "ENTIC Hogares"}
    assert body["comparisons"] == []
    assert body["result_hash"] == brief_service.build()["result_hash"]
    assert client.get("/v1/survey-briefs?limit=3", headers=api_bundle.auth).json()["truncated"]
    for query in ("limit=21", "limit=0", "sql=select+1", "department=05", "query=" + "x" * 121):
        assert client.get("/v1/survey-briefs?" + query, headers=api_bundle.auth).status_code in (
            400,
            422,
        )
    assert client.post("/v1/survey-briefs", headers=api_bundle.auth, json={}).status_code == 405


def test_bad_brief_not_presented_as_success(api_bundle, brief_service):
    corrupted = brief_service.build()
    corrupted["items"][0]["value"] = 110
    broken = SimpleNamespace(build=lambda *_: corrupted)
    client = TestClient(
        create_app(api_bundle.settings, replace(api_bundle.services, survey_briefs=broken))
    )
    response = client.get("/v1/survey-briefs", headers=api_bundle.auth)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SURVEY_BRIEF_RESPONSE_INVALID"


@pytest.mark.parametrize(
    "defect",
    [
        "empty_success",
        "populated_absence",
        "missing_revisions",
        "wrong_count",
        "foreign_locator",
        "foreign_hash",
    ],
)
def test_integrity_and_status_controls(brief_service, defect):
    value = brief_service.build()
    if defect == "empty_success":
        value.update(items=[], sections=[], total=0)
    elif defect == "populated_absence":
        value["status"] = "not_materialized"
    elif defect == "missing_revisions":
        value["source_revisions"] = {}
    elif defect == "wrong_count":
        value["sections"][0]["available_count"] += 1
        value["sections"][0]["expected_count"] += 1
    elif defect == "foreign_locator":
        value["items"][0]["source_locator"]["worksheet"] = "foreign"
    else:
        value["items"][0]["source_sha256"] = "0" * 64
    if not defect.startswith("foreign"):
        # Rehash to exercise semantic shape checks independently of byte integrity.
        value["result_hash"] = canonical_json_hash(
            {k: v for k, v in value.items() if k != "result_hash"}
        )
    with pytest.raises(ValidationError):
        SurveyBrief.model_validate(value)
