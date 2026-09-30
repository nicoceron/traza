"""Workspace search, library and drafts through real middleware with isolated readers."""

import json
import sqlite3
import time
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from test_review_queue_routes import issue, retained_work

from cpdi_api import CallbackSigner, create_app, workspace_search
from cpdi_contracts import (
    CatalogSearchItem,
    CatalogSearchResult,
    CursorPage,
    DependencyUnavailable,
    GeographyUnit,
    canonical_json_hash,
)
from cpdi_contracts.workspace import DraftTarget, draft_id_for

CANDIDATE = {
    "candidate_id": "company-candidate-" + "b" * 64,
    "name": "Isolated Supplier SAS",
    "identifier_masked": "******123",
    "source_ids": ["test-directory"],
    "match_method": "exact_name",
}


class Directory:
    def __init__(self, delay=0.0):
        self.delay, self.calls = delay, []

    def discover(self, query, limit):
        self.calls.append((query, limit))
        time.sleep(self.delay)
        return {"candidates": [CANDIDATE], "truncated": False, "partial": True}


class Geographies:
    def search(self, request, page, context):
        assert request.schemes == ["DIVIPOLA"] and page.limit == 6
        return CursorPage[GeographyUnit](
            items=[
                GeographyUnit(
                    geography_id="geo-test-05",
                    scheme="DIVIPOLA",
                    code="05",
                    name="Isolated Department",
                    level="department",
                    parent_geography_id=None,
                    valid_from=None,
                    valid_to=None,
                    geography_version_id="test-version",
                )
            ],
            next_cursor="more",
        )


class FailingCatalog:
    def search_assets(self, request, context):
        raise DependencyUnavailable("Catalog offline.", code="CATALOG_TEST_OFFLINE")


class Catalog:
    def search_assets(self, request, context):
        return CatalogSearchResult(
            items=[
                CatalogSearchItem(
                    asset_id="asset-test",
                    title="Isolated metadata resource",
                    resource_kind="dataset",
                    source_system_id="test-source",
                    publisher_name=None,
                    status="current",
                    access_class="public",
                    current_revision_id=None,
                    evidence=[],
                )
            ],
            next_cursor=None,
            total_estimate=None,
        )


def app(bundle, **services):
    return create_app(bundle.settings, replace(bundle.services, **services))


def groups(response):
    assert response.status_code == 200, response.text
    return {group["kind"]: group for group in response.json()["groups"]}


def test_typed_groups_are_bounded_permissioned_and_honest_about_failure(api_bundle, monkeypatch):
    work = retained_work(api_bundle)
    directory = Directory()
    public = app(
        api_bundle, company_directory=directory, geographies=Geographies(), catalog=Catalog()
    )
    with TestClient(public) as client:
        assert client.get("/v1/search?query=proveedor").status_code == 401
        response = client.get("/v1/search?query=Assigned", headers=api_bundle.auth)
        assert response.headers["cache-control"] == "no-store, private"
        found = groups(response)
        assert list(found) == ["companies", "territories", "questions", "cases", "sources"]
        assert found["cases"]["items"][0]["case_id"] == work.case_id
        assert found["companies"]["items"][0]["candidate_id"] == CANDIDATE["candidate_id"]
        assert found["companies"]["partial"] is True and directory.calls == [("Assigned", 6)]
        assert found["territories"]["truncated"] is True
        assert found["sources"]["items"][0]["asset_id"] == "asset-test"
        questions = groups(client.get("/v1/search?query=proveedores", headers=api_bundle.auth))
        assert questions["questions"]["items"][0]["route"] == "/suppliers"
        assert questions["cases"] == {
            "kind": "cases",
            "status": "ok",
            "items": [],
            "limit": 5,
            "truncated": False,
            "safe_code": None,
        }
        short = groups(client.get("/v1/search?query=ab", headers=api_bundle.auth))
        assert short["companies"]["status"] == "query_too_short"
        other = issue(api_bundle, "tenant-b", "admin-b", ["analyst"])
        assert (
            groups(client.get("/v1/search?query=Assigned", headers=other))["cases"]["items"] == []
        )
        machine = issue(api_bundle, "tenant-a", "admin-a", ["api_client"])
        denied = groups(client.get("/v1/search?query=Assigned", headers=machine))
        assert denied["cases"]["status"] == "not_authorized" and not denied["cases"]["items"]
        for path in ("/v1/search?query=x", "/v1/search?query=abc&kind=all"):
            assert client.get(path, headers=api_bundle.auth).status_code in {400, 422}
        # The public counterpart never consults the case library.
        response = client.get("/v1/search/public?query=Assigned", headers=api_bundle.auth)
        assert response.headers["cache-control"] == "no-store"
        assert list(groups(response)) == ["companies", "territories", "questions", "sources"]
    monkeypatch.setitem(workspace_search.DEADLINES, "companies", 0.05)
    slow = app(api_bundle, company_directory=Directory(delay=0.5), catalog=FailingCatalog())
    with TestClient(slow) as client:
        started = time.monotonic()
        found = groups(client.get("/v1/search?query=Assigned", headers=api_bundle.auth))
        assert time.monotonic() - started < 0.45
        assert found["companies"] == {
            "kind": "companies",
            "status": "unavailable",
            "items": [],
            "limit": 5,
            "truncated": False,
            "safe_code": "SEARCH_GROUP_DEADLINE",
            "partial": False,
        }
        assert found["sources"]["safe_code"] == "CATALOG_TEST_OFFLINE"
        assert found["cases"]["status"] == "ok"
    with TestClient(api_bundle.public) as client:
        unconfigured = groups(client.get("/v1/search?query=Assigned", headers=api_bundle.auth))
        assert unconfigured["companies"]["status"] == "not_configured"


