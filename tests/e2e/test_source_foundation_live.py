from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from releases.native_stack_r1.source_foundation_live import (
    MAX_RESPONSE_BYTES,
    RetryWaitRecorder,
    SourceFoundationLiveRunner,
    _metadata_fields,
    _parse_metadata,
    _WallClock,
    main,
    socrata_host_policy,
)

from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient


def test_display_labels_never_substitute_for_api_field_keys():
    with pytest.raises(ValueError, match="FIELD_KEY_MISSING"):
        _metadata_fields({"columns": [{"name": "invented_key"}]})
    with pytest.raises(ValueError, match="DUPLICATE_FIELD_KEY"):
        _metadata_fields({"columns": [{"fieldName": "x"}, {"fieldName": "x"}]})


@pytest.mark.parametrize("response_id", [None, "bbbb-bbbb"])
def test_metadata_response_must_identify_requested_dataset(response_id):
    with pytest.raises(ValueError, match="DATASET_ID_MISMATCH"):
        _parse_metadata("aaaa-aaaa", {"id": response_id, "columns": []}, {})


def _historical_receipt(path: Path, counts: dict[str, int]) -> Path:
    records = []
    for dataset_id, row_count in counts.items():
        records.append(
            {
                "dataset_id": dataset_id,
                "status": "presence_profile_complete",
                "total_rows": row_count,
                "body_sha256": hashlib.sha256(
                    f"historical-count:{dataset_id}".encode()
                ).hexdigest(),
                "observed_at": "2026-09-05T00:00:00+00:00",
            }
        )
    path.write_text(json.dumps({"records": records}) + "\n", encoding="utf-8")
    return path


def _metadata(dataset_id: str, revision: str = "rev-1") -> dict[str, Any]:
    return {
        "id": dataset_id,
        "rowsUpdatedAt": revision,
        "owner": {"id": "owner-that-must-not-be-retained"},
        "columns": [
            {
                "fieldName": ":id",
                "dataTypeName": "number",
                "position": 0,
                "cachedContents": {
                    "cardinality": 100,
                    "count": 100,
                    "non_null": 100,
                    "null": 0,
                    "top": [{"item": "ROW_SECRET_VALUE"}],
                    "smallest": "ROW_SECRET_VALUE",
                    "largest": "ROW_SECRET_VALUE",
                },
            },
            {
                "fieldName": "name",
                "dataTypeName": "text",
                "position": 1,
                "cachedContents": {"count": 100, "non_null": 99, "null": 1},
            },
        ],
    }


def _rows() -> list[dict[str, Any]]:
    return [
        {":id": 1, "name": "ROW_SECRET_VALUE", "score": 4},
        {":id": 2, "name": "ANOTHER_ROW_SECRET", "score": None},
    ]


async def _managed_client(
    root: Path,
    handler: Any,
    recorder: RetryWaitRecorder,
    *,
    wall_now: datetime | None = None,
) -> tuple[ManagedHttpClient, httpx.AsyncClient]:
    raw_client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
    )
    managed = ManagedHttpClient(
        HostPolicyRegistry([socrata_host_policy()]),
        root / ".scratch",
        clock=_FixedWallClock(wall_now) if wall_now is not None else _WallClock(),
        client=raw_client,
        resolver=lambda _host: asyncio.sleep(0, result=["8.8.8.8"]),
        sleep=recorder,
    )
    return managed, raw_client


async def _run(
    tmp_path: Path,
    counts: dict[str, int],
    handler: Any,
    *,
    retry_failures: bool = False,
    now_utc: Any = None,
    wall_now: datetime | None = None,
) -> dict[str, Any]:
    receipt = _historical_receipt(tmp_path / "historical.json", counts)
    recorder = RetryWaitRecorder()
    managed, raw_client = await _managed_client(
        tmp_path / "run", handler, recorder, wall_now=wall_now
    )
    try:
        runner = SourceFoundationLiveRunner(
            client=managed,
            output_dir=tmp_path / "run",
            historical_receipt=receipt,
            dataset_ids=tuple(counts),
            retry_failures=retry_failures,
            retry_recorder=recorder,
            now_utc=now_utc,
        )
        return await runner.run_async()
    finally:
        await managed.close()
        await raw_client.aclose()


