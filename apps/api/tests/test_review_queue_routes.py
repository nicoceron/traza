"""Queue API verifies actor, tenant, lifecycle and exact revision through real middleware."""

from datetime import UTC, date, datetime

from fastapi.testclient import TestClient

from cpdi_contracts import CreateApiClientRequest, MutationContext, canonical_json_hash
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkEvidence, WorkScope


def context(tenant="tenant-a", actor="admin-a", key="queue-fixture"):
    return MutationContext(
        trace_id="isolated-queue",
        tenant_id=tenant,
        principal_id=actor,
        purpose_code="isolated_test",
        idempotency_key=key,
    )


def retained_work(bundle):
    ctx = context()
    payload = {"name": "Isolated queue fixture"}
    with bundle.state.write(ctx) as session:
        return session.workflows.create(
            CreateWorkRequest(
                kind="shortlist",
                title="Assigned evidence review",
                candidate_ids=["company-candidate-" + "a" * 64],
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(
                        question="Review isolated evidence",
                        geography="National",
                        as_of=date(2026, 8, 27),
                    ),
                ),
            ),
            [
                WorkEvidence(
                    evidence_id="source-one",
                    kind="directory",
                    source_identity="test-only",
                    source_revision="test-r1",
                    observed_at=datetime(2026, 8, 27, tzinfo=UTC),
                    complete=True,
                    payload=payload,
                    sha256=canonical_json_hash(payload),
                )
            ],
            ctx,
        )


def issue(bundle, tenant, actor, roles):
    ctx = context(tenant, actor, "queue-token-" + actor)
    with bundle.state.write(ctx) as session:
        value = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id=tenant,
                display_name="Isolated queue reader",
                roles=roles,
            ),
            ctx,
        )
    return {"Authorization": "Bearer " + value.bearer_token.get_secret_value()}


def test_queue_exact_revision_acknowledgement_and_validation(api_bundle):
    work = retained_work(api_bundle)
    with TestClient(api_bundle.public) as client:
        assert client.get("/v1/review-queue").status_code == 401
        response = client.get("/v1/review-queue?assignment=all", headers=api_bundle.auth)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store, private"
        item = response.json()["items"][0]
        assert item["case_id"] == work.case_id
        body = dict(
            expected_revision=item["revision"],
            work_sha256=item["work_sha256"],
            attention_sha256=item["attention_sha256"],
            reason="Reviewed pending evidence only",
        )
        endpoint = f"/v1/review-queue/{work.case_id}/acknowledge"
        assert client.post(endpoint, json=body, headers=api_bundle.auth).status_code == 400
        headers = {**api_bundle.auth, "Idempotency-Key": "queue-acknowledgement"}
        ack = client.post(endpoint, json=body, headers=headers)
        assert ack.status_code == 200, ack.text
        assert client.post(endpoint, json=body, headers=headers).json() == ack.json()
        assert (
            client.get("/v1/review-queue?assignment=all", headers=api_bundle.auth).json()["items"]
            == []
        )
        assert client.get(
            "/v1/review-queue?assignment=all&acknowledged=only", headers=api_bundle.auth
        ).json()["items"][0]["acknowledged"]
        current = client.get(f"/v1/workflows/{work.case_id}", headers=api_bundle.auth).json()
        assert (
            current["revision"] == work.revision
            and current["content"]["decision"]["disposition"] == "pending"
        )
        for suffix, status in (
            ("?limit=51", 422),
            ("?assignment=unknown", 422),
            ("?limit=1&limit=2", 400),
            ("?unknown=1", 400),
        ):
            assert (
                client.get("/v1/review-queue" + suffix, headers=api_bundle.auth).status_code
                == status
            )


def test_queue_tenant_readonly_and_live_restriction(api_bundle):
    work = retained_work(api_bundle)
    other = issue(api_bundle, "tenant-b", "admin-b", ["analyst"])
    reader = issue(api_bundle, "tenant-a", "admin-a", ["viewer"])
    with TestClient(api_bundle.public) as client:
        assert client.get("/v1/review-queue?assignment=all", headers=other).json()["items"] == []
        response = client.get("/v1/review-queue?assignment=all", headers=reader)
        assert response.status_code == 200, response.text
        item = response.json()["items"][0]
        body = dict(
            expected_revision=item["revision"],
            work_sha256=item["work_sha256"],
            attention_sha256=item["attention_sha256"],
            reason="Read-only actor cannot acknowledge",
        )
        assert (
            client.post(
                f"/v1/review-queue/{work.case_id}/acknowledge",
                json=body,
                headers={**reader, "Idempotency-Key": "readonly-queue-ack"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/v1/review-queue/{work.case_id}/acknowledge",
                json=body,
                headers={**other, "Idempotency-Key": "foreign-queue-ack"},
            ).status_code
            == 404
        )
        ctx = context(key="restrict-queue-case")
        with api_bundle.state.write(ctx) as session:
            session.lifecycle.update(
                work.case_id,
                LifecycleCommand(
                    expected_version=0,
                    access="restricted",
                    retain_until=None,
                    reason="Evidence access restricted for review",
                ),
                ctx,
            )
        assert (
            client.get("/v1/review-queue?assignment=all", headers=api_bundle.auth).json()["items"]
            == []
        )
