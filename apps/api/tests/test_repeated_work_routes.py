"""Closed repeated-work endpoints require tenant authorization and reject injected results."""

from fastapi.testclient import TestClient

from cpdi_contracts import canonical_json_hash


def test_portfolio_readback_replay_and_operation_reconciliation(api_bundle):
    client = TestClient(api_bundle.public)
    principal = client.get("/v1/me", headers=api_bundle.auth).json()["principal_id"]
    body = {"title": "Isolated private portfolio", "owner": principal, "members": []}
    headers = {**api_bundle.auth, "Idempotency-Key": "repeat-api-create-0001"}
    saved = client.post("/v1/portfolios", json=body, headers=headers)
    assert saved.status_code == 201, saved.text
    assert client.post("/v1/portfolios", json=body, headers=headers).json() == saved.json()
    value = saved.json()
    assert (
        client.get(f"/v1/portfolios/{value['portfolio_id']}", headers=api_bundle.auth).json()
        == value
    )
    digest = canonical_json_hash({"action": "portfolio.create", "body": body})
    reconciled = client.get(
        f"/v1/repeat-operations/repeat-api-create-0001?request_sha256={digest}",
        headers=api_bundle.auth,
    )
    assert reconciled.status_code == 200 and reconciled.json() == value
    assert client.get("/v1/portfolios").status_code == 401
    assert client.get("/v1/usage", headers=api_bundle.auth).json()["items"] == []


def test_rows_cannot_bypass_preview_with_external_result_payload(api_bundle):
    client = TestClient(api_bundle.public)
    body = {
        "title": "Isolated",
        "policy_version": "v1",
        "rows": [{"row_id": "42", "case_id": "not-a-case"}],
    }
    response = client.post("/v1/batches/preview", json=body, headers=api_bundle.auth)
    assert response.status_code == 200
    preview = response.json()
    assert preview["rows"][0]["error"] == "CASE_UNAVAILABLE"
    confirm = {"input": body, "preview_sha256": preview["preview_sha256"]}
    headers = {**api_bundle.auth, "Idempotency-Key": "confirm-bad-rows-0001"}
    response = client.post("/v1/batches", json=confirm, headers=headers)
    assert response.status_code == 400, response.text
    confirm["source_result"] = {"accepted": True}
    assert client.post("/v1/batches", json=confirm, headers=headers).status_code == 422


def test_csv_preview_requires_auth_and_revalidates_the_explicit_mapping(api_bundle):
    client = TestClient(api_bundle.public)
    body = {
        "csv_text": "nota;case_id\nRegistro;not-a-case\n",
        "delimiter": ";",
        "has_header": True,
        "case_id_column": None,
    }
    path = "/v1/batches/import/preview"
    assert client.post(path, json=body).status_code == 401
    proposed = client.post(path, json=body, headers=api_bundle.auth)
    assert proposed.status_code == 200, proposed.text
    assert not proposed.json()["mapping_confirmed"]
    body["case_id_column"] = 1
    confirmed = client.post(path, json=body, headers=api_bundle.auth)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["blockers"] == []
    rows = [
        {"row_id": row["row_id"], "case_id": row["case_id"]} for row in confirmed.json()["rows"]
    ]
    request = {"title": "Isolated file", "policy_version": "v1", "rows": rows, "import_file": body}
    preview = client.post("/v1/batches/preview", json=request, headers=api_bundle.auth)
    assert preview.status_code == 200, preview.text
    assert preview.json()["rows"][0]["error"] == "CASE_UNAVAILABLE"
    request["rows"][0]["case_id"] = "injected-case"
    assert (
        client.post("/v1/batches/preview", json=request, headers=api_bundle.auth).status_code == 422
    )
    body["csv_text"] = "case_id\ncase\u202e-a"
    body["case_id_column"] = 0
    assert client.post(path, json=body, headers=api_bundle.auth).status_code == 400


