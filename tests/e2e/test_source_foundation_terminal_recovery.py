from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from releases.native_stack_r1.source_foundation_terminal_recovery import (
    MAX_ALTERNATIVES,
    SIEP_TARGET_DATASETS,
    build_assignment,
    run_live,
    siep_terminal_policy,
    socrata_terminal_policy,
    verify_evidence,
)
from releases.native_stack_r1.source_foundation_verify import verify_component

ROOT = Path(__file__).parents[2]


def test_error_receipt_retains_safe_transport_category_not_untrusted_details():
    from releases.native_stack_r1.source_foundation_terminal_recovery import _safe_error

    from cpdi_contracts import RetryableOperationFailure

    error = RetryableOperationFailure(
        "safe",
        code="FETCH_RETRIES_EXHAUSTED",
        details={
            "transport_category": "read_timeout",
            "attempt": 2,
            "duration_ms": 40000,
            "url": "https://private.invalid/?token=secret",
            "body": "private",
            "retry_after_seconds": float("inf"),
            "limit": -1,
            "status_code": True,
        },
    )
    assert _safe_error(error) == (
        "FETCH_RETRIES_EXHAUSTED",
        {
            "transport_category": "read_timeout",
            "attempt": 2,
            "duration_ms": 40000,
        },
    )
    for category in ["url-with-secret", {"private": "body"}, None]:
        invalid = RetryableOperationFailure("safe", details={"transport_category": category})
        assert "transport_category" not in _safe_error(invalid)[1]
    oversized = RetryableOperationFailure("safe", details={"limit": 10**1000})
    assert _safe_error(oversized)[1] == {}


@pytest.mark.retained_data("source-foundation")
def test_assignment_derives_only_the_remaining_exact_targets() -> None:
    assignment = build_assignment(ROOT)

    assert assignment["target_set"]["socrata_total"] == [
        "8kpz-m6cc",
        "emau-zp5d",
        "endg-udcv",
        "gw2d-7n7y",
    ]
    assert assignment["target_set"]["socrata_field"] == {
        "dataset_id": "gw2d-7n7y",
        "source_field_key": "fch_publ_tarifa_apl",
    }
    assert {item["source_dataset_id"] for item in assignment["siep_targets"]} == set(
        SIEP_TARGET_DATASETS
    )
    assert assignment["bounds"] == {
        "workers": 1,
        "max_alternatives_per_target": 3,
        "max_attempts": 2,
        "max_response_bytes": 2 * 1024 * 1024,
        "requests_per_second_each_host": 1.0,
        "max_concurrency_each_host": 1,
        "deadline_scope": "per_alternative",
        "alternative_deadline_seconds": 90,
        "stage_deadline_seconds": 90,
        "good_datasets_redownloaded": False,
    }
    assert assignment["siep_official_metadata"]["codelist_cache"]["verified_codelist_count"] == 14
    assert assignment["siep_official_metadata"]["codelist_cache"]["verified_code_count"] == 4104


def test_terminal_policies_are_p07_bounded() -> None:
    for policy in (socrata_terminal_policy(), siep_terminal_policy()):
        assert policy.max_concurrency == 1
        assert policy.requests_per_second == 1.0
        assert policy.burst == 1
        assert policy.max_attempts == 2
        assert policy.max_response_bytes == 2 * 1024 * 1024
        assert policy.allowed_methods == {"GET"}


def _series_fixture(key="05.A.M_DEUE_UE_EA", period="2024"):
    values = "".join(
        f'<Value id="{field}" value="{value}"/>'
        for field, value in zip(["LOCAL_GEOGR", "FREQ", "MEASURE"], key.split("."), strict=True)
    )
    return (
        f'<GenericData xmlns="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message">'
        f'<DataSet xmlns="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/data/generic">'
        f'<Series><SeriesKey>{values}</SeriesKey><Obs><ObsDimension value="{period}"/>'
        '<ObsValue value="100"/></Obs></Series></DataSet></GenericData>'
    ).encode()


@pytest.mark.retained_data("source-foundation")
def test_siep_refinement_stays_in_exact_flow_and_uses_dictionary_codes():
    from releases.native_stack_r1.source_foundation_terminal_recovery import (
        _siep_refined_spec,
        _siep_verify_requested_slice,
    )

    target = next(
        t
        for t in build_assignment(ROOT)["siep_targets"]
        if t["source_dataset_id"].endswith("EA_GEO:1.0")
    )
    codes = {"LOCAL_GEOGR": "05", "FREQ": "A", "MEASURE": "M_DEUE_UE_EA"}
    dictionaries = {
        field["source_codelist_ref"]: {"code_ids": {codes[field["source_field_id"]]}}
        for field in target["field_candidates"]
        if field["source_field_id"] in codes
    }
    body = _series_fixture()
    spec = _siep_refined_spec(body, target, dictionaries)
    assert spec["url"].endswith("/DANE,M_DEUE_EA_GEO,1.0/05.A.M_DEUE_UE_EA")
    assert _siep_verify_requested_slice(body, target, spec["expected_key"]) is True
    assert _siep_verify_requested_slice(body, target, target["sdmx_key"]) is False
    assert (
        _siep_verify_requested_slice(_series_fixture(period="2019"), target, spec["expected_key"])
        is False
    )
    assert _siep_refined_spec(_series_fixture(key="05.A.WRONG"), target, dictionaries) is None
    assert _siep_refined_spec(body, target, {}) is None


