"""No transport mocks; live refresh is explicit and opt-in."""

import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path

import pytest
from ops.runtime.company_directory import (
    RUES_METADATA_POLICY,
    RUES_REVIEWED_REVISION_ID,
    CompanyDirectory,
    RuesHttpBudget,
    _candidate_order,
    _private_json,
    rues_bind_metadata,
    rues_failure_record,
    rues_metadata_observation,
    rues_require_reviewed_revision,
    rues_worker_identity,
)

from cpdi_catalog_state.company_directory import CompanyDirectoryStore, RuesDirectoryStore
from cpdi_contracts import ContractViolation, DependencyUnavailable


def test_constructor_and_unloaded_discovery_never_fetch_or_write(tmp_path):
    root = tmp_path / "unloaded"
    service = CompanyDirectory(root)
    assert not root.exists()
    with pytest.raises(DependencyUnavailable):
        service.discover("DISTRACOM")
    assert not root.exists()


@pytest.mark.parametrize("healthy_first", [True, False])
def test_actual_source_identity_failure_is_visible_without_losing_healthy_source(healthy_first):
    root = os.environ.get("CPDI_COMPANY_DIRECTORY_TEST_ROOT")
    if not root:
        pytest.skip("Requires real retained 6cat; no fabricated source generation")
    service = CompanyDirectory(Path(root))
    path = service.store.path
    # Real read through the wrong source-scoped reader must fail validation.
    # No SQLite copy, mutation, network mock or fake RUES generation.
    healthy, wrong_source = CompanyDirectoryStore(path), RuesDirectoryStore(path)
    service.store, service.rues_store = (
        (healthy, wrong_source) if healthy_first else (wrong_source, healthy)
    )
    before = healthy.snapshot()
    result = service.discover("DISTRACOM")
    assert result["partial"] and result["candidates"]
    states = {s["source_id"]: s for s in result["coverage"]["per_source"]}
    assert states[healthy.source_id]["status"] == "loaded"
    assert states[wrong_source.source_id]["status"] == "unavailable"
    assert states[wrong_source.source_id]["reasons"] == ["DIRECTORY_SOURCE_IDENTITY"]
    assert result["coverage"]["candidate_count"] == before["candidate_count"]
    selected = service.lookup_candidate(result["candidates"][0]["candidate_id"])
    assert selected["candidate_id"] == result["candidates"][0]["candidate_id"]
    with pytest.raises(DependencyUnavailable) as error:
        service.lookup_candidate("company-candidate-" + "0" * 64)
    assert error.value.to_error_detail().code == "DIRECTORY_CANDIDATE_SOURCE_UNAVAILABLE"
    assert healthy.snapshot() == before


def test_all_sources_failed_is_not_a_successful_empty_result():
    root = os.environ.get("CPDI_COMPANY_DIRECTORY_TEST_ROOT")
    if not root:
        pytest.skip("Requires real retained source")
    service = CompanyDirectory(Path(root))
    service.store = RuesDirectoryStore(service.store.path)
    service.rues_store = RuesDirectoryStore(service.store.path)
    with pytest.raises(DependencyUnavailable) as error:
        service.discover("DISTRACOM")
    assert error.value.to_error_detail().code == "DIRECTORY_ALL_SOURCES_UNAVAILABLE"


def test_invalid_candidate_stays_input_error_before_source_failures(tmp_path):
    with pytest.raises(ContractViolation):
        CompanyDirectory(tmp_path).lookup_candidate("invalid")


def test_unit_federation_keeps_match_quality_before_alphabetical_order():
    # Rank DTOs only, not company rows or a fabricated complete directory.
    prefix = {"match_rank": [3, 1, 0, 0], "name": "aaa-unit", "candidate_id": "unit-a"}
    exact_tokens = {"match_rank": [2, 0, 0, 0], "name": "zzz-unit", "candidate_id": "unit-z"}
    exact_name = {"match_rank": [1, 0, 0, 0], "name": "zzz-unit", "candidate_id": "unit-y"}
    first = sorted([prefix, exact_tokens, exact_name], key=_candidate_order)
    assert first == [exact_name, exact_tokens, prefix]
    assert sorted(reversed(first), key=_candidate_order) == first


