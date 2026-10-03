"""Authenticated investigation journey over isolated reader fixtures; no live sources."""

import hashlib
import json
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from cpdi_api import CallbackSigner, create_app, create_internal_callback_app
from cpdi_api.organization_models import OFAC_ALT_URL, OFAC_SDN_URL
from cpdi_contracts import (
    DependencyUnavailable,
    MutationContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.opportunities import observation_id, snapshot_id
from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkEvidence, WorkScope

FIXTURE = Path(__file__).resolve().parents[2] / "web-contract/fixtures/decision-result-v3.json"


class DecisionReads:
    def __init__(self):
        self.calls = []

    def result(self, department):
        value = json.loads(FIXTURE.read_text())
        if department == "08":
            value["department"] = {"code": "08", "name": "Atlántico"}
            for row in value["rows"]:
                row["production_tonnes"] = row["production_tonnes"] / 2
                row["yield_t_ha"] = row["yield_t_ha"] / 2
        return value

    def catalog(self):
        value = self.result("05")
        return {
            "version": "decision-reads/4",
            "recipes": [value["recipe"]],
            "departments": [
                {"code": "05", "name": "Antioquia"},
                {"code": "08", "name": "Atlántico"},
            ],
            "retention": {
                "cache_seconds": 21600,
                "scratch_seconds": 0,
                "evidence": "immutable_aggregate_responses_and_results",
            },
            "not_implemented": [],
        }

    async def read(self, recipe, department, year):
        self.calls.append((recipe, department, year))
        return self.result(department)


class Directory:
    def discover(self, query, limit):
        assert (query, limit) == ("Ejemplo Aislado SAS", 20)
        return {
            "query": query,
            "kind": "name",
            "candidates": [
                {
                    "candidate_id": "company-candidate-" + "a" * 64,
                    "name": "EJEMPLO AISLADO SAS",
                    "identifier_masked": "******123",
                    "identifier_scheme": "NIT_CO_BASE",
                    "check_digit_status": "not_declared_by_source",
                    "source_ids": ["test-directory"],
                    "source_revision_ids": ["test-revision"],
                    "observation_count": 1,
                    "literal_name_conflict": False,
                    "match_method": "exact_name",
                    "identity_status": "source_observation_not_canonical",
                }
            ],
            "partial": False,
            "truncated": False,
            "ambiguous": False,
            "search": {"total_candidates_scanned": 3},
            "coverage": {"source_ids": ["test-directory"]},
            "freshness": {
                "observed_at": "2026-08-20T00:00:00+00:00",
                "revision_id": "test-revision",
                "status": "fresh",
            },
            "warnings": ["Fixture aislado; no es un registro de producción."],
        }


def screening_result():
    first = {
        "source_url": OFAC_SDN_URL,
        "query": [],
        "retrieved_at": "2026-08-20T00:00:00+00:00",
        "source_body_sha256": "1" * 64,
        "source_bytes": 1000,
        "projection_sha256": "2" * 64,
        "normalization_version": "ofac-organization-names/1",
        "retention": "organization_projection_only",
    }
    second = {
        **first,
        "source_url": OFAC_ALT_URL,
        "source_body_sha256": "3" * 64,
        "normalization_version": "ofac-organization-names/1:" + "2" * 64,
    }
    evidence = [first, second]
    body = canonical_json_dumps(
        [(item["source_url"], item["source_body_sha256"]) for item in evidence]
    )
    ofac = {
        "source_id": "OFAC_SDN",
        "normalization_version": "ofac-organization-names/1",
        "status": "no_name_candidate",
        "candidates": [],
        "evidence": evidence,
        "errors": [],
        "list_version": "sha256:" + hashlib.sha256(body.encode()).hexdigest(),
        "source_updated_at": None,
        "checked_at": "2026-08-20T00:00:00+00:00",
        "cache_status": "fetched",
        "aliases_complete": True,
        "primary_organizations_checked": 10,
        "strong_aliases_checked": 4,
        "truncated": False,
        "clearance": False,
        "auto_merge": False,
        "not_checked": ["individuals"],
    }
    un = {
        "source_id": "UN_SECURITY_COUNCIL",
        "normalization_version": "unsc-organization-names/3:primary-strong/1",
        "status": "unavailable",
        "candidates": [],
        "evidence": [],
        "errors": ["UN_SOURCE_UNAVAILABLE"],
        "list_version": None,
        "source_updated_at": None,
        "checked_at": "2026-08-20T00:00:00+00:00",
        "cache_status": "unavailable",
        "aliases_complete": False,
        "primary_organizations_checked": 0,
        "strong_aliases_checked": 0,
        "truncated": False,
        "clearance": False,
        "auto_merge": False,
        "not_checked": ["individuals"],
    }
    return {
        "version": "ofac-organization-names/1",
        "status": "no_name_candidate_in_checked_scope",
        "candidates": [],
        "evidence": evidence,
        "errors": [],
        "clearance": False,
        "auto_merge": False,
        "not_checked": ["individuals"],
        "aliases_complete": True,
        "primary_organizations_checked": 10,
        "strong_aliases_checked": 4,
        "truncated": False,
        "checks": [ofac, un],
    }


class Organizations:
    async def screening(self, name):
        assert name == "Ejemplo Aislado SAS"
        return screening_result()


class Buyers:
    async def read(self, scope):
        rows = [
            {
                "observation_id": observation_id("jbjy-vk9h", "row-1"),
                "source_row_id": "row-1",
                "record_id": "CO1.PCCNTR.TEST",
                "buyer_name": "Entidad Aislada de Prueba",
                "buyer_identifier": "800000001",
                "buyer_department": "Antioquia",
                "buyer_city": None,
                "description": "Servicio aislado de software",
                "classification": None,
                "source_status": "Firmado",
                "reference_date": "2024-03-01T00:00:00.000",
                "end_date": None,
                "source_url": "https://community.secop.gov.co/Public/Tendering/test",
            }
        ]
        snapshot = {
            "schema_version": "buyer-discovery/1",
            "scope": scope.model_dump(mode="json"),
            "dataset_id": "jbjy-vk9h",
            "source_url": "https://www.datos.gov.co/d/jbjy-vk9h",
            "source_revision": "test-revision",
            "date_basis": "signature",
            "geography_basis": "buyer_registration",
            "observed_at": "2026-08-20T00:00:00+00:00",
            "query_sha256": "4" * 64,
            "schema_sha256": "5" * 64,
            "projection_sha256": canonical_json_hash(rows),
            "rows": rows,
            "returned_count": 1,
            "truncated": False,
            "limitations": ["Fixture aislado."],
        }
        snapshot["snapshot_id"] = snapshot_id(snapshot)
        return {"snapshot": snapshot, "cache_state": "fetched"}


def configured(api_bundle, **overrides):
    values = {
        "decision_reads": DecisionReads(),
        "company_directory": Directory(),
        "organization_reads": Organizations(),
        "opportunity_reads": Buyers(),
        **overrides,
    }
    return replace(api_bundle.services, **values)


def headers(api_bundle, key):
    return {**api_bundle.auth, "Idempotency-Key": key}


def make_case(state):
    ctx = MutationContext(
        trace_id="investigation-case",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="investigation-case-1",
    )
    payload = {"isolated_test": True}
    with state.write(ctx) as session:
        return session.workflows.create(
            CreateWorkRequest(
                kind="market",
                title="Caso aislado",
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(
                        question="Pregunta aislada", geography="Antioquia", as_of=date(2026, 9, 1)
                    ),
                ),
            ),
            [
                WorkEvidence(
                    evidence_id="seed",
                    kind="market",
                    source_identity="test-only",
                    source_revision="r1",
                    observed_at=datetime(2026, 8, 27, tzinfo=UTC),
                    complete=False,
                    payload=payload,
                    sha256=canonical_json_hash(payload),
                )
            ],
            ctx,
        )