class _FixedWallClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def now_utc(self) -> datetime:
        return self.value


def _read_jsonl_gzip(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def _all_output_bytes(root: Path) -> bytes:
    chunks = []
    for path in root.rglob("*"):
        if path.is_file() and ".part" not in path.name:
            if path.name.endswith(".jsonl.gz"):
                with gzip.open(path, "rb") as stream:
                    chunks.append(stream.read())
            else:
                chunks.append(path.read_bytes())
    return b"\n".join(chunks)


def test_fresh_counts_without_fabricated_historical_receipt(tmp_path):
    requests = []

    def handler(request):
        requests.append(str(request.url))
        if "/api/views/" in request.url.path:
            return httpx.Response(200, json=_metadata("aaaa-aaaa"))
        if "count(*)" in request.url.params.get("$select", ""):
            return httpx.Response(200, json=[{"count": "4"}])
        return httpx.Response(200, json=[{"name": None}, {}, {"name": "PRIVATE"}])

    async def scenario():
        recorder = RetryWaitRecorder()
        client, raw = await _managed_client(tmp_path, handler, recorder)
        try:
            runner = SourceFoundationLiveRunner(
                client=client,
                output_dir=tmp_path / "fresh",
                historical_receipt=None,
                dataset_ids=["aaaa-aaaa"],
                retry_recorder=recorder,
            )
            await runner.run_async()
            before = len(requests)
            await runner.run_async()
            assert len(requests) == before
        finally:
            await client.close()
            await raw.aclose()

    asyncio.run(scenario())
    records = _read_jsonl_gzip(tmp_path / "fresh" / "value-profiles.jsonl.gz")
    assert len(records) == 1
    record = records[0]
    assert record["count_observation"]["source"] == "fresh_count_before_samples"
    assert record["historical_count_receipt"]["body_sha256"] is None
    profile = next(
        x for x in record["sample_windows"][0]["field_profiles"] if x["field_name"] == "name"
    )
    assert profile["present_count"] == 2
    assert profile["absent_count"] == 1
    assert profile["explicit_null_count"] == 1
    assert profile["non_null_count"] == 1
    assert b"PRIVATE" not in _all_output_bytes(tmp_path / "fresh")
    assert not list((tmp_path / "fresh").rglob("*.part"))


def test_count_failure_still_profiles_start_and_retains_error(tmp_path):
    def handler(request):
        if "/api/views/" in request.url.path:
            return httpx.Response(200, json=_metadata("aaaa-aaaa"))
        if "count(*)" in request.url.params.get("$select", ""):
            return httpx.Response(400, json={"error": True})
        assert request.url.params["$offset"] == "0"
        return httpx.Response(200, json=[{"name": "PRIVATE"}])

    async def scenario():
        recorder = RetryWaitRecorder()
        client, raw = await _managed_client(tmp_path, handler, recorder)
        try:
            runner = SourceFoundationLiveRunner(
                client=client,
                output_dir=tmp_path / "fresh",
                historical_receipt=None,
                dataset_ids=["aaaa-aaaa"],
                retry_recorder=recorder,
            )
            return await runner.run_async()
        finally:
            await client.close()
            await raw.aclose()

    manifest = asyncio.run(scenario())
    assert manifest["coverage"]["complete"] == 1
    assert manifest["counts"]["count_unavailable"] == 1
    record = _read_jsonl_gzip(tmp_path / "fresh" / "value-profiles.jsonl.gz")[0]
    assert record["count_observation"]["row_count"] is None
    assert "COUNT_UNAVAILABLE_START_WINDOW_ONLY" in record["warnings"]
    assert record["count_error"]["stage"] == "count_before_samples"
    assert len({w["request_sha256"] for w in record["sample_windows"]}) == 1
    assert (
        len(
            json.loads((tmp_path / "fresh" / "errors.json").read_text())[
                "count_failures_with_sample_fallback"
            ]
        )
        == 1
    )


def test_default_cli_is_offline_and_requires_live_opt_in(tmp_path, capsys):
    dataset_id = "aaaa-aaaa"
    receipt = _historical_receipt(tmp_path / "historical.json", {dataset_id: 1})
    output_dir = tmp_path / "output"

    result = main(
        [
            "--dataset-id",
            dataset_id,
            "--historical-receipt",
            str(receipt),
            "--output-dir",
            str(output_dir),
        ]
    )

    assert result == 0
    assert json.loads(capsys.readouterr().out)["network_executed"] is False
    assert not output_dir.exists()


def test_small_empty_missing_and_secret_free_cleanup(tmp_path):
    counts = {"aaaa-aaaa": 5, "bbbb-bbbb": 0, "cccc-cccc": 3}
    calls: Counter[tuple[str, str | None]] = Counter()

    async def handler(request: httpx.Request) -> httpx.Response:
        dataset_id = request.url.path.rsplit("/", 1)[-1].removesuffix(".json")
        if request.url.path.startswith("/api/views/"):
            calls[(dataset_id, "metadata")] += 1
            if dataset_id == "cccc-cccc":
                return httpx.Response(
                    404,
                    headers={"content-type": "application/json"},
                    content=b'{"error":"ROW_SECRET_VALUE"}',
                    request=request,
                )
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=_metadata(dataset_id),
                request=request,
            )
        if request.url.path.startswith("/resource/"):
            select = request.url.params.get("$select")
            calls[(dataset_id, select)] += 1
            assert select != "count(*) AS count"
            payload = [] if dataset_id == "bbbb-bbbb" else _rows()
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=payload,
                request=request,
            )
        raise AssertionError("unexpected path")

    manifest = asyncio.run(_run(tmp_path, counts, handler))
    output_dir = tmp_path / "run"
    profiles = _read_jsonl_gzip(output_dir / "value-profiles.jsonl.gz")
    ledger = _read_jsonl_gzip(output_dir / "resource-ledger.jsonl.gz")
    errors = json.loads((output_dir / "errors.json").read_text(encoding="utf-8"))

    assert manifest["coverage"] == {
        "expected": 3,
        "complete": 2,
        "final_failures": 1,
        "remaining": 0,
        "complete_ids": ["aaaa-aaaa", "bbbb-bbbb"],
        "failed_ids": ["cccc-cccc"],
        "remaining_ids": [],
    }
    assert manifest["validation"] == "PARTIAL"
    assert manifest["raw_rows_retained"] is False
    assert manifest["semantic_auto_promoted"] is False
    assert manifest["resource_ledger_filename"] == "resource-ledger.jsonl.gz"
    assert manifest["artifacts"]["value-profiles.jsonl.gz"]["records"] == 2
    assert manifest["artifacts"]["resource-ledger.jsonl.gz"]["records"] == 3
    assert manifest["artifacts"]["errors.json"]["records"] == 1
    assert len(profiles) == 2
    assert len(ledger) == 3
    assert {item["source_identity"] for item in ledger} == {
        "www.datos.gov.co:aaaa-aaaa",
        "www.datos.gov.co:bbbb-bbbb",
        "www.datos.gov.co:cccc-cccc",
    }
    assert all(
        item["field_keys"] == [":id", "name"]
        for item in ledger
        if item["source_identity"] != "www.datos.gov.co:cccc-cccc"
    )
    assert all(
        item["fields"][0]["field_key_utf8sha256"] == hashlib.sha256(b":id").hexdigest()
        for item in ledger
        if item["source_identity"] != "www.datos.gov.co:cccc-cccc"
    )
    assert {profile["count_observation"]["source"] for profile in profiles} == {
        "historical_presence_receipt"
    }
    assert all(
        "HISTORICAL_OFFSETS_NOT_EXACT_CURRENT_TAIL" in profile["warnings"] for profile in profiles
    )
    assert (
        next(item for item in profiles if item["dataset_id"] == "bbbb-bbbb")["sample_windows"][0][
            "sample_count"
        ]
        == 0
    )
    assert errors["final_failures"][0]["safe_code"] == "HTTP_ERROR_BODY"
    failed_ledger = next(
        item for item in ledger if item["source_identity"] == "www.datos.gov.co:cccc-cccc"
    )
    assert failed_ledger["access_status"] != "verified_data"
    assert failed_ledger["structure_status"] != "fully_bound"
    assert b"ROW_SECRET_VALUE" not in _all_output_bytes(output_dir)
    assert not list((output_dir / ".scratch").glob("*.part"))
    assert all(
        attempt["scratch_removed"]
        for state in json.loads((output_dir / "checkpoint.json").read_text())["datasets"].values()
        for attempt in state.get("attempts", [])
    )
    assert all(calls[("aaaa-aaaa", "count(*) AS count")] == 0 for _ in [0])


