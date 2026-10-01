from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from releases.native_stack_r1 import source_foundation_geospatial_values as values
from releases.native_stack_r1.source_foundation_verify import verify_component

from cpdi_contracts import RateLimited, ResourceLimitExceeded, RetryableOperationFailure, RunContext

ROOT = Path(__file__).resolve().parents[2]
ASSIGNMENT = (
    ROOT
    / "releases"
    / "native_stack_r1"
    / "data"
    / "source-foundation"
    / "geospatial-values"
    / "assignment.json"
)
LIVE_OUTPUT = (
    ROOT / "releases" / "native_stack_r1" / "data" / "source-foundation" / "geospatial-values"
)


class _FixedClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def now_utc(self) -> datetime:
        return self.value


class _FakeClient:
    def __init__(
        self,
        spool_dir: Path,
        clock: _FixedClock,
        *,
        large_query_url: str | None = None,
        bad_metadata_url: str | None = None,
        retry_after: bool = False,
    ) -> None:
        self.spool_dir = spool_dir
        self.clock = clock
        self.large_query_url = large_query_url
        self.bad_metadata_url = bad_metadata_url
        self.retry_after = retry_after
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.fetch_count = 0

    async def fetch(self, request: object, _context: RunContext) -> object:
        url = str(request.url)
        query = dict(request.query)
        self.calls.append((url, query))
        self.fetch_count += 1
        if self.retry_after and self.fetch_count == 1:
            raise RateLimited(
                "bounded test retry-after",
                code="HTTP_RETRY_DEFERRED",
                details={
                    "attempt": 2,
                    "status_code": 429,
                    "retry_after_seconds": 120.0,
                },
            )
        if url.endswith("/query"):
            if (
                self.large_query_url == url.removesuffix("/query")
                and query.get("returnGeometry") == "true"
            ):
                raise ResourceLimitExceeded(
                    "bounded test response too large",
                    code="RESPONSE_TOO_LARGE",
                )
            payload = {
                "features": [
                    {
                        "attributes": {"OBJECTID": 1, "LABEL": "secret-value"},
                    }
                ]
            }
            if query.get("returnGeometry") == "true":
                payload["features"][0]["geometry"] = {
                    "x": 1.0,
                    "y": 2.0,
                    "spatialReference": {"wkid": 4326},
                }
                payload["spatialReference"] = {"wkid": 4326}
        else:
            layer_id = url.rstrip("/").rsplit("/", 1)[-1]
            payload = {
                "id": int(layer_id) if layer_id.isdigit() else 1,
                "name": "bounded test layer",
                "type": "Feature Layer",
                "capabilities": "Query",
                "geometryType": "esriGeometryPoint",
                "objectIdField": "OBJECTID",
                "fields": [
                    {"name": "OBJECTID", "type": "esriFieldTypeOID", "nullable": False},
                    {"name": "LABEL", "type": "esriFieldTypeString", "nullable": True},
                ],
            }
            if url == self.bad_metadata_url:
                payload.pop("fields")
        body = json.dumps(payload, separators=(",", ":")).encode()
        path = self.spool_dir / f"fake-{self.fetch_count}.part"
        path.write_bytes(body)
        return SimpleNamespace(
            observation=SimpleNamespace(
                status_code=200,
                retrieved_at=self.clock.now_utc(),
                final_url=request.url,
                selected_headers={"content-type": "application/json"},
            ),
            local_spool_path=path,
            sha256=SimpleNamespace(hex_digest=hashlib.sha256(body).hexdigest()),
            size_bytes=len(body),
            detected_content_type="application/json",
            classification="expected_data",
            warning_codes=[],
        )

    async def close(self) -> None:
        return None


def _fake_factory(clock: _FixedClock, clients: list[_FakeClient], **options: object):
    def factory(_registry: object, spool_dir: Path, *, clock: _FixedClock) -> _FakeClient:
        client = _FakeClient(spool_dir, clock, **options)
        clients.append(client)
        return client

    return factory


def _run_fake(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    clock: _FixedClock,
    **options: object,
) -> tuple[dict, list[_FakeClient], Path]:
    clients: list[_FakeClient] = []
    monkeypatch.setattr(values, "ManagedHttpClient", _fake_factory(clock, clients, **options))
    output = tmp_path / "geo-worker-output"
    manifest = values.run_live(ASSIGNMENT, output, clock=clock)
    return manifest, clients, output