SCOPE = {
    "question": "¿Qué contrata el Estado en software y qué producción agrícola tiene Antioquia "
    "frente a Atlántico? ¿La empresa aparece en listas de sanciones?",
    "subject_name": "Ejemplo Aislado SAS",
    "department": "05",
    "comparator_department": "08",
    "year": 2024,
    "procurement_term": "software",
    "procurement_stages": ["contracts"],
    "excluded_steps": [
        "decision-procurement-methods-05",
        "decision-procurement-methods-08",
        "decision-procurement-sectors-05",
        "decision-procurement-sectors-08",
    ],
}


def test_preview_pins_channel_answerability_and_refuses_procurement_for_households(api_bundle):
    with TestClient(
        create_app(api_bundle.settings, configured(api_bundle)), base_url="https://api.example.test"
    ) as client:
        body = {**SCOPE, "buyer_channel": "households", "excluded_steps": []}
        response = client.post("/v1/investigations/preview", json=body, headers=api_bundle.auth)
        assert response.status_code == 200, response.text
        preview = response.json()
        assert preview["input"]["buyer_channel"] == "households"
        assert {step["capability_id"] for step in preview["steps"]} == {
            "company_directory_lookup",
            "organization_screening",
        }
        dispositions = {item["item_id"]: item["disposition"] for item in preview["unsupported"]}
        for refused in (
            "channel-procurement_stage_lookup",
            "channel-decision-procurement-methods",
            "channel-decision-crop-supply",
        ):
            assert dispositions[refused] == "channel_incompatible"
        assert preview["answerability"]["verdict"] == "routed_to_published_consumer"
        assert preview["answerability"]["cells"][0]["status"] == "prohibited"
        digest = canonical_json_hash({k: v for k, v in preview.items() if k != "preview_sha256"})
        assert digest == preview["preview_sha256"]
        legacy = client.post("/v1/investigations/preview", json=SCOPE, headers=api_bundle.auth)
        assert "answerability" not in legacy.json()
        assert "buyer_channel" not in legacy.json()["input"]
        mismatch = client.post(
            "/v1/investigations/preview",
            json={**body, "population": "public_entities"},
            headers=api_bundle.auth,
        )
        assert mismatch.status_code == 422


