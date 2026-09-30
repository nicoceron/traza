"""KYB template/request routes and the capability-only counterparty portal."""

from __future__ import annotations

import hashlib

from document_support import ClamdTestServer, multipart, pdf_bytes
from fastapi.testclient import TestClient
from test_document_routes import callback, documents_bundle, drain, make_case, principal_token

from cpdi_api.document_scanner import ClamdScanner, ClamdSettings
from cpdi_contracts import canonical_json_hash

__all__ = ["documents_bundle"]
ORIGIN = "https://app.example.test"
TEMPLATE = {
    "name": "Proveedor importador",
    "purpose_notice": "Usamos esta información para evaluar la relación comercial propuesta.",
    "retention_notice": "Conservamos la respuesta mientras el caso esté vigente.",
    "attestation_text": "Declaro que la información entregada es veraz y completa.",
    "fields": [
        {"field_id": "legal_name", "label": "Razón social"},
        {
            "field_id": "import_license",
            "label": "Licencia de importación",
            "when": [{"field": "activity", "operator": "in", "values": ["Importación"]}],
        },
        {
            "field_id": "foreign_registry",
            "label": "Registro extranjero",
            "when": [{"field": "jurisdiction", "operator": "equals", "values": ["Perú"]}],
        },
    ],
    "documents": [{"document_key": "chamber_certificate", "label": "Certificado de existencia"}],
    "change_reason": "Versión inicial aislada.",
}


