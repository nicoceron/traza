"""Usage, support and source-operations routes over isolated fixtures, never production."""

from dataclasses import replace
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from cpdi_api import RepeatedWorkService, create_app
from cpdi_contracts import (
    CreateApiClientRequest,
    DependencyUnavailable,
    MutationContext,
    canonical_json_hash,
)
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    WorkContent,
    WorkEvidence,
    WorkScope,
)

NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)
CONTRACT = {"mapping_id": "isolated-test-contract/1", "grain": "isolated test grain only"}


class Screening:
    """Isolated list reader; its output is never a production observation."""

    def __init__(self, failure=None):
        self.failure, self.calls = failure, 0

    async def lookup(self, kind, value):
        raise AssertionError((kind, value))

    async def screening(self, name):
        self.calls += 1
        if self.failure:
            raise self.failure
        # A truthful unavailable result: the isolated reader queried no list.
        return {
            "version": "ofac-organization-names/1",
            "status": "unavailable",
            "candidates": [],
            "evidence": [],
            "errors": ["ISOLATED_TEST_NOT_QUERIED"],
            "clearance": False,
            "auto_merge": False,
            "not_checked": ["OFAC_SDN", "UN_SECURITY_COUNCIL"],
            "aliases_complete": False,
            "primary_organizations_checked": 0,
            "strong_aliases_checked": 0,
            "truncated": False,
        }

    async def screening_sources(self, name, source_ids):
        raise AssertionError((name, source_ids))


class Directory:
    def discover(self, query, limit):
        return {"isolated_test": query, "limit": limit}

    def lookup_candidate(self, candidate_id):
        raise AssertionError(candidate_id)


class Index:
    """Isolated runtime index; production derives these values from the producers."""

    def __init__(self):
        self.contract = dict(CONTRACT)

    def capability(self, capability_id):
        return {
            "capability_id": capability_id,
            "configured": True,
            "sources": [
                {"source_identity": "test-only", "role": "Prueba aislada", "version": None}
            ],
            "budgets": [{"name": "max_bytes", "value": 1024, "unit": "bytes"}],
            "runs": [],
            "run_store_shared_with": [],
            "contracts": [
                {
                    "mapping_id": CONTRACT["mapping_id"],
                    "contract_sha256": canonical_json_hash(self.contract),
                    "kind": "source_extension",
                    "status": "isolated_test",
                    "used": capability_id == "organization_screening",
                }
            ],
            "gates": [
                {"gate": "schema", "state": "passed", "code": "LAST_RUN_ACCEPTED", "detail": "Ok"},
            ],
            "observed_at": NOW.isoformat(),
            "index_sha256": "e" * 64,
        }

    def meaning_contracts(self):
        return [
            {
                "mapping_id": CONTRACT["mapping_id"],
                "kind": "source_extension",
                "source_identity": "test-only",
                "status": "isolated_test",
                "contract_sha256": canonical_json_hash(self.contract),
                "facets": {
                    "grain": self.contract["grain"],
                    "units": [],
                    "universe": [],
                    "crosswalk": [],
                    "partition": [],
                    "time_basis": [],
                    "evidence": [],
                    "warnings": [],
                },
                "used_by": ["organization_screening"],
            }
        ]

    def raw_contract(self, mapping_id):
        assert mapping_id == CONTRACT["mapping_id"]
        return self.contract

    def ontology_version(self):
        return "f" * 64


def client_for(api_bundle, role, key):
    ctx = MutationContext(
        trace_id="operations-test",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key=key,
    )
    with api_bundle.state.write(ctx) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(tenant_id="tenant-a", display_name=role, roles=[role]), ctx
        )
    return {"Authorization": f"Bearer {issued.bearer_token.get_secret_value()}"}


def application(api_bundle, **services):
    return TestClient(
        create_app(api_bundle.settings, replace(api_bundle.services, **services)),
        base_url="https://api.example.test",
    )


def relationship_case(api_bundle):
    ctx = MutationContext(
        trace_id="operations-case",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="operations-case",
    )
    payload = {
        "name": "Isolated usage test subject",
        "isolated_test": "not a production observation",
    }
    evidence = WorkEvidence(
        evidence_id="test-directory",
        kind="directory",
        source_identity="test-only",
        source_revision="test-one",
        observed_at=NOW,
        complete=True,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )
    request = CreateWorkRequest(
        kind="relationship",
        title="Isolated usage test",
        candidate_ids=["company-candidate-" + "a" * 64],
        content=WorkContent(
            owner="admin-a",
            scope=WorkScope(
                question="Isolated test",
                geography="Test only",
                as_of="2026-08-27",
                policy_name="Test policy",
                policy_version="test-v1",
            ),
        ),
    )
    with api_bundle.state.write(ctx) as session:
        return session.workflows.create(request, [evidence], ctx)