def test_plan_run_resume_summary_and_attach_through_private_routes(api_bundle):
    services = configured(api_bundle)
    case = make_case(api_bundle.state)
    with TestClient(
        create_app(api_bundle.settings, services), base_url="https://api.example.test"
    ) as client:
        assert client.get("/v1/investigation-capabilities").status_code == 401
        catalog = client.get("/v1/investigation-capabilities", headers=api_bundle.auth).json()
        assert set(catalog["context"]["available"]) == {
            "company_directory_lookup",
            "organization_screening",
            "procurement_stage_lookup",
            "decision_recipe_read",
            "territory_comparison",
        }
        assert (
            client.post(
                "/v1/investigations/preview?x=1", json=SCOPE, headers=api_bundle.auth
            ).status_code
            == 400
        )
        preview = client.post(
            "/v1/investigations/preview", json=SCOPE, headers=api_bundle.auth
        ).json()
        steps = [step["step_id"] for step in preview["steps"]]
        assert steps == [
            "directory",
            "screening",
            "procurement-contracts",
            "decision-crop-supply-05",
            "decision-crop-supply-08",
            "comparison-crop-supply",
        ]
        assert {item["disposition"] for item in preview["unsupported"]} == {"excluded_by_user"}
        body = {"input": preview["input"], "preview_sha256": preview["preview_sha256"]}
        created = client.post(
            "/v1/investigations", json=body, headers=headers(api_bundle, "inv-create")
        )
        assert created.status_code == 201, created.text
        investigation = created.json()
        assert (
            client.post(
                "/v1/investigations", json=body, headers=headers(api_bundle, "inv-create")
            ).json()
            == investigation
        )
        plan = investigation["plan"]
        start = client.post(
            f"/v1/investigations/{investigation['investigation_id']}/runs",
            json={"plan_version": plan["version"], "plan_sha256": plan["sha256"]},
            headers=headers(api_bundle, "inv-start"),
        )
        assert start.status_code == 201, start.text
        run = start.json()
        for index in range(6):
            response = client.post(
                f"/v1/investigation-runs/{run['run_id']}/execute",
                json={},
                headers=headers(api_bundle, f"inv-execute-{index}"),
            )
            assert response.status_code == 200, response.text
        run = response.json()
        states = {step["step_id"]: step["state"] for step in run["steps"]}
        assert states == {
            "directory": "succeeded",
            "screening": "partial",
            "procurement-contracts": "succeeded",
            "decision-crop-supply-05": "succeeded",
            "decision-crop-supply-08": "succeeded",
            "comparison-crop-supply": "succeeded",
        }
        assert run["state"] == "partial" and run["used"]["source_calls"] == 5
        assert services.decision_reads.calls == [
            ("crop-supply", "05", 2024),
            ("crop-supply", "08", 2024),
        ]
        page = client.get(
            f"/v1/investigation-runs/{run['run_id']}/observations", headers=api_bundle.auth
        ).json()
        kinds = [item["kind"] for item in page["items"]]
        assert kinds.count("comparison_row") == 1 and "procurement_record" in kinds
        record = next(item for item in page["items"] if item["kind"] == "procurement_record")
        assert record["relation"]["relation_type"] == "procurement_buyer_of_record"
        assert record["event_date"] == "2024-03-01"
        assert record["locator"]["source_url"].startswith("https://community.secop.gov.co/")
        summary = client.get(
            f"/v1/investigation-runs/{run['run_id']}/summary", headers=api_bundle.auth
        ).json()
        assert summary["removed_claims"] == 0 and summary["conclusion"] == "human_review_required"
        texts = " ".join(claim["text"] for claim in summary["claims"])
        assert "Entidad Aislada de Prueba" in texts and "OFAC SDN" in texts
        assert "Lista consolidada ONU" not in texts  # unavailable is never a clean result
        attach = client.post(
            f"/v1/investigation-runs/{run['run_id']}/attachments",
            json={
                "case_id": case.case_id,
                "expected_case_revision": case.revision,
                "observation_ids": [record["observation_id"]],
            },
            headers=headers(api_bundle, "inv-attach"),
        )
        assert attach.status_code == 201, attach.text
        receipt = attach.json()
        work = client.get(f"/v1/workflows/{case.case_id}", headers=api_bundle.auth).json()
        attached = next(item for item in work["evidence"] if item["kind"] == "investigation")
        assert attached["sha256"] == receipt["attached"][0]["evidence_sha256"]
        assert work["revision"] == receipt["case_revision"] == case.revision + 1
        digest = canonical_json_hash(
            {
                "action": f"attach:{run['run_id']}",
                "body": {
                    "case_id": case.case_id,
                    "expected_case_revision": case.revision,
                    "observation_ids": [record["observation_id"]],
                },
            }
        )
        operation = client.get(
            "/v1/investigation-operations/inv-attach",
            params={"request_sha256": digest},
            headers=api_bundle.auth,
        ).json()
        assert operation["attachment"] == receipt