def test_unit_accented_tie_matches_normalized_source_top_k():
    # Same token-only example as P04, with source display accents preserved.
    ba = {"match_rank": [2, 0, 1, 3], "name": "alpha ba", "candidate_id": "unit-0"}
    aa = {"match_rank": [2, 0, 1, 3], "name": "alpha áa", "candidate_id": "unit-1"}
    assert sorted([ba, aa], key=_candidate_order)[:1] == [aa]
    assert aa["name"] == "alpha áa"


@pytest.mark.parametrize("healthy_first", [True, False])
def test_actual_permission_failure_keeps_healthy_source_visible(tmp_path, healthy_first):
    root = os.environ.get("CPDI_COMPANY_DIRECTORY_TEST_ROOT")
    if not root or os.geteuid() == 0:
        pytest.skip("Requires actual retained source and non-root POSIX permission enforcement")
    service = CompanyDirectory(Path(root))
    selected = service.store.discover(
        {"kind": "name", "value": "distracom", "public_query": "DISTRACOM"}
    )["candidates"][0]["candidate_id"]
    blocked = tmp_path / "permission-denied-unit"
    blocked.mkdir()
    service.rues_store.path = blocked / "rues.sqlite"
    if not healthy_first:
        service.store, service.rues_store = service.rues_store, service.store
    blocked.chmod(0)
    try:
        with pytest.raises(PermissionError):
            (blocked / "rues.sqlite").exists()
        result = service.discover("DISTRACOM")
        assert result["partial"] and result["candidates"]
        failed = [s for s in result["coverage"]["per_source"] if s["status"] == "unavailable"]
        assert len(failed) == 1 and failed[0]["reasons"] == ["DIRECTORY_SOURCE_IO_UNAVAILABLE"]
        assert service.lookup_candidate(selected)["candidate_id"] == selected
        with pytest.raises(DependencyUnavailable):
            service.lookup_candidate("company-candidate-" + "0" * 64)
    finally:
        blocked.chmod(0o700)


def test_actual_deadline_failure_does_not_become_an_empty_success():
    root = os.environ.get("CPDI_COMPANY_DIRECTORY_TEST_ROOT")
    if not root:
        pytest.skip("Requires actual retained directory")
    service = CompanyDirectory(Path(root))
    service.store = CompanyDirectoryStore(service.store.path, read_timeout_seconds=0.000001)
    with pytest.raises(DependencyUnavailable) as error:
        # A broad real prefix executes enough VM work to exercise the documented
        # 1000-instruction progress callback; a tiny exact hit may finish sooner.
        service.discover("CON")
    assert error.value.to_error_detail().code == "DIRECTORY_ALL_SOURCES_UNAVAILABLE"


def test_invalid_request_does_not_create_a_directory(tmp_path):
    service = CompanyDirectory(tmp_path / "unloaded")
    with pytest.raises(ContractViolation):
        service.discover("%")
    assert not service.root.exists()


def test_actual_retained_discover_contract():
    root = os.environ.get("CPDI_COMPANY_DIRECTORY_TEST_ROOT")
    if not root:
        pytest.skip("Requires real refreshed source directory")
    result = CompanyDirectory(Path(root)).discover("DISTRACOM", 20)
    assert result["version"] == "company-discovery/1"
    assert result["candidates"] and not result["auto_merge"]
    assert result["coverage"]["blocked_sources"]["qmzu-gj57"]
    assert all(c["match_method"] in {"exact_name", "token_prefix"} for c in result["candidates"])
    assert all("nit_base" not in c and "nit_literal" not in c for c in result["candidates"])
    json.dumps(result)
    assert result["coverage"]["per_source"][0]["status"] == "loaded"
    assert result["coverage"]["per_source"][1]["status"] == "not_loaded"


@pytest.mark.live
def test_real_bounded_refresh_and_restart(tmp_path):
    service = CompanyDirectory(tmp_path / "directory")
    summary = asyncio.run(service.refresh())
    assert summary["status"] == "pass" and summary["source_rows"] <= 250_000
    assert summary["source_bytes"] <= 100_000_000 and not summary["raw_spools_retained"]
    result = CompanyDirectory(service.root).discover("DISTRACOM")
    assert result["candidates"] and result["coverage"]["publication_scan_complete"]
    assert not list(service.root.glob("directory-scratch-*"))