def test_429_retry_after_is_managed_and_bounded(tmp_path):
    dataset_id = "aaaa-aaaa"
    metadata_calls = 0
    retry_calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal metadata_calls
        if request.url.path.startswith("/api/views/"):
            metadata_calls += 1
            if metadata_calls == 1:
                retry_calls.append(request.url.path)
                return httpx.Response(
                    429,
                    headers={"content-type": "application/json", "retry-after": "0"},
                    content=b'{"error":"ROW_SECRET_VALUE"}',
                    request=request,
                )
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=_metadata(dataset_id),
                request=request,
            )
        if request.url.path.startswith("/resource/"):
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=_rows(),
                request=request,
            )
        raise AssertionError("unexpected path")

    manifest = asyncio.run(_run(tmp_path, {dataset_id: 2}, handler))
    receipts = _read_jsonl_gzip(tmp_path / "run" / "retry-receipts.jsonl.gz")
    assert manifest["validation"] == "PASS"
    assert metadata_calls == 3  # first metadata request, managed retry, metadata after
    assert retry_calls == ["/api/views/aaaa-aaaa"]
    assert len(receipts) >= 1
    assert all(item["delay_seconds"] == 0.0 for item in receipts)
    assert all(item["safe_code"] == "MANAGED_RETRY_WAIT" for item in receipts)
    assert all(item["request_sha256"] for item in receipts)


