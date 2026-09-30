"""Authenticated private-list routes over isolated state; no real list or company is used."""

import json
from dataclasses import replace

from fastapi.testclient import TestClient
from test_policy_routes import policy_body

from cpdi_api import create_app
from cpdi_contracts import CreateApiClientRequest, MutationContext, canonical_json_hash
from cpdi_contracts.private_lists import ImportCommit, nit_check_digit

NIT = "900123456"
NAME = "Empresa Aislada de Prueba S.A.S."
CANDIDATE = "company-candidate-" + "c" * 64


class Directory:
    """Test-only stand-in for the accepted directory's bounded internal lookup."""

    def __init__(self):
        self.calls = []

    def lookup_candidate(self, candidate_id):
        self.calls.append(candidate_id)
        return {
            "candidate_id": candidate_id,
            "name": NAME,
            "revision_id": "test-directory-v1",
            "observed_at": "2026-08-27T00:00:00Z",
            "identifier_scheme": "NIT_CO_BASE",
            "identifier_masked": "******" + NIT[-3:],
            "check_digit": nit_check_digit(NIT),
            "check_digit_status": "source_declared_checksum_valid",
            "source_ids": ["test-only:directory"],
            "identity_status": "source_observation_not_canonical",
            "nit_base": NIT,
            "calculated_check_digit": nit_check_digit(NIT),
        }


def issue(bundle, role, key, tenant="tenant-a", admin="admin-a"):
    context = MutationContext(
        trace_id="private-list-test",
        principal_id=admin,
        tenant_id=tenant,
        purpose_code="test",
        idempotency_key=key,
    )
    with bundle.state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(tenant_id=tenant, display_name="Test " + role, roles=[role]),
            context,
        )
    return {"Authorization": "Bearer " + issued.bearer_token.get_secret_value()}


def client_for(bundle, directory=None):
    settings = bundle.settings.model_copy(update={"max_request_bytes": 2_000_000})
    services = replace(bundle.services, company_directory=directory or Directory())
    return TestClient(create_app(settings, services), base_url="https://api.example.test")


def post(client, path, headers, key, body):
    return client.post(path, headers={**headers, "Idempotency-Key": key}, json=body)


LIST = {
    "metadata": {
        "name": "Proveedores vetados de prueba",
        "purpose_code": "supplier_exclusion",
        "legal_basis": "Registro interno aislado para pruebas automáticas.",
        "owner_id": "",
        "review_cadence_days": 90,
        "retain_until": "2027-12-31",
    },
    "reason": "Lista aislada de prueba",
}
CSV = (
    "nit;nombre;alias;categoria;nota\n"
    f"{NIT};Nombre Registrado Distinto;;Incumplimiento;Nota privada que no sale del espacio\n"
    ";=Empresa Con Formula;;Revisión;\n"
)


