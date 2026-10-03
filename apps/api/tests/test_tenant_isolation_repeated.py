"""Batch/watch execution traverses normal P05 ownership before isolated private refresh."""

from dataclasses import replace

from fastapi.testclient import TestClient
from tenant_isolation_support import (
    ORIGIN,
    call,
    collection_pair,
    credentials,
    read_pair,
    work,
    write_pair,
)
from test_change_inbox_routes import retained_change
from test_private_list_routes import Directory
from test_repeated_private_lists import prepare
from test_scheduled_work_routes import signed

from cpdi_api import RepeatedWorkService, create_app, create_internal_callback_app
from cpdi_contracts import canonical_json_hash


def test_portfolio_batch_watch_execution_and_scheduled_occurrence(api_bundle):
    _, case, watch = prepare(api_bundle.state)
    owner = credentials(api_bundle, "tenant-a", "admin-a")
    foreign = credentials(api_bundle, "tenant-b", "admin-b")
    work(api_bundle)
    directory = Directory()
    services = replace(
        api_bundle.services,
        company_directory=directory,
        repeated_work=RepeatedWorkService(api_bundle.state, None, company_directory=directory),
    )
    settings = api_bundle.settings.model_copy(update={"max_request_bytes": 262144})
    with (
        TestClient(create_app(settings, services), base_url=ORIGIN) as client,
        TestClient(
            create_internal_callback_app(settings, services), base_url="http://127.0.0.1:8001"
        ) as internal,
    ):
        client.isolation_state = api_bundle.state
        principal = client.get("/v1/me", headers=owner).json()["principal_id"]
        body = {
            "title": "private-canary-tenant-a",
            "owner": principal,
            "members": [
                {"case_id": case.case_id, "owner": "admin-a", "relationship": "Isolated supplier"}
            ],
        }
        created = call(
            client,
            "portfolios.create",
            "/v1/portfolios",
            owner,
            body=body,
            key="isolation-portfolio",
        )
        assert created.status_code == 201, created.text
        portfolio = created.json()
        base = f"/v1/portfolios/{portfolio['portfolio_id']}"
        read_pair(client, "portfolios.get", base, owner, foreign)
        coverage = read_pair(client, "portfolios.watches", base + "/watches", owner, foreign)
        assert [w["watch_id"] for w in coverage.json()["members"][0]["watches"]] == [watch.watch_id]
        write_pair(
            client,
            "portfolios.update",
            base,
            owner,
            foreign,
            body={"expected_version": portfolio["version"], "content": body},
        )
        read_pair(
            client,
            "repeated_work.operation",
            "/v1/repeat-operations/isolation-portfolio",
            owner,
            foreign,
            params={
                "request_sha256": canonical_json_hash(
                    {
                        "action": "portfolio.create",
                        "body": {
                            **body,
                            "members": [{**body["members"][0], "tags": [], "next_review": None}],
                        },
                    }
                )
            },
        )
        rows = {
            "title": "private-canary-tenant-a batch",
            "policy_version": case.content.scope.policy_version,
            "rows": [{"row_id": "one", "case_id": case.case_id}],
        }
        preview = call(client, "batches.preview", "/v1/batches/preview", owner, body=rows)
        assert preview.status_code == 200, preview.text
        unavailable = call(client, "batches.preview", "/v1/batches/preview", foreign, body=rows)
        assert unavailable.status_code == 200
        assert unavailable.json()["rows"][0]["error"] == "CASE_UNAVAILABLE"
        created = call(
            client,
            "batches.create",
            "/v1/batches",
            owner,
            body={"input": rows, "preview_sha256": preview.json()["preview_sha256"]},
        )
        assert created.status_code == 201, created.text
        batch = created.json()
        assert batch["state"] == "queued"
        base = f"/v1/batches/{batch['batch_id']}"
        read_pair(client, "batches.get", base, owner, foreign)
        exported = read_pair(
            client,
            "batches.export",
            base + "/export",
            owner,
            foreign,
            params={"version": batch["version"], "format": "json"},
        )
        assert exported.json()["batch_id"] == batch["batch_id"]
        collection_pair(
            client,
            "workspace.unfinished",
            "/v1/unfinished-work",
            owner,
            foreign,
            expected={"resource_id": batch["batch_id"]},
            foreign_empty=True,
        )
        cancelled = write_pair(
            client,
            "batches.cancel",
            base + "/cancel",
            owner,
            foreign,
            body={"expected_version": batch["version"]},
        ).json()
        resumed = write_pair(
            client,
            "batches.resume",
            base + "/resume",
            owner,
            foreign,
            body={"expected_version": cancelled["version"]},
        ).json()
        executed = write_pair(
            client,
            "batches.execute",
            base + "/execute",
            owner,
            foreign,
            body={"expected_version": resumed["version"], "max_items": 1},
        ).json()
        assert executed["state"] == "completed", executed
        # The exact occurrence is produced by normal signed scheduler admission.
        due = signed(internal, "/internal/v1/repeated-work:due", {})
        assert due.status_code == 200 and len(due.json()["items"]) == 1, due.text
        dispatch = due.json()["items"][0]["dispatch_id"]
        read_pair(
            client,
            "repeat.watch_occurrence",
            f"/v1/watches/{watch.watch_id}/occurrences/{dispatch}",
            owner,
            foreign,
        )
        base = f"/v1/watches/{watch.watch_id}"
        read_pair(client, "watches.get", base, owner, foreign)
        updated = write_pair(
            client,
            "watches.update",
            base,
            owner,
            foreign,
            body={
                "expected_version": watch.version,
                "content": {
                    k: v
                    for k, v in watch.model_dump(mode="json").items()
                    if k
                    in {
                        "title",
                        "case_id",
                        "owner",
                        "policy_version",
                        "interval_hours",
                        "freshness_hours",
                        "enabled",
                    }
                },
            },
        ).json()
        result = write_pair(
            client, "watches.execute", base + "/execute", owner, foreign, body={}
        ).json()
        assert result["watch_id"] == updated["watch_id"]
        for operation_id, path, expected in (
            ("portfolios.list", "/v1/portfolios", {"portfolio_id": portfolio["portfolio_id"]}),
            ("batches.list", "/v1/batches", {"batch_id": batch["batch_id"]}),
            ("watches.list", "/v1/watches", {"watch_id": watch.watch_id}),
            ("usage.list", "/v1/usage", {"case_id": case.case_id}),
            (
                "usage.attempts",
                "/v1/usage/attempts",
                {"resource_id": batch["batch_id"]},
            ),
        ):
            collection_pair(
                client,
                operation_id,
                path,
                owner,
                foreign,
                expected=expected,
                foreign_empty=True,
            )


def test_change_records_history_and_review_cannot_cross_tenants(api_bundle):
    change = retained_change(api_bundle)
    owner = credentials(api_bundle, "tenant-a", "admin-a")
    foreign = credentials(api_bundle, "tenant-b", "admin-b")
    work(api_bundle)
    with TestClient(api_bundle.public, base_url=ORIGIN) as client:
        client.isolation_state = api_bundle.state
        base = f"/v1/changes/{change.change_id}"
        for operation_id, path in (
            ("changes.get", base),
            ("changes.history", base + "/history"),
            ("changes.revision", base + "/history/1"),
        ):
            read_pair(client, operation_id, path, owner, foreign)
        write_pair(
            client,
            "changes.update",
            base,
            owner,
            foreign,
            body={
                "expected_version": 1,
                "state": "acknowledged",
                "owner": "admin-a",
                "receipt": "private-canary-tenant-a reviewed change",
            },
        )
        collection_pair(
            client,
            "changes.list",
            "/v1/changes",
            owner,
            foreign,
            expected={"change_id": change.change_id},
            foreign_empty=True,
        )
