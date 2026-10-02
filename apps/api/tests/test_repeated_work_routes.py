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
