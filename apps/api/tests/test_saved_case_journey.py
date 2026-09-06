from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from cpdi_api import create_app
from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import CreateApiClientRequest, MutationContext


def test_save_note_restart_reopen_idempotency_and_tenant_denial(api_bundle):
    state = api_bundle.state
    context = MutationContext(
        trace_id="issue-b",
        principal_id="admin-b",
        tenant_id="tenant-b",
        purpose_code="test",
        idempotency_key="issue-b-client",
    )
    with state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-b", display_name="Other test tenant", roles=["analyst"]
            ),
            context,
        )
    other = {"Authorization": f"Bearer {issued.bearer_token.get_secret_value()}"}
    client = TestClient(api_bundle.public)
    body = {
        "title": "Synthetic organization review",
        "purpose_code": "organization_due_diligence",
        "classification": "standard",
    }
    headers = {**api_bundle.auth, "Idempotency-Key": "saved-case-journey"}
    created = client.post("/v1/cases", headers=headers, json=body)
    assert created.status_code == 201
    case_id = created.json()["case_id"]
    assert client.post("/v1/cases", headers=headers, json=body).json()["case_id"] == case_id
    assert (
        client.post("/v1/cases", headers=headers, json={**body, "title": "Conflicting"}).status_code
        == 409
    )
    note = {"body": "Synthetic source evidence, not a certified conclusion", "evidence": []}
    note_headers = {**api_bundle.auth, "Idempotency-Key": "saved-case-journey:note"}
    saved = client.post(f"/v1/cases/{case_id}/notes", headers=note_headers, json=note)
    assert saved.status_code == 201
    assert (
        client.post(f"/v1/cases/{case_id}/notes", headers=note_headers, json=note).json()["note_id"]
        == saved.json()["note_id"]
    )
    restarted = SQLiteApplicationState(
        api_bundle.settings.app_db_path,
        clock=SimpleNamespace(now_utc=lambda: datetime(2026, 8, 28, tzinfo=UTC)),
        id_factory=SimpleNamespace(new_uuid=lambda: str(uuid4())),
        pepper_file=api_bundle.settings.app_token_pepper_file,
    )
    restarted.initialize()
    client = TestClient(
        create_app(api_bundle.settings, replace(api_bundle.services, application_state=restarted))
    )
    reopened = client.get(f"/v1/cases/{case_id}", headers=api_bundle.auth)
    assert (
        reopened.status_code == 200 and reopened.json()["recent_notes"][0]["body"] == note["body"]
    )
    assert len(reopened.json()["recent_notes"]) == 1
    assert client.get(f"/v1/cases/{case_id}", headers=other).status_code == 404
    assert (
        client.post(
            f"/v1/cases/{case_id}/notes",
            headers={**other, "Idempotency-Key": "other-note"},
            json=note,
        ).status_code
        == 404
    )
    listing = client.get("/v1/cases", headers=other)
    assert listing.status_code == 200, listing.json()
    assert listing.json()["items"] == []
    assert (
        client.get(
            "/v1/cases?query=Synthetic&statuses=open&limit=1", headers=api_bundle.auth
        ).json()["items"][0]["case_id"]
        == case_id
    )
    assert client.get("/v1/cases?unknown=1", headers=api_bundle.auth).status_code == 422