def test_120_second_deferral_is_retained_and_predeadline_resume_does_not_refetch(tmp_path):
    dataset_id = "aaaa-aaaa"
    fixed_now = datetime(2026, 9, 5, tzinfo=UTC)
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            429,
            headers={"content-type": "application/json", "retry-after": "120"},
            content=b'{"error":"ROW_SECRET_VALUE"}',
            request=request,
        )

    manifest = asyncio.run(
        _run(
            tmp_path,
            {dataset_id: 1},
            handler,
            now_utc=lambda: fixed_now,
            wall_now=fixed_now,
        )
    )
    output_dir = tmp_path / "run"
    errors = json.loads((output_dir / "errors.json").read_text(encoding="utf-8"))
    error = errors["final_failures"][0]
    expected_deadline = (fixed_now + timedelta(seconds=120)).isoformat()

    assert manifest["validation"] == "PARTIAL"
    assert calls == 1
    assert error["safe_code"] == "HTTP_RETRY_DEFERRED"
    assert error["details"] == {
        "attempt": 1,
        "retry_after_seconds": 120.0,
        "status_code": 429,
    }
    assert error["retry_after"] == 120.0
    assert error["deferred_until"] == expected_deadline
    checkpoint = json.loads((output_dir / "checkpoint.json").read_text(encoding="utf-8"))
    state = checkpoint["datasets"][dataset_id]
    assert state["error"]["deferred_until"] == expected_deadline
    assert state["attempts"][0]["details"] == error["details"]
    assert state["attempts"][0]["deferred_until"] == expected_deadline

    async def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"predeadline refetch: {request.url}")

    resumed = asyncio.run(
        _run(
            tmp_path,
            {dataset_id: 1},
            fail_if_called,
            retry_failures=True,
            now_utc=lambda: fixed_now,
            wall_now=fixed_now,
        )
    )
    resumed_checkpoint = json.loads((output_dir / "checkpoint.json").read_text(encoding="utf-8"))
    assert resumed["validation"] == "PARTIAL"
    assert calls == 1
    assert len(resumed_checkpoint["datasets"][dataset_id]["attempts"]) == 1


