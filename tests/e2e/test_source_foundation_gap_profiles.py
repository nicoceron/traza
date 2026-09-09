import asyncio
import json

import httpx
import pytest
from releases.native_stack_r1.source_foundation_acceptance import artifact_record, rows, write_rows
from releases.native_stack_r1.source_foundation_gap_profiles import (
    GapProfileRunner,
    execute,
    prepare,
)
from releases.native_stack_r1.source_foundation_live import _WallClock, socrata_host_policy
from releases.native_stack_r1.verify_source_gap_profiles import verify

from cpdi_contracts import canonical_json_hash
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient


def test_exact_parent_assignment_and_immutable_resume(tmp_path):
    root, output = tmp_path / "root", tmp_path / "out"
    root.mkdir()
    (root / "manifest.json").write_text("{}")
    fields = [
        {
            "source_identity": "www.datos.gov.co:aaaa-aaaa",
            "source_field_key": "x",
            "evidence_kind": "declaration_only",
        },
        {
            "source_identity": "www.datos.gov.co:aaaa-aaaa",
            "source_field_key": "y",
            "evidence_kind": "declaration_only",
        },
        {
            "source_identity": "www.datos.gov.co:bbbb-bbbb",
            "source_field_key": "x",
            "evidence_kind": "exact_legacy_field_profile",
        },
    ]
    write_rows(root / "field-ownership.jsonl.gz", fields)
    assignment = prepare(root, output)
    assert assignment["target_field_count"] == 2
    assert assignment["target_resource_count"] == 1
    assert assignment["batches"][0]["dataset_ids"] == ["aaaa-aaaa"]
    assert assignment["parents"]["www.datos.gov.co:aaaa-aaaa"][0][
        "field_record_sha256"
    ] == canonical_json_hash(fields[0])
    with pytest.raises(ValueError, match="GAP_BATCH_SELECTION_INVALID"):
        asyncio.run(execute(root, output, only_batches=["batch-9999"]))
    write_rows(root / "field-ownership.jsonl.gz", [])
    assert prepare(root, output) == assignment
    assignment["target_field_count"] = 0
    (output / "assignment.json").write_text(json.dumps(assignment))
    with pytest.raises(ValueError, match="HASH_MISMATCH"):
        prepare(root, output)


def test_batch_bound(tmp_path):
    with pytest.raises(ValueError, match="SIZE_INVALID"):
        prepare(tmp_path, tmp_path / "out", 65)


def test_oversized_full_row_recovers_only_assigned_fields(tmp_path):
    (tmp_path / "manifest.json").write_text("{}")
    write_rows(
        tmp_path / "field-ownership.jsonl.gz",
        [
            {
                "source_identity": "www.datos.gov.co:aaaa-aaaa",
                "source_field_key": "b",
                "evidence_kind": "declaration_only",
            }
        ],
    )
    prepare(tmp_path, tmp_path / "gap-profiles")
    batch = tmp_path / "gap-profiles/batch-0000"

    def handler(request):
        if "/api/views/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "id": "aaaa-aaaa",
                    "rowsUpdatedAt": 1,
                    "columns": [{"fieldName": key, "dataTypeName": "text"} for key in ["a", "b"]],
                },
            )
        if "count(*)" in request.url.params.get("$select", ""):
            return httpx.Response(200, json=[{"count": "5"}])
        if request.url.params["$select"] == ":*, *":
            return httpx.Response(
                200, content=b" " * 2097153, headers={"content-type": "application/json"}
            )
        assert request.url.params["$select"] == ":id, `b`"
        assert request.url.params["$limit"] == "1"
        return httpx.Response(200, json=[{"b": "PRIVATE"}])

    async def scenario():
        raw = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client = ManagedHttpClient(
            HostPolicyRegistry([socrata_host_policy()]),
            tmp_path / ".scratch",
            client=raw,
            resolver=lambda host: asyncio.sleep(0, result=["8.8.8.8"]),
            clock=_WallClock(),
        )
        try:
            runner = GapProfileRunner(
                client=client,
                output_dir=batch,
                historical_receipt=None,
                dataset_ids=["aaaa-aaaa"],
                target_fields={"aaaa-aaaa": ["b"]},
            )
            assert (await runner.run_async())["coverage"]["final_failures"] == 1
            runner.retry_failures = True
            assert (await runner.run_async())["coverage"]["complete"] == 1
        finally:
            await client.close()
            await raw.aclose()

    asyncio.run(scenario())
    profile = next(rows(batch / "value-profiles.jsonl.gz"))
    assert profile["selected_sample_fields"] == ["b"]
    assert profile["sample_window_limit"] == 1
    assert [window["offset"] for window in profile["sample_windows"]] == [0, 2, 4]
    assert all(
        {field["field_name"] for field in window["field_profiles"]} == {"b"}
        for window in profile["sample_windows"]
    )
    assert profile["sample_projection_scope"] == "assigned_fields_only_one_row_per_window"
    assert verify(tmp_path)["counts"]["field_statuses"] == {"non_null_values_profiled": 1}
    assert not list(tmp_path.rglob("*.part"))