class _FakeClient:
    def __init__(self, tmp_path: Path, *, cancel_on_call: int | None = None) -> None:
        self.tmp_path = tmp_path
        self.cancel_on_call = cancel_on_call
        self.calls: list[tuple[str, tuple[tuple[str, str], ...]]] = []
        self.ordinal = 0

    async def fetch(self, request, _context):
        self.ordinal += 1
        if self.ordinal == self.cancel_on_call:
            raise asyncio.CancelledError
        query = tuple(request.query)
        self.calls.append((str(request.url), query))
        if "www.datos.gov.co" in str(request.url):
            if any("count(" in value for key, value in query if key in {"$select", "$query"}):
                body = b'[{"total":"7"}]'
            else:
                body = b'[{"fch_publ_tarifa_apl":"in-memory-only"}]'
            status = 200
            content_type = "application/json"
        else:
            body = b"<html>not found</html>"
            status = 404
            content_type = "text/html"
        spool = self.tmp_path / f"response-{self.ordinal}.part"
        spool.write_bytes(body)
        return SimpleNamespace(
            local_spool_path=spool,
            observation=SimpleNamespace(
                request_url=request.url,
                final_url=request.url,
                status_code=status,
                retrieved_at=datetime.now(UTC),
                duration_ms=1,
                selected_headers={"content-type": content_type},
            ),
            sha256=SimpleNamespace(hex_digest=hashlib.sha256(body).hexdigest()),
            size_bytes=len(body),
            detected_content_type=content_type,
            classification="expected_data" if status == 200 else "error_body",
            warning_codes=[],
        )


@pytest.mark.retained_data("source-foundation")
def test_live_evidence_is_append_only_aggregate_and_machine_verifiable(tmp_path: Path) -> None:
    output = tmp_path / "terminal-recovery"
    fake = _FakeClient(tmp_path)
    result = asyncio.run(
        run_live(
            ROOT,
            output,
            run_id="test-terminal-recovery-01",
            client=fake,
        )
    )

    assert result["verification"]["valid"] is True
    assert verify_component(output)["status"] == "pass"
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["version"]
    assert manifest["artifacts"]
    assert manifest["counts"]["completed_target_count"] == 7
    assert manifest["raw_rows_retained"] is False
    assert manifest["semantic_auto_promoted"] is False
    evidence = json.loads((output / "recovery-evidence.json").read_text())
    assert verify_evidence(evidence, root=ROOT)["valid"] is True
    run = evidence["runs"][-1]
    assert all(item["exact_recovered"] for item in run["socrata_total_counts"])
    assert run["socrata_field"]["exact_recovered"] is True
    assert all(not item["exact_flow_recovered"] for item in run["siep"])
    assert all(
        len(item["observations"]) <= MAX_ALTERNATIVES
        for item in [*run["socrata_total_counts"], run["socrata_field"], *run["siep"]]
    )
    assert not list((output).glob(".scratch-*/*"))
    encoded = json.dumps(evidence)
    assert "in-memory-only" not in encoded
    assert '"raw_values":' not in encoded
    assert '"sample_values":' not in encoded

    # Resume is append-only and does not download recovered count targets.
    resumed = _FakeClient(tmp_path)
    second = asyncio.run(run_live(ROOT, output, run_id="test-terminal-recovery-02", client=resumed))
    assert second["verification"]["valid"] is True
    assert all(
        item["fresh_request_this_run"] is False for item in second["run"]["socrata_total_counts"]
    )
    assert all(
        item["reused_from_run_id"] == "test-terminal-recovery-01"
        for item in second["run"]["socrata_total_counts"]
    )
    assert not any("count(" in v for _, query in resumed.calls for _, v in query)
    assert not any("www.datos.gov.co" in url for url, _ in resumed.calls)
    after = json.loads((output / "recovery-evidence.json").read_text())
    assert after["runs"][0] == run


