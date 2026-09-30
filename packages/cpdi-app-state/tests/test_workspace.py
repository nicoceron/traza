"""Isolated draft and case-library persistence tests; fixtures never enter the product."""

import sqlite3
from datetime import date, timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_workflows import body as work_body, create, save

from cpdi_contracts import (
    AddCaseSubjectRequest,
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    CreateCaseRequest,
    DependencyUnavailable,
    Forbidden,
    MutationContext,
    NotFound,
    canonical_json_hash,
)
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.workflows import WorkDecision, WorkTask
from cpdi_contracts.workspace import (
    DiscardDraft,
    DraftTarget,
    LibraryFilters,
    SaveDraft,
    draft_id_for,
)

SELECTION = {"kind": "shortlist", "candidate_ids": ["company-candidate-" + "a" * 64]}


def new_target(selection=SELECTION):
    return DraftTarget(
        kind="new_case",
        form="workflow",
        work_kind=selection["kind"],
        selection_sha256=canonical_json_hash(selection),
    )


def draft(target, version=0, text="Private isolated specification", base=None, selection=None):
    payload = {"title": "Isolated draft", "content": {"note": text}}
    if target.kind == "new_case" and target.form == "workflow":
        payload["selection"] = selection or SELECTION
    return SaveDraft(target=target, expected_version=version, base_revision=base, payload=payload)


def save_draft(state, request, key, principal="admin-a", tenant="tenant-a"):
    ctx = mutation(tenant=tenant, principal=principal, key=key)
    with state.write(ctx) as session:
        return session.drafts.save(draft_id_for(request.target), request, ctx)


def analyst(state, roles=("analyst",)):
    ctx = mutation(key="issue-" + "-".join(roles))
    with state.write(ctx) as session:
        return session.principals.create_api_client(
            CreateApiClientRequest(tenant_id="tenant-a", display_name="Isolated", roles=roles),
            ctx,
        ).client.api_client_id


def test_draft_versions_replay_restart_discard_and_hash_only_receipts(tmp_path):
    state = initialized_state(tmp_path)
    target = new_target()
    first = save_draft(state, draft(target), "draft-save-0001")
    assert first.version == 1 and first.action == "save"
    assert save_draft(state, draft(target), "draft-save-0001") == first
    with pytest.raises(Conflict, match="another window"):
        save_draft(state, draft(target, text="Second tab"), "draft-save-0002")
    with pytest.raises(Conflict, match="differs"):
        save_draft(state, draft(target, 1, text="Changed intent"), "draft-save-0001")
    second = save_draft(state, draft(target, 1, text="Updated private text"), "draft-save-0003")
    state = make_state(tmp_path)
    state.initialize()
    state._id_factory.value = 10_000  # the isolated id sequence restarts with the process
    with state.read(read()) as session:
        record = session.drafts.get(first.draft_id, read())
        assert record.version == 2 and record.previous_sha256 == first.sha256
        assert record.payload["content"]["note"] == "Updated private text"
        assert record.sha256 == second.sha256
        assert [item.draft_id for item in session.drafts.list(read()).items] == [first.draft_id]
    ctx = mutation(key="draft-discard-0001")
    with state.write(ctx) as session:
        with pytest.raises(Conflict):
            session.drafts.discard(first.draft_id, DiscardDraft(expected_version=1), ctx)
    ctx = mutation(key="draft-discard-0002")
    with state.write(ctx) as session:
        gone = session.drafts.discard(first.draft_id, DiscardDraft(expected_version=2), ctx)
        assert session.drafts.discard(first.draft_id, DiscardDraft(expected_version=2), ctx) == gone
    with state.read(read()) as session:
        with pytest.raises(NotFound):
            session.drafts.get(first.draft_id, read())
        digest = canonical_json_hash(
            {
                "action": "discard",
                "draft_id": first.draft_id,
                "body": {"expected_version": 2},
            }
        )
        assert session.drafts.operation("draft-discard-0002", digest, read()) == gone
        assert session.audit.verify_chain("tenant-a").status == "pass"
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        receipts = " ".join(
            row[0] for row in db.execute("SELECT receipt_json FROM workspace_draft_operation")
        )
        assert "Private isolated" not in receipts and "Updated private" not in receipts
        assert db.execute("SELECT count(*) FROM workspace_draft").fetchone()[0] == 0
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM workspace_draft_operation")
    # A new draft starts from version one after an explicit discard.
    assert save_draft(state, draft(target), "draft-save-0004").version == 1


