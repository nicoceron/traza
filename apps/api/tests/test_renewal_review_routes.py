"""Real private routes and SQLite; explicit synthetic acquisition/retained-proof port."""

from contextlib import contextmanager
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_opportunity_routes import Reads, save_body

from cpdi_api import create_app
from cpdi_contracts import CreateApiClientRequest, MutationContext, canonical_json_hash
from cpdi_contracts.opportunities import BuyerSnapshot, snapshot_id
from cpdi_contracts.renewal_reviews import ContractIdentity, ContractRevalidation
from cpdi_contracts.source_operations import CapabilityDecisionCommand
from cpdi_contracts.workflows import UpdateWorkRequest, WorkContent, WorkScope


def context(actor="admin-a", *, tenant="tenant-a", key=None):
    return MutationContext(
        trace_id="isolated-renewal-api",
        tenant_id=tenant,
        principal_id=actor,
        purpose_code="private_workflow",
        idempotency_key=key or str(uuid4()),
    )


class RenewalReads(Reads):
    """Only the source port is substituted; normal routes own all private writes."""

    def __init__(self):
        super().__init__()
        raw = self.evidence.model_dump(mode="json")
        raw["rows"][0].update(
            buyer_identifier="ISOLATED-BUYER-ID",
            reference_date="2025-06-01T00:00:00",
            end_date="2026-09-10T00:00:00",
        )
        raw["projection_sha256"] = canonical_json_hash(raw["rows"])
        self.evidence = BuyerSnapshot.model_validate({**raw, "snapshot_id": snapshot_id(raw)})
        row = self.evidence.rows[0]
        proof = {
            "schema_version": "contract-revalidation/1",
            "dataset_id": "jbjy-vk9h",
            "identity": ContractIdentity.from_row(row).model_dump(mode="json"),
            "row": row.model_dump(mode="json"),
            "row_sha256": canonical_json_hash(row),
            "source_updated_at": "2026-08-27T12:00:00Z",
            "source_revision": "1787832000",
            "schema_sha256": "b" * 64,
            "query_sha256": "c" * 64,
            "responses": [
                {
                    "url": f"https://www.datos.gov.co/{endpoint}/jbjy-vk9h.json",
                    "status": 200,
                    "retrieved_at": "2026-08-27T12:00:00Z",
                    "body_sha256": str(index + 1) * 64,
                    "size_bytes": 100,
                }
                for index, endpoint in enumerate(("api/views", "resource", "api/views"))
            ],
        }
        self.proof = ContractRevalidation.model_validate(
            {**proof, "proof_id": "cr-" + canonical_json_hash(proof)}
        )
        self.fresh_reads = 0
        self.proof_reads = 0
        self.available = True
        self.after_fresh = None

    async def revalidate_contract(self, identity):
        assert self.available, "Unexpected source read during retained replay"
        assert identity == self.proof.identity
        self.fresh_reads += 1
        if self.after_fresh:
            self.after_fresh()
        return self.proof.model_dump(mode="json")

    def resolve_contract(self, proof_id):
        assert self.available, "Unexpected proof lookup during committed replay"
        assert proof_id == self.proof.proof_id
        self.proof_reads += 1
        return self.proof.model_dump(mode="json")


@pytest.fixture
def renewal(api_bundle):
    source = RenewalReads()
    app = create_app(
        api_bundle.settings.model_copy(update={"max_request_bytes": 60000}),
        replace(api_bundle.services, opportunity_reads=source),
    )
    with TestClient(app, base_url="https://api.example.test") as client:
        actor = client.get("/v1/me", headers=api_bundle.auth).json()["principal_id"]
        case = client.post(
            "/v1/cases/from-opportunity",
            json=save_body(source),
            headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())},
        )
        assert case.status_code == 201, case.text
        content = WorkContent(
            owner=actor,
            scope=WorkScope(
                question="Review a contract renewal hypothesis",
                geography="National",
                as_of="2026-08-27",
            ),
        )
        response = client.post(
            "/v1/workflows",
            json={
                "kind": "opportunity",
                "title": "Isolated renewal review",
                "opportunity_case_id": case.json()["case_id"],
                "content": content.model_dump(mode="json"),
            },
            headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())},
        )
        assert response.status_code == 201, response.text
        work = response.json()
        request = {
            "selection": {
                "expected_revision": work["revision"],
                "work_sha256": work["sha256"],
                "evidence_id": work["evidence"][0]["evidence_id"],
                "evidence_sha256": work["evidence"][0]["sha256"],
                "observation_id": source.evidence.rows[0].observation_id,
            },
            "planning_date": "2026-08-27",
            "horizon_days": 30,
        }
        yield client, source, actor, work, request


def preview(client, bundle, work, request):
    response = client.post(
        f"/v1/workflows/{work['case_id']}/renewal-review/preview",
        json=request,
        headers=bundle.auth,
    )
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    value = response.json()
    return {
        **request,
        "proof_id": value["proof"]["proof_id"],
        "preview_sha256": value["sha256"],
        "rationale": "Unconfirmed planning hypothesis; inspect official modifications.",
    }


def withdraw(bundle):
    admin = context()
    with bundle.state.write(admin) as session:
        session.source_operations.decide(
            "buyer_discovery",
            CapabilityDecisionCommand(
                action="withdraw", reason="Isolated authority test", customer_message="Unavailable"
            ),
            admin,
            gates=[],
            index_sha256="a" * 64,
        )