@pytest.mark.retained_data("source-foundation")
def test_frozen_assignment_has_exact_sixteen_allowlisted_layers() -> None:
    assignment = values.load_assignment(ASSIGNMENT)
    assert assignment["assignment_status"] == "frozen_before_fetch"
    assert len(assignment["layers"]) == values.EXPECTED_LAYER_COUNT
    assert [row["source_id"] for row in assignment["layers"]] == sorted(
        row["source_id"] for row in assignment["layers"]
    )
    assert all(
        row["layer_url"].startswith("https://geoportal.dane.gov.co/")
        and row["server_type"].casefold() in {"mapserver", "featureserver"}
        for row in assignment["layers"]
    )


@pytest.mark.retained_data("source-foundation")
def test_bounded_success_resumes_without_refetching_completed_layers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clock = _FixedClock(datetime(2026, 9, 7, tzinfo=UTC))
    manifest, clients, output = _run_fake(monkeypatch, tmp_path, clock=clock)

    assert manifest["status"] == "complete"
    assert manifest["counts"]["attempted_layers"] == 16
    assert manifest["counts"]["completed_layers"] == 16
    assert clients[0].fetch_count == 32
    assert (output / "assignment.json").is_file()
    assert values.independent_validate(output)["status"] == "pass"

    second_clients: list[_FakeClient] = []
    monkeypatch.setattr(values, "ManagedHttpClient", _fake_factory(clock, second_clients))
    resumed = values.run_live(ASSIGNMENT, output, clock=clock)

    assert resumed["status"] == "complete"
    assert second_clients[0].fetch_count == 0
    assert values.independent_validate(output)["status"] == "pass"


@pytest.mark.retained_data("source-foundation")
def test_response_bound_uses_no_geometry_fallback_and_keeps_validation_explicit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assignment = values.load_assignment(ASSIGNMENT)
    target_url = assignment["layers"][0]["layer_url"]
    clock = _FixedClock(datetime(2026, 9, 7, tzinfo=UTC))
    manifest, clients, output = _run_fake(
        monkeypatch,
        tmp_path,
        clock=clock,
        large_query_url=target_url,
    )

    assert manifest["status"] == "complete"
    assert clients[0].fetch_count == 33
    target_calls = [call for call in clients[0].calls if call[0] == f"{target_url}/query"]
    assert [query["returnGeometry"] for _url, query in target_calls] == ["true", "false"]
    assert all(query["resultRecordCount"] == "3" for _url, query in target_calls)
    profiles = values._read_jsonl_gz(output / values.FIELD_PROFILES_FILENAME)
    target = next(row for row in profiles if row["layer_url"] == target_url)
    query = target["query"]
    assert query["geometry_requested"] is False
    assert query["geometry_observation_status"] == "not_requested_due_to_response_bound"
    assert query["geometry_validation_status"] == "unvalidated_missing_geometry_or_crs"
    assert query["geometry_consistent_with_metadata"] is None
    assert query["crs_consistent_with_metadata"] is None
    assert query["field_profiles"][1]["present_feature_count"] == 1
    assert "secret-value" not in (output / values.FIELD_PROFILES_FILENAME).read_bytes().decode(
        "utf-8", errors="ignore"
    )
    assert values.independent_validate(output)["status"] == "pass"


@pytest.mark.retained_data("source-foundation")
def test_retry_after_stops_queue_and_records_exact_unattempted_deadline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clock = _FixedClock(datetime(2026, 9, 7, tzinfo=UTC))
    manifest, clients, output = _run_fake(
        monkeypatch,
        tmp_path,
        clock=clock,
        retry_after=True,
    )

    deadline = (clock.value + timedelta(seconds=120)).isoformat()
    assert clients[0].fetch_count == 1
    assert manifest["status"] == "partial"
    assert manifest["counts"]["attempted_layers"] == 1
    assert manifest["counts"]["error_layers"] == 1
    assert manifest["counts"]["deferred_unattempted_layers"] == 15
    checkpoint = json.loads((output / values.CHECKPOINT_FILENAME).read_text())
    assert checkpoint["host_deferred_until"] == deadline
    receipts = values._read_jsonl_gz(output / values.RECEIPTS_FILENAME)
    assert sum(row["status"] == "unattempted_deferred" for row in receipts) == 15
    assert all(
        row["deferred_until"] == deadline
        for row in receipts
        if row["status"] == "unattempted_deferred"
    )
    errors = values._read_jsonl_gz(output / values.ERRORS_FILENAME)
    assert errors[0]["deferred_until"] == deadline
    assert values.independent_validate(output)["status"] == "pass"


