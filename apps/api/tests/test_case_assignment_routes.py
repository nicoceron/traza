"""Real middleware, P05 transactions and exact actor-bound recovery receipts."""

from fastapi.testclient import TestClient
from test_review_queue_routes import issue, retained_work

from cpdi_contracts import canonical_json_hash


def selection(work):
    return {
        "target_owner": "admin-a",
        "items": [{"case_id": work.case_id, "revision": work.revision, "sha256": work.sha256}],
    }


def test_assignment_preview_confirm_and_exact_recovery(api_bundle):
    work = retained_work(api_bundle)
    body = selection(work)
    key = "8dd1603f-0a32-40ce-a056-9e6bb199f63f"
    with TestClient(api_bundle.public) as client:
        preview = client.post("/v1/case-assignments/preview", json=body, headers=api_bundle.auth)
        assert preview.status_code == 200, preview.text
        assert preview.headers["cache-control"] == "no-store, private"
        value = preview.json()
        assert value["sha256"] == canonical_json_hash(
            {k: v for k, v in value.items() if k != "sha256"}
        )
        command = {**body, "preview_sha256": value["sha256"]}
        digest = canonical_json_hash({"action": "case_owner_assignment", "body": command})
        path = f"/v1/case-assignment-operations/{key}?request_sha256={digest}"
        absent = client.get(path, headers=api_bundle.auth)
        assert absent.status_code == 404
        assert absent.json()["error"]["code"] == "ASSIGNMENT_OPERATION_NOT_FOUND"
        response = client.post(
            "/v1/case-assignments",
            json=command,
            headers={**api_bundle.auth, "Idempotency-Key": key},
        )
        assert response.status_code == 200, response.text
        receipt = response.json()
        assert receipt["sha256"] == canonical_json_hash(
            {k: v for k, v in receipt.items() if k != "sha256"}
        )
        assert receipt["request_sha256"] == digest
        assert receipt["items"][0]["revision"] == work.revision + 1
        assert client.get(path, headers=api_bundle.auth).json() == receipt
        assert (
            client.post(
                "/v1/case-assignments",
                json=command,
                headers={**api_bundle.auth, "Idempotency-Key": key},
            ).json()
            == receipt
        )
        other = issue(api_bundle, "tenant-a", "admin-a", ["analyst"])
        assert client.get(path, headers=other).status_code == 409
        foreign = issue(api_bundle, "tenant-b", "admin-b", ["analyst"])
        assert client.get(path, headers=foreign).status_code == 404


def test_assignment_closed_query_finite_set_and_authorization(api_bundle):
    work = retained_work(api_bundle)
    body = selection(work)
    with TestClient(api_bundle.public) as client:
        assert client.post("/v1/case-assignments/preview", json=body).status_code == 401
        for malformed in [
            dict(body, query="all"),
            dict(body, items=[]),
            dict(body, items=body["items"] * 2),
            dict(body, items=body["items"] * 51),
        ]:
            assert client.post(
                "/v1/case-assignments/preview", json=malformed, headers=api_bundle.auth
            ).status_code in {413, 422}
        for query in ["?all=true", "?query=private", "?revision=1&revision=2"]:
            assert (
                client.post(
                    "/v1/case-assignments/preview" + query, json=body, headers=api_bundle.auth
                ).status_code
                == 400
            )
        reader = issue(api_bundle, "tenant-a", "admin-a", ["api_client"])
        assert (
            client.post("/v1/case-assignments/preview", json=body, headers=reader).status_code
            == 403
        )
        changed = dict(body, items=[dict(body["items"][0], sha256="a" * 64)])
        response = client.post(
            "/v1/case-assignments/preview", json=changed, headers=api_bundle.auth
        )
        assert (
            response.status_code == 409
            and response.json()["error"]["code"] == "ASSIGNMENT_CASE_CHANGED"
        )
        preview = client.post(
            "/v1/case-assignments/preview", json=body, headers=api_bundle.auth
        ).json()
        assert (
            client.post(
                "/v1/case-assignments",
                json={**body, "preview_sha256": preview["sha256"]},
                headers=api_bundle.auth,
            ).status_code
            == 400
        )