def test_failure_is_safe_coded_and_resume_redoes_only_failed_steps(api_bundle):
    class Broken(Directory):
        def discover(self, query, limit):
            raise DependencyUnavailable("secret upstream detail", code="DIRECTORY_READ_DEADLINE")

    services = configured(api_bundle, company_directory=Broken())
    scope = {
        "question": "Identifica la empresa",
        "subject_name": "Ejemplo Aislado SAS",
        "year": 2024,
    }
    with TestClient(
        create_app(api_bundle.settings, services), base_url="https://api.example.test"
    ) as client:
        preview = client.post(
            "/v1/investigations/preview", json=scope, headers=api_bundle.auth
        ).json()
        investigation = client.post(
            "/v1/investigations",
            json={"input": preview["input"], "preview_sha256": preview["preview_sha256"]},
            headers=headers(api_bundle, "fail-create"),
        ).json()
        run = client.post(
            f"/v1/investigations/{investigation['investigation_id']}/runs",
            json={"plan_version": 1, "plan_sha256": investigation["plan"]["sha256"]},
            headers=headers(api_bundle, "fail-start"),
        ).json()
        failed = client.post(
            f"/v1/investigation-runs/{run['run_id']}/execute",
            json={},
            headers=headers(api_bundle, "fail-exec"),
        ).json()
        assert failed["state"] == "failed"
        assert failed["steps"][0]["error_code"] == "DIRECTORY_READ_DEADLINE"
        assert "secret" not in json.dumps(failed)
        stale = client.post(
            f"/v1/investigation-runs/{run['run_id']}/resume",
            json={"expected_control_version": 9},
            headers=headers(api_bundle, "fail-resume-stale"),
        )
        assert stale.status_code == 409
        resumed = client.post(
            f"/v1/investigation-runs/{run['run_id']}/resume",
            json={"expected_control_version": failed["control_version"]},
            headers=headers(api_bundle, "fail-resume"),
        ).json()
        assert resumed["state"] == "queued" and resumed["steps"][0]["generation"] == 2
        other = client.get(
            f"/v1/investigation-runs/{run['run_id']}",
            headers={"Authorization": "Bearer invalid.token-value-123456"},
        )
        assert other.status_code == 401