def test_retry_recovers_count_without_relabeling_original_windows(tmp_path):
    calls = []
    count_calls = 0

    def handler(request):
        nonlocal count_calls
        calls.append(request)
        if "/api/views/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "id": "aaaa-aaaa",
                    "rowsUpdatedAt": 1,
                    "columns": [{"fieldName": "a", "dataTypeName": "text"}],
                },
            )
        if "count(*)" in request.url.params.get("$select", ""):
            count_calls += 1
            if count_calls == 1:
                return httpx.Response(400, json={"error": True})
            return httpx.Response(200, json=[{"count": "12"}])
        assert request.url.params["$offset"] == "0"
        return httpx.Response(200, json=[{"a": "PRIVATE"}])

    async def scenario():
        raw = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client = ManagedHttpClient(
            HostPolicyRegistry([socrata_host_policy()]),
            tmp_path / ".scratch",
            client=raw,
            resolver=lambda host: asyncio.sleep(0, result=["8.8.8.8"]),
            clock=_WallClock(),
        )
        try:
            runner = GapProfileRunner(
                client=client,
                output_dir=tmp_path / "batch",
                historical_receipt=None,
                dataset_ids=["aaaa-aaaa"],
                target_fields={"aaaa-aaaa": ["a"]},
                retry_failures=True,
            )
            first = await runner.run_async()
            assert first["counts"]["count_unavailable"] == 1
            assert first["validation"] == "PARTIAL"
            before = next(rows(tmp_path / "batch" / "value-profiles.jsonl.gz"))
            result = await runner.run_async()
            after = next(rows(tmp_path / "batch" / "value-profiles.jsonl.gz"))
            assert after["sample_windows"] == before["sample_windows"]
            assert after["count_observation"] == before["count_observation"]
            assert after["count_error"] == before["count_error"]
            assert after["recovered_count_observation"]["row_count"] == 12
            assert after["recovered_count_observation"]["used_for_original_sample_offsets"] is False
            assert result["counts"]["count_unavailable"] == 0
            assert result["counts"]["counts_recovered_after_original_samples"] == 1
            assert result["validation"] == "PASS"
            n = len(calls)
            await runner.run_async()
            assert len(calls) == n
        finally:
            await client.close()
            await raw.aclose()

    asyncio.run(scenario())
    assert count_calls == 2
    assert not list(tmp_path.rglob("*.part"))


