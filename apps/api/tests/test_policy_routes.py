"""Isolated actual API/state policy lifecycle, without source calls."""

from fastapi.testclient import TestClient

from cpdi_contracts import CreateApiClientRequest, MutationContext, canonical_json_hash


def policy_body():
    return {
        "name": "Isolated test policy",
        "purpose": "Test case review",
        "subject_type": "legal_entity",
        "jurisdiction": "Colombia",
        "change_reason": "Test publication",
        "independent_reviewer": True,
        "review_role": "reviewer",
        "priority_rule": "mandatory_gaps_then_candidate_findings_then_routine/1",
        "checks": [
            {
                "check_id": "source-OFAC_SDN",
                "source_id": "OFAC_SDN",
                "label": "Test OFAC rule",
                "requirement": "required",
                "collection": "existing_reader",
                "freshness_hours": 24,
                "rationale": "Isolated test; not universal legal applicability",
            }
        ],
    }


def manager_headers(bundle):
    context = MutationContext(
        trace_id="test-policy",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="policy-api-client",
    )
    with bundle.state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Isolated policy author",
                roles=["workspace_admin"],
            ),
            context,
        )
    return {"Authorization": "Bearer " + issued.bearer_token.get_secret_value()}


def test_policy_api_publish_exact_draft_replay_history_and_reader_permissions(api_bundle):
    headers = manager_headers(api_bundle)
    with TestClient(api_bundle.public, base_url="https://api.example.test") as client:
        denied = client.post(
            "/v1/policies",
            json=policy_body(),
            headers={**api_bundle.auth, "Idempotency-Key": "denied-policy"},
        )
        assert denied.status_code == 403
        draft = client.post(
            "/v1/policies",
            json=policy_body(),
            headers={**headers, "Idempotency-Key": "create-policy"},
        )
        assert draft.status_code == 201, draft.text
        record = draft.json()
        preview = client.post("/v1/policies/test", json=record["content"], headers=headers)
        assert preview.status_code == 200
        assert preview.json()["content_sha256"] == canonical_json_hash(record["content"])
        assert (
            client.get(f"/v1/policies/{record['policy_id']}", headers=api_bundle.auth).status_code
            == 404
        )
        body = {"expected_revision": 1, "content_sha256": preview.json()["content_sha256"]}
        endpoint = f"/v1/policies/{record['policy_id']}/publish"
        published = client.post(
            endpoint, json=body, headers={**headers, "Idempotency-Key": "publish-policy"}
        )
        assert published.status_code == 200, published.text
        assert published.json()["revision"] == 2
        assert (
            client.post(
                endpoint, json=body, headers={**headers, "Idempotency-Key": "publish-policy"}
            ).json()
            == published.json()
        )
        assert (
            client.get(f"/v1/policies/{record['policy_id']}", headers=api_bundle.auth).json()
            == published.json()
        )
        history = client.get(
            f"/v1/policies/{record['policy_id']}/history?published_only=false", headers=headers
        )
        assert [item["revision"] for item in history.json()["items"]] == [2, 1]
        assert (
            client.get("/v1/policies?published_only=false", headers=api_bundle.auth).status_code
            == 403
        )
        assert client.get("/v1/policies?invented=true", headers=headers).status_code == 400


def test_policy_preview_cannot_activate_unknown_reader_or_disable_separation(api_bundle):
    headers = manager_headers(api_bundle)
    with TestClient(api_bundle.public, base_url="https://api.example.test") as client:
        body = policy_body()
        body["checks"][0]["source_id"] = "UNCONNECTED_PRIVATE_SOURCE"
        assert client.post("/v1/policies/test", json=body, headers=headers).status_code == 422
        body = policy_body()
        body["independent_reviewer"] = False
        assert client.post("/v1/policies/test", json=body, headers=headers).status_code == 422