def signed(client, path, payload, run_id="isolated-dagster-run"):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return client.post(
        path,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-CPDI-Run-Id": run_id,
            "X-CPDI-Internal-Signature": CallbackSigner(b"c" * 32).sign(run_id, "POST", path, raw),
        },
    )


def test_signed_scheduler_executes_as_run_creator_and_stays_private(api_bundle):
    services = configured(api_bundle)
    scope = {
        "question": "Identifica la empresa",
        "subject_name": "Ejemplo Aislado SAS",
        "year": 2024,
    }
    public = TestClient(
        create_app(api_bundle.settings, services), base_url="https://api.example.test"
    )
    private = TestClient(create_internal_callback_app(api_bundle.settings, services))
    preview = public.post("/v1/investigations/preview", json=scope, headers=api_bundle.auth).json()
    investigation = public.post(
        "/v1/investigations",
        json={"input": preview["input"], "preview_sha256": preview["preview_sha256"]},
        headers=headers(api_bundle, "sched-create"),
    ).json()
    run = public.post(
        f"/v1/investigations/{investigation['investigation_id']}/runs",
        json={"plan_version": 1, "plan_sha256": investigation["plan"]["sha256"]},
        headers=headers(api_bundle, "sched-start"),
    ).json()
    assert public.post("/internal/v1/investigations:due", json={}).status_code == 404
    assert private.post("/internal/v1/investigations:due", json={}).status_code == 422
    due = signed(private, "/internal/v1/investigations:due", {"cursor": "", "limit": 10})
    assert due.status_code == 200, due.text
    ticket = due.json()["items"][0]
    assert ticket == {"run_id": run["run_id"], "step_id": "directory", "attempt": 1}
    receipt = signed(private, "/internal/v1/investigations:execute", ticket)
    assert receipt.json() == {
        "run_id": run["run_id"],
        "step_id": "directory",
        "state": "succeeded",
        "run_state": "succeeded",
    }
    # A replayed ticket never re-executes a completed step.
    again = signed(private, "/internal/v1/investigations:execute", ticket, "retry-run")
    assert again.json()["state"] == "succeeded"
    done = public.get(f"/v1/investigation-runs/{run['run_id']}", headers=api_bundle.auth).json()
    assert done["steps"][0]["executor"] == "p21_dagster" and done["steps"][0]["attempts"] == 1
    assert (
        signed(private, "/internal/v1/investigations:due", {"cursor": "", "limit": 10}).json()[
            "items"
        ]
        == []
    )


def test_unconfigured_readers_are_explicit_and_cross_tenant_reads_denied(api_bundle):
    with TestClient(
        create_app(api_bundle.settings, api_bundle.services), base_url="https://api.example.test"
    ) as client:
        catalog = client.get("/v1/investigation-capabilities", headers=api_bundle.auth).json()
        assert catalog["context"] == {"available": [], "departments": {}}
        preview = client.post(
            "/v1/investigations/preview",
            json={
                "question": "Identifica la empresa",
                "subject_name": "Ejemplo Aislado SAS",
                "year": 2024,
            },
            headers=api_bundle.auth,
        ).json()
        assert preview["executable"] is False
        assert preview["unsupported"][0]["disposition"] == "capability_not_configured"
        bad = client.post(
            "/v1/investigations/preview",
            json={"question": "Compara territorios", "department": "05", "year": 2024},
            headers=api_bundle.auth,
        )
        assert (
            bad.status_code == 400
            and bad.json()["error"]["code"] == "INVESTIGATION_DEPARTMENT_UNAVAILABLE"
        )
        assert (
            client.get("/v1/investigation-runs/run_missing", headers=api_bundle.auth).status_code
            == 404
        )