def test_case_library_filters_and_rejects_unknown_or_invalid_filters(api_bundle):
    work = retained_work(api_bundle)
    with TestClient(api_bundle.public) as client:
        response = client.get(
            "/v1/case-library?kind=shortlist&owner=admin-a", headers=api_bundle.auth
        )
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store, private"
        item = response.json()["items"][0]
        assert (item["case_id"], item["kind"], item["revision"]) == (work.case_id, "shortlist", 1)
        assert item["subjects"] == ["Isolated queue fixture"]
        assert (
            client.get("/v1/case-library?kind=case", headers=api_bundle.auth).json()["items"] == []
        )
        for path in (
            "/v1/case-library?kind=unknown",
            "/v1/case-library?kind=case&owner=admin-a",
            "/v1/case-library?updated_from=2026-09-02&updated_to=2026-09-01",
            "/v1/case-library?unbounded=true",
        ):
            response = client.get(path, headers=api_bundle.auth)
            assert response.status_code == 400, path
        other = issue(api_bundle, "tenant-b", "admin-b", ["analyst"])
        assert client.get("/v1/case-library", headers=other).json()["items"] == []
        viewer = issue(api_bundle, "tenant-a", "admin-a", ["api_client"])
        assert client.get("/v1/case-library", headers=viewer).status_code == 403


def test_draft_save_readback_replay_discard_and_actor_isolation(api_bundle):
    work = retained_work(api_bundle)
    target = DraftTarget(kind="case_revision", form="workflow", case_id=work.case_id)
    draft_id = draft_id_for(target)
    body = {
        "target": target.model_dump(mode="json"),
        "expected_version": 0,
        "base_revision": 1,
        "payload": {"title": "Draft", "content": {"note": "Unsaved private edit"}},
    }
    headers = {**api_bundle.auth, "Idempotency-Key": "draft-save-route-1"}
    with TestClient(api_bundle.public) as client:
        saved = client.post(f"/v1/drafts/{draft_id}", json=body, headers=headers)
        assert saved.status_code == 200, saved.text
        receipt = saved.json()
        assert "Unsaved private edit" not in saved.text
        assert client.post(f"/v1/drafts/{draft_id}", json=body, headers=headers).json() == receipt
        record = client.get(f"/v1/drafts/{draft_id}", headers=api_bundle.auth)
        assert record.headers["cache-control"] == "no-store, private"
        assert record.json()["sha256"] == receipt["sha256"]
        assert record.json()["payload_sha256"] == canonical_json_hash(body["payload"])
        listing = client.get("/v1/drafts", headers=api_bundle.auth).json()["items"]
        assert [(item["draft_id"], item["label"]) for item in listing] == [(draft_id, "Draft")]
        digest = canonical_json_hash({"action": "save", "draft_id": draft_id, "body": body})
        operation = client.get(
            f"/v1/draft-operations/draft-save-route-1?request_sha256={digest}",
            headers=api_bundle.auth,
        )
        assert operation.json() == receipt
        stale = client.post(
            f"/v1/drafts/{draft_id}",
            json=body,
            headers={**api_bundle.auth, "Idempotency-Key": "draft-save-route-2"},
        )
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "DRAFT_VERSION_CONFLICT"
        colleague = issue(api_bundle, "tenant-a", "admin-a", ["analyst"])
        assert client.get(f"/v1/drafts/{draft_id}", headers=colleague).status_code == 404
        assert (
            client.post(
                f"/v1/drafts/{draft_id}",
                json={**body, "payload": {"title": "x", "content": {}, "selection": {}}},
                headers={**api_bundle.auth, "Idempotency-Key": "draft-save-route-3"},
            ).status_code
            == 422
        )
        assert client.get("/v1/drafts/not-a-draft", headers=api_bundle.auth).status_code == 400
        discarded = client.post(
            f"/v1/drafts/{draft_id}/discard",
            json={"expected_version": 1},
            headers={**api_bundle.auth, "Idempotency-Key": "draft-discard-route-1"},
        )
        assert discarded.status_code == 200 and discarded.json()["action"] == "discard"
        assert client.get(f"/v1/drafts/{draft_id}", headers=api_bundle.auth).status_code == 404
        missing_key = client.post(
            f"/v1/drafts/{draft_id}/discard", json={"expected_version": 1}, headers=api_bundle.auth
        )
        assert missing_key.status_code == 400