def test_rues_http_consumption_is_cumulative_and_cannot_reset_on_retry():
    from cpdi_source_socrata.company_directory import RUES_MAX_BYTES

    budget = RuesHttpBudget()
    budget.consume(RUES_MAX_BYTES - 1)
    budget.consume(1)
    assert budget.consumed == 1 << 30
    with pytest.raises(ContractViolation):
        budget.consume(1)


def test_rues_loader_and_status_are_explicit_not_constructor_side_effects(tmp_path):
    service = CompanyDirectory(tmp_path / "directory")
    assert service.rues_store.path.name == "rues.sqlite"
    assert service.store.path.name == "directory.sqlite"
    with pytest.raises(DependencyUnavailable):
        service.rues_store.snapshot()
    assert not service.root.exists()


def test_actual_multisource_contract_if_both_approved_generations_retained():
    root = os.environ.get("CPDI_RUES_DIRECTORY_TEST_ROOT")
    if not root:
        pytest.skip("No RUES job authorized/executed by tests")
    service = CompanyDirectory(Path(root))
    candidate_id = None
    import sqlite3

    with sqlite3.connect(service.rues_store.path.as_uri() + "?mode=ro", uri=True) as db:
        candidate_id, base = db.execute(
            "SELECT candidate_id,nit_base FROM directory_candidate LIMIT 1"
        ).fetchone()
    result = service.discover(base, 20)
    assert len(result["candidates"]) <= 20 and not result["auto_merge"]
    assert result["coverage"]["scope"] == "retained_corporate_source_observations"
    assert service.lookup_candidate(candidate_id)["nit_base"] == base
    assert "per_source" in result["freshness"] and base not in json.dumps(result)


def test_new_rues_worker_requires_operator_identity_before_any_io(tmp_path):
    service = CompanyDirectory(tmp_path / "not-created")
    with pytest.raises(ContractViolation) as error:
        asyncio.run(service.refresh_rues())
    assert error.value.to_error_detail().code == "DIRECTORY_WORKER_IDENTITY_REQUIRED"
    assert not service.root.exists()


@pytest.mark.parametrize(
    "image,config,context",
    [
        (None, None, None),
        ("wrong", "sha256:" + "a" * 64, "b" * 64),
        ("ghcr.io/nicoceron/col-data-engine/api:sha-" + "b" * 40, "bad", "b" * 64),
    ],
)
def test_worker_identity_rejects_missing_or_mismatched_pins(image, config, context):
    with pytest.raises(ContractViolation):
        rues_worker_identity(image, config, context)


def test_worker_source_receipt_hashes_actual_installed_bytes_only():
    import hashlib
    import sys

    from cpdi_catalog_state.company_directory import RuesStaging
    from cpdi_source_socrata.company_directory import rues_seek_query

    # Image values exercise syntax/binding only; this is NOT a deployed image proof.
    receipt = rues_worker_identity(
        "ghcr.io/nicoceron/col-data-engine/api:sha-" + "b" * 40, "sha256:" + "a" * 64, "b" * 64
    )
    for key, function in (
        ("P04", RuesStaging),
        ("P09", rues_seek_query),
        ("runtime", rues_worker_identity),
    ):
        expected = hashlib.sha256(
            Path(sys.modules[function.__module__].__file__).read_bytes()
        ).hexdigest()
        assert receipt["source_sha256"][key] == expected
    assert set(receipt) == {
        "image_reference",
        "config_digest",
        "context_sha256",
        "source_sha256",
        "binding",
    }