def publish(client, admin, key="tpl"):
    created = client.post(
        "/v1/kyb/templates", json=TEMPLATE, headers={**admin, "Idempotency-Key": key + "-create"}
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    published = client.post(
        f"/v1/kyb/templates/{draft['template_id']}/publish",
        json={"expected_revision": 1, "content_sha256": canonical_json_hash(draft["content"])},
        headers={**admin, "Idempotency-Key": key + "-publish"},
    )
    assert published.status_code == 200, published.text
    return published.json()


def issue(client, auth, work, template, key="issue-link"):
    return client.post(
        "/v1/kyb/requests",
        json={
            "case_id": work.case_id,
            "expected_case_revision": work.revision,
            "template_id": template["template_id"],
            "template_revision": template["revision"],
            "template_sha256": template["sha256"],
            "recipient": {"name": "Contacto Aislado", "organization": "Proveedor Aislado"},
            "purpose": "Validar la relación de suministro del caso aislado.",
            "expires_in_days": 7,
        },
        headers={**auth, "Idempotency-Key": key},
    )


def test_templates_conditions_and_request_issue(documents_bundle):
    env = documents_bundle()
    work = make_case(env)
    admin = principal_token(env, "workspace_admin", "kyb-admin")
    with TestClient(env.public, base_url="https://api.example.test") as client:
        denied = client.post(
            "/v1/kyb/templates", json=TEMPLATE, headers={**env.auth, "Idempotency-Key": "a-tpl"}
        )
        assert denied.status_code == 403
        template = publish(client, admin)
        preview = client.post(
            "/v1/kyb/templates/preview",
            json={
                "content": TEMPLATE,
                "context": {"jurisdiction": "Colombia", "activity": "importación"},
            },
            headers={**env.auth, "Idempotency-Key": "preview-1"},
        ).json()
        assert [f["field_id"] for f in preview["fields"]] == ["legal_name", "import_license"]
        assert preview["excluded_field_ids"] == ["foreign_registry"]
        issued = issue(client, env.auth, work, template)
        assert issued.status_code == 201, issued.text
        request = issued.json()["request"]
        assert issued.json()["link"].startswith(ORIGIN + "/submit#request=")
        assert (request["email_delivery"], request["delivery"]) == (
            "not_configured",
            "manual_capability_link",
        )
        assert [f["field_id"] for f in request["requirements"]["fields"]] == [
            "legal_name",
            "import_license",
        ]
        repeated = issue(client, env.auth, work, template)
        assert repeated.json()["error"]["code"] == "KYB_LINK_ALREADY_ISSUED"
        stale = issue(client, env.auth, work, template, key="stale-case")
        assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
        listed = client.get("/v1/kyb/requests", params={"case_id": work.case_id}, headers=env.auth)
        assert [item["effective_status"] for item in listed.json()["items"]] == ["issued"]
        # The capability secret is shown once and never appears in later reads.
        assert issued.json()["link"].split("#request=")[1] not in listed.text


def test_portal_exchange_draft_upload_submit_and_fail_closed(documents_bundle):
    with ClamdTestServer() as clamd:
        env = documents_bundle(
            scanner=ClamdScanner(ClamdSettings(host="127.0.0.1", port=clamd.port))
        )
        work = make_case(env)
        admin = principal_token(env, "workspace_admin", "kyb-admin-portal")
        with (
            TestClient(env.public, base_url="https://api.example.test") as client,
            TestClient(env.public, base_url="https://api.example.test") as visitor,
            TestClient(env.internal, base_url="http://127.0.0.1:8001") as internal,
        ):
            template = publish(client, admin)
            link = issue(client, env.auth, work, template).json()["link"]
            token = link.split("#request=")[1]
            portal = {"Origin": ORIGIN}
            assert (
                visitor.post("/v1/submissions/exchange", json={"token": token}).status_code == 403
            )
            assert (
                visitor.post(
                    "/v1/submissions/exchange", json={"token": "x" * 43}, headers=portal
                ).status_code
                == 401
            )
            opened = visitor.post("/v1/submissions/exchange", json={"token": token}, headers=portal)
            assert opened.status_code == 200, opened.text
            assert "__Host-cpdi-submit" in opened.headers["set-cookie"]
            assert (
                "HttpOnly" in opened.headers["set-cookie"]
                and "Secure" in opened.headers["set-cookie"]
            )
            # The isolated clock predates wall time, so httpx would drop the cookie as
            # expired; the exact server-issued value is replayed explicitly instead.
            cookie = opened.headers["set-cookie"].split(";", 1)[0]
            visitor.headers["Cookie"] = cookie
            view = opened.json()
            assert view["scanner_configured"] is True and view["draft_version"] == 0
            # The capability cannot read tenant routes; a bearer alone cannot read the portal.
            assert visitor.get("/v1/documents", params={"case_id": work.case_id}).status_code == 401
            anonymous = TestClient(env.public, base_url="https://api.example.test")
            assert anonymous.get("/v1/submissions/current", headers=env.auth).status_code == 401
            saved = visitor.post(
                "/v1/submissions/current/draft",
                json={
                    "expected_version": 0,
                    "content": {
                        "values": {"legal_name": "Proveedor Aislado SAS", "import_license": "LIC-1"}
                    },
                },
                headers={**portal, "Idempotency-Key": "portal-draft-1"},
            )
            assert saved.status_code == 200, saved.text
            data = pdf_bytes(["Certificado aislado"])
            body, header = multipart(
                {"requirement_key": "chamber_certificate"},
                "certificado.pdf",
                "application/pdf",
                data,
            )
            uploaded = visitor.post(
                "/v1/submissions/current/documents",
                content=body,
                headers={**portal, "Content-Type": header, "Idempotency-Key": "portal-upload-1"},
            )
            assert uploaded.status_code == 201, uploaded.text
            documents = uploaded.json()["documents"]
            assert [(d["state"], d["display_name"]) for d in documents] == [
                ("received", "certificado.pdf")
            ]
            assert documents[0]["object_sha256"] == hashlib.sha256(data).hexdigest()
            drain(env, internal)
            current = visitor.get("/v1/submissions/current").json()
            assert current["documents"][0]["state"] == "clean"
            submit = {
                "expected_draft_version": current["draft_version"],
                "draft_sha256": current["draft_sha256"],
                "attestation": {
                    "signer_name": "Contacto Aislado",
                    "signer_role": "Gerente",
                    "accepted": True,
                },
            }
            receipt = visitor.post(
                "/v1/submissions/current/submit",
                json=submit,
                headers={**portal, "Idempotency-Key": "portal-submit"},
            )
            assert receipt.status_code == 200, receipt.text
            replay = visitor.post(
                "/v1/submissions/current/submit",
                json=submit,
                headers={**portal, "Idempotency-Key": "portal-submit"},
            )
            assert replay.json() == receipt.json()
            assert receipt.json()["provenance"] == "counterparty_declaration"
            after = visitor.get("/v1/submissions/current").json()
            assert after["status"] == "submitted" and after["receipt"] == receipt.json()
            closed_draft = visitor.post(
                "/v1/submissions/current/draft",
                json={"expected_version": 1, "content": {"values": {}}},
                headers={**portal, "Idempotency-Key": "late-draft"},
            )
            assert closed_draft.status_code == 409
            assert (
                visitor.post(
                    "/v1/submissions/exchange", json={"token": token}, headers=portal
                ).status_code
                == 401
            )
            tenant_view = client.get(
                f"/v1/kyb/requests/{after['request_id']}/submission", headers=env.auth
            )
            assert tenant_view.json() == receipt.json()
            assert visitor.post(
                "/v1/submissions/current/close", json={}, headers=portal
            ).json() == {"closed": True}


def test_portal_disabled_and_revoked_links(documents_bundle):
    env = documents_bundle(portal=False)
    work = make_case(env)
    admin = principal_token(env, "workspace_admin", "kyb-admin-disabled")
    with TestClient(env.public, base_url="https://api.example.test") as client:
        template = publish(client, admin)
        disabled = issue(client, env.auth, work, template)
        assert disabled.status_code == 503
        assert disabled.json()["error"]["code"] == "COUNTERPARTY_PORTAL_DISABLED"
        assert client.get("/v1/submissions/current").status_code == 503
    env = documents_bundle()
    work = make_case(env, "document-case-two")
    admin = principal_token(env, "workspace_admin", "kyb-admin-revoke")
    with TestClient(env.public, base_url="https://api.example.test") as client:
        template = publish(client, admin, "tpl-second")
        issued = issue(client, env.auth, work, template).json()
        revoked = client.post(
            f"/v1/kyb/requests/{issued['request']['request_id']}/revoke",
            json={"expected_revision": 1, "reason": "El proveedor cambió de representante."},
            headers={**env.auth, "Idempotency-Key": "revoke-link"},
        )
        assert revoked.json()["effective_status"] == "revoked"
        token = issued["link"].split("#request=")[1]
        response = client.post(
            "/v1/submissions/exchange", json={"token": token}, headers={"Origin": ORIGIN}
        )
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "KYB_LINK_UNAVAILABLE"


def test_internal_document_callbacks_require_signatures(documents_bundle):
    env = documents_bundle()
    with TestClient(env.internal, base_url="http://127.0.0.1:8001") as internal:
        unsigned = internal.post(
            "/internal/v1/documents:due",
            json={"limit": 1, "cursor": ""},
            headers={"X-CPDI-Run-Id": "r", "X-CPDI-Internal-Signature": "v1=bad"},
        )
        assert unsigned.status_code == 401
        assert callback(
            env, internal, "/internal/v1/documents:due", {"limit": 1, "cursor": ""}
        ).json() == {
            "items": [],
            "next_cursor": "",
        }