def test_budget_refusal_is_explicit_before_any_source_call(api_bundle):
    admin = client_for(api_bundle, "workspace_admin", "operations-admin")
    reads = Screening()
    client = application(api_bundle, repeated_work=RepeatedWorkService(api_bundle.state, reads))
    case = relationship_case(api_bundle)
    rows = {"title": "Lote aislado", "policy_version": "test-v1", "rows": []}
    rows["rows"] = [{"row_id": "1", "case_id": case.case_id}]
    preview = client.post("/v1/batches/preview", json=rows, headers=api_bundle.auth).json()
    batch = client.post(
        "/v1/batches",
        json={"input": rows, "preview_sha256": preview["preview_sha256"]},
        headers={**api_bundle.auth, "Idempotency-Key": "operations-batch"},
    ).json()
    body = {
        "scope": "workspace",
        "metric": "billable_units",
        "limit": 0,
        "reason": "Pausa de ejecuciones del piloto",
    }
    budget = client.post(
        "/v1/usage/budgets", json=body, headers={**admin, "Idempotency-Key": "operations-budget"}
    )
    assert budget.status_code == 200, budget.text
    analyst = client.post(
        "/v1/usage/budgets",
        json={**body, "expected_revision": 1, "limit": 3},
        headers={**api_bundle.auth, "Idempotency-Key": "operations-budget-analyst-2"},
    )
    assert analyst.status_code == 403
    preview_admission = client.get("/v1/usage/admission?units=1", headers=api_bundle.auth).json()
    assert preview_admission["admitted"] is False
    refused = client.post(
        f"/v1/batches/{batch['batch_id']}/execute",
        json={},
        headers={**api_bundle.auth, "Idempotency-Key": "operations-execute"},
    )
    assert refused.status_code == 422, refused.text
    error = refused.json()["error"]
    assert error["code"] == "USAGE_BUDGET_EXHAUSTED"
    assert error["details"]["limit"] == 0 and error["details"]["attempts_in_this_run"] == 0
    assert reads.calls == 0
    summary = client.get("/v1/usage/summary", headers=api_bundle.auth).json()
    assert summary["totals"]["refused"] == 1 and summary["totals"]["units"] == 0
    assert summary["pricing"]["configured"] is False
    page = client.get("/v1/usage/attempts?outcome=refused", headers=api_bundle.auth).json()
    assert page["items"][0]["refusal"]["budget_id"] == budget.json()["budget_id"]
    assert client.get("/v1/usage/summary?extra=1", headers=api_bundle.auth).status_code == 400
    assert (
        client.get("/v1/usage/summary?period=2026-13", headers=api_bundle.auth).status_code == 422
    )
    digest = canonical_json_hash(
        {"action": "set_budget", "body": {**body, "credential_id": None, "expected_revision": None}}
    )
    assert (
        client.get(
            f"/v1/usage-operations/operations-budget?request_sha256={digest}", headers=admin
        ).json()
        == budget.json()
    )
    failures = client.get("/v1/support/failures", headers=api_bundle.auth).json()["items"]
    assert failures[0]["source"] == "run_attempt" and failures[0]["outcome"] == "refused"


