"""Real P05 tenant fixtures and refusal assertions; never replace authentication."""

import re
from datetime import UTC, datetime
from uuid import uuid4

from cpdi_contracts import CreateApiClientRequest, MutationContext, canonical_json_hash
from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkEvidence, WorkScope

ORIGIN = "https://api.example.test"


def context(tenant, actor, key=None):
    return MutationContext(
        trace_id="tenant-isolation",
        tenant_id=tenant,
        principal_id=actor,
        purpose_code="isolated_test",
        idempotency_key=key or str(uuid4()),
    )


def credentials(bundle, tenant, actor):
    ctx = context(tenant, actor)
    with bundle.state.write(ctx) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id=tenant,
                display_name="Isolated tenant acceptance",
                roles=["workspace_admin", "reviewer"],
            ),
            ctx,
        )
    return {"Authorization": "Bearer " + issued.bearer_token.get_secret_value()}


def work(bundle, tenant="tenant-b", actor="admin-b"):
    ctx = context(tenant, actor)
    payload = {"fixture": "private-canary-" + tenant}
    with bundle.state.write(ctx) as session:
        return session.workflows.create(
            CreateWorkRequest(
                kind="market",
                title="private-canary-" + tenant,
                content=WorkContent(
                    owner=actor,
                    scope=WorkScope(
                        question="private-canary-" + tenant,
                        geography="Isolated scope",
                        as_of="2026-08-27",
                    ),
                ),
            ),
            [
                WorkEvidence(
                    evidence_id="isolated-evidence",
                    kind="market",
                    source_identity="isolated-test",
                    source_revision="isolated-r1",
                    observed_at=datetime(2026, 8, 27, tzinfo=UTC),
                    complete=False,
                    payload=payload,
                    sha256=canonical_json_hash(payload),
                )
            ],
            ctx,
        )


def registered(client, operation_id, path):
    routes = [r for r in client.app.routes if getattr(r, "operation_id", None) == operation_id]
    assert len(routes) == 1, operation_id
    route = routes[0]
    pattern = re.sub(r"\{[^}]+\}", "[^/]+", route.path)
    assert re.fullmatch(pattern, path.split("?", 1)[0]), (operation_id, path)
    assert len(route.methods) == 1
    return next(iter(route.methods))


def call(client, operation_id, path, auth, *, body=None, params=None, key=None):
    headers = dict(auth)
    method = registered(client, operation_id, path)
    if method != "GET":
        headers["Idempotency-Key"] = key or str(uuid4())
    options = {"headers": headers}
    if body is not None:
        options["json"] = body
    if params is not None:
        options["params"] = params
    return client.request(method, path, **options)


def read_pair(client, operation_id, path, owner, foreign, *, params=None):
    accepted = call(client, operation_id, path, owner, params=params)
    assert accepted.status_code == 200, (operation_id, accepted.status_code, accepted.text)
    before = private_rows(client.isolation_state)
    refused = call(client, operation_id, path, foreign, params=params)
    assert_refused(refused, operation_id)
    assert private_rows(client.isolation_state) == before, operation_id
    return accepted


def collection_pair(client, operation_id, path, owner, foreign, *, expected, foreign_empty=False):
    """Require an eligible owner fixture before claiming tenant collection filtering."""
    assert len(expected) == 1, (
        "Use one retained identity; state/label changes must not hide a leak."
    )
    accepted = call(client, operation_id, path, owner)
    assert accepted.status_code == 200, (operation_id, accepted.status_code, accepted.text)
    payload = accepted.json()
    owned_items = payload if isinstance(payload, list) else payload["items"]
    assert any(
        all(item.get(key) == value for key, value in expected.items()) for item in owned_items
    ), (
        operation_id,
        expected,
        accepted.text,
    )
    before = private_rows(client.isolation_state)
    response = call(client, operation_id, path, foreign)
    assert response.status_code == 200, (operation_id, response.status_code, response.text)
    payload = response.json()
    foreign_items = payload if isinstance(payload, list) else payload["items"]
    assert not any(
        all(item.get(key) == value for key, value in expected.items()) for item in foreign_items
    ), (operation_id, response.text)
    if foreign_empty:
        assert foreign_items == [], (operation_id, response.text)
    assert "private-canary-tenant-a" not in response.text, (operation_id, response.text)
    assert "private-canary-tenant-b" not in accepted.text, (operation_id, accepted.text)
    assert private_rows(client.isolation_state) == before, operation_id


def assert_refused(response, label):
    assert response.status_code in {403, 404}, (label, response.status_code, response.text)
    assert "error" in response.json(), (label, response.text)
    assert response.json()["error"]["code"] != "REQUEST_VALIDATION_FAILED"
    for canary in ("private-canary-tenant-a", "private-canary-tenant-b", "Isolated usage test"):
        assert canary not in response.text, (label, response.text)


def write_pair(client, operation_id, path, owner, foreign, *, body, key=None, status=200):
    key = key or str(uuid4())
    before = private_rows(client.isolation_state)
    refused = call(client, operation_id, path, foreign, body=body, key=key)
    assert_refused(refused, operation_id)
    assert private_rows(client.isolation_state) == before, operation_id
    accepted = call(client, operation_id, path, owner, body=body, key=key)
    assert accepted.status_code == status, (operation_id, accepted.status_code, accepted.text)
    return accepted


def private_rows(state):
    """Owned business tables; excludes credential last-use and denial diagnostics."""
    prefixes = (
        "cases_",
        "work_",
        "reports_",
        "report_derivative",
        "lifecycle_",
        "document_",
        "extraction_",
        "kyb_",
        "ownership_",
        "repeat_",
        "review_policy_",
        "private_list_",
        "product_feedback_",
        "usage_",
        "webhook_",
        "support_request",
        "support_operation",
        "workspace_",
        "investigation_",
        "identity_mapping_",
        "identity_service_account",
        "review_queue_",
        "case_owner_",
        "screening_execution",
    )
    with state._database.connection() as db:
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {
            name: sorted(tuple(row) for row in db.execute('SELECT * FROM "' + name + '"'))  # noqa: S608
            for name in names
            if name.startswith(prefixes)
        }