@pytest.mark.retained_data("source-foundation")
def test_metadata_profile_failure_has_metadata_stage_and_preserves_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assignment = values.load_assignment(ASSIGNMENT)
    bad_url = assignment["layers"][0]["layer_url"]
    clock = _FixedClock(datetime(2026, 9, 7, tzinfo=UTC))
    manifest, clients, output = _run_fake(
        monkeypatch,
        tmp_path,
        clock=clock,
        bad_metadata_url=bad_url,
    )

    assert manifest["status"] == "partial"
    assert clients[0].fetch_count == 31
    errors = values._read_jsonl_gz(output / values.ERRORS_FILENAME)
    error = next(row for row in errors if row["layer_url"] == bad_url)
    assert error["stage"] == "metadata_profile"
    assert error["metadata_evidence"] is not None
    assert error["query_evidence"] is None
    assert values.independent_validate(output)["status"] == "pass"


@pytest.mark.retained_data("source-foundation")
def test_metadata_identity_and_container_classification_require_explicit_evidence() -> None:
    assignment = values.load_assignment(ASSIGNMENT)
    layer_url = assignment["layers"][0]["layer_url"]
    layer_payload = {
        "name": "layer without source id",
        "type": "Feature Layer",
        "capabilities": "Query",
        "geometryType": "esriGeometryPoint",
        "fields": [{"name": "OBJECTID", "type": "esriFieldTypeOID"}],
    }
    layer_metadata = values._metadata_profile(layer_payload, layer_url)
    assert layer_metadata["container_status"] == "layer"
    assert layer_metadata["metadata_id_matches_layer_url"] is False
    assert values._metadata_gate_error(layer_metadata).to_error_detail().code == (
        "ARCGIS_LAYER_ID_MISMATCH"
    )

    container_payload = {
        "id": values._url_layer_id(layer_url),
        "type": "Map Service",
        "layers": [{"id": 7}, {"id": 8}],
        "capabilities": "Map",
    }
    container_metadata = values._metadata_profile(container_payload, layer_url)
    assert container_metadata["container_status"] == "container"
    assert container_metadata["layers_metadata_status"] == "present"
    assert container_metadata["layers_metadata_count"] == 2
    assert container_metadata["child_locators"] == [
        f"{layer_url.rsplit('/', 1)[0]}/7",
        f"{layer_url.rsplit('/', 1)[0]}/8",
    ]
    container_error = values._metadata_gate_error(container_metadata)
    assert container_error.to_error_detail().code == "ARCGIS_QUERY_CAPABILITY_MISSING"


def test_structured_arcgis_error_preserves_numeric_code_and_safe_message() -> None:
    with pytest.raises(values._ArcGisError) as caught:
        values._json_object(b'{"error":{"code":400,"message":"Pagination is unsupported"}}')

    code, message, retryable, details = values._safe_error(caught.value)
    assert code == "ARCGIS_QUERY_ERROR"
    assert message == "Pagination is unsupported"
    assert retryable is False
    assert details == {
        "arcgis_error_code": 400,
        "arcgis_error_message": "Pagination is unsupported",
    }


@pytest.mark.retained_data("source-foundation")
def test_total_fetch_deadline_cancels_dribbling_client(monkeypatch: pytest.MonkeyPatch) -> None:
    class _SlowClient:
        async def fetch(self, _request: object, _context: RunContext) -> object:
            await asyncio.sleep(0.05)
            raise AssertionError("deadline did not cancel the fetch")

    assignment = values.load_assignment(ASSIGNMENT)
    request = values._request(
        assignment["layers"][0], role="metadata", url=assignment["layers"][0]["layer_url"], query=[]
    )
    context = RunContext(
        trace_id="test",
        pipeline_run_id="test",
        package_id="P25",
        idempotency_key="test-deadline",
        requested_by="test",
    )
    monkeypatch.setattr(values, "TOTAL_FETCH_DEADLINE_SECONDS", 0.001)
    with pytest.raises(RetryableOperationFailure) as caught:
        asyncio.run(values._read_fetch(_SlowClient(), request, context))
    assert caught.value.to_error_detail().code == "FETCH_TOTAL_DEADLINE"


@pytest.mark.retained_data("source-foundation")
def test_independent_validation_cli_reads_existing_live_receipts_only() -> None:
    assert values.main(["--validate-only", "--output", str(LIVE_OUTPUT)]) == 0
    verified = verify_component(LIVE_OUTPUT)
    assert verified["status"] == "pass"
