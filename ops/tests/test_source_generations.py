"""Real isolated P04/P05 databases and P09/P04 projection, never provider evidence."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from ops.runtime.company_directory import CompanyDirectory
from ops.runtime.source_generations import SourceGenerationService
from ops.runtime.source_operations import SourceOperationsIndex

from cpdi_app_state import SQLiteApplicationState
from cpdi_catalog_state import SQLiteCatalogState
from cpdi_catalog_state.company_directory import CompanyDirectoryStore
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    MutationContext,
    ReadContext,
)
from cpdi_contracts.source_generations import GenerationPromotionCommand, promotion_request_hash
from cpdi_contracts.source_operations import MeaningContract, MeaningDecisionCommand
from cpdi_source_socrata import company_directory as adapter

CLOCK = SimpleNamespace(now_utc=lambda: datetime(2026, 10, 2, 12, tzinfo=UTC))
IDS = SimpleNamespace(new_uuid=lambda: str(uuid4()))


def context(key=None, actor="operator"):
    raw = dict(
        trace_id="isolated-generation",
        principal_id=actor,
        tenant_id="tenant-a",
        purpose_code="source_operations",
    )
    return MutationContext(**raw, idempotency_key=key) if key else ReadContext(**raw)


def snapshot(path, name="Isolated Source Alpha"):
    # Explicit synthetic adapter input; no claim of live or publisher acceptance.
    metadata = dict(
        id="6cat-2gcs",
        assetType="dataset",
        licenseId="CC_40_BY_SA",
        rowsUpdatedAt=123,
        viewLastModified=456,
        columns=[
            {"fieldName": field, "dataTypeName": kind} for field, kind in adapter.SCHEMA.items()
        ],
    )
    revision = adapter.metadata_revision(metadata)
    page = adapter.project_page(
        [
            {
                "source_row_id": "fixture-row",
                "nit": "800000001",
                "raz_n_social": name,
                "a_o_de_corte": "2026",
            }
        ],
        revision_id=revision["revision_id"],
        page_sha256="a" * 64,
    )
    manifest = dict(
        version=adapter.VERSION,
        source_id=adapter.SOURCE_ID,
        revision_id=revision["revision_id"],
        source_revision=revision,
        status="complete",
        revision_rechecked=True,
        terminal_empty_page=True,
        expected_rows=1,
        fetched_rows=1,
        unique_source_rows=1,
        excluded_rows=0,
        exclusions=page["exclusions"],
        source_bytes=100,
        observed_at="2026-10-02T12:00:00Z",
        pages=[{"offset": 0, "rows": 1, "sha256": "a" * 64}],
    )
    CompanyDirectoryStore(path).replace_snapshot(page["observations"], manifest)


@pytest.fixture
def setup(tmp_path):
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    app = SQLiteApplicationState(
        tmp_path / "app.sqlite", clock=CLOCK, id_factory=IDS, pepper_file=pepper
    )
    app.initialize()
    app.bootstrap_tenant("tenant-a", "operator")
    catalog = SQLiteCatalogState(tmp_path / "catalog.sqlite", clock=CLOCK, id_factory=IDS)
    catalog.initialize()
    root = tmp_path / "directory"
    root.mkdir()
    snapshot(root / "directory.sqlite")
    index = SourceOperationsIndex(ontology_coverage=SimpleNamespace(mappings={}))
    service = SourceGenerationService(app, catalog, root, index, CLOCK)
    return service


def approve(service, key="approve-contract", decision="approve", expected=None):
    contract = MeaningContract.model_validate(
        next(
            item
            for item in service.index.meaning_contracts()
            if item["mapping_id"] == adapter.VERSION
        )
    )
    ctx = context(key)
    with service.application.write(ctx) as session:
        return session.source_operations.decide_meaning(
            MeaningDecisionCommand(
                mapping_id=adapter.VERSION,
                contract_sha256=contract.contract_sha256,
                expected_revision=expected,
                decision=decision,
                rationale="Reviewed isolated exact directory grain and reuse declaration.",
                evidence_checked=["grain", "universe"],
            ),
            ctx,
            contract=contract,
        )


def command(service, generation, action="promote"):
    preview = service.preview(generation.generation_id, action, context())
    return GenerationPromotionCommand(
        generation_id=generation.generation_id,
        generation_sha256=generation.sha256,
        expected_version=preview.head.version,
        expected_current_generation_id=preview.head.current_generation_id,
        action=action,
        preview_sha256=preview.sha256,
        reason="Reviewed the exact isolated candidate and retained previous generation.",
    )


def test_stage_is_not_acceptance_and_requires_current_meaning_before_promotion(setup):
    service = setup
    generation = service.stage_retained(context("stage-initial"))
    assert service.page(context()).head.current_generation_id is None
    with pytest.raises(Conflict, match="Approve the exact"):
        command(service, generation)
    approve(service)
    body = command(service, generation)
    result = service.promote(body, context("promote-initial"))
    assert result.audit_projection == "recorded"
    assert service.promote(body, context("promote-initial")) == result
    assert (
        service.reconcile(
            "promote-initial",
            promotion_request_hash(adapter.VERSION, body),
            context("reconcile-initial"),
        )
        == result
    )
    with sqlite3.connect(service.application._database.path) as db:
        assert db.execute("SELECT count(*) FROM source_generation_audit").fetchone()[0] == 1


def test_accepted_reader_never_falls_back_to_replaced_legacy_or_corrupt_generation(setup):
    service = setup
    approve(service)
    first = service.stage_retained(context("stage-alpha"))
    service.promote(command(service, first), context("promote-alpha"))
    directory = CompanyDirectory(service.root, catalog=service.catalog)
    snapshot(service.root / "directory.sqlite", "Isolated Source Beta")
    assert directory.discover("Alpha")["candidates"][0]["name"] == "Isolated Source Alpha"
    second = service.stage_retained(context("stage-beta"))
    assert service.page(context()).head.current_generation_id == first.generation_id
    service.promote(command(service, second), context("promote-beta"))
    assert directory.discover("Beta")["candidates"][0]["name"] == "Isolated Source Beta"
    service.promote(command(service, first, "rollback"), context("rollback-alpha"))
    assert directory.discover("Alpha")["candidates"][0]["name"] == "Isolated Source Alpha"
    service.files.verify(first).unlink()
    with pytest.raises(ContractViolation):
        directory.discover("Beta")
    # Accepted bytes remain required even when a perfectly valid legacy buffer exists.
    with pytest.raises(ContractViolation):
        directory.lookup_candidate("company-candidate-" + "0" * 64)


def test_p04_commit_survives_audit_failure_then_reconciles_once_after_restart(setup):
    service = setup
    approve(service)
    generation = service.stage_retained(context("stage-fault"))
    body = command(service, generation)
    with sqlite3.connect(service.application._database.path) as db:
        db.execute(
            "CREATE TRIGGER injected_audit_failure BEFORE INSERT ON source_generation_audit "
            "BEGIN SELECT RAISE(ABORT,'isolated audit fault'); END"
        )
    result = service.promote(body, context("promote-audit-fault"))
    assert result.audit_projection == "pending_reconciliation"
    assert service.page(context()).head.version == 1
    with sqlite3.connect(service.application._database.path) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM audit_audit_event WHERE resource_id='company_directory'"
            ).fetchone()[0]
            == 0
        )
        db.execute("DROP TRIGGER injected_audit_failure")
    restarted = SourceGenerationService(
        service.application, service.catalog, service.root, service.index, CLOCK
    )
    repaired = restarted.reconcile(
        "promote-audit-fault",
        promotion_request_hash(adapter.VERSION, body),
        context("repair-audit-fault"),
    )
    assert repaired.receipt == result.receipt and repaired.audit_projection == "recorded"
    assert restarted.promote(body, context("promote-audit-fault")) == repaired
    assert restarted.page(context()).head.version == 1


def test_stale_review_schema_contract_and_revocation_cannot_promote(setup):
    service = setup
    approve(service)
    generation = service.stage_retained(context("stage-stale"))
    body = command(service, generation)
    approve(service, "reject-contract", "reject", 1)
    with pytest.raises(Conflict):
        service.promote(body, context("stale-promote"))
    approve(service, "reapprove-contract", "approve", 2)
    with pytest.raises(Conflict, match="preview changed"):
        service.promote(body, context("stale-preview"))
    body = command(service, generation)
    with sqlite3.connect(service.application._database.path) as db:
        db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='operator'")
    with pytest.raises(ContractViolation):
        service.promote(body, context("revoked-promote"))
    with service.catalog.read(context()) as catalog:
        assert catalog.source_generations.head().version == 0


def test_parallel_requests_share_one_exact_cas_and_one_audit(setup):
    service = setup
    approve(service)
    generation = service.stage_retained(context("stage-race"))
    body = command(service, generation)

    def run(key):
        try:
            return service.promote(body, context(key))
        except Conflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(run, ["promote-race-a", "promote-race-b"]))
    assert sum(item is not None for item in outcomes) == 1
    assert service.page(context()).head.version == 1


def test_operator_evidence_reads_the_accepted_generation_not_a_newer_staging_status(setup):
    import json

    service = setup
    approve(service)
    generation = service.stage_retained(context("stage-evidence"))
    service.promote(command(service, generation), context("promote-evidence"))
    (service.root / "refresh-status.json").write_text(
        json.dumps(
            {"status": "pass", "observed_at": "2099-01-01T00:00:00Z", "revision_id": "unaccepted"}
        )
    )
    directory = CompanyDirectory(service.root, catalog=service.catalog)
    index = SourceOperationsIndex(
        company_directory=directory, ontology_coverage=SimpleNamespace(mappings={})
    )
    runs = index.capability("company_directory")["runs"]
    assert len(runs) == 1 and "unaccepted" not in runs[0]["run_id"]
    assert runs[0]["started_at"].startswith("2026-10-02")
    service.files.verify(generation).unlink()
    gates = index.capability("company_directory")["gates"]
    assert gates[0]["state"] == "failed" and gates[0]["code"] == "SOURCE_GENERATION_UNAVAILABLE"


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_accepted_reader_refuses_unhashed_sidecar_without_fallback(setup, suffix):
    from pathlib import Path

    service = setup
    approve(service)
    generation = service.stage_retained(context("stage-sidecar"))
    service.promote(command(service, generation), context("promote-sidecar"))
    directory = CompanyDirectory(service.root, catalog=service.catalog)
    candidate_id = directory.discover("Alpha")["candidates"][0]["candidate_id"]
    retained = service.files.verify(generation)
    original = retained.read_bytes()
    Path(str(retained) + suffix).write_bytes(b"Unexpected retained sidecar")
    assert retained.read_bytes() == original
    with pytest.raises(ContractViolation):
        directory.discover("Alpha")
    with pytest.raises(ContractViolation):
        directory.lookup_candidate(candidate_id)
    with pytest.raises(ContractViolation):
        directory.accepted_store().snapshot()


def test_stage_replay_after_buffer_refresh_never_recopies_and_rechecks_authority(
    setup, monkeypatch
):
    service = setup
    first = service.stage_retained(context("stage-retry"))
    snapshot(service.root / "directory.sqlite", "Isolated Source Beta")
    restarted = SourceGenerationService(
        service.application, service.catalog, service.root, service.index, CLOCK
    )

    def unexpected_copy(*args, **kwargs):
        raise AssertionError("A committed stage retry must not read the current buffer")

    monkeypatch.setattr(restarted.files, "stage", unexpected_copy)
    assert restarted.stage_retained(context("stage-retry")) == first
    second = service.stage_retained(context("stage-new-intent"))
    assert second.generation_id != first.generation_id
    assert service.page(context()).head.version == 0
    with sqlite3.connect(service.application._database.path) as db:
        db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='operator'")
    with pytest.raises(ContractViolation):
        restarted.stage_retained(context("stage-retry"))