def test_batch_export_route_returns_exact_audited_attachments(api_bundle):
    import csv
    import hashlib
    import io

    from tenant_isolation_support import credentials
    from test_repeated_private_lists import prepare

    _, case, _ = prepare(api_bundle.state)
    auth = credentials(api_bundle, "tenant-a", "admin-a")
    client = TestClient(api_bundle.public)
    rows = {
        "title": "=HYPERLINK(1) isolated batch",
        "policy_version": case.content.scope.policy_version,
        "rows": [
            {"row_id": "1", "case_id": case.case_id},
            {"row_id": "2", "case_id": case.case_id},
        ],
    }
    preview = client.post("/v1/batches/preview", json=rows, headers=auth)
    assert preview.status_code == 200, preview.text
    created = client.post(
        "/v1/batches",
        json={"input": rows, "preview_sha256": preview.json()["preview_sha256"]},
        headers={**auth, "Idempotency-Key": "export-route-create"},
    )
    assert created.status_code == 201, created.text
    batch = created.json()
    path = f"/v1/batches/{batch['batch_id']}"
    cancelled = client.post(
        path + "/cancel",
        json={"expected_version": batch["version"]},
        headers={**auth, "Idempotency-Key": "export-route-cancel"},
    ).json()
    query = {"version": cancelled["version"], "format": "csv"}
    response = client.get(path + "/export", params=query, headers=auth)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="lote-{batch["batch_id"].lower().replace("_", "-")}'
        f'-v{cancelled["version"]}.csv"'
    )
    assert response.headers["cache-control"] == "no-store, private"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["etag"] == f'"{hashlib.sha256(response.content).hexdigest()}"'
    table = list(csv.DictReader(io.StringIO(response.text, newline="")))
    assert [(row["fila"], row["estado"], row["lote_estado"]) for row in table] == [
        ("1", "cancelled", "cancelled"),
        ("2", "duplicate", "cancelled"),
    ]
    assert all(row["lote_titulo"].startswith("'=") for row in table)
    document = client.get(path + "/export", params={**query, "format": "json"}, headers=auth)
    assert document.status_code == 200 and document.headers["content-type"] == "application/json"
    assert document.json()["kind"] == "batch.results/1"
    assert document.json()["state_counts"]["cancelled"] == 1
    assert [item["state"] for item in document.json()["items"]] == ["cancelled", "duplicate"]

    stale = client.get(
        path + "/export", params={**query, "version": batch["version"]}, headers=auth
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "BATCH_EXPORT_VERSION_CHANGED"
    assert client.get(path + "/export", params=query).status_code == 401
    for bad in (
        f"{path}/export?version={cancelled['version']}&format=csv&tenant_id=tenant-b",
        f"{path}/export?version={cancelled['version']}&version=1&format=csv",
        f"{path}/export?version={cancelled['version']}&format=xlsx",
        f"{path}/export?format=csv",
    ):
        refused = client.get(bad, headers=auth)
        assert refused.status_code in {400, 422}, (bad, refused.text)
        assert refused.headers["content-type"].startswith("application/json")


def test_portfolio_watch_coverage_and_watch_creation_from_a_member(api_bundle):
    from tenant_isolation_support import credentials
    from test_repeated_private_lists import prepare

    _, case, watch = prepare(api_bundle.state)
    auth = credentials(api_bundle, "tenant-a", "admin-a")
    client = TestClient(api_bundle.public)
    created = client.post(
        "/v1/portfolios",
        json={
            "title": "Isolated counterparties",
            "owner": "admin-a",
            "members": [{"case_id": case.case_id, "owner": "admin-a", "relationship": "Supplier"}],
        },
        headers={**auth, "Idempotency-Key": "coverage-route-portfolio"},
    )
    assert created.status_code == 201, created.text
    path = f"/v1/portfolios/{created.json()['portfolio_id']}/watches"
    coverage = client.get(path, headers=auth)
    assert coverage.status_code == 200, coverage.text
    assert coverage.headers["cache-control"] == "no-store, private"
    assert coverage.json()["portfolio_version"] == created.json()["version"]
    member = coverage.json()["members"][0]
    assert member["case_id"] == case.case_id
    assert [item["watch_id"] for item in member["watches"]] == [watch.watch_id]
    body = {
        "title": "Monitoreo de Isolated repeat review",
        "case_id": case.case_id,
        "owner": "admin-a",
        "policy_version": case.content.scope.policy_version,
        "interval_hours": 24,
        "freshness_hours": 48,
        "enabled": True,
    }
    headers = {**auth, "Idempotency-Key": "coverage-route-watch"}
    first = client.post("/v1/watches", json=body, headers=headers)
    assert first.status_code == 201, first.text
    assert client.post("/v1/watches", json=body, headers=headers).json() == first.json()
    after = client.get(path, headers=auth).json()["members"][0]["watches"]
    assert {item["watch_id"] for item in after} == {watch.watch_id, first.json()["watch_id"]}
    assert client.get(path + "?limit=1", headers=auth).status_code == 400
    assert client.get(path).status_code == 401
