"""Isolated SQLite contract/failure tests; fabricated fixtures are not live source evidence."""

# Dynamic SQL identifiers below are closed fixture constants, never request input.
# ruff: noqa: S608

from __future__ import annotations

import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from test_app_state import MIGRATIONS, initialized_state, make_state, mutation, read

from cpdi_app_state import MAX_OPPORTUNITY_EVIDENCE_BYTES, SQLiteApplicationState
from cpdi_app_state.opportunities import OPPORTUNITY_PURPOSE, _bounded_json
from cpdi_contracts import (
    AddCaseNoteRequest,
    Conflict,
    ContractViolation,
    CreateCaseRequest,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    NotFound,
    ReadContext,
    Unauthorized,
    UpdateCaseRequest,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.opportunities import (
    DATE_BASES,
    SOURCES,
    BuyerObservation,
    BuyerScope,
    BuyerSnapshot,
    OpportunityCaseEvidence,
    SaveOpportunityRequest,
    observation_id,
    snapshot_id,
)

TABLES = (
    "cases_case",
    "cases_case_note",
    "cases_case_subject",
    "audit_audit_event",
    "cases_opportunity_evidence",
)


def context(key: str = "opportunity-0001", **changes: object) -> MutationContext:
    return mutation(key=key).model_copy(update={"purpose_code": OPPORTUNITY_PURPOSE, **changes})


def snapshot(
    stage: str = "contracts", count: int = 3, description: str = "Test procurement"
) -> BuyerSnapshot:
    dataset = SOURCES[stage]
    rows = [
        BuyerObservation(
            observation_id=observation_id(dataset, f"test-row-{i}"),
            source_row_id=f"test-row-{i}",
            record_id=f"test-record-{i}",
            buyer_name=f"Test public buyer {i}",
            buyer_identifier=None,
            buyer_department=None,
            buyer_city=None,
            description=description,
            classification=None,
            source_status="test only",
            reference_date=None,
            end_date=None,
            source_url=None,
        )
        for i in range(count)
    ]
    payload = {
        "schema_version": "buyer-discovery/1",
        "scope": BuyerScope(stage=stage, term="procurement", year=2026, limit=50).model_dump(
            mode="json"
        ),
        "dataset_id": dataset,
        "source_url": f"https://www.datos.gov.co/d/{dataset}",
        "source_revision": "1789000000",
        "date_basis": DATE_BASES[stage],
        "geography_basis": "national_only" if stage == "plans" else "buyer_registration",
        "observed_at": "2026-09-11T00:00:00Z",
        "query_sha256": "a" * 64,
        "schema_sha256": "b" * 64,
        "rows": [row.model_dump(mode="json") for row in rows],
        "returned_count": count,
        "truncated": count == 50,
        "limitations": ["Isolated synthetic test, not release evidence."],
    }
    # canonical_json_hash does not recursively convert nested BaseModels.
    payload["projection_sha256"] = canonical_json_hash(payload["rows"])
    return BuyerSnapshot.model_validate({**payload, "snapshot_id": snapshot_id(payload)})


def request(source: BuyerSnapshot, **changes: object) -> SaveOpportunityRequest:
    return SaveOpportunityRequest.model_validate(
        {
            "snapshot_id": source.snapshot_id,
            "observation_ids": [source.rows[1].observation_id, source.rows[0].observation_id],
            "title": "Test opportunity",
            "offering_kind": "service",
            "specification": "Private technical specification",
            "note": "Private qualification note",
            **changes,
        }
    )


def saved(
    state: SQLiteApplicationState,
) -> tuple[MutationContext, SaveOpportunityRequest, BuyerSnapshot, OpportunityCaseEvidence]:
    ctx, source = context(), snapshot()
    body = request(source)
    with state.write(ctx) as session:
        result = session.cases.save_opportunity(body, source, ctx)
    return ctx, body, source, result


def counts(state: SQLiteApplicationState) -> dict[str, int]:
    with state._database.connection() as db:
        return {
            table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in TABLES
        }


@pytest.mark.parametrize("stage", ["plans", "processes", "contracts"])
def test_atomic_save_full_snapshot_and_unpromoted_subjects(tmp_path: Path, stage: str) -> None:
    state = initialized_state(tmp_path)
    ctx, source = context(), snapshot(stage, count=50)
    body = request(source)
    with state.write(ctx) as session:
        result = session.cases.save_opportunity(body, source, ctx)
        assert result.case_version == 3  # initial 0, one note, two subjects
        assert session.cases.save_opportunity(body, source, ctx) == result
    assert result.evidence_sha256 == canonical_json_hash(
        {"snapshot": source.model_dump(mode="json"), "intent": body.model_dump(mode="json")}
    )
    assert counts(state) == dict(zip(TABLES, (1, 1, 2, 1, 1), strict=True))
    with state.read(read()) as session:
        assert session.cases.get_opportunity(result.case_id, read()) == result
        assert (
            session.cases.get_opportunity_operation(
                ctx.idempotency_key, canonical_json_hash(body.model_dump(mode="json")), read()
            )
            == result
        )
        detail = session.cases.get(result.case_id, read())
        assert detail.purpose_code == OPPORTUNITY_PURPOSE
        assert detail.classification == "sensitive"
        assert [subject.subject_type for subject in detail.subjects] == ["free_text", "free_text"]
        assert [subject.subject_id for subject in detail.subjects] == body.observation_ids
        assert all("not a canonical entity" in subject.reason for subject in detail.subjects)
        assert body.specification in detail.recent_notes[0].body
        assert [ref.evidence_id for ref in detail.recent_notes[0].evidence] == body.observation_ids
        selected = {row.observation_id: row for row in source.rows}
        for ref in detail.recent_notes[0].evidence:
            assert ref.evidence_type == "source_manifest"
            assert ref.object_id == source.snapshot_id
            assert ref.source_revision_id is None
            assert ref.label == (
                f"{source.dataset_id} / {selected[ref.evidence_id].source_row_id} / "
                f"literal source revision {source.source_revision}"
            )
            assert ref.as_of is not None and ref.as_of.isoformat() == "2026-09-11T00:00:00+00:00"
        assert session.audit.verify_chain("tenant-a").status == "pass"
    with state._database.connection() as db:
        row = db.execute("SELECT * FROM cases_opportunity_evidence").fetchone()
        assert len(row["payload_json"].encode("utf-8")) <= MAX_OPPORTUNITY_EVIDENCE_BYTES
        assert len(json.loads(row["payload_json"])["snapshot"]["rows"]) == 50
        assert ctx.idempotency_key not in row["payload_json"]
        audit = db.execute("SELECT payload_json FROM audit_audit_event").fetchone()[0]
        assert body.specification not in audit and body.note not in audit
    assert not (tmp_path / "cache.sqlite").exists()


def test_retry_restart_and_reconciliation_outlive_notes_case_changes_and_source(
    tmp_path: Path,
) -> None:
    state = initialized_state(tmp_path)
    ctx, body, source, result = saved(state)
    for i in range(55):
        edit = context(f"later-note-{i:04d}")
        with state.write(edit) as session:
            session.cases.add_note(result.case_id, AddCaseNoteRequest(body=f"Later note {i}"), edit)
    edit = context("later-case-edit", expected_version=result.case_version + 55)
    with state.write(edit) as session:
        session.cases.update(
            result.case_id, UpdateCaseRequest(title="Changed", status="closed"), edit
        )
    # A returned model is not a live view into the immutable database record.
    result.snapshot.rows[0].buyer_name = "Caller mutates their copy"
    result.intent.note = "Caller mutation"
    restarted = make_state(tmp_path)
    retry = ctx.model_copy(update={"trace_id": "different-retry-trace", "expected_version": 999})
    with restarted.read(retry) as session:
        original = session.cases.find_opportunity_replay(body, retry)
        assert original is not None and original.snapshot == source and original.intent == body
        assert original.case_version == 3
        assert (
            session.cases.get_opportunity_operation(
                retry.idempotency_key, canonical_json_hash(body), retry
            )
            == original
        )
    with restarted.write(retry) as session:
        assert session.cases.save_opportunity(body, source, retry) == original
    with restarted.read(read()) as session:
        detail = session.cases.get(original.case_id, read())
        assert detail.version == 59 and detail.title == "Changed" and detail.status == "closed"
        assert len(detail.recent_notes) == 50
        assert all(body.specification not in note.body for note in detail.recent_notes)
        assert session.cases.get_opportunity(original.case_id, read()) == original
    assert counts(restarted) == dict(zip(TABLES, (1, 56, 2, 1, 1), strict=True))


@pytest.mark.parametrize(
    "field,value",
    [
        ("title", "Changed title"),
        ("note", "Changed note"),
        ("specification", "Changed specification"),
        ("offering_kind", "goods"),
        ("snapshot_id", "bd-" + "f" * 64),
        ("observation_ids", ["bo-" + "f" * 64]),
    ],
)
def test_same_key_other_intent_conflicts_on_all_paths(
    tmp_path: Path, field: str, value: object
) -> None:
    state = initialized_state(tmp_path)
    ctx, body, source, _result = saved(state)
    changed = body.model_copy(update={field: value})
    with state.read(ctx) as session:
        with pytest.raises(Conflict, match="different intent"):
            session.cases.find_opportunity_replay(changed, ctx)
        with pytest.raises(Conflict):
            session.cases.get_opportunity_operation(
                ctx.idempotency_key, canonical_json_hash(changed), ctx
            )
    with state.write(ctx) as session, pytest.raises(Conflict):
        session.cases.save_opportunity(changed, source, ctx)
    assert counts(state) == dict(zip(TABLES, (1, 1, 2, 1, 1), strict=True))


def test_operation_hash_uses_all_defaults_and_requires_digest_match(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    source, ctx = snapshot(), context()
    body = request(source, specification="", note="")
    with state.write(ctx) as session:
        result = session.cases.save_opportunity(body, source, ctx)
    with state.read(read()) as session:
        assert (
            session.cases.get_opportunity_operation(
                ctx.idempotency_key, canonical_json_hash(body), read()
            )
            == result
        )
        for digest in (canonical_json_hash(body.model_dump(exclude_defaults=True)), "0" * 64):
            with pytest.raises(Conflict):
                session.cases.get_opportunity_operation(ctx.idempotency_key, digest, read())
        with pytest.raises(ContractViolation) as error:
            session.cases.get_opportunity_operation(ctx.idempotency_key, "A" * 64, read())
        assert error.value.to_error_detail().code == "OPPORTUNITY_REQUEST_DIGEST_INVALID"
        with pytest.raises(NotFound):
            session.cases.get_opportunity_operation(
                "unknown-key", canonical_json_hash(body), read()
            )


def test_old_case_key_namespace_is_distinct(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    ctx = context()
    with state.write(ctx) as session:
        old = session.cases.create(
            CreateCaseRequest(title="Old R1", purpose_code="investigation"), ctx
        )
        session.cases.add_note(old.case_id, AddCaseNoteRequest(body="Old R1 note"), ctx)
    with state.read(read()) as session, pytest.raises(NotFound):
        session.cases.get_opportunity_operation(ctx.idempotency_key, "0" * 64, read())
    _, body, _, result = saved(state)
    assert result.case_id != old.case_id
    with state.read(read()) as session:
        with pytest.raises(NotFound):
            session.cases.get_opportunity(old.case_id, read())
        assert (
            session.cases.get_opportunity_operation(
                ctx.idempotency_key, canonical_json_hash(body), read()
            )
            == result
        )


def test_namespaced_hash_cannot_alias_a_prefixed_r1_string_key(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    ctx, source = context(), snapshot()
    body = request(source)
    prefixed = context(
        "opportunity:"
        + canonical_json_hash({"operation": "save_opportunity/1", "key": ctx.idempotency_key})
    )
    with state.write(prefixed) as session:
        old = session.cases.create(
            CreateCaseRequest(
                title=body.title,
                description="Public procurement source observations; no entity promotion.",
                purpose_code=OPPORTUNITY_PURPOSE,
                classification="sensitive",
            ),
            prefixed,
        )
    with state.write(ctx) as session:
        result = session.cases.save_opportunity(body, source, ctx)
    assert result.case_id != old.case_id
    with state.read(read()) as session:
        assert session.cases.get(old.case_id, read()).version == 0


def test_replay_rejects_a_different_supplied_snapshot(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    ctx, body, _source, _result = saved(state)
    with state.write(ctx) as session, pytest.raises(Conflict):
        session.cases.save_opportunity(body, snapshot(stage="processes"), ctx)
    assert counts(state) == dict(zip(TABLES, (1, 1, 2, 1, 1), strict=True))


def test_cross_tenant_and_context_scope_including_same_key(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    ctx, body, source, result = saved(state)
    other = context(tenant_id="tenant-b", principal_id="admin-b")
    with state.read(other) as session:
        assert session.cases.find_opportunity_replay(body, other) is None
        with pytest.raises(NotFound):
            session.cases.get_opportunity(result.case_id, other)
        with pytest.raises(NotFound):
            session.cases.get_opportunity_operation(
                ctx.idempotency_key, canonical_json_hash(body), other
            )
        with pytest.raises(Forbidden):
            session.cases.get_opportunity(result.case_id, read())
    spoofed = other.model_copy(update={"principal_id": "admin-a"})
    with state.read(spoofed) as session, pytest.raises(Forbidden):
        session.cases.find_opportunity_replay(body, spoofed)
    with state.write(other) as session:
        second = session.cases.save_opportunity(body, source, other)
    assert second.tenant_id == "tenant-b" and second.case_id != result.case_id
    assert second.evidence_sha256 == result.evidence_sha256  # DTO hash excludes tenant/IDs/time
    with state.read(other) as session:
        assert (
            session.cases.get_opportunity_operation(
                other.idempotency_key, canonical_json_hash(body), other
            )
            == second
        )


@pytest.mark.parametrize("missing", ["case:create", "case:read", "case:write"])
def test_save_and_replay_require_all_permissions_even_after_success(
    tmp_path: Path, missing: str
) -> None:
    state = initialized_state(tmp_path)
    ctx, body, source, result = saved(state)
    permissions = sorted({"case:create", "case:read", "case:write"} - {missing})
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_principal SET permissions_json = ? WHERE principal_id = ?",
            (canonical_json_dumps(permissions), ctx.principal_id),
        )
    with state.read(ctx) as session, pytest.raises(Forbidden):
        session.cases.find_opportunity_replay(body, ctx)
    with state.write(ctx) as session, pytest.raises(Forbidden):
        session.cases.save_opportunity(body, source, ctx)
    with state.read(read()) as session:
        if missing == "case:read":
            with pytest.raises(Forbidden):
                session.cases.get_opportunity(result.case_id, read())
            with pytest.raises(Forbidden):
                session.cases.get_opportunity_operation(
                    ctx.idempotency_key, canonical_json_hash(body), read()
                )
        else:
            assert session.cases.get_opportunity(result.case_id, read()) == result
            assert (
                session.cases.get_opportunity_operation(
                    ctx.idempotency_key, canonical_json_hash(body), read()
                )
                == result
            )


def test_no_token_no_scope_revocation_and_wrong_purpose(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    ctx, body, source, result = saved(state)
    anonymous = ReadContext(trace_id="anonymous", tenant_id="tenant-a", roles=["platform_admin"])
    with state.read(anonymous) as session:
        with pytest.raises(Unauthorized):
            session.cases.get_opportunity(result.case_id, anonymous)
        with pytest.raises(Unauthorized):
            session.cases.get_opportunity_operation(
                ctx.idempotency_key, canonical_json_hash(body), anonymous
            )
    wrong = ctx.model_copy(update={"purpose_code": "diligence"})
    with state.write(wrong) as session, pytest.raises(Forbidden):
        session.cases.save_opportunity(body, source, wrong)
    with state.read(wrong) as session, pytest.raises(Forbidden):
        session.cases.find_opportunity_replay(body, wrong)
    with state.read(ctx) as session, pytest.raises(Forbidden):
        session.cases.find_opportunity_replay(
            body, ctx.model_copy(update={"idempotency_key": "other-key"})
        )
    state.bootstrap_tenant("tenant-a", "another-admin")
    another = ctx.model_copy(update={"principal_id": "another-admin"})
    with state.read(another) as session, pytest.raises(Conflict):
        session.cases.find_opportunity_replay(body, another)
    with state.read(another) as session:
        assert (
            session.cases.get_opportunity_operation(
                ctx.idempotency_key, canonical_json_hash(body), another
            )
            == result
        )
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_principal SET active = 0 WHERE principal_id = ?", (ctx.principal_id,)
        )
    with state.read(ctx) as session, pytest.raises(Unauthorized):
        session.cases.find_opportunity_replay(body, ctx)
    with state.read(read()) as session, pytest.raises(Unauthorized):
        session.cases.get_opportunity_operation(
            ctx.idempotency_key, canonical_json_hash(body), read()
        )


def test_quarantine_blocks_replay_reconciliation_and_read_before_conflict(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    ctx, body, source, result = saved(state)
    quarantine = context("quarantine-operation", purpose_code="case_quarantine")
    with state.write(quarantine) as session:
        event = session.case_quarantine.set(
            result.case_id,
            quarantine,
            expected_version=3,
            reason_code="TEST_EXCLUDED",
            expected_event_id=None,
        )
    with state.read(ctx) as session:
        for intent in (body, body.model_copy(update={"title": "Changed"})):
            with pytest.raises(NotFound):
                session.cases.find_opportunity_replay(intent, ctx)
        with pytest.raises(NotFound):
            session.cases.get_opportunity(result.case_id, ctx)
        for digest in (canonical_json_hash(body), "0" * 64):
            with pytest.raises(NotFound):
                session.cases.get_opportunity_operation(ctx.idempotency_key, digest, ctx)
    with state.write(ctx) as session, pytest.raises(NotFound):
        session.cases.save_opportunity(body, source, ctx)
    with state.write(quarantine) as session:
        session.case_quarantine.set(
            result.case_id,
            quarantine,
            expected_version=3,
            reason_code="TEST_RESTORED",
            expected_event_id=event["event_id"],
            restore=True,
        )
    with state.read(ctx) as session:
        assert session.cases.find_opportunity_replay(body, ctx) == result


@pytest.mark.parametrize("failure_table", TABLES)
def test_each_insert_failure_rolls_back_even_if_caught_then_retry(
    tmp_path: Path, failure_table: str
) -> None:
    state = initialized_state(tmp_path)
    source, ctx = snapshot(), context()
    body = request(source)
    with state._database.connection() as db:
        db.execute(
            f"CREATE TRIGGER injected_failure BEFORE INSERT ON {failure_table} "
            "BEGIN SELECT RAISE(ABORT, 'TEST_INJECTED_FAILURE'); END"
        )
    with state.write(ctx) as session:
        with pytest.raises(sqlite3.IntegrityError, match="TEST_INJECTED_FAILURE"):
            session.cases.save_opportunity(body, source, ctx)
        # Commit after catching: the nested command must still have rolled back completely.
    assert counts(state) == dict.fromkeys(TABLES, 0)
    with state._database.connection() as db:
        db.execute("DROP TRIGGER injected_failure")
    with state.read(ctx) as session:
        assert session.cases.find_opportunity_replay(body, ctx) is None
    with state.write(ctx) as session:
        result = session.cases.save_opportunity(body, source, ctx)
    with state.read(ctx) as session:
        assert session.cases.find_opportunity_replay(body, ctx) == result


def test_outer_transaction_failure_does_not_leave_receipt(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    source, ctx = snapshot(), context()
    body = request(source)
    with pytest.raises(RuntimeError, match="outer failure"), state.write(ctx) as session:
        session.cases.save_opportunity(body, source, ctx)
        raise RuntimeError("outer failure")
    assert counts(state) == dict.fromkeys(TABLES, 0)
    with state.read(ctx) as session:
        assert session.cases.find_opportunity_replay(body, ctx) is None


def test_partial_subject_failure_preserves_outer_work_but_no_partial_opportunity(
    tmp_path: Path,
) -> None:
    state = initialized_state(tmp_path)
    source, ctx = snapshot(), context()
    body = request(source)
    with state._database.connection() as db:
        db.execute(
            "CREATE TRIGGER fail_second_subject BEFORE INSERT ON cases_case_subject "
            "WHEN (SELECT count(*) FROM cases_case_subject WHERE case_id = NEW.case_id) = 1 "
            "BEGIN SELECT RAISE(ABORT, 'TEST_SECOND_SUBJECT'); END"
        )
    with state.write(ctx) as session:
        old = session.cases.create(CreateCaseRequest(title="Outer work", purpose_code="test"), ctx)
        with pytest.raises(sqlite3.IntegrityError, match="TEST_SECOND_SUBJECT"):
            session.cases.save_opportunity(body, source, ctx)
    assert counts(state) == dict(zip(TABLES, (1, 0, 0, 0, 0), strict=True))
    with state.read(read()) as session:
        assert session.cases.get(old.case_id, read()) == old


def test_no_write_session_and_closed_session(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    ctx, body, source, result = saved(state)
    with state.read(ctx) as session:
        with pytest.raises(ContractViolation) as error:
            session.cases.save_opportunity(body, source, ctx)
        assert error.value.to_error_detail().code == "READ_SESSION_MUTATION"
    for action in (
        lambda: session.cases.find_opportunity_replay(body, ctx),
        lambda: session.cases.get_opportunity(result.case_id, ctx),
        lambda: session.cases.get_opportunity_operation(
            ctx.idempotency_key, canonical_json_hash(body), ctx
        ),
    ):
        with pytest.raises(ContractViolation) as error:
            action()
        assert error.value.to_error_detail().code == "SESSION_CLOSED"


@pytest.mark.parametrize(
    "invalid", ["snapshot_id", "selection", "nested_snapshot", "intent", "extra", "rows"]
)
def test_invalid_or_constructed_dtos_fail_without_writes(tmp_path: Path, invalid: str) -> None:
    state = initialized_state(tmp_path)
    source, ctx = snapshot(), context()
    body = request(source)
    if invalid == "snapshot_id":
        body = body.model_copy(update={"snapshot_id": "bd-" + "c" * 64})
    elif invalid == "selection":
        body = body.model_copy(update={"observation_ids": ["bo-" + "c" * 64]})
    elif invalid == "nested_snapshot":
        source.rows[0].buyer_name = "Changed without rehash"
    elif invalid == "intent":
        body.observation_ids = [body.observation_ids[0]] * 2
    elif invalid == "extra":
        source.scope = source.scope.model_copy(update={"year": 2030})
    else:
        source.rows = source.rows * 20  # bypasses field validation on assignment
    with state.write(ctx) as session, pytest.raises(ContractViolation):
        session.cases.save_opportunity(body, source, ctx)
    assert counts(state) == dict.fromkeys(TABLES, 0)


def test_one_mib_utf8_limit_including_full_envelope(tmp_path: Path) -> None:
    assert (
        len(_bounded_json("a" * (MAX_OPPORTUNITY_EVIDENCE_BYTES - 2)).encode())
        == MAX_OPPORTUNITY_EVIDENCE_BYTES
    )
    assert (
        len(_bounded_json("é" * ((MAX_OPPORTUNITY_EVIDENCE_BYTES - 2) // 2)).encode())
        == MAX_OPPORTUNITY_EVIDENCE_BYTES
    )
    with pytest.raises(ContractViolation) as error:
        _bounded_json("a" * (MAX_OPPORTUNITY_EVIDENCE_BYTES - 1))
    assert error.value.to_error_detail().code == "OPPORTUNITY_EVIDENCE_TOO_LARGE"
    state = initialized_state(tmp_path)
    ctx, source = context(), snapshot(count=50, description="é" * 12000)
    assert len(canonical_json_dumps(source)) < MAX_OPPORTUNITY_EVIDENCE_BYTES
    assert len(canonical_json_dumps(source).encode()) > MAX_OPPORTUNITY_EVIDENCE_BYTES
    with state.write(ctx) as session, pytest.raises(ContractViolation) as error:
        session.cases.save_opportunity(request(source), source, ctx)
    assert error.value.to_error_detail().code == "OPPORTUNITY_EVIDENCE_TOO_LARGE"
    assert counts(state) == dict.fromkeys(TABLES, 0)
    source = snapshot(count=50, description="a" * 12000)
    with state.write(ctx) as session:
        result = session.cases.save_opportunity(request(source), source, ctx)
    with state._database.connection() as db:
        db.execute("DROP TRIGGER cases_opportunity_no_update")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
            db.execute(
                "UPDATE cases_opportunity_evidence SET payload_json = ? WHERE case_id = ?",
                (canonical_json_dumps("é" * MAX_OPPORTUNITY_EVIDENCE_BYTES), result.case_id),
            )


def test_full_envelope_limit_rejects_even_when_snapshot_plus_intent_fits(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    source = snapshot(count=50, description="a" * 12000)
    body = request(source)
    content = {"snapshot": source.model_dump(mode="json"), "intent": body.model_dump(mode="json")}
    # Preserve all DTO character bounds while adding one UTF-8 byte per substituted character.
    remaining = MAX_OPPORTUNITY_EVIDENCE_BYTES - 100 - len(canonical_json_dumps(content).encode())
    for row in content["snapshot"]["rows"]:
        added = min(remaining, len(row["description"]))
        row["description"] = "é" * added + row["description"][added:]
        remaining -= added
    assert remaining == 0
    content["snapshot"]["projection_sha256"] = canonical_json_hash(content["snapshot"]["rows"])
    content["snapshot"]["snapshot_id"] = snapshot_id(content["snapshot"])
    content["intent"]["snapshot_id"] = content["snapshot"]["snapshot_id"]
    source = BuyerSnapshot.model_validate(content["snapshot"])
    body = SaveOpportunityRequest.model_validate(content["intent"])
    assert len(canonical_json_dumps(content).encode()) == MAX_OPPORTUNITY_EVIDENCE_BYTES - 100
    ctx = context()
    with state.write(ctx) as session, pytest.raises(ContractViolation) as error:
        session.cases.save_opportunity(body, source, ctx)
    assert error.value.to_error_detail().code == "OPPORTUNITY_EVIDENCE_TOO_LARGE"
    assert counts(state) == dict.fromkeys(TABLES, 0)


@pytest.mark.parametrize(
    "table,id_column",
    [
        ("cases_opportunity_evidence", "case_id"),
        ("cases_case_note", "note_id"),
        ("cases_case_subject", "case_subject_id"),
        ("audit_audit_event", "audit_event_id"),
    ],
)
def test_evidence_and_bound_artifacts_reject_update_delete_and_replace(
    tmp_path: Path, table: str, id_column: str
) -> None:
    state = initialized_state(tmp_path)
    saved(state)
    with state._database.connection() as db:
        key = db.execute(f"SELECT {id_column} FROM {table}").fetchone()[0]
        for sql in (
            f"UPDATE {table} SET payload_json = payload_json WHERE {id_column} = ?",
            f"DELETE FROM {table} WHERE {id_column} = ?",
            f"INSERT OR REPLACE INTO {table} SELECT * FROM {table} WHERE {id_column} = ?",
        ):
            with pytest.raises(sqlite3.IntegrityError, match=r"APPEND_ONLY|IMMUTABLE"):
                db.execute(sql, (key,))


@pytest.mark.parametrize(
    "target",
    [
        "snapshot",
        "intent",
        "case_version",
        "saved_at",
        "request_sha256",
        "operation_key_hash",
        "bindings",
        "note",
        "subject",
        "audit",
        "missing_note",
        "missing_subject",
        "missing_audit",
    ],
)
def test_tamper_is_detected_on_all_read_and_replay_paths(tmp_path: Path, target: str) -> None:
    state = initialized_state(tmp_path)
    ctx, body, source, result = saved(state)
    with state._database.connection() as db:
        # Simulate offline corruption, deliberately bypassing SQL immutability in this fixture only.
        for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
            db.execute(f'DROP TRIGGER "{row[0]}"')
        db.execute("PRAGMA foreign_keys = OFF")
        row = db.execute("SELECT * FROM cases_opportunity_evidence").fetchone()
        payload = json.loads(row["payload_json"])
        if target in {"snapshot", "intent", "case_version", "saved_at"}:
            if target == "snapshot":
                payload["snapshot"]["rows"][0]["buyer_name"] = "Tampered"
            elif target == "intent":
                payload["intent"]["note"] = "Tampered"
            elif target == "case_version":
                payload["case_version"] = 1
            else:
                payload["saved_at"] = "different"
            db.execute(
                "UPDATE cases_opportunity_evidence SET payload_json = ?",
                (canonical_json_dumps(payload),),
            )
        elif target in {"request_sha256", "operation_key_hash"}:
            db.execute(f"UPDATE cases_opportunity_evidence SET {target} = ?", ("f" * 64,))
        elif target == "bindings":
            bindings = json.loads(row["bindings_json"])
            bindings["subjects"].reverse()
            db.execute(
                "UPDATE cases_opportunity_evidence SET bindings_json = ?",
                (canonical_json_dumps(bindings),),
            )
        else:
            table = {
                "note": "cases_case_note",
                "subject": "cases_case_subject",
                "audit": "audit_audit_event",
            }[target.removeprefix("missing_")]
            if target.startswith("missing_"):
                db.execute(f"DELETE FROM {table}")
            else:
                db.execute(f"UPDATE {table} SET payload_json = '{{}}'")
    with state.read(ctx) as session:
        with pytest.raises(IntegrityFailure) as error:
            session.cases.get_opportunity(result.case_id, ctx)
        assert error.value.to_error_detail().code == "OPPORTUNITY_EVIDENCE_INVALID"
        if target != "operation_key_hash":  # the old key can no longer address a corrupt index
            with pytest.raises(IntegrityFailure):
                session.cases.find_opportunity_replay(body, ctx)
            with pytest.raises(IntegrityFailure):
                session.cases.get_opportunity_operation(
                    ctx.idempotency_key, canonical_json_hash(body), ctx
                )
    if target != "operation_key_hash":
        with state.write(ctx) as session, pytest.raises(IntegrityFailure):
            session.cases.save_opportunity(body, source, ctx)


def test_read_preflight_is_not_reservation_and_two_writers_replay_atomically(
    tmp_path: Path,
) -> None:
    state = initialized_state(tmp_path)
    ctx, source = context(), snapshot()
    body = request(source)
    with state.read(ctx) as session:
        assert session.cases.find_opportunity_replay(body, ctx) is None
        with pytest.raises(NotFound):
            session.cases.get_opportunity_operation(
                ctx.idempotency_key, canonical_json_hash(body), ctx
            )

    def write(trace: str) -> OpportunityCaseEvidence:
        attempt = ctx.model_copy(update={"trace_id": trace})
        with state.write(attempt) as session:
            return session.cases.save_opportunity(body, source, attempt)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(write, ["writer-one", "writer-two"]))
    assert first == second
    assert counts(state) == dict(zip(TABLES, (1, 1, 2, 1, 1), strict=True))
    with state.read(read()) as session:
        assert (
            session.cases.get_opportunity_operation(
                ctx.idempotency_key, canonical_json_hash(body), read()
            )
            == first
        )


def test_additive_migration_preserves_previous_schema_digests_and_cases(tmp_path: Path) -> None:
    old_migrations = tmp_path / "old-migrations"
    old_migrations.mkdir()
    for path in sorted(MIGRATIONS.glob("p05_000[123]__*.sql")):
        shutil.copyfile(path, old_migrations / path.name)
    state = make_state(tmp_path, migrations_dir=old_migrations)
    state.initialize()
    state.bootstrap_tenant("tenant-a", "admin-a")
    ctx = context()
    with state.write(ctx) as session:
        old_case = session.cases.create(
            CreateCaseRequest(title="Pre-opportunity", purpose_code="investigation"), ctx
        )
    with state._database.connection() as db:
        old_digests = [
            tuple(row) for row in db.execute("SELECT * FROM schema_migration ORDER BY migration_id")
        ]
    upgraded = make_state(tmp_path)
    summary = upgraded.initialize()
    assert [item.migration_id for item in summary.applied] == [
        "p05_0004",
        "p05_0005",
        "p05_0006",
        "p05_0007",
        "p05_0008",
        "p05_0009",
        "p05_0010",
        "p05_0011",
        "p05_0012",
        "p05_0013",
        "p05_0014",
        "p05_0015",
        "p05_0016",
        "p05_0017",
        "p05_0018",
        "p05_0019",
        "p05_0020",
        "p05_0021",
        "p05_0022",
        "p05_0023",
        "p05_0024",
        "p05_0025",
        "p05_0026",
        "p05_0027",
        "p05_0028",
        "p05_0029",
        "p05_0030",
        "p05_0031",
        "p05_0032",
        "p05_0033",
        "p05_0034",
        "p05_0035",
        "p05_0036",
        "p05_0037",
        "p05_0038",
        "p05_0039",
    ]
    with upgraded._database.connection() as db:
        assert [
            tuple(row)
            for row in db.execute(
                "SELECT * FROM schema_migration WHERE migration_id < 'p05_0004' "
                "ORDER BY migration_id"
            )
        ] == old_digests
    with upgraded.read(read()) as session:
        assert session.cases.get(old_case.case_id, read()) == old_case
    assert upgraded.integrity_check().status == "pass"