def _unit_reviewed_metadata():
    """UNIT metadata shape from pinned claims; not a fetched body/full generation."""
    from cpdi_source_socrata.company_directory import RUES_ALL_FIELDS, RUES_EVIDENCE

    return {
        "id": "c82u-588k",
        "attribution": "Confecámaras, Bogotá D.C.",
        "provenance": "official",
        "assetType": "dataset",
        "licenseId": "CC_40_BY_SA",
        "rowsUpdatedAt": RUES_EVIDENCE["rows_updated_at"],
        "viewLastModified": RUES_EVIDENCE["view_last_modified"],
        "columns": [{"fieldName": field, "dataTypeName": "text"} for field in RUES_ALL_FIELDS],
    }


def _unit_bind(payload, audit, phase):
    body = json.dumps(payload, sort_keys=True).encode()
    return rues_bind_metadata(payload, hashlib.sha256(body).hexdigest(), len(body), audit, phase)


def test_unit_metadata_body_difference_preserves_exact_reviewed_field_revision():
    before = _unit_reviewed_metadata()
    after = copy.deepcopy(before)
    after.update({"viewCount": 123, "description": "UNIT OUTSIDE CONTRACT NOT A MEANING CLAIM"})
    after["columns"].append({"fieldName": ":id", "dataTypeName": "UNIT SYSTEM METADATA"})
    audit = {}
    revision = _unit_bind(before, audit, "before")
    assert _unit_bind(after, audit, "after") == revision
    assert revision["revision_id"] == RUES_REVIEWED_REVISION_ID
    assert audit["before"]["body_sha256"] != audit["after"]["body_sha256"]
    assert all(item["gate_status"] == "pass" for item in audit.values())
    assert "UNIT OUTSIDE" not in json.dumps(audit)
    assert revision["evidence"]["metadata_sha256"] == (
        "bdb2749190db084811d933d60ab9b9cf4b200d4a9369b23f26a0b87eb47841a7"
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "6cat-2gcs"),
        ("attribution", "UNIT OTHER PUBLISHER"),
        ("provenance", "community"),
        ("assetType", "chart"),
        ("licenseId", "UNIT OTHER LICENSE"),
        ("rowsUpdatedAt", 1788549336),
        ("viewLastModified", 1788826872),
        ("rowsUpdatedAt", 1788549335.0),
        ("viewLastModified", True),
        ("rowsUpdatedAt", "1788549335"),
    ],
)
@pytest.mark.parametrize("phase", ["before", "after"])
def test_unit_metadata_material_drift_rejected_and_failure_audit_persisted(
    tmp_path, field, value, phase
):
    payload = _unit_reviewed_metadata()
    audit = {}
    if phase == "after":
        _unit_bind(payload, audit, "before")
    payload[field] = value
    payload["cachedContents"] = "UNIT PRIVATE SENTINEL NEVER RETAIN"
    with pytest.raises(ContractViolation) as error:
        _unit_bind(payload, audit, phase)
    record = rues_failure_record("unit-not-a-source-run", {}, error.value, audit)
    path = tmp_path / "unit-failure-receipt.json"
    _private_json(path, record)
    retained = json.loads(path.read_text())
    assert retained["metadata_binding_policy"] == RUES_METADATA_POLICY
    assert retained["metadata_audit"][phase]["gate_status"] == "rejected"
    assert retained["metadata_audit"][phase]["revision_id"] is None
    assert len(retained["metadata_audit"][phase]["body_sha256"]) == 64
    assert retained["metadata_audit"][phase]["body_bytes"] > 0
    if phase == "after":
        assert retained["metadata_audit"]["before"]["gate_status"] == "pass"
    assert "UNIT PRIVATE" not in path.read_text() and "cachedContents" not in path.read_text()
    if type(value) is not int and field in {"rowsUpdatedAt", "viewLastModified"}:
        assert retained["metadata_audit"][phase][field] is None


@pytest.mark.parametrize("change", ["missing", "extra", "duplicate", "type", "rename"])
@pytest.mark.parametrize("phase", ["before", "after"])
def test_unit_metadata_schema_drift_rejected(change, phase):
    payload = _unit_reviewed_metadata()
    if change == "missing":
        payload["columns"].pop()
    elif change == "extra":
        payload["columns"].append({"fieldName": "unit_extra", "dataTypeName": "text"})
    elif change == "duplicate":
        payload["columns"][-1] = dict(payload["columns"][0])
    elif change == "type":
        payload["columns"][0]["dataTypeName"] = "number"
    else:
        payload["columns"][0]["fieldName"] = "unit_renamed"
    with pytest.raises(ContractViolation):
        _unit_bind(payload, {}, phase)