@pytest.mark.parametrize(
    "total,non_null,cancel", [(0, 0, False), (2, 0, False), (2, 1, False), (2, 1, True)]
)
@pytest.mark.parametrize("count_failure", [False, True])
def test_native_counts_resolve_sample_absence_without_raw_retention(
    tmp_path, total, non_null, cancel, count_failure
):
    requests = []
    (tmp_path / "manifest.json").write_text("{}")
    write_rows(
        tmp_path / "field-ownership.jsonl.gz",
        [
            {
                "source_identity": "www.datos.gov.co:aaaa-aaaa",
                "source_field_key": key,
                "evidence_kind": "declaration_only",
            }
            for key in ["a", "b"]
        ],
    )
    prepare(tmp_path, tmp_path / "gap-profiles")
    batch = tmp_path / "gap-profiles" / "batch-0000"

    def handler(request):
        requests.append(request)
        if "/api/views/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "id": "aaaa-aaaa",
                    "rowsUpdatedAt": 1,
                    "columns": [{"fieldName": name, "dataTypeName": "text"} for name in ["a", "b"]],
                },
            )
        select = request.url.params.get("$select", "")
        if "as total" in select:
            if count_failure:
                return httpx.Response(400, json={"error": True})
            return httpx.Response(200, json=[{"total": str(total), "f0": str(non_null)}])
        if "$where" in request.url.params:
            assert request.url.params["$limit"] == "3"
            assert request.url.params["$where"] == "`b` IS NOT NULL"
            return httpx.Response(200, json=[{"b": "PRIVATE"}] if non_null else [])
        if "count(*)" in select:
            return httpx.Response(200, json=[{"count": str(total)}])
        return httpx.Response(200, json=[{"a": "PRIVATE"}] if total else [])

    async def scenario():
        raw = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client = ManagedHttpClient(
            HostPolicyRegistry([socrata_host_policy()]),
            tmp_path / ".scratch",
            client=raw,
            resolver=lambda host: asyncio.sleep(0, result=["8.8.8.8"]),
            clock=_WallClock(),
        )
        try:
            runner = GapProfileRunner(
                client=client,
                output_dir=batch,
                historical_receipt=None,
                dataset_ids=["aaaa-aaaa"],
                target_fields={"aaaa-aaaa": ["a", "b"]},
            )
            if cancel:
                original = runner._profile_sparse_fields

                async def interrupted(*args):
                    raise asyncio.CancelledError()

                runner._profile_sparse_fields = interrupted
                with pytest.raises(asyncio.CancelledError):
                    await runner.run_async()
                manifest = json.loads((batch / "manifest.json").read_text())
                assert manifest["validation"] == "PARTIAL"
                assert manifest["counts"]["extension_pending"] == 1
                runner._profile_sparse_fields = original
                runner.retry_failures = True
            await runner.run_async()
            count = len(requests)
            await runner.run_async()
            assert len(requests) == count
        finally:
            await client.close()
            await raw.aclose()

    asyncio.run(scenario())
    profile = next(rows(batch / "value-profiles.jsonl.gz"))
    if count_failure and total:
        assert profile["presence_errors"]
        assert "global_presence" not in profile
    else:
        presence = profile["global_presence"][0]
        assert presence["total_rows"] == total
        assert {field["name"] for field in presence["fields"]} == ({"b"} if total else {"a", "b"})
        assert all(field["non_null_count"] == non_null for field in presence["fields"])
    if non_null:
        assert profile["targeted_sample_windows"][0]["field_profiles"][0]["non_null_count"] == 1
    assert "PRIVATE" not in json.dumps(profile)
    assert not list(tmp_path.rglob("*.part"))
    verified = verify(tmp_path, tmp_path / "verified")
    assert verified["status"] == "pass"
    assert verified["counts"]["target_fields"] == 2
    assert verified["counts"]["resources_profiled"] == 1
    statuses = verified["counts"]["field_statuses"]
    if non_null:
        assert statuses == {"non_null_values_profiled": 2}
    elif count_failure and total:
        assert statuses["source_native_empty_non_null_query"] == 1
    else:
        assert statuses["source_native_zero_non_null_count"] == (1 if total else 2)
    if count_failure and total and not non_null:
        # Even internally consistent receipt hashes cannot turn another query
        # into proof that this exact non-null predicate returned no rows.
        window = profile["targeted_sample_windows"][0]
        old_request = window["request_sha256"]
        window["request_sha256"] = "a" * 64
        write_rows(batch / "value-profiles.jsonl.gz", [profile])
        checkpoint = json.loads((batch / "checkpoint.json").read_text())
        state = checkpoint["datasets"]["aaaa-aaaa"]
        state["record"] = profile
        for attempt in state["attempts"]:
            if attempt["request_sha256"] == old_request:
                attempt["request_sha256"] = "a" * 64
        (batch / "checkpoint.json").write_text(json.dumps(checkpoint))
        manifest = json.loads((batch / "manifest.json").read_text())
        for name in ("value-profiles.jsonl.gz", "checkpoint.json"):
            manifest["artifacts"][name] = artifact_record(batch / name)
        (batch / "manifest.json").write_text(json.dumps(manifest))
        with pytest.raises(ValueError, match="GAP_TARGETED_QUERY_BINDING_INVALID"):
            verify(tmp_path)
    if cancel:
        # Recomputed file hashes cannot launder inconsistent field claims.
        profile["sample_windows"][0]["field_profiles"][0]["non_null_count"] += 1
        write_rows(batch / "value-profiles.jsonl.gz", [profile])
        checkpoint = json.loads((batch / "checkpoint.json").read_text())
        checkpoint["datasets"]["aaaa-aaaa"]["record"] = profile
        (batch / "checkpoint.json").write_text(json.dumps(checkpoint))
        manifest = json.loads((batch / "manifest.json").read_text())
        for name in ("value-profiles.jsonl.gz", "checkpoint.json"):
            manifest["artifacts"][name] = artifact_record(batch / name)
        (batch / "manifest.json").write_text(json.dumps(manifest))
        with pytest.raises(ValueError, match="GAP_FIELD_PRESENCE_COUNTER_INVALID"):
            verify(tmp_path)