def test_signed_expiry_callback_deletes_only_expired_private_text(api_bundle):
    work = retained_work(api_bundle)
    target = DraftTarget(kind="case_revision", form="workflow", case_id=work.case_id)
    draft_id = draft_id_for(target)
    body = {
        "target": target.model_dump(mode="json"),
        "expected_version": 0,
        "base_revision": 1,
        "payload": {"title": "Draft", "content": {"note": "Expiring private edit"}},
    }
    headers = {**api_bundle.auth, "Idempotency-Key": "draft-expiry-route-1"}
    with TestClient(api_bundle.public) as client:
        assert client.post(f"/v1/drafts/{draft_id}", json=body, headers=headers).status_code == 200
    raw = json.dumps({"limit": 100}, separators=(",", ":"), sort_keys=True).encode() + b"\n"
    path = "/internal/v1/drafts:purge"

    def purge(client, signature=None):
        return client.post(
            path,
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-CPDI-Run-Id": "isolated-draft-expiry",
                "X-CPDI-Internal-Signature": signature
                or CallbackSigner(b"c" * 32).sign("isolated-draft-expiry", "POST", path, raw),
            },
        )

    with TestClient(api_bundle.internal) as client:
        assert purge(client, "v1=" + "0" * 64).status_code in {401, 403}
        assert purge(client).json() == {"purged": 0, "remaining": False}
        api_bundle.state._clock.value += timedelta(days=8)
        assert purge(client).json() == {"purged": 1, "remaining": False}
    with sqlite3.connect(api_bundle.settings.app_db_path) as db:
        assert db.execute("SELECT count(*) FROM workspace_draft").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM workspace_draft_operation").fetchone()[0] == 1


class Recipes:
    """The exact reviewed-recipe contract shape, one isolated entry; nothing is executed."""

    def __init__(self):
        self.reads = 0

    def catalog(self):
        return {
            "version": "decision-reads/4",
            "recipes": [
                {
                    "recipe_id": "tourism-register",
                    "title": "Registros turísticos · RNT",
                    "dataset_id": "thwd-ivmp",
                    "source_url": "https://www.datos.gov.co/d/thwd-ivmp",
                    "version": "decision-reads/4",
                    "dimensions": ["category", "registration_status"],
                    "numbers": ["records", "registrations"],
                    "units": {
                        "records": "filas fuente",
                        "registrations": "RNT distintos dentro del grupo",
                    },
                    "limitations": ["Un registro no es un establecimiento activo."],
                    "status": "bounded_live_read",
                    "years": [2022, 2023, 2024, 2025],
                }
            ],
            "departments": [],
            "retention": {
                "cache_seconds": 21600,
                "scratch_seconds": 0,
                "evidence": "immutable_aggregate_responses_and_results",
            },
            "not_implemented": ["arbitrary_question_execution"],
        }

    async def read(self, *args):
        self.reads += 1
        raise AssertionError("search must not execute a recipe")


def test_reviewed_recipes_are_capabilities_not_answers(api_bundle):
    recipes = Recipes()
    with TestClient(app(api_bundle, decision_reads=recipes)) as client:
        found = groups(client.get("/v1/search?query=turisticos", headers=api_bundle.auth))
        items = found["questions"]["items"]
        assert [item["capability_id"] for item in items] == ["decision.tourism-register"]
        assert items[0]["kind"] == "reviewed_recipe" and items[0]["route"] == "/investigations"
        assert items[0]["limitation"] == "Un registro no es un establecimiento activo."
        assert recipes.reads == 0
        outside = issue(api_bundle, "tenant-a", "admin-a", ["api_client"])
        denied = groups(client.get("/v1/search?query=turisticos", headers=outside))
        assert denied["questions"]["status"] == "ok"


@pytest.mark.parametrize("remaining, expected_batches", [(False, 1), (True, 10)])
def test_startup_draft_purge_has_a_hard_work_bound(remaining, expected_batches):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from cpdi_api.runtime import _purge_expired_drafts

    state, logger = MagicMock(), MagicMock()
    drafts = state.write.return_value.__enter__.return_value.drafts
    drafts.purge_expired.return_value = SimpleNamespace(purged=100, remaining=remaining)
    _purge_expired_drafts(state, logger)
    assert state.write.call_count == drafts.purge_expired.call_count == expected_batches
    for call in drafts.purge_expired.call_args_list:
        assert call.args[0].principal_id == "dagster-callback" and call.args[0].tenant_id is None
        assert call.kwargs == {"limit": 100}
    logger.info.assert_called_once_with(
        "workspace_draft_expiry_purge", purged=100 * expected_batches, remaining=remaining
    )
