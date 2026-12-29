import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from ops.runtime.decision_reads import STALE_LIMIT, TTL, DecisionReads

from cpdi_contracts import ContractViolation, DependencyUnavailable, HashRef, HttpObservation
from cpdi_ingest import FetchedResponse


def _pinned_dane_profile(department: str, backbone: Path):
    from cpdi_contracts import GeographyProfile
    from cpdi_geography import DaneMarketProfileProvider, DivipolaReferenceLoader

    reference = DivipolaReferenceLoader().load_json(
        backbone.parent / "geography/divipola-observed-2024-12-30.json"
    )
    geography = next(
        item for item in reference.units if item.level == "department" and item.code == department
    )
    provider = DaneMarketProfileProvider(backbone)
    return GeographyProfile(
        geography=geography,
        as_of=None,
        metrics=list(provider(geography, None)),
        source_revision_ids=list(provider.source_revision_ids),
        boundary_version=None,
        caveats=["Pinned release backbone; not a fresh download of every DANE source."],
    )


def test_actual_pinned_context_and_normalized_rows_pass_serving_contract(tmp_path):
    from cpdi_api import DecisionResult
    from cpdi_metrics import align_decision_context

    root = Path(__file__).resolve().parents[2]
    backbone = root / "releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz"
    profile = _pinned_dane_profile("05", backbone)
    context = align_decision_context(profile.model_dump(mode="json"), "05", 2024)
    service = DecisionReads(tmp_path, fetcher=Fetcher())
    result = asyncio.run(service.read("crop-supply", "05", 2024))
    validated = DecisionResult.model_validate({**result, "territory_context": context})
    assert validated.territory_context.status == "aligned_context"
    assert validated.territory_context.missing_periods == {
        "profile-dane-department-gdp-v2": [],
        "profile-dane-department-population-v2": [],
        "profile-dane-department-poverty-v1": [],
    }
    assert len(validated.territory_context.metrics) == 3
    assert all(
        metric.result_hash != metric.source_result_hash
        for metric in validated.territory_context.metrics
    )
    assert not list(service.scratch.iterdir())


class Fetcher:
    def __init__(self):
        self.calls = 0
        self.error = None
        self.invalid = False

    async def __call__(self, request, context, work):
        self.calls += 1
        path = work / f"fetch-{self.calls}.part"
        path.write_bytes(b"temporary")
        if self.error:
            raise self.error
        data = [
            {
                "crop_code": "1",
                "crop": "Synthetic",
                "physical_state": "Fresh",
                "cycle": "Permanent",
                "records": "2",
                "production_tonnes": "30",
                "harvested_hectares": "10",
                "production_count": "2",
                "area_count": "2",
            }
        ]
        if self.invalid:
            data[0]["private_field"] = "must not retain"
        payload = json.dumps(data).encode()
        path.write_bytes(payload)
        return FetchedResponse(
            request=request,
            observation=HttpObservation(
                request_url=request.url,
                final_url=request.url,
                content_signature=None,
                status_code=200,
                retrieved_at=datetime.now(UTC),
                duration_ms=1,
                selected_headers={},
                redirect_chain=[],
            ),
            local_spool_path=path,
            sha256=HashRef(hex_digest=hashlib.sha256(payload).hexdigest()),
            size_bytes=len(payload),
            detected_content_type="application/json",
            classification="expected_data",
            warning_codes=[],
        )


def test_actual_store_cache_restart_and_cleanup(tmp_path):
    fetch = Fetcher()
    service = DecisionReads(tmp_path, fetcher=fetch)
    orphan = service.scratch / "run-interrupted-test"
    orphan.mkdir()
    (orphan / "fetch.part").write_text("synthetic interrupted scratch")
    first = asyncio.run(service.read("crop-supply", "05", 2024))
    assert fetch.calls == 2 and first["cache_status"] == "fetched"
    assert first["scratch_removed"] and list(service.scratch.iterdir()) == []
    assert "body_ref" not in first["evidence"][0]
    assert first["comparisons"][0]["change_percent"] == 0
    restarted = DecisionReads(tmp_path, fetcher=fetch)
    second = asyncio.run(restarted.read("crop-supply", "05", 2024))
    assert fetch.calls == 2 and second["cache_status"] == "reused"
    assert first["run_id"] == second["run_id"]
    assert list((tmp_path / "objects").rglob("*.json"))


def test_stale_transport_fallback_but_never_invalid_data(tmp_path):
    now = [1_780_000_000.0]
    fetch = Fetcher()
    service = DecisionReads(tmp_path, fetcher=fetch, now=lambda: now[0])
    asyncio.run(service.read("crop-supply", "05", 2024))
    now[0] += TTL + 1
    fetch.error = DependencyUnavailable("Synthetic upstream failure", code="HTTP_503")
    result = asyncio.run(service.read("crop-supply", "05", 2024))
    assert result["cache_status"] == "stale" and result["upstream_error"] == "HTTP_503"
    assert list(service.scratch.iterdir()) == []
    now[0] += 61
    fetch.error = None
    fetch.invalid = True
    with pytest.raises(ContractViolation, match="fuente"):
        asyncio.run(service.read("crop-supply", "05", 2024))
    assert list(service.scratch.iterdir()) == []
    assert not any(
        b"must not retain" in p.read_bytes()
        for p in (tmp_path / "objects").rglob("*")
        if p.is_file()
    )


@pytest.mark.parametrize("error", [TimeoutError(), asyncio.CancelledError()])
def test_cleanup_on_timeout_and_cancellation(tmp_path, error):
    fetch = Fetcher()
    fetch.error = error
    service = DecisionReads(tmp_path, fetcher=fetch)
    with pytest.raises((DependencyUnavailable, asyncio.CancelledError)):
        asyncio.run(service.read("crop-supply", "05", 2024))
    assert list(service.scratch.iterdir()) == []


def test_stale_limit_and_immutable_evidence_integrity(tmp_path):
    now = [1_780_000_000.0]
    fetch = Fetcher()
    service = DecisionReads(tmp_path, fetcher=fetch, now=lambda: now[0])
    asyncio.run(service.read("crop-supply", "05", 2024))
    now[0] += STALE_LIMIT + 1
    fetch.error = DependencyUnavailable("Synthetic", code="HTTP_503")
    with pytest.raises(DependencyUnavailable):
        asyncio.run(service.read("crop-supply", "05", 2024))
    result_file = next((tmp_path / "objects" / "decisions" / "results").glob("*.json"))
    result_file.write_bytes(b"tampered")
    with pytest.raises(ContractViolation):
        asyncio.run(service.read("crop-supply", "05", 2024))


def test_cross_process_lock_and_cooldown(tmp_path):
    import fcntl

    fetch = Fetcher()
    service = DecisionReads(tmp_path, fetcher=fetch)
    with (tmp_path / "fill.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ContractViolation) as failure:
            asyncio.run(service.read("crop-supply", "05", 2024))
        assert failure.value.to_error_detail().code == "DECISION_FILL_BUSY"
    assert fetch.calls == 0
    fetch.error = TimeoutError()
    with pytest.raises(DependencyUnavailable):
        asyncio.run(service.read("crop-supply", "05", 2024))
    with pytest.raises(ContractViolation) as failure:
        asyncio.run(service.read("crop-supply", "05", 2024))
    assert failure.value.to_error_detail().code == "DECISION_QUERY_BUDGET"