def test_http_date_deferral_preserves_normalized_safe_details(tmp_path):
    dataset_id = "aaaa-aaaa"
    fixed_now = datetime(2026, 9, 5, tzinfo=UTC)
    retry_at = fixed_now + timedelta(seconds=120)

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={
                "content-type": "application/json",
                "retry-after": format_datetime(retry_at, usegmt=True),
            },
            content=b'{"error":"ROW_SECRET_VALUE"}',
            request=request,
        )

    asyncio.run(
        _run(
            tmp_path,
            {dataset_id: 1},
            handler,
            now_utc=lambda: fixed_now,
            wall_now=fixed_now,
        )
    )
    errors = json.loads((tmp_path / "run" / "errors.json").read_text(encoding="utf-8"))
    error = errors["final_failures"][0]
    assert error["safe_code"] == "HTTP_RETRY_DEFERRED"
    assert error["details"] == {
        "attempt": 1,
        "retry_after_seconds": 120.0,
        "status_code": 429,
    }
    assert error["retry_after"] == 120.0
    assert error["deferred_until"] == retry_at.isoformat()


def test_metadata_revision_change_refreshes_count_and_samples(tmp_path):
    dataset_id = "aaaa-aaaa"
    metadata_calls = 0
    count_calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal metadata_calls, count_calls
        if request.url.path.startswith("/api/views/"):
            metadata_calls += 1
            revision = "rev-1" if metadata_calls == 1 else "rev-2"
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=_metadata(dataset_id, revision),
                request=request,
            )
        if request.url.path.startswith("/resource/"):
            if request.url.params.get("$select") == "count(*) AS count":
                count_calls += 1
                return httpx.Response(
                    200,
                    headers={"content-type": "application/json"},
                    json=[{"count": "7"}],
                    request=request,
                )
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=_rows(),
                request=request,
            )
        raise AssertionError("unexpected path")

    manifest = asyncio.run(_run(tmp_path, {dataset_id: 5}, handler))
    profiles = _read_jsonl_gzip(tmp_path / "run" / "value-profiles.jsonl.gz")
    profile = profiles[0]
    assert manifest["validation"] == "PASS"
    assert metadata_calls == 2
    assert count_calls == 1
    assert profile["count_observation"] == {
        "row_count": 7,
        "source": "fresh_count_after_revision_change",
        "body_sha256": profile["count_observation"]["body_sha256"],
    }
    assert profile["metadata_revision_stable"] is False
    assert "SNAPSHOT_NOT_ATOMIC" in profile["warnings"]
    assert len(profile["sample_windows"]) == 3
    assert profile["sample_windows"][0]["offset"] == 0


def test_resume_complete_dataset_without_refetch(tmp_path):
    dataset_id = "aaaa-aaaa"
    first_calls = 0

    async def first_handler(request: httpx.Request) -> httpx.Response:
        nonlocal first_calls
        first_calls += 1
        if request.url.path.startswith("/api/views/"):
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=_metadata(dataset_id),
                request=request,
            )
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json=_rows(),
            request=request,
        )

    manifest = asyncio.run(_run(tmp_path, {dataset_id: 2}, first_handler))
    assert manifest["validation"] == "PASS"
    assert first_calls == 3

    async def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected refetch: {request.url}")

    receipt = tmp_path / "historical.json"
    recorder = RetryWaitRecorder()
    managed, raw_client = asyncio.run(_managed_client(tmp_path / "run", fail_if_called, recorder))
    try:
        runner = SourceFoundationLiveRunner(
            client=managed,
            output_dir=tmp_path / "run",
            historical_receipt=receipt,
            dataset_ids=(dataset_id,),
            retry_recorder=recorder,
        )
        resumed = asyncio.run(runner.run_async())
    finally:
        asyncio.run(managed.close())
        asyncio.run(raw_client.aclose())
    assert resumed["validation"] == "PASS"
    assert resumed["coverage"]["complete"] == 1
    assert resumed["bounds"]["response_bytes"] == MAX_RESPONSE_BYTES