@pytest.mark.retained_data("source-foundation")
def test_live_runner_passes_codelists_not_cache_envelope(tmp_path, monkeypatch):
    import releases.native_stack_r1.source_foundation_terminal_recovery as terminal

    original = terminal._run_siep_target
    checked = []

    async def check(client, context, target, dictionaries, **kwargs):
        assert len(dictionaries) == 14
        assert sum(len(v["code_ids"]) for v in dictionaries.values()) == 4104
        assert "DANE:CL_ODS_LOCAL_GEOGR(1.3)" in dictionaries
        checked.append(target["source_dataset_id"])
        return await original(client, context, target, dictionaries, **kwargs)

    monkeypatch.setattr(terminal, "_run_siep_target", check)
    result = asyncio.run(
        run_live(
            ROOT,
            tmp_path / "runner",
            run_id="dictionary-wiring-check",
            client=_FakeClient(tmp_path),
        )
    )
    assert result["verification"]["valid"] is True
    assert len(checked) == 2


@pytest.mark.retained_data("source-foundation")
def test_count_only_field_recovery_is_not_a_value_profile(tmp_path):
    import releases.native_stack_r1.source_foundation_terminal_recovery as terminal

    from cpdi_contracts import RunContext

    class CountOnly(_FakeClient):
        async def fetch(self, request, context):
            response = await super().fetch(request, context)
            body = (
                b'[{"non_null_count":"7"}]'
                if any("count(" in value for _, value in request.query)
                else b"[]"
            )
            response.local_spool_path.write_bytes(body)
            response.size_bytes = len(body)
            response.sha256.hex_digest = hashlib.sha256(body).hexdigest()
            return response

    context = RunContext(
        trace_id="count-only",
        pipeline_run_id="count-only",
        package_id="test",
        idempotency_key="count-only",
        requested_by="pytest",
    )
    target = build_assignment(ROOT)["socrata_field_target"]
    client = CountOnly(tmp_path)
    result = asyncio.run(terminal._run_socrata_field(client, context, target))
    # Show receipt diagnostics if transport/spool failure prevented the count
    # alternative; do not replace a missing count with a permissive default.
    assert result["exact_recovered"] is True, result["observations"]
    assert result["recovery_status"] == "exact_field_count_recovered", result["observations"]
    assert result["non_null_count"] == 7
    assert result["non_null_presence_proven"] is True
    assert result["non_null_values_observed"] is False
    assert len(client.calls) == 3
    assert [r["alternative_id"] for r in result["observations"]] == [
        "select_non_null_rows",
        "query_non_null_rows",
        "select_non_null_count",
    ]
    assert result["observations"][-1]["parsed"] == {
        "evidence_kind": "exact_field_non_null_count",
        "field_key": target["source_field_key"],
        "non_null_count": 7,
        "raw_values_retained": False,
    }
    assert not list(tmp_path.glob("response-*.part"))


@pytest.mark.retained_data("source-foundation")
def test_cancel_flushes_completed_and_unattempted_targets_separately(tmp_path: Path) -> None:
    output = tmp_path / "terminal-recovery"
    fake = _FakeClient(tmp_path, cancel_on_call=2)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            run_live(
                ROOT,
                output,
                run_id="test-terminal-recovery-cancel-01",
                client=fake,
            )
        )

    evidence = json.loads((output / "recovery-evidence.json").read_text())
    verification = verify_evidence(evidence, root=ROOT)
    assert verification["valid"] is True
    run = evidence["runs"][-1]
    assert run["stage_status"] == "cancelled"
    assert run["completed_target_keys"] == ["socrata-total:8kpz-m6cc"]
    assert len(run["unattempted_target_keys"]) == 6
    assert len(run["socrata_total_counts"]) == 1
    assert run["socrata_field"] is None
    assert verify_component(output)["status"] == "pass"


@pytest.mark.retained_data("source-foundation")
def test_verifier_rejects_false_counts_and_retained_raw_values() -> None:
    assignment = build_assignment(ROOT)
    observation = {
        "alternative_id": "test",
        "observed_at": "2026-09-07T00:00:00+00:00",
        "request_sha256": "a" * 64,
        "query": [],
        "response_hashes": {},
    }
    evidence = {
        "schema_version": assignment["schema_version"],
        "assignment": assignment,
        "runs": [
            {
                "socrata_total_counts": [
                    {
                        "dataset_id": "8kpz-m6cc",
                        "exact_recovered": False,
                        "recovered_count": 12,
                        "observations": [observation],
                    }
                ],
                "socrata_field": {
                    "dataset_id": "gw2d-7n7y",
                    "source_field_key": "fch_publ_tarifa_apl",
                    "exact_recovered": False,
                    "observations": [observation],
                },
                "siep": [],
                "raw_values": ["must-not-be-retained"],
            }
        ],
    }
    verification = verify_evidence(evidence, root=ROOT)
    assert verification["valid"] is False
    assert any("false_count_present" in error for error in verification["errors"])
    assert any("raw_values" in error for error in verification["errors"])