def test_quarantine_fails_closed_only_for_that_capability_and_restores(api_bundle):
    steward = client_for(api_bundle, "data_steward", "operations-steward")
    admin = client_for(api_bundle, "workspace_admin", "operations-admin-q")
    reads = Screening()
    client = application(
        api_bundle,
        organization_reads=reads,
        company_directory=Directory(),
        source_operations=Index(),
    )
    assert (
        client.get("/v1/organizations/screening?name=Prueba", headers=api_bundle.auth).status_code
        == 200
    )
    assert client.get("/v1/source-operations/capabilities", headers=admin).status_code == 403
    listing = client.get("/v1/source-operations/capabilities", headers=steward)
    assert listing.status_code == 200, listing.text
    screening = next(
        item
        for item in listing.json()["items"]
        if item["binding"]["capability_id"] == "organization_screening"
    )
    assert screening["serving"]["state"] == "active"
    assert screening["semantic_gate"]["code"] == "NO_STEWARD_DECISION"
    command = {
        "action": "quarantine",
        "reason": "Cambio de esquema pendiente de revisión.",
        "customer_message": "La verificación en listas está en mantenimiento.",
    }
    decided = client.post(
        "/v1/source-operations/capabilities/organization_screening/decisions",
        json=command,
        headers={**steward, "Idempotency-Key": "operations-quarantine"},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["gate_snapshot"][-1]["gate"] == "semantic"
    blocked = client.get("/v1/organizations/screening?name=Prueba", headers=api_bundle.auth)
    assert blocked.status_code == 503
    assert blocked.json()["error"]["code"] == "CAPABILITY_QUARANTINED"
    assert reads.calls == 1
    assert (
        client.get("/v1/organizations/discover?query=Prueba", headers=api_bundle.auth).status_code
        == 200
    )
    status = client.get("/v1/support/status", headers=api_bundle.auth).json()
    components = {item["key"]: item for item in status["components"]}
    assert components["organization_screening"]["status"] == "unavailable"
    assert components["company_directory"]["status"] == "operational"
    assert components["buyer_discovery"]["status"] == "disabled"
    assert "http" not in str(status) and "sqlite" not in str(status)
    detail = client.get(
        "/v1/source-operations/capabilities/organization_screening", headers=steward
    ).json()
    assert detail["impact"]["tenant_work"] == "requires_case_read"
    assert "company_directory" in detail["impact"]["unaffected_capabilities"]
    restored = client.post(
        "/v1/source-operations/capabilities/organization_screening/decisions",
        json={
            **command,
            "action": "restore",
            "expected_revision": 1,
            "customer_message": "La verificación en listas volvió a operar.",
        },
        headers={**steward, "Idempotency-Key": "operations-restore"},
    )
    assert restored.status_code == 200, restored.text
    assert (
        client.get("/v1/organizations/screening?name=Prueba", headers=api_bundle.auth).status_code
        == 200
    )


def test_meaning_rejection_blocks_and_stale_content_requires_new_review(api_bundle):
    steward = client_for(api_bundle, "data_steward", "operations-meaning")
    index = Index()
    client = application(api_bundle, organization_reads=Screening(), source_operations=index)
    page = client.get("/v1/source-operations/meaning", headers=steward)
    assert page.status_code == 200, page.text
    assert page.json()["items"][0]["decision_state"] == "undecided"
    sha = canonical_json_hash(index.contract)
    body = {
        "mapping_id": CONTRACT["mapping_id"],
        "contract_sha256": sha,
        "decision": "reject",
        "rationale": "El universo no está documentado para esta partición.",
        "evidence_checked": ["universe", "partition"],
    }
    rejected = client.post(
        "/v1/source-operations/meaning/decisions",
        json=body,
        headers={**steward, "Idempotency-Key": "operations-meaning-reject"},
    )
    assert rejected.status_code == 200, rejected.text
    blocked = client.get("/v1/organizations/screening?name=Prueba", headers=api_bundle.auth)
    assert blocked.json()["error"]["code"] == "CAPABILITY_MEANING_BLOCKED"
    index.contract = {**CONTRACT, "grain": "isolated grain after correction"}
    detail = client.get(
        "/v1/source-operations/meaning/contract",
        params={"mapping_id": CONTRACT["mapping_id"]},
        headers=steward,
    ).json()
    assert detail["decision_state"] == "stale" and detail["impact"]["reject_blocks"] == [
        "organization_screening"
    ]
    stale = client.post(
        "/v1/source-operations/meaning/decisions",
        json={**body, "decision": "approve", "expected_revision": 1},
        headers={**steward, "Idempotency-Key": "operations-meaning-stale"},
    )
    assert stale.status_code == 409
    approved = client.post(
        "/v1/source-operations/meaning/decisions",
        json={
            **body,
            "decision": "approve",
            "expected_revision": 1,
            "contract_sha256": canonical_json_hash(index.contract),
        },
        headers={**steward, "Idempotency-Key": "operations-meaning-approve"},
    )
    assert approved.status_code == 200, approved.text
    assert (
        client.get("/v1/organizations/screening?name=Prueba", headers=api_bundle.auth).status_code
        == 200
    )
    assert client.get("/v1/source-operations/meaning", headers=api_bundle.auth).status_code == 403


def test_server_failures_leave_safe_receipts_bound_to_support_requests(api_bundle):
    client = application(
        api_bundle,
        organization_reads=Screening(
            DependencyUnavailable("Isolated outage.", code="ORGANIZATION_SOURCE_UNAVAILABLE")
        ),
    )
    failed = client.get("/v1/organizations/screening?name=Prueba", headers=api_bundle.auth)
    assert failed.status_code == 503
    trace = failed.headers["x-trace-id"]
    items = client.get("/v1/support/failures", headers=api_bundle.auth).json()["items"]
    assert items[0] == {
        **items[0],
        "source": "request",
        "trace_id": trace,
        "operation": "GET /v1/organizations/screening",
        "status_code": 503,
        "error_code": "ORGANIZATION_SOURCE_UNAVAILABLE",
    }
    request = {
        "category": "service_error",
        "summary": "Fallo en verificación",
        "description": "La verificación en listas no respondió.",
        "trace_id": trace,
    }
    headers = {**api_bundle.auth, "Idempotency-Key": "operations-support"}
    submitted = client.post("/v1/support/requests", json=request, headers=headers)
    assert submitted.status_code == 201, submitted.text
    assert submitted.json()["trace_binding"]["record_kinds"] == ["request_failure"]
    assert client.post("/v1/support/requests", json=request, headers=headers).json() == (
        submitted.json()
    )
    respond = client.post(
        f"/v1/support/requests/{submitted.json()['request_id']}/respond",
        json={"expected_revision": 1, "status": "resolved", "message": "Autorrespuesta."},
        headers={**api_bundle.auth, "Idempotency-Key": "operations-self-respond"},
    )
    assert respond.status_code == 403
    other = client.get("/v1/support/failures", headers=client_for(api_bundle, "viewer", "viewer-x"))
    assert other.json()["items"] == []
    assert client.get("/v1/support/failures").status_code == 401