def test_lost_reply_exact_receipt_replay_without_source_or_proof_lookup(api_bundle, renewal):
    client, source, _actor, work, request = renewal
    body = preview(client, api_bundle, work, request)
    assert (source.fresh_reads, source.proof_reads) == (1, 0)
    path = f"/v1/workflows/{work['case_id']}/renewal-review"
    key = str(uuid4())
    headers = {**api_bundle.auth, "Idempotency-Key": key}
    response = client.post(path, json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    accepted = response.json()
    assert accepted["revision"] == 2
    assert accepted["evidence"] == work["evidence"]
    source.available = False
    withdraw(api_bundle)
    digest = canonical_json_hash({"action": f"renewal-review:{work['case_id']}", "body": body})
    operation = f"/v1/workflow-operations/{key}?request_sha256={digest}"
    admin = context()
    with api_bundle.state.write(admin) as session:
        other = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Other renewal actor", roles=["analyst"]
            ),
            admin,
        )
    other_auth = {"Authorization": "Bearer " + other.bearer_token.get_secret_value()}
    assert client.get(operation, headers=other_auth).status_code == 409
    assert (
        client.post(path, json=body, headers={**other_auth, "Idempotency-Key": key}).status_code
        == 409
    )
    # The response is treated as lost; recover the exact actor/request receipt.
    assert client.get(operation, headers=api_bundle.auth).json() == accepted
    assert (
        client.get(f"/v1/workflows/{work['case_id']}?revision=2", headers=api_bundle.auth).json()
        == accepted
    )
    replay = client.post(path, json=body, headers=headers)
    assert replay.status_code == 200, replay.text
    assert "no-store" in replay.headers["cache-control"]
    assert replay.json() == accepted
    assert (source.fresh_reads, source.proof_reads) == (1, 1)
    history = client.get(f"/v1/workflows/{work['case_id']}/history", headers=api_bundle.auth)
    assert history.status_code == 200, history.text
    assert len(history.json()["items"]) == 2


def test_foreign_actor_and_closed_query_refuse_before_source_io(api_bundle, renewal):
    client, source, _actor, work, request = renewal
    admin = context("admin-b", tenant="tenant-b")
    with api_bundle.state.write(admin) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-b", display_name="Foreign renewal", roles=["analyst"]
            ),
            admin,
        )
    foreign = {"Authorization": "Bearer " + issued.bearer_token.get_secret_value()}
    path = f"/v1/workflows/{work['case_id']}/renewal-review/preview"
    assert client.post(path, json=request, headers=foreign).status_code in (403, 404)
    rejected = client.post(path + "?source=other", json=request, headers=api_bundle.auth)
    assert rejected.status_code == 400
    assert source.fresh_reads == 0


@pytest.mark.parametrize("mode", ["revoke", "withdraw"])
def test_preview_rechecks_current_authority_after_source_io(api_bundle, renewal, mode):
    client, source, actor, work, request = renewal

    def intervene():
        if mode == "withdraw":
            withdraw(api_bundle)
        else:
            admin = context()
            with api_bundle.state.write(admin) as session:
                session.principals.revoke_api_client(actor, admin)

    source.after_fresh = intervene
    response = client.post(
        f"/v1/workflows/{work['case_id']}/renewal-review/preview",
        json=request,
        headers=api_bundle.auth,
    )
    assert response.status_code in (401, 403, 503), response.text
    assert source.fresh_reads == 1 and source.proof_reads == 0
    admin = context()
    with api_bundle.state.read(admin) as session:
        assert session.workflows.get(work["case_id"], admin).model_dump(mode="json") == work


@pytest.mark.parametrize("mode", ["revoke", "withdraw", "head_changed"])
def test_save_rechecks_exact_case_and_authority_inside_writer(
    api_bundle, renewal, monkeypatch, mode
):
    client, source, actor, work, request = renewal
    body = preview(client, api_bundle, work, request)
    key = str(uuid4())
    original = api_bundle.state.write
    intervened = False

    @contextmanager
    def fenced(current):
        nonlocal intervened
        if current.idempotency_key == key and not intervened:
            intervened = True
            admin = context()
            with original(admin) as session:
                if mode == "revoke":
                    session.principals.revoke_api_client(actor, admin)
                elif mode == "withdraw":
                    session.source_operations.decide(
                        "buyer_discovery",
                        CapabilityDecisionCommand(
                            action="withdraw",
                            reason="Final writer fence",
                            customer_message="Unavailable",
                        ),
                        admin,
                        gates=[],
                        index_sha256="a" * 64,
                    )
                else:
                    prior = session.workflows.get(work["case_id"], admin)
                    session.workflows.update(
                        work["case_id"],
                        UpdateWorkRequest(
                            expected_revision=1,
                            content=prior.content.model_copy(update={"note": "Concurrent edit"}),
                        ),
                        admin,
                    )
        with original(current) as session:
            yield session

    monkeypatch.setattr(api_bundle.state, "write", fenced)
    response = client.post(
        f"/v1/workflows/{work['case_id']}/renewal-review",
        json=body,
        headers={**api_bundle.auth, "Idempotency-Key": key},
    )
    assert response.status_code in (401, 403, 409, 503), response.text
    assert intervened and (source.fresh_reads, source.proof_reads) == (1, 1)
    admin = context()
    with api_bundle.state.read(admin) as session:
        current = session.workflows.get(work["case_id"], admin)
        assert not current.content.renewal_reviews
        assert current.revision == (2 if mode == "head_changed" else 1)
        assert current.evidence == session.workflows.get(work["case_id"], admin, 1).evidence