def test_private_list_api_import_match_readiness_export_and_isolation(api_bundle):
    admin = issue(api_bundle, "workspace_admin", "issue-list-admin")
    other = issue(api_bundle, "workspace_admin", "issue-other-admin", "tenant-b", "admin-b")
    directory = Directory()
    with client_for(api_bundle, directory) as client:
        me = client.get("/v1/me", headers=admin).json()["principal_id"]
        body = json.loads(json.dumps(LIST))
        body["metadata"]["owner_id"] = me
        assert client.get("/v1/private-lists").status_code == 401
        denied = post(client, "/v1/private-lists", api_bundle.auth, "analyst-create", body)
        assert denied.status_code == 403
        created = post(client, "/v1/private-lists", admin, "create-list-1", body)
        assert created.status_code == 201, created.text
        assert post(client, "/v1/private-lists", admin, "create-list-1", body).json() == (
            created.json()
        )
        head = created.json()["list"]
        list_id = head["list_id"]
        base = f"/v1/private-lists/{list_id}"
        options = {"expected_version": 0, "csv_text": CSV, "delimiter": ";"}
        proposed = post(client, base + "/imports/preview", admin, "preview-1", options).json()
        assert proposed["blockers"] == ["MAPPING_CONFIRMATION_REQUIRED"]
        options["mapping"] = proposed["mapping"]
        preview = post(client, base + "/imports/preview", admin, "preview-2", options).json()
        assert preview["blockers"] == [] and preview["counts"]["new"] == 2
        commit = {**options, "preview_sha256": preview["preview_sha256"], "reason": "Carga"}
        imported = post(client, base + "/imports", admin, "import-1", commit)
        assert imported.status_code == 201, imported.text
        receipt = imported.json()
        digest = canonical_json_hash(
            {
                "action": f"import:{list_id}",
                "body": ImportCommit.model_validate(commit).model_dump(mode="json"),
            }
        )
        reconciled = client.get(
            "/v1/private-list-operations/import-1",
            params={"request_sha256": digest},
            headers=admin,
        )
        assert reconciled.json() == receipt
        found = post(client, base + "/entries/search", admin, "search-1", {"query": "registrado"})
        assert [e["content"]["primary_name"] for e in found.json()["items"]] == [
            "Nombre Registrado Distinto"
        ]
        assert client.get(base + "/versions", headers=admin).json()["items"][0]["version"] == 1
        assert client.get(base, params={"query": "x"}, headers=admin).status_code == 400
        for path, method in ((base, "get"), (base + "/entries/search", "post")):
            for headers in (api_bundle.auth, other):
                response = (
                    client.get(path, headers=headers)
                    if method == "get"
                    else post(client, path, headers, "cross-" + method, {})
                )
                assert response.status_code in {403, 404}, (path, response.text)
                assert "Registrado" not in response.text
        assert client.get("/v1/private-lists", headers=other).json()["items"] == []

        policy = policy_body()
        policy["checks"] = [
            {
                "check_id": "private-list-" + list_id,
                "source_id": list_id,
                "label": "Lista privada del cliente",
                "requirement": "required",
                "collection": "private_list",
                "freshness_hours": 24,
                "rationale": "Requisito aislado de prueba",
            }
        ]
        foreign = post(client, "/v1/policies", other, "foreign-policy", policy)
        assert foreign.status_code == 400
        assert foreign.json()["error"]["code"] == "POLICY_PRIVATE_LIST_UNAVAILABLE"
        draft = post(client, "/v1/policies", admin, "list-policy", policy).json()
        published = post(
            client,
            f"/v1/policies/{draft['policy_id']}/publish",
            admin,
            "publish-list-policy",
            {
                "expected_revision": draft["revision"],
                "content_sha256": canonical_json_hash(draft["content"]),
            },
        ).json()
        work = post(
            client,
            "/v1/workflows",
            admin,
            "list-case",
            {
                "kind": "relationship",
                "title": "Revisión aislada",
                "candidate_ids": [CANDIDATE],
                "content": {
                    "owner": me,
                    "scope": {
                        "question": "Revisar",
                        "geography": "Nacional",
                        "as_of": "2026-08-27",
                    },
                },
            },
        ).json()
        work = post(
            client,
            f"/v1/workflows/{work['case_id']}/policy",
            admin,
            "apply-list-policy",
            {
                "expected_revision": work["revision"],
                "policy_id": published["policy_id"],
                "policy_revision": published["revision"],
                "policy_sha256": published["sha256"],
            },
        ).json()
        path = f"/v1/workflows/{work['case_id']}/private-lists"
        viewer = issue(api_bundle, "viewer", "issue-viewer")
        assert (
            post(
                client, path, viewer, "viewer-run", {"expected_revision": work["revision"]}
            ).status_code
            == 403
        )
        ran = post(
            client, path, api_bundle.auth, "run-lists", {"expected_revision": work["revision"]}
        )
        assert ran.status_code == 200, ran.text
        assert NIT not in ran.text and "Nota privada" not in ran.text
        assert directory.calls == [CANDIDATE, CANDIDATE]
        match = next(e for e in ran.json()["evidence"] if e["kind"] == "private_list")
        assert match["payload"]["status"] == "exact_identifier_match"
        assert match["payload"]["candidates"][0]["method"] == "exact_identifier"
        check = ran.json()["content"]["checks"][0]
        assert (check["outcome"], check["provenance"]) == ("candidate_finding", "customer_record")
        readiness = client.get(f"/v1/workflows/{work['case_id']}/readiness", headers=admin).json()
        assert [u["state"] for u in readiness["private_lists"]] == ["current"]
        edit = {
            "expected_version": 1,
            "action": "upsert",
            "entry": {"primary_name": "Otra Empresa", "category": "Revisión"},
            "reason": "Nueva entrada",
        }
        assert post(client, base + "/entries", admin, "edit-list-1", edit).status_code == 200
        readiness = client.get(f"/v1/workflows/{work['case_id']}/readiness", headers=admin).json()
        assert readiness["private_lists"][0]["state"] == "superseded"
        assert f"PRIVATE_LIST_RECHECK_REQUIRED:private-list-{list_id}" in readiness["approval_gaps"]
        affected = client.get(base + "/affected-cases", headers=admin).json()
        assert [item["case_id"] for item in affected["items"]] == [work["case_id"]]
        exported = post(client, base + "/exports", admin, "export-list-1", {}).json()
        assert '"\'=Empresa Con Formula"' in exported["csv"]
        assert exported["neutralized_cells"] == 1 and exported["version"] == 2
    logged = json.dumps(api_bundle.logger.events)
    assert "Registrado" not in logged and "Nota privada" not in logged and NIT not in logged