def test_drafts_are_actor_tenant_and_target_scoped(tmp_path):
    state = initialized_state(tmp_path)
    target = new_target()
    saved = save_draft(state, draft(target), "scoped-save-0001")
    other = analyst(state)
    with state.read(read(principal=other)) as session:
        with pytest.raises(NotFound):
            session.drafts.get(saved.draft_id, read(principal=other))
        assert session.drafts.list(read(principal=other)).items == []
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.drafts.get(saved.draft_id, read("tenant-b", "admin-b"))
    viewer = analyst(state, ("viewer",))
    with pytest.raises(Forbidden):
        save_draft(state, draft(target), "viewer-save-0001", principal=viewer)
    mismatch = draft(target)
    ctx = mutation(key="mismatch-save-0001")
    with state.write(ctx) as session:
        with pytest.raises(ContractViolation, match="identity"):
            session.drafts.save("draft-" + "0" * 40, mismatch, ctx)
    with pytest.raises(ValueError, match="SELECTION"):
        draft(target, selection={"kind": "shortlist", "candidate_ids": []})
    with pytest.raises(ValueError, match="TARGET"):
        DraftTarget(kind="case_revision", form="workflow")
    with pytest.raises(ValueError, match="TOO_LARGE"):
        SaveDraft(
            target=DraftTarget(kind="new_case", form="case_note"),
            expected_version=0,
            payload={"title": "Large", "body": "x" * 50_000},
        )
    with pytest.raises(ValueError, match="TYPE"):
        SaveDraft(
            target=DraftTarget(kind="new_case", form="case_note"),
            expected_version=0,
            payload={"title": "Fraction", "body": "", "value": 1.5},
        )


def test_case_revision_draft_binds_retained_revision_and_lifecycle(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    target = DraftTarget(kind="case_revision", form="workflow", case_id=work.case_id)
    with pytest.raises(ContractViolation, match="retained case revision"):
        save_draft(state, draft(target, base=2), "revision-save-0001")
    saved = save_draft(state, draft(target, base=1), "revision-save-0002")
    changed = work.content.model_copy(deep=True)
    changed.note = "Another reviewer saved a newer revision"
    save(state, work, changed)
    with state.read(read()) as session:
        record = session.drafts.get(saved.draft_id, read())
        # The draft keeps its base; the caller must show the conflict, never merge.
        assert record.base_revision == 1
        assert session.workflows.get(work.case_id, read()).revision == 2
    ctx = mutation(key="restrict-draft-case")
    with state.write(ctx) as session:
        session.lifecycle.update(
            work.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Restricted during a private review",
            ),
            ctx,
        )
    with state.read(read()) as session:
        with pytest.raises(NotFound):
            session.drafts.get(saved.draft_id, read())
        assert session.drafts.list(read()).items == []


def test_expiry_hides_and_purges_private_text_with_bounded_actor_limit(tmp_path):
    state = initialized_state(tmp_path)
    note = DraftTarget(kind="new_case", form="case_note")
    request = SaveDraft(
        target=note, expected_version=0, payload={"title": "Note", "body": "Private note"}
    )
    saved = save_draft(state, request, "expiry-save-0001")
    state._clock.value += timedelta(days=7, seconds=1)
    with state.read(read()) as session:
        with pytest.raises(NotFound):
            session.drafts.get(saved.draft_id, read())
        assert session.drafts.list(read()).items == []
    state.register_internal_service("draft-purger")
    ctx = MutationContext(
        trace_id="trace-test",
        principal_id="draft-purger",
        purpose_code="draft_purge",
        idempotency_key="purge-expired-drafts",
    )
    with state.write(ctx) as session:
        result = session.drafts.purge_expired(ctx)
        assert (result.purged, result.remaining) == (1, False)
    with pytest.raises(Forbidden):
        with state.write(mutation(key="tenant-purge-attempt")) as session:
            session.drafts.purge_expired(mutation(key="tenant-purge-attempt"))
    for number in range(50):
        selection = {"kind": "market", "query": f"isolated-{number}"}
        target = new_target(selection)
        save_draft(state, draft(target, selection=selection), f"limit-save-{number:04d}")
    selection = {"kind": "market", "query": "one-too-many"}
    with pytest.raises(Conflict, match="older draft"):
        save_draft(state, draft(new_target(selection), selection=selection), "limit-save-over")
    with state.read(read()) as session:
        page = session.drafts.list(read(), limit=20)
        second = session.drafts.list(read(), limit=40, cursor=page.next_cursor)
        assert len({i.draft_id for i in page.items + second.items}) == 50
        assert second.next_cursor is None


