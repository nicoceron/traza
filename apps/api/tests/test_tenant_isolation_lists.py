"""Tenant-private list contents, exports and physical-retention receipts."""

from datetime import timedelta

from conftest import NOW
from tenant_isolation_support import call, credentials, read_pair, work, write_pair
from test_private_list_routes import LIST, client_for

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.private_lists import ImportCommit


def test_private_list_import_export_history_and_retention_ids(api_bundle):
    owner = credentials(api_bundle, "tenant-a", "admin-a")
    foreign = credentials(api_bundle, "tenant-b", "admin-b")
    work(api_bundle, "tenant-a", "admin-a")
    work(api_bundle)
    with client_for(api_bundle) as client:
        client.isolation_state = api_bundle.state
        me = client.get("/v1/me", headers=owner).json()["principal_id"]
        body = {
            **LIST,
            "metadata": {
                **LIST["metadata"],
                "owner_id": me,
                "retain_until": NOW.date().isoformat(),
            },
        }
        created = call(client, "private_lists.create", "/v1/private-lists", owner, body=body)
        assert created.status_code == 201, created.text
        head = created.json()["list"]
        list_id = head["list_id"]
        base = f"/v1/private-lists/{list_id}"
        options = {
            "expected_version": 0,
            "csv_text": "nombre;nota\nprivate-canary-tenant-a;private contents\n",
            "delimiter": ";",
            "default_category": "Isolated",
        }
        proposed = write_pair(
            client,
            "private_lists.imports.preview",
            base + "/imports/preview",
            owner,
            foreign,
            body=options,
        ).json()
        options["mapping"] = proposed["mapping"]
        preview = write_pair(
            client,
            "private_lists.imports.preview",
            base + "/imports/preview",
            owner,
            foreign,
            body=options,
        ).json()
        body = {
            **options,
            "preview_sha256": preview["preview_sha256"],
            "reason": "Isolated list import",
        }
        receipt = write_pair(
            client,
            "private_lists.imports.commit",
            base + "/imports",
            owner,
            foreign,
            body=body,
            key="isolation-list-import",
            status=201,
        ).json()
        digest = canonical_json_hash(
            {
                "action": f"import:{list_id}",
                "body": ImportCommit.model_validate(body).model_dump(mode="json"),
            }
        )
        for operation_id, path, params in (
            ("private_lists.get", base, None),
            ("private_lists.history", base + "/history", None),
            ("private_lists.versions", base + "/versions", None),
            ("private_lists.affected_cases", base + "/affected-cases", None),
            (
                "private_lists.operation",
                "/v1/private-list-operations/isolation-list-import",
                {"request_sha256": digest},
            ),
        ):
            read_pair(client, operation_id, path, owner, foreign, params=params)
        entries = write_pair(
            client,
            "private_lists.entries.search",
            base + "/entries/search",
            owner,
            foreign,
            body={},
        ).json()["items"]
        assert len(entries) == 1
        entry_id = entries[0]["entry_id"]
        read_pair(
            client,
            "private_lists.entries.history",
            base + f"/entries/{entry_id}/history",
            owner,
            foreign,
        )
        exported = write_pair(
            client, "private_lists.export", base + "/exports", owner, foreign, body={"version": 1}
        ).json()
        assert "private-canary-tenant-a" in exported["csv"]
        edited = write_pair(
            client,
            "private_lists.entries.edit",
            base + "/entries",
            owner,
            foreign,
            body={
                "expected_version": receipt["list"]["content_version"],
                "action": "upsert",
                "entry_id": entry_id,
                "entry": {
                    "primary_name": "private-canary-tenant-a",
                    "private_note": "Retained edit",
                    "category": "Isolated",
                },
                "reason": "Edit isolated private record",
            },
        ).json()["list"]
        write_pair(
            client,
            "private_lists.change",
            base,
            owner,
            foreign,
            body={
                "expected_revision": edited["revision"],
                "action": "retire",
                "reason": "Isolated retention expiry",
            },
        )
        api_bundle.state._clock.value = NOW + timedelta(days=1)
        plan = read_pair(
            client, "private_lists.retention.plan", base + "/retention/plan", owner, foreign
        ).json()
        assert plan["eligible"]
        body = {
            "expected_revision": plan["list_revision"],
            "confirm_list_id": list_id,
            "plan_sha256": plan["sha256"],
            "entry_content_only_acknowledged": True,
        }
        receipt = write_pair(
            client,
            "private_lists.retention.purge",
            base + "/retention/purge",
            owner,
            foreign,
            body=body,
            key="isolation-list-purge",
        ).json()
        assert receipt["entry_payloads_removed"] == 2
        read_pair(
            client, "private_lists.retention.receipt", base + "/retention/receipt", owner, foreign
        )
        read_pair(
            client,
            "private_lists.retention.operation",
            "/v1/private-list-purge-operations/isolation-list-purge",
            owner,
            foreign,
            params={
                "request_sha256": canonical_json_hash({"action": f"purge:{list_id}", "body": body})
            },
        )