@pytest.mark.parametrize(
    "field,value",
    [
        ("filter", "1=1"),
        ("category_label", "UNIT CHANGED LABEL"),
        ("legal_forms", {"01": "UNIT EXPANDED SCOPE"}),
        ("rows_updated_at", 1788549336),
        ("evidence", {"metadata_sha256": "a" * 64}),
    ],
)
def test_unit_rehashed_changed_revision_is_not_a_new_approval(field, value):
    revision = _unit_bind(_unit_reviewed_metadata(), {}, "before")
    revision[field] = value
    revision["revision_id"] = hashlib.sha256(
        json.dumps(
            {k: v for k, v in revision.items() if k != "revision_id"},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    with pytest.raises(ContractViolation):
        rues_require_reviewed_revision(revision)


def test_unit_unparsed_metadata_failure_retains_verified_raw_receipt_only():
    audit = {"before": rues_metadata_observation(None, "a" * 64, 123)}
    record = rues_failure_record("unit-not-a-source-run", {}, ValueError("UNIT SECRET"), audit)
    assert record["metadata_audit"]["before"] == {
        "body_sha256": "a" * 64,
        "body_bytes": 123,
        "rowsUpdatedAt": None,
        "viewLastModified": None,
        "gate_status": "not_validated",
        "revision_id": None,
    }
    assert record["safe_code"] == "ValueError" and "UNIT SECRET" not in json.dumps(record)


@pytest.mark.parametrize(
    "change", ["pending", "hash", "scope", "limits", "full", "memory", "missing"]
)
def test_unreviewed_10k_evidence_rejected_without_io(tmp_path, change):
    from ops.runtime.company_directory import rues_require_traversal_review

    from cpdi_source_socrata.company_directory import RUES_10K_EVIDENCE

    # UNIT changed evidence envelopes, not source rows or network substitutes.
    evidence = copy.deepcopy(RUES_10K_EVIDENCE)
    if change == "pending":
        evidence.update(status="pending_real_probe_review", receipt_sha256=None)
    elif change == "hash":
        evidence["receipt_sha256"] = "a" * 64
    elif change == "scope":
        evidence["scope"] = "UNIT UNREVIEWED"
    elif change == "limits":
        evidence["limits"]["data_rows"] += 1
    elif change == "full":
        evidence["full_generation_approved"] = True
    elif change == "memory":
        evidence["new_worker_peak_memory_proven"] = True
    else:
        evidence.pop("limits")
    with pytest.raises(ContractViolation) as error:
        rues_require_traversal_review(evidence)
    assert error.value.to_error_detail().code == "DIRECTORY_RUES_TRAVERSAL_REVIEW_REQUIRED"
    assert list(tmp_path.iterdir()) == []


def test_actual_reviewed_10k_protocol_gate_passes_without_launch():
    from ops.runtime.company_directory import rues_require_traversal_review

    assert rues_require_traversal_review() is None


def test_rues_data_response_cap_does_not_expand_metadata_or_6cat():
    from ops.runtime.company_directory import PAGE_BYTES, RUES_PAGE_BYTES, rues_response_bytes

    from cpdi_source_socrata.company_directory import (
        MAX_BYTES,
        PAGE_SIZE,
        RUES_MAX_BYTES,
        RUES_MAX_DISK,
        RUES_MAX_ROWS,
        RUES_SECONDS,
    )

    assert PAGE_BYTES == rues_response_bytes() == 5_000_000
    assert RUES_PAGE_BYTES == rues_response_bytes(data_page=True) == 10_000_000
    assert PAGE_SIZE == 5000 and MAX_BYTES == 100_000_000
    assert (RUES_MAX_ROWS, RUES_MAX_BYTES, RUES_MAX_DISK, RUES_SECONDS) == (
        3_000_000,
        1 << 30,
        8 << 30,
        3600,
    )
    with pytest.raises(ContractViolation):
        rues_response_bytes(data_page=1)