def library(state, principal="admin-a", **filters):
    with state.read(read(principal=principal)) as session:
        return session.case_library.list(LibraryFilters(**filters), read(principal=principal))


def test_library_filters_complete_set_and_subject_text(tmp_path):
    state = initialized_state(tmp_path)
    member = analyst(state)
    relationship = create(state)
    shortlist = create(state, work_body("shortlist"), key="library-shortlist")
    ctx = mutation(key="library-plain-case")
    with state.write(ctx) as session:
        plain = session.cases.create(
            CreateCaseRequest(
                title="Plain analyst note",
                description="Isolated",
                purpose_code="investigation",
                classification="standard",
            ),
            ctx,
        )
        session.cases.add_subject(
            plain.case_id,
            AddCaseSubjectRequest(
                subject_type="free_text", label="Proveedor Aislado SAS", reason="Isolated test"
            ),
            ctx,
        )
    content = relationship.content.model_copy(deep=True)
    content.tasks = [
        WorkTask(task_id="collect", title="Collect", owner=member, due_date=date(2026, 8, 1))
    ]
    content.decision = WorkDecision(disposition="needs_information", rationale="Pending evidence")
    relationship = save(state, relationship, content)
    assert {i.case_id for i in library(state).items} == {
        relationship.case_id,
        shortlist.case_id,
        plain.case_id,
    }
    assert [i.case_id for i in library(state, kind="case").items] == [plain.case_id]
    assert [i.case_id for i in library(state, query="aislado").items] == [plain.case_id]
    assert [i.case_id for i in library(state, assignee=member).items] == [relationship.case_id]
    assigned = library(state, principal=member, assignee=member).items[0]
    assert assigned.assigned_to_me and assigned.open_tasks == 1
    assert [i.case_id for i in library(state, disposition="needs_information").items] == [
        relationship.case_id
    ]
    assert [i.case_id for i in library(state, reviewer="admin-a").items] == [relationship.case_id]
    assert library(state, owner=member).items == []
    assert library(state, review="complete").items == []
    item = next(i for i in library(state).items if i.case_id == shortlist.case_id)
    assert item.kind == "shortlist" and item.subjects and item.decided_by is None
    # Relationship work without a published policy lacks required evidence; notes are N/A.
    assert [i.case_id for i in library(state, freshness="missing").items] == [relationship.case_id]
    assert [i.case_id for i in library(state, freshness="current").items] == [shortlist.case_id]
    assert library(state, updated_from=date(2030, 1, 1)).items == []
    with pytest.raises(ValueError, match="NOT_APPLICABLE"):
        LibraryFilters(kind="case", owner="admin-a")
    with state.read(read("tenant-b", "admin-b")) as session:
        assert session.case_library.list(LibraryFilters(), read("tenant-b", "admin-b")).items == []


def test_library_paging_is_snapshot_stable_and_scope_bound(tmp_path):
    state = initialized_state(tmp_path)
    created = [create(state, key=f"library-page-{n:03d}") for n in range(23)]
    with state.read(read()) as session:
        first = session.case_library.list(LibraryFilters(), read(), limit=10)
    changed = created[0].content.model_copy(deep=True)
    changed.note = "Revised while another page is open"
    save(state, created[0], changed)
    seen, cursor = [item.case_id for item in first.items], first.next_cursor
    with state.read(read()) as session:
        while cursor:
            page = session.case_library.list(LibraryFilters(), read(), limit=10, cursor=cursor)
            seen.extend(item.case_id for item in page.items)
            cursor = page.next_cursor
        assert len(seen) == len(set(seen)) == 23
        with pytest.raises(ContractViolation, match="cursor"):
            session.case_library.list(
                LibraryFilters(query="other"), read(), cursor=first.next_cursor
            )
    state._clock.value += timedelta(hours=2)
    with state.read(read()) as session:
        with pytest.raises(ContractViolation, match="expired"):
            session.case_library.list(LibraryFilters(), read(), cursor=first.next_cursor)


def test_library_reports_incomplete_index_instead_of_partial_results(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        db.execute("DROP TRIGGER review_queue_task_no_delete")
        db.execute("DROP TRIGGER review_queue_evidence_no_delete")
        db.execute("DROP TRIGGER review_queue_projection_no_delete")
        db.execute("DELETE FROM review_queue_task")
        db.execute("DELETE FROM review_queue_evidence")
        db.execute("DELETE FROM review_queue_projection WHERE case_id=?", (work.case_id,))
    with pytest.raises(DependencyUnavailable, match="indexed"):
        library(state)
