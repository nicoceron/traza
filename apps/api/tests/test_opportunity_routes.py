"""Isolated contract tests; synthetic records never ship in runtime data."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from cpdi_api import create_app
from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import CreateApiClientRequest, MutationContext, canonical_json_hash
from cpdi_contracts.market_answerability import (
    MarketAnswerabilityCatalog,
    market_answerability_catalog,
)
from cpdi_contracts.opportunities import (
    BuyerScope,
    BuyerSnapshot,
    SaveOpportunityRequest,
    observation_id,
    snapshot_id,
)

WEB_FIXTURE = Path(__file__).resolve().parents[2] / "web/tests/market-answerability.fixture.json"


def snapshot(scope=None):
    scope = scope or BuyerScope(stage="contracts", term="TEST PRODUCT", year=2025)
    rows = [
        {
            "observation_id": observation_id("jbjy-vk9h", "test-row-1"),
            "source_row_id": "test-row-1",
            "record_id": "TEST-CONTRACT-1",
            "buyer_name": "SYNTHETIC TEST BUYER",
            "buyer_identifier": None,
            "buyer_department": None,
            "buyer_city": None,
            "description": "TEST PRODUCT <script>not executable</script>",
            "classification": None,
            "source_status": "Test status",
            "reference_date": "2025-06-01",
            "end_date": None,
            "source_url": "https://www.datos.gov.co/d/jbjy-vk9h",
        }
    ]
    value = {
        "schema_version": "buyer-discovery/1",
        "scope": scope.model_dump(mode="json"),
        "dataset_id": "jbjy-vk9h",
        "source_url": "https://www.datos.gov.co/d/jbjy-vk9h",
        "source_revision": "test-revision",
        "date_basis": "signature",
        "geography_basis": "buyer_registration",
        "observed_at": "2026-09-11T12:00:00Z",
        "query_sha256": "a" * 64,
        "schema_sha256": "b" * 64,
        "projection_sha256": canonical_json_hash(rows),
        "rows": rows,
        "returned_count": 1,
        "truncated": False,
        "limitations": ["Synthetic isolated test evidence, never runtime content."],
    }
    value["snapshot_id"] = snapshot_id(value)
    return BuyerSnapshot.model_validate(value)


class Reads:
    def __init__(self):
        self.calls = 0
        self.resolutions = 0
        self.evidence = snapshot()

    async def read(self, scope):
        self.calls += 1
        return {"snapshot": self.evidence.model_dump(mode="json"), "cache_state": "fetched"}

    def resolve(self, value):
        self.resolutions += 1
        assert value == self.evidence.snapshot_id
        return self.evidence.model_dump(mode="json")


def save_body(reads):
    return SaveOpportunityRequest(
        snapshot_id=reads.evidence.snapshot_id,
        observation_ids=[reads.evidence.rows[0].observation_id],
        title="Isolated test purchasing review",
        offering_kind="goods",
        specification="CONFIDENTIAL TEST REQUIREMENT",
        note="Test note",
    ).model_dump(mode="json")


def test_auth_closed_scope_and_unavailable(api_bundle):
    with TestClient(api_bundle.public) as client:
        assert client.get("/v1/buyer-discovery").status_code == 401
        result = client.get(
            "/v1/buyer-discovery?stage=contracts&term=TEST%20PRODUCT&year=2025",
            headers=api_bundle.auth,
        )
        assert result.status_code == 503
        assert result.json()["error"]["code"] == "BUYER_DISCOVERY_DISABLED"
    reads = Reads()
    app = create_app(api_bundle.settings, replace(api_bundle.services, opportunity_reads=reads))
    with TestClient(app) as client:
        good = "/v1/buyer-discovery?stage=contracts&term=TEST%20PRODUCT&year=2025"
        assert client.get(good, headers=api_bundle.auth).status_code == 200
        for suffix in ("&sql=SELECT1", "&term=second", "&limit=500", "&department=secret"):
            assert client.get(good + suffix, headers=api_bundle.auth).status_code in {400, 422}
        assert (
            client.get(
                "/v1/buyer-discovery?stage=plans&term=test&year=2025&department=05",
                headers=api_bundle.auth,
            ).status_code
            == 400
        )
        for channel in ("private_businesses", "households"):
            rejected = client.get(good + "&buyer_channel=" + channel, headers=api_bundle.auth)
            assert rejected.status_code == 400
            assert rejected.json()["error"]["code"] == "BUYER_CHANNEL_UNSUPPORTED"
        assert (
            client.get(
                good + "&buyer_channel=public_institutions&buyer_channel=households",
                headers=api_bundle.auth,
            ).status_code
            == 400
        )
        assert reads.calls == 1


def test_answerability_catalog_is_closed_public_metadata_without_source_reads(api_bundle):
    reads = Reads()
    app = create_app(api_bundle.settings, replace(api_bundle.services, opportunity_reads=reads))
    with TestClient(app) as client:
        assert client.get("/v1/market-answerability").status_code == 401
        response = client.get("/v1/market-answerability", headers=api_bundle.auth)
        assert response.status_code == 200
        catalog = MarketAnswerabilityCatalog.model_validate(response.json())
        assert catalog == market_answerability_catalog()
        # The browser fixture is exactly the served matrix and per-class matches.
        served = response.json()
        fixture = json.loads(WEB_FIXTURE.read_text(encoding="utf-8"))
        assert served["industry"]["classes"] == fixture.pop("classes")
        assert {key: served[key] for key in fixture} == fixture
        verdicts = {item.buyer_channel: item.verdict for item in catalog.channels}
        assert verdicts == {
            "public_institutions": "answerable",
            "households": "routed_to_published_consumer",
            "private_businesses": "not_answerable_with_current_sources",
        }
        # A private industry declaration is never accepted as a public query parameter.
        for suffix in ("?buyer_industry=5511", "?code=5511", "?buyer_channel=households"):
            rejected = client.get("/v1/market-answerability" + suffix, headers=api_bundle.auth)
            assert rejected.status_code == 400
            assert rejected.json()["error"]["code"] == "PARAMETERS_INVALID"
    assert reads.calls == 0


@pytest.mark.parametrize("corruption", ["scope", "hash", "unknown", "amount", "url", "count"])
def test_invalid_producer_data_never_becomes_success(api_bundle, corruption):
    class BadReads(Reads):
        async def read(self, scope):
            result = await super().read(scope)
            item = result["snapshot"]
            if corruption == "scope":
                item["scope"]["year"] = 2024
                item["snapshot_id"] = snapshot_id(item)
            elif corruption == "hash":
                item["snapshot_id"] = "bd-" + "c" * 64
            elif corruption == "unknown":
                item["private_contact"] = "private-test-value"
            elif corruption == "amount":
                item["rows"][0]["value"] = 100
            elif corruption == "url":
                item["rows"][0]["source_url"] = "javascript:alert(1)"
            else:
                item["returned_count"] = 9
            return result

    with TestClient(
        create_app(api_bundle.settings, replace(api_bundle.services, opportunity_reads=BadReads()))
    ) as client:
        result = client.get(
            "/v1/buyer-discovery?stage=contracts&term=TEST%20PRODUCT&year=2025",
            headers=api_bundle.auth,
        )
        assert result.status_code == 503
        assert result.json()["error"]["code"] == "BUYER_RESPONSE_INVALID"
        assert "private-test-value" not in result.text


@pytest.mark.parametrize(
    "industry",
    [
        None,
        {"status": "unknown"},
        {"status": "declared", "scheme": "CIIU", "version": "isolated-test", "code": "0000"},
    ],
)
def test_atomic_case_replay_reconcile_restart_and_tenant_denial(api_bundle, industry):
    reads = Reads()
    services = replace(api_bundle.services, opportunity_reads=reads)
    body = save_body(reads)
    if industry is not None:
        body["commercial_context"] = {
            "schema_version": "buyer-intent/1",
            "buyer_channel": "public_institutions",
            "buyer_industry": industry,
        }
    headers = {**api_bundle.auth, "Idempotency-Key": "test-buyer-case"}
    with TestClient(create_app(api_bundle.settings, services)) as client:
        missing_key = client.post("/v1/cases/from-opportunity", headers=api_bundle.auth, json=body)
        assert missing_key.status_code == 400
        result = client.post("/v1/cases/from-opportunity", headers=headers, json=body)
        assert result.status_code == 201, result.text
        saved = result.json()
        assert saved["snapshot"]["snapshot_id"] == reads.evidence.snapshot_id
        assert saved["intent"] == body
        assert reads.resolutions == 1
        again = client.post("/v1/cases/from-opportunity", headers=headers, json=body)
        assert again.status_code == 201 and again.json() == saved
        assert reads.resolutions == 1
        conflict = client.post(
            "/v1/cases/from-opportunity", headers=headers, json={**body, "title": "Changed content"}
        )
        assert conflict.status_code == 409
        path = f"/v1/cases/{saved['case_id']}/opportunity"
        assert client.get(path, headers=api_bundle.auth).json() == saved
        operation = "/v1/case-operations/test-buyer-case?request_sha256=" + canonical_json_hash(
            body
        )
        assert client.get(operation, headers=api_bundle.auth).json() == saved
        assert client.get(operation).status_code == 401

    restarted = SQLiteApplicationState(
        api_bundle.settings.app_db_path,
        clock=SimpleNamespace(now_utc=lambda: datetime(2026, 9, 11, tzinfo=UTC)),
        id_factory=SimpleNamespace(new_uuid=lambda: str(uuid4())),
        pepper_file=api_bundle.settings.app_token_pepper_file,
    )
    restarted.initialize()
    # Source reader absent after process replacement: saved evidence and replay
    # remain independent of cache, transport and the current publication.
    with TestClient(
        create_app(
            api_bundle.settings,
            replace(services, application_state=restarted, opportunity_reads=None),
        )
    ) as client:
        assert client.get(path, headers=api_bundle.auth).json() == saved
        assert client.get(operation, headers=api_bundle.auth).json() == saved
        assert client.post("/v1/cases/from-opportunity", headers=headers, json=body).json() == saved
        context = MutationContext(
            trace_id="issue-b",
            principal_id="admin-b",
            tenant_id="tenant-b",
            purpose_code="test",
            idempotency_key="buyer-other-tenant",
        )
        with restarted.write(context) as session:
            issued = session.principals.create_api_client(
                CreateApiClientRequest(
                    tenant_id="tenant-b", display_name="Other test tenant", roles=["analyst"]
                ),
                context,
            )
        other = {"Authorization": "Bearer " + issued.bearer_token.get_secret_value()}
        assert client.get(path, headers=other).status_code == 404
        assert client.get(operation, headers=other).status_code == 404
        assert client.get("/v1/cases", headers=other).json()["items"] == []