def test_private_list_routes_are_closed_and_bounded(api_bundle):
    admin = issue(api_bundle, "workspace_admin", "issue-bound-admin")
    with client_for(api_bundle) as client:
        me = client.get("/v1/me", headers=admin).json()["principal_id"]
        body = json.loads(json.dumps(LIST))
        body["metadata"]["owner_id"] = me
        list_id = post(client, "/v1/private-lists", admin, "bound-list", body).json()["list"][
            "list_id"
        ]
        base = f"/v1/private-lists/{list_id}"
        oversized = {"expected_version": 0, "csv_text": "nombre\n" + "A" * 600_000}
        response = post(client, base + "/imports/preview", admin, "oversized", oversized)
        assert response.status_code == 422
        unsafe = {"expected_version": 0, "csv_text": "nombre\nEmpresa\x00\n"}
        response = post(client, base + "/imports/preview", admin, "unsafe-file", unsafe)
        assert response.json()["error"]["code"] == "PRIVATE_LIST_ENCODING_INVALID"
        stale = {
            "expected_version": 3,
            "action": "upsert",
            "entry": {"primary_name": "Empresa", "category": "X"},
            "reason": "Versión antigua",
        }
        response = post(client, base + "/entries", admin, "stale-edit", stale)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "PRIVATE_LIST_VERSION_CONFLICT"
        assert client.post(base + "/entries", headers=admin, json=stale).status_code == 400
        assert client.get(base + "/affected-cases", headers=api_bundle.auth).status_code == 403


def test_browser_reconciliation_digests_match_the_contract():
    """Pinned in apps/web/tests/private-lists.test.ts; both sides must change together."""
    from cpdi_contracts.private_lists import CreatePrivateList, EditEntry

    edit = {
        "expected_version": 1,
        "action": "upsert",
        "entry_id": None,
        "entry": {
            "identifier": " 900.123.456 ",
            "primary_name": "  Cafe\N{COMBINING ACUTE ACCENT}  Ábaco ",
            "aliases": [" A1 "],
            "category": "Fraude",
            "private_note": "",
            "source_reference": "",
            "valid_until": "",
        },
        "reason": "  línea uno  \r\n  línea dos ",
    }
    body = EditEntry.model_validate(edit).model_dump(mode="json")
    assert canonical_json_hash({"action": "edit:plist_00000001", "body": body}) == (
        "74a135507e17b45f99367edfc4ce924109e9b99e06c976830a68a23ce25ad892"
    )
    create = {
        "metadata": {
            **LIST["metadata"],
            "name": "  Lista   de  prueba ",
            "owner_id": "admin-a",
            "legal_basis": " Base legal\r\n  de prueba aislada ",
        },
        "reason": " Motivo ",
    }
    body = CreatePrivateList.model_validate(create).model_dump(mode="json")
    assert canonical_json_hash({"action": "create", "body": body}) == (
        "99179f833dc22e0bbe386db40da60345efe5407c564cc46235e521363e082ffd"
    )
