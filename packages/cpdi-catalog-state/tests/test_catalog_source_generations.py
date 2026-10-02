"""Real SQLite transactions and immutable files, using isolated synthetic rows only."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from cpdi_catalog_state import SourceGenerationFiles, SQLiteCatalogState
from cpdi_catalog_state.company_directory import CompanyDirectoryStore
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    IntegrityFailure,
    MutationContext,
    ReadContext,
    canonical_json_hash,
)
from cpdi_contracts.source_generations import (
    GenerationContract,
    GenerationPromotionCommand,
    promotion_request_hash,
)

PROJECTION = "supersoc-company-directory/1"
SOURCE = "www.datos.gov.co:6cat-2gcs"
CLOCK = SimpleNamespace(now_utc=lambda: datetime(2026, 10, 2, 12, tzinfo=UTC))
IDS = SimpleNamespace(new_uuid=lambda: str(uuid4()))
AUTHORITY = "e" * 64


def mutation(key, actor="operator"):
    return MutationContext(
        trace_id="source-generation-test",
        principal_id=actor,
        tenant_id="operator-tenant",
        purpose_code="source_operations",
        idempotency_key=key,
    )


def read():
    return ReadContext(
        trace_id="source-generation-test",
        principal_id="operator",
        tenant_id="operator-tenant",
        purpose_code="source_operations",
    )


def contract():
    return GenerationContract(
        projection=PROJECTION,
        source_id=SOURCE,
        reader_sha256="1" * 64,
        adapter_sha256="2" * 64,
        meaning_contract_sha256="3" * 64,
        rights_sha256=canonical_json_hash({"source_id": SOURCE, "license_id": "CC_40_BY_SA"}),
    )


def snapshot(path, name="Isolated Alpha Unit Fixture"):
    revision = {
        "source_id": SOURCE,
        "license_id": "CC_40_BY_SA",
        "fields": {"unit_fixture": "text"},
    }
    revision["revision_id"] = canonical_json_hash(revision)
    observation = dict(
        candidate_id="company-candidate-" + canonical_json_hash([SOURCE, "800000001", name]),
        name=name,
        normalized_name=name.casefold(),
        nit_base="800000001",
        nit_literal="800000001",
        check_digit=None,
        calculated_check_digit="4",
        identifier_scheme="NIT_CO_BASE",
        check_digit_status="not_declared_by_source",
        entity_kind="legal_entity_candidate",
        source_id=SOURCE,
        source_row_id="isolated-row",
        source_year=2026,
        revision_id=revision["revision_id"],
        page_sha256="a" * 64,
    )
    manifest = dict(
        version=PROJECTION,
        source_id=SOURCE,
        revision_id=revision["revision_id"],
        source_revision=revision,
        status="complete",
        revision_rechecked=True,
        terminal_empty_page=True,
        expected_rows=1,
        fetched_rows=1,
        unique_source_rows=1,
        excluded_rows=0,
        exclusions={"outside_corporate_nit_scope": 0, "unusable_source_name": 0},
        source_bytes=100,
        observed_at="2026-10-02T12:00:00Z",
        pages=[{"offset": 0, "rows": 1, "sha256": "a" * 64}],
    )
    CompanyDirectoryStore(path).replace_snapshot([observation], manifest)
    return path


@pytest.fixture
def setup(tmp_path):
    state = SQLiteCatalogState(tmp_path / "catalog.sqlite", clock=CLOCK, id_factory=IDS)
    state.initialize()
    files = SourceGenerationFiles(tmp_path / "generations")
    candidate = files.stage(
        snapshot(tmp_path / "legacy.sqlite"), contract(), clock=CLOCK, staged_by="isolated-stage"
    )
    with state.write(mutation("register")) as session:
        candidate = session.source_generations.register(candidate)
    return state, files, candidate


def command(state, generation, action="promote"):
    with state.read(read()) as session:
        head = session.source_generations.head()
    preview = dict(
        schema_version="source-promotion-preview/1",
        generation=generation.model_dump(mode="json"),
        head=head.model_dump(mode="json"),
        action=action,
        authority_sha256=AUTHORITY,
    )
    return GenerationPromotionCommand(
        generation_id=generation.generation_id,
        generation_sha256=generation.sha256,
        expected_version=head.version,
        expected_current_generation_id=head.current_generation_id,
        action=action,
        preview_sha256=canonical_json_hash(preview),
        reason="Explicit isolated generation review",
    )


def promote(state, body, key):
    ctx = mutation(key)
    with state.write(ctx) as session:
        return session.source_generations.promote(body, AUTHORITY, ctx)


def test_stage_is_immutable_and_never_changes_serving_head(setup, tmp_path):
    state, files, candidate = setup
    assert files.verify(candidate, full=True).stat().st_mode & 0o222 == 0
    with state.read(read()) as session:
        assert session.source_generations.head().version == 0
    snapshot(tmp_path / "legacy.sqlite", "Later Legacy Unit Fixture")
    assert CompanyDirectoryStore(files.verify(candidate)).snapshot()["candidate_count"] == 1
    assert (
        "Alpha"
        in CompanyDirectoryStore(files.verify(candidate)).discover(
            {"kind": "name", "value": "isolated", "public_query": "isolated"}
        )["candidates"][0]["name"]
    )
    with sqlite3.connect(tmp_path / "catalog.sqlite") as db:
        for statement in [
            "DELETE FROM source_generation",
            "UPDATE source_generation SET sha256=sha256",
        ]:
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(statement)


def test_atomic_pointer_receipt_restart_replay_and_previous_rollback(setup, tmp_path):
    state, files, first = setup
    first_body = command(state, first)
    receipt = promote(state, first_body, "first-promotion")
    assert promote(state, first_body, "first-promotion") == receipt
    newer = files.stage(
        snapshot(tmp_path / "new.sqlite", "Isolated Beta Unit Fixture"),
        contract(),
        clock=CLOCK,
        staged_by="second-stage",
    )
    with state.write(mutation("register-second")) as session:
        newer = session.source_generations.register(newer)
    second = promote(state, command(state, newer), "second-promotion")
    reopened = SQLiteCatalogState(tmp_path / "catalog.sqlite", clock=CLOCK, id_factory=IDS)
    with reopened.read(read()) as session:
        head = session.source_generations.head()
        assert (head.current_generation_id, head.previous_generation_id, head.receipt_sha256) == (
            newer.generation_id,
            first.generation_id,
            second.sha256,
        )
        assert (
            session.source_generations.operation(
                "first-promotion",
                promotion_request_hash(PROJECTION, first_body),
                mutation("first-promotion"),
            )
            == receipt
        )
    rollback = promote(reopened, command(reopened, first, "rollback"), "rollback")
    assert rollback.version == 3 and rollback.previous_generation_id == newer.generation_id
    assert files.verify(first).exists() and files.verify(newer).exists()
    with sqlite3.connect(tmp_path / "catalog.sqlite") as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM source_generation_head")


def test_competing_same_version_promotions_have_one_receipt(setup):
    state, _, generation = setup
    body = command(state, generation)

    def attempt(key):
        try:
            return promote(state, body, key)
        except Conflict as error:
            return error.to_error_detail().code

    with ThreadPoolExecutor(2) as pool:
        values = list(pool.map(attempt, ["concurrent-a", "concurrent-b"]))
    assert sum(not isinstance(value, str) for value in values) == 1
    assert "SOURCE_GENERATION_VERSION_CONFLICT" in values
    with state.read(read()) as session:
        assert session.source_generations.head().version == 1


def test_same_key_different_actor_or_body_never_replays(setup):
    state, _, generation = setup
    body = command(state, generation)
    promote(state, body, "bound-key")
    with pytest.raises(Conflict):
        promote(
            state, body.model_copy(update={"reason": "A different isolated review"}), "bound-key"
        )
    ctx = mutation("bound-key", actor="different-operator")
    with state.write(ctx) as session, pytest.raises(Conflict):
        session.source_generations.promote(body, AUTHORITY, ctx)


def test_catalog_failure_after_receipt_insert_rolls_back_pointer_and_receipt(setup, tmp_path):
    state, _, generation = setup
    with sqlite3.connect(tmp_path / "catalog.sqlite") as db:
        db.execute(
            "CREATE TRIGGER isolated_failure BEFORE INSERT ON source_generation_head "
            "BEGIN SELECT RAISE(ABORT,'isolated fault'); END"
        )
    body = command(state, generation)
    # Catch inside the outer transaction: repository savepoint still removes receipt.
    with state.write(mutation("failed-promotion")) as session:
        with pytest.raises(sqlite3.IntegrityError):
            session.source_generations.promote(body, AUTHORITY, mutation("failed-promotion"))
        assert session.source_generations.head().version == 0
        assert (
            session.source_generations.operation(
                "failed", promotion_request_hash(PROJECTION, body), mutation("failed-promotion")
            )
            is None
        )


def test_missing_corrupt_and_symlink_generation_fail_without_legacy_fallback(setup, tmp_path):
    _, files, generation = setup
    path = files.verify(generation)
    saved = path.read_bytes()
    path.unlink()
    with pytest.raises(IntegrityFailure):
        files.verify(generation)
    other = tmp_path / "other.sqlite"
    other.write_bytes(saved)
    path.symlink_to(other)
    with pytest.raises(IntegrityFailure):
        files.verify(generation)
    path.unlink()
    path.write_bytes(saved + b"changed")
    with pytest.raises(IntegrityFailure):
        files.verify(generation)


def test_changed_preview_or_authority_never_commits(setup):
    state, _, generation = setup
    body = command(state, generation)
    with state.write(mutation("changed-authority")) as session, pytest.raises(Conflict):
        session.source_generations.promote(body, "f" * 64, mutation("changed-authority"))
    with state.read(read()) as session:
        assert session.source_generations.head().version == 0


def test_ancestor_symlink_cannot_stage_or_resolve_retained_files(setup, tmp_path):
    _, files, generation = setup
    linked = tmp_path / "linked-parent"
    linked.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ContractViolation, match="validation failed"):
        SourceGenerationFiles(linked / "generations")
    with pytest.raises(ContractViolation):
        files.stage(linked / "legacy.sqlite", contract(), clock=CLOCK, staged_by="isolated-stage")
    actual = files.root
    moved = tmp_path / "moved-generations"
    actual.rename(moved)
    actual.symlink_to(moved, target_is_directory=True)
    with pytest.raises(ContractViolation):
        files.verify(generation)


def test_storage_bound_preserves_every_existing_generation(setup, tmp_path, monkeypatch):
    from cpdi_catalog_state import generation_files

    _, files, first = setup
    old = files.verify(first).read_bytes()
    monkeypatch.setattr(generation_files, "MAX_GENERATIONS", 1)
    with pytest.raises(ContractViolation) as error:
        files.stage(
            snapshot(tmp_path / "second.sqlite", "Isolated Second Fixture"),
            contract(),
            clock=CLOCK,
            staged_by="isolated-stage",
        )
    assert error.value.to_error_detail().code == "SOURCE_GENERATION_STORAGE_BOUND"
    assert files.verify(first).read_bytes() == old
    assert len(list(files.root.glob("*.sqlite"))) == 1


def test_wal_source_copy_is_self_contained_delete_mode_without_sidecars(tmp_path):
    source = snapshot(tmp_path / "wal-source.sqlite")
    with sqlite3.connect(source) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        files = SourceGenerationFiles(tmp_path / "immutable")
        value = files.stage(source, contract(), clock=CLOCK, staged_by="isolated-stage")
        retained = files.verify(value, full=True)
        with sqlite3.connect(retained.as_uri() + "?mode=ro", uri=True) as saved:
            assert saved.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert not Path(str(retained) + "-wal").exists()
        assert not Path(str(retained) + "-shm").exists()


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_retained_sidecars_fail_before_and_after_proof(setup, suffix, monkeypatch):
    _, files, generation = setup
    path = files.verify(generation)
    original = path.read_bytes()
    sidecar = Path(str(path) + suffix)
    sidecar.write_bytes(b"Unexpected retained SQLite state")
    with pytest.raises(ContractViolation) as error:
        files.verify(generation)
    assert error.value.to_error_detail().code == "SOURCE_GENERATION_SIDECAR_INVALID"
    assert path.read_bytes() == original
    sidecar.unlink()
    original_hash = files._hash

    def late_sidecar(target):
        result = original_hash(target)
        sidecar.write_bytes(b"Appeared during main-file proof")
        return result

    monkeypatch.setattr(files, "_hash", late_sidecar)
    with pytest.raises(ContractViolation) as error:
        files.verify(generation)
    assert error.value.to_error_detail().code == "SOURCE_GENERATION_SIDECAR_INVALID"
    assert path.read_bytes() == original


def test_retained_read_refuses_late_sidecar_before_returning_result(setup):
    _, files, generation = setup
    reader = files.reader(generation)
    assert reader.immutable is True
    path = files.verify(generation)
    with pytest.raises(ContractViolation) as error, reader._read() as db:
        assert db.execute("SELECT count(*) FROM directory_candidate").fetchone()[0] == 1
        Path(str(path) + "-journal").write_bytes(b"Unexpected concurrent journal")
    assert error.value.to_error_detail().code == "SOURCE_GENERATION_SIDECAR_INVALID"
    with pytest.raises(ContractViolation) as error:
        reader.replace_snapshot([], {})
    assert error.value.to_error_detail().code == "DIRECTORY_IMMUTABLE"


def test_stage_key_replay_is_actor_bound_and_transactional(setup, tmp_path):
    state, files, first = setup
    ctx = mutation("stage-first")
    with state.write(ctx) as session:
        assert session.source_generations.stage(first, ctx) == first
    second = files.stage(
        snapshot(tmp_path / "second.sqlite", "Second Unit Fixture"),
        contract(),
        clock=CLOCK,
        staged_by="second",
    )
    reopened = SQLiteCatalogState(tmp_path / "catalog.sqlite", clock=CLOCK, id_factory=IDS)
    with reopened.write(ctx) as session:
        assert session.source_generations.stage(second, ctx) == first
        with pytest.raises(Conflict):
            session.source_generations.stage_operation(
                mutation("stage-first", actor="another-operator")
            )
    with sqlite3.connect(tmp_path / "catalog.sqlite") as db:
        assert db.execute("SELECT count(*) FROM source_generation_stage").fetchone()[0] == 1
        for sql in (
            "DELETE FROM source_generation_stage",
            "UPDATE source_generation_stage SET sha256=sha256",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql)
        db.execute(
            "CREATE TRIGGER injected_stage_failure BEFORE INSERT ON source_generation_stage "
            "BEGIN SELECT RAISE(ABORT,'stage failure'); END"
        )
    failed = mutation("stage-failed")
    with state.write(failed) as session:
        with pytest.raises(sqlite3.IntegrityError):
            session.source_generations.stage(second, failed)
        assert session.source_generations.stage_operation(failed) is None
        assert [value.generation_id for value in session.source_generations.page().items] == [
            first.generation_id
        ]


def test_concurrent_stage_key_chooses_one_candidate(setup, tmp_path):
    state, files, first = setup
    second = files.stage(
        snapshot(tmp_path / "competing.sqlite", "Competing Unit Fixture"),
        contract(),
        clock=CLOCK,
        staged_by="second",
    )
    ctx = mutation("stage-concurrent")

    def register(value):
        with state.write(ctx) as session:
            return session.source_generations.stage(value, ctx)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(register, [first, second]))
    assert results[0] == results[1]
    with state.read(read()) as session:
        assert session.source_generations.stage_operation(ctx) == results[0]
    with sqlite3.connect(tmp_path / "catalog.sqlite") as db:
        assert db.execute("SELECT count(*) FROM source_generation_stage").fetchone()[0] == 1
