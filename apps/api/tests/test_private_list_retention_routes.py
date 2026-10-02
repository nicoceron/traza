"""Real isolated P05/API removal, exact recovery and current authority."""

from datetime import timedelta

from conftest import NOW
from test_private_list_routes import LIST, client_for, issue, post

from cpdi_contracts import canonical_json_hash


def test_private_list_retention_review_remove_reconcile_and_revocation(api_bundle):
    bundle = api_bundle
    admin = issue(bundle, "workspace_admin", "purge-admin")
    other = issue(bundle, "workspace_admin", "purge-other", "tenant-b", "admin-b")
    reviewer = issue(bundle, "reviewer", "purge-reviewer")
    with client_for(bundle) as client:
        me = client.get("/v1/me", headers=admin).json()["principal_id"]
        body = {
            **LIST,
            "metadata": {
                **LIST["metadata"],
                "owner_id": me,
                "retain_until": NOW.date().isoformat(),
            },
        }
        head = post(client, "/v1/private-lists", admin, "create-purge-list", body).json()["list"]
        base = f"/v1/private-lists/{head['list_id']}"
        edited = post(
            client,
            base + "/entries",
            admin,
            "entry-purge-list",
            {
                "expected_version": 0,
                "action": "upsert",
                "entry": {
                    "primary_name": "Empresa Eliminable Aislada",
                    "category": "Registro de prueba",
                    "private_note": "Private retention HTTP fixture only",
                },
                "reason": "Prueba aislada",
            },
        )
        assert edited.status_code == 200, edited.text
        head = edited.json()["list"]
        retired = post(
            client,
            base,
            admin,
            "retire-purge-list",
            {
                "expected_revision": head["revision"],
                "action": "retire",
                "reason": "Plazo de prueba terminado",
            },
        )
        assert retired.status_code == 200
        bundle.state._clock.value = NOW + timedelta(days=1)
        assert client.get(base + "/retention/plan", headers=other).status_code == 404
        assert client.get(base + "/retention/plan", headers=reviewer).status_code == 403
        assert client.get(base + "/retention/plan?revision=1", headers=admin).status_code == 400
        planned = client.get(base + "/retention/plan", headers=admin)
        assert planned.status_code == 200, planned.text
        value = planned.json()
        assert value["eligible"] and value["entry_revisions"] == 1
        command = {
            "expected_revision": value["list_revision"],
            "confirm_list_id": head["list_id"],
            "plan_sha256": value["sha256"],
            "entry_content_only_acknowledged": True,
        }
        key = "01234567-1234-4123-8123-012345678901"
        saved = post(client, base + "/retention/purge", admin, key, command)
        assert saved.status_code == 200, saved.text
        assert "Private retention HTTP" not in saved.text
        assert saved.json()["entry_payloads_removed"] == 1
        assert post(client, base + "/retention/purge", admin, key, command).json() == saved.json()
        digest = canonical_json_hash({"action": f"purge:{head['list_id']}", "body": command})
        lookup = f"/v1/private-list-purge-operations/{key}?request_sha256={digest}"
        assert client.get(lookup, headers=admin).json() == saved.json()
        assert client.get(base + "/retention/receipt", headers=admin).json() == saved.json()
        assert client.get(lookup, headers=other).status_code == 404
        exported = post(client, base + "/exports", admin, "purged-export", {"version": 1})
        assert exported.status_code == 403
        assert exported.json()["error"]["code"] == "PRIVATE_LIST_CONTENT_PURGED"
        with bundle.state._database.connection() as db:
            db.execute(
                "UPDATE identity_principal SET permissions_json='[]' WHERE principal_id=?", (me,)
            )
        assert client.get(lookup, headers=admin).status_code == 403
        assert client.get(base + "/retention/receipt", headers=admin).status_code == 403
