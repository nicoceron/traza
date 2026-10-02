"""Authorized history routes using real P05 watch observations and middleware."""

from datetime import timedelta

from fastapi.testclient import TestClient
from test_review_queue_routes import issue
from tests.e2e.test_policy_source_selection import case_with_policy, context

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.repeated_work import RefreshResult, SnapshotCollection, WatchContent


def retained_change(bundle):
    state = bundle.state
    case = case_with_policy(state)
    ctx = context("history-watch")
    with state.write(ctx) as session:
        watch = session.repeated_work.create_watch(
            WatchContent(
                title="Isolated change history",
                case_id=case.case_id,
                owner="admin-a",
                policy_version=case.content.scope.policy_version,
                interval_hours=1,
                freshness_hours=2,
            ),
            ctx,
        )
    for index in range(2):
        state._clock.value += timedelta(hours=2)
        ctx = context(f"history-refresh-{index}")
        with state.write(ctx) as session:
            claim = session.repeated_work.claim_watch(watch.watch_id, ctx)
        result = RefreshResult(
            case_id=case.case_id,
            case_revision=case.revision,
            observed_at=state._clock.now_utc(),
            policy_version=case.content.scope.policy_version,
            source_calls=0,
            collections=[
                SnapshotCollection(
                    source_identity="isolated-history",
                    comparison_key="isolated-scope",
                    revision=str(index),
                    accepted=True,
                    complete=True,
                    records={"native-id": canonical_json_hash(index)},
                )
            ],
        )
        with state.write(ctx) as session:
            session.repeated_work.complete_watch(claim, result, None, ctx)
    with state.read(ctx) as session:
        return session.repeated_work.changes(ctx)["items"][0]


def test_exact_history_filter_replay_and_actor_scoped_cursor(api_bundle):
    change = retained_change(api_bundle)
    path = f"/v1/changes/{change.change_id}"
    with TestClient(api_bundle.public) as client:
        listed = client.get("/v1/changes?state=open&limit=1", headers=api_bundle.auth)
        assert listed.status_code == 200 and len(listed.json()["items"]) == 1
        assert listed.headers["cache-control"] == "no-store, private"
        headers = {**api_bundle.auth, "Idempotency-Key": "review-change-api"}
        body = dict(
            expected_version=1,
            state="acknowledged",
            owner="admin-a",
            receipt="Isolated reviewer receipt",
        )
        saved = client.post(path, headers=headers, json=body)
        assert saved.status_code == 200, saved.text
        assert client.post(path, headers=headers, json=body).json() == saved.json()
        assert client.get("/v1/changes?state=open", headers=api_bundle.auth).json()["items"] == []
        history = client.get(path + "/history?limit=1", headers=api_bundle.auth)
        assert history.status_code == 200, history.text
        assert history.headers["cache-control"] == "no-store, private"
        entry = history.json()["items"][0]
        assert entry["version"] == 2 and entry["receipt"] == body["receipt"]
        detail = client.get(path + "/history/2", headers=api_bundle.auth)
        assert detail.status_code == 200
        assert detail.json()["entry"] == entry
        assert canonical_json_hash(detail.json()["value"]) == entry["change_sha256"]
        cursor = history.json()["next_cursor"]
        assert (
            client.get(
                path + "/history", params={"cursor": cursor}, headers=api_bundle.auth
            ).json()["items"][0]["version"]
            == 1
        )
        other = issue(api_bundle, "tenant-a", "admin-a", ["analyst"])
        assert (
            client.get(path + "/history", params={"cursor": cursor}, headers=other).status_code
            == 400
        )
        foreign = issue(api_bundle, "tenant-b", "admin-b", ["analyst"])
        assert client.get(path + "/history", headers=foreign).status_code == 404
        assert client.get(path + "/history/1", headers=foreign).status_code == 404
        assert client.get(path + "/history").status_code == 401


def test_change_history_queries_are_closed_and_limits_bounded(api_bundle):
    change = retained_change(api_bundle)
    path = f"/v1/changes/{change.change_id}/history"
    with TestClient(api_bundle.public) as client:
        for route in [
            "/v1/changes?unknown=true",
            "/v1/changes?state=open&state=all",
            path + "?version=1",
            path + "/1?limit=2",
        ]:
            assert client.get(route, headers=api_bundle.auth).status_code == 400
        for route in [
            "/v1/changes?state=unsupported",
            path + "?limit=21",
            path + "/0",
            path + "/99999999999999999999999",
        ]:
            assert client.get(route, headers=api_bundle.auth).status_code == 422
        assert client.get(path + "/999", headers=api_bundle.auth).status_code == 404
        assert (
            client.post(
                path, headers={**api_bundle.auth, "Idempotency-Key": "no-history-mutation"}, json={}
            ).status_code
            == 405
        )
