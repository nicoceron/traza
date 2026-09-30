"""Tenant-private lists against isolated P05 state; every record is a test-only fixture."""

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest
from test_app_state import NOW, initialized_state, make_state, mutation as base_mutation, read
from test_policies import content as policy_content, publish

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    Forbidden,
    IntegrityFailure,
    NotFound,
    canonical_json_hash,
)
from cpdi_contracts.policy import ApplyPolicyRequest
from cpdi_contracts.private_lists import (
    ChangePrivateList,
    CreatePrivateList,
    EditEntry,
    EntryDraft,
    EntrySearch,
    ImportCommit,
    ImportOptions,
    ListMetadata,
    RunPrivateLists,
    nit_check_digit,
)
from cpdi_contracts.review_queue import QueueFilters
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkEvidence,
    WorkScope,
)


def mutation(key="mutation", **kwargs):
    return base_mutation(key="plist-test-" + key, **kwargs)


SUBJECT = "company-candidate-" + "b" * 64
NIT = "900123456"
NAME = "Isolated Test Company S.A.S."


def metadata(**overrides):
    return ListMetadata.model_validate(
        {
            "name": "Proveedores vetados de prueba",
            "purpose_code": "supplier_exclusion",
            "legal_basis": "Registro interno aislado para pruebas; no es un dato real.",
            "owner_id": "admin-a",
            "review_cadence_days": 90,
            "retain_until": "2027-12-31",
            **overrides,
        }
    )


def create_list(state, key="create-list", principal="admin-a", tenant="tenant-a", **overrides):
    context = mutation(key=key, principal=principal, tenant=tenant)
    owner = {"owner_id": principal} if principal != "admin-a" else {}
    with state.write(context) as session:
        return session.private_lists.create(
            CreatePrivateList(metadata=metadata(**owner, **overrides), reason="Lista aislada"),
            context,
        ).list


def edit(state, head, key, principal="admin-a", **entry):
    context = mutation(key=key, principal=principal)
    removal = entry.pop("remove", None)
    body = (
        EditEntry(
            expected_version=head.content_version,
            action="remove",
            entry_id=removal,
            reason="Retirada de prueba",
        )
        if removal
        else EditEntry(
            expected_version=head.content_version,
            action="upsert",
            entry_id=entry.pop("entry_id", None),
            entry=EntryDraft(**{"category": "Incumplimiento de prueba", **entry}),
            reason="Edición de prueba",
        )
    )
    with state.write(context) as session:
        return session.private_lists.edit(head.list_id, body, context)


def entries(state, head, principal="admin-a", **search):
    context = read(principal=principal)
    with state.read(context) as session:
        return session.private_lists.search(head.list_id, EntrySearch(**search), context)


def preview(state, head, text, **options):
    context = read()
    with state.read(context) as session:
        return session.private_lists.preview_import(
            head.list_id,
            ImportOptions(expected_version=head.content_version, csv_text=text, **options),
            context,
        )


def commit(state, head, text, result, key="commit-import", **options):
    context = mutation(key=key)
    with state.write(context) as session:
        return session.private_lists.commit_import(
            head.list_id,
            ImportCommit(
                expected_version=head.content_version,
                csv_text=text,
                mapping=result.mapping,
                preview_sha256=result.preview_sha256,
                reason="Importación de prueba",
                **options,
            ),
            context,
        )


def api_client(state, role, key):
    context = mutation(key=key)
    with state.write(context) as session:
        return session.principals.create_api_client(
            CreateApiClientRequest(tenant_id="tenant-a", display_name=f"Test {role}", roles=[role]),
            context,
        ).client.api_client_id


def directory(declared=True):
    payload = {
        "candidate_id": SUBJECT,
        "name": NAME,
        "identifier_masked": "******" + NIT[-3:],
        "identifier_scheme": "NIT_CO_BASE",
        "check_digit": nit_check_digit(NIT) if declared else None,
        "check_digit_status": "source_declared_checksum_valid"
        if declared
        else "not_declared_by_source",
        "identity_status": "source_observation_not_canonical",
    }
    return WorkEvidence(
        evidence_id="directory-subject",
        kind="directory",
        source_identity=SUBJECT,
        source_revision="test-r1",
        observed_at=datetime(2026, 8, 27, tzinfo=UTC),
        complete=True,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )


def case_with_list_policy(state, head, requirement="required", declared=True):
    check = {
        "check_id": "private-list-" + head.list_id,
        "source_id": head.list_id,
        "label": "Lista privada del cliente",
        "requirement": requirement,
        "collection": "private_list",
        "freshness_hours": 24,
        "rationale": "Requisito aislado de prueba; no es una regla legal",
    }
    context = mutation(key="create-list-policy")
    with state.write(context) as session:
        draft = session.policies.create(policy_content(checks=[check]), context)
    policy = publish(state, draft, key="publish-list-policy")
    context = mutation(key="create-list-case")
    with state.write(context) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="relationship",
                title="Isolated list review",
                candidate_ids=[SUBJECT],
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(
                        question="Review", geography="National", as_of=date(2026, 8, 27)
                    ),
                ),
            ),
            [directory(declared)],
            context,
        )
    context = mutation(key="apply-list-policy")
    with state.write(context) as session:
        return session.workflows.apply_policy(
            work.case_id,
            ApplyPolicyRequest(
                expected_revision=work.revision,
                policy_id=policy.policy_id,
                policy_revision=policy.revision,
                policy_sha256=policy.sha256,
            ),
            context,
        )


def run_lists(state, work, key, principal="admin-a", **subject):
    context = mutation(key=key, principal=principal)
    value = {"candidate_id": SUBJECT, "name": NAME, "nit_base": NIT, **subject}
    with state.write(context) as session:
        return session.workflow_private_lists.capture_private_lists(
            work.case_id, RunPrivateLists(expected_revision=work.revision), value, context
        )


def uses(state, work):
    context = read()
    with state.read(context) as session:
        return session.private_lists.use_states("tenant-a", work.content, work.evidence)


def test_lifecycle_versions_restart_replay_and_immutable_storage(tmp_path):
    state = initialized_state(tmp_path)
    head = create_list(state)
    assert (head.revision, head.content_version, head.status) == (1, 0, "active")
    assert head.review_due_on == NOW.date() + timedelta(days=90)
    first = edit(state, head, "add-one", identifier="900.123.456", primary_name="Otra  Empresa")
    assert (first.list.content_version, first.version.added) == (1, 1)
    assert (
        edit(state, head, "add-one", identifier="900.123.456", primary_name="Otra  Empresa")
        == first
    )
    with pytest.raises(Conflict, match="reopen"):
        edit(state, head, "stale-add", primary_name="Tercera Empresa")
    second = edit(state, first.list, "add-two", primary_name="Tercera Empresa", aliases=["T3"])
    page = entries(state, second.list)
    assert [e.content.primary_name for e in page.items] == ["Otra Empresa", "Tercera Empresa"]
    stored = page.items[0].content.identifier
    assert (stored.value, stored.check_digit, stored.check_digit_status) == (
        NIT,
        nit_check_digit(NIT),
        "calculated_not_declared",
    )
    removed = edit(state, second.list, "remove-one", remove=page.items[0].entry_id)
    assert (removed.version.removed, removed.list.active_entries) == (1, 1)
    state = make_state(tmp_path)
    state.initialize()
    context = read()
    with state.read(context) as session:
        repo = session.private_lists
        assert repo.get(head.list_id, context) == removed.list
        assert [v.version for v in repo.versions(head.list_id, context).items] == [3, 2, 1]
        assert [r.change for r in repo.history(head.list_id, context).items] == [
            "content",
            "content",
            "content",
            "created",
        ]
        history = repo.entry_history(head.list_id, page.items[0].entry_id, context)
        assert [(e.status, e.content is None) for e in history.items] == [
            ("removed", True),
            ("active", False),
        ]
        assert (
            repo.search(head.list_id, EntrySearch(version=2), context).items == page.items
        )  # Historical version remains reproducible for its administrator.
        assert repo.search(head.list_id, EntrySearch(query="t3"), context).items[0].entry_id
        assert repo.search(head.list_id, EntrySearch(query="otra"), context).items == []
        assert session.audit.verify_chain("tenant-a").status == "pass"
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        audit = " ".join(row[0] for row in db.execute("SELECT payload_json FROM audit_audit_event"))
        assert "Otra Empresa" not in audit and NIT not in audit
        for table in (
            "private_list_revision",
            "private_list_version",
            "private_list_entry_revision",
            "private_list_match_key",
            "private_list_operation",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed test table names
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(f"UPDATE {table} SET tenant_id=tenant_id")  # noqa: S608


def test_tampered_entry_fails_closed(tmp_path):
    state = initialized_state(tmp_path)
    head = edit(state, create_list(state), "add", primary_name="Empresa Uno").list
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        db.execute("DROP TRIGGER private_list_entry_no_update")
        db.execute(
            "UPDATE private_list_entry_revision SET payload_json=json_set(payload_json,"
            "'$.content.category','Otra')"
        )
    with pytest.raises(IntegrityFailure):
        entries(state, head)


def test_import_preview_reports_rows_duplicates_normalization_and_binds_commit(tmp_path):
    state = initialized_state(tmp_path)
    head = create_list(state)
    dv = nit_check_digit(NIT)
    other = "800197268"
    text = (
        "NIT;Razón social;Alias;Categoría;Vigente hasta;Observaciones\n"
        f"{NIT[:3]}.{NIT[3:6]}.{NIT[6:]}-{dv};  Empresa   Uno ;E1 | Uno SAS;Fraude;31/12/2027;\n"
        f"{other};Empresa Dos;;;2027-01-01;=HYPERLINK(1)\n"
        f"{NIT}-{(int(dv) + 1) % 10};Empresa Mala;;Fraude;;\n"
        f"{other};Empresa Dos Repetida;;Fraude;;\n"
        ";;;Fraude;;\n"
        "123;Empresa Persona;;Fraude;;\n"
        ";Empresa Vencida;;Fraude;2020-01-01;\n"
        ";Empresa Tres;;Fraude\n"
    )
    proposed = preview(state, head, text, delimiter=";")
    assert proposed.mapping == [
        "identifier",
        "primary_name",
        "alias",
        "category",
        "valid_until",
        "private_note",
    ]
    assert "MAPPING_CONFIRMATION_REQUIRED" in proposed.blockers
    confirmed = preview(
        state, head, text, delimiter=";", mapping=proposed.mapping, default_category="General"
    )
    rows = {row.row: row for row in confirmed.rows}
    assert rows[2].action == "new" and rows[2].primary_name == "Empresa Uno"
    assert {
        "NIT_FORMAT_NORMALIZED",
        "VALID_UNTIL_REFORMATTED",
        "NAME_WHITESPACE_NORMALIZED",
    } <= set(rows[2].notes)
    assert rows[3].errors == ["ROW_DUPLICATE_KEY"] and rows[5].errors == ["ROW_DUPLICATE_KEY"]
    assert "FORMULA_PREFIX_NEUTRALIZED_ON_EXPORT" in rows[3].notes
    assert rows[4].errors == ["ROW_DV_MISMATCH"]
    assert rows[6].errors == ["ROW_NAME_REQUIRED"]
    assert rows[7].errors == ["ROW_NIT_OUTSIDE_SCOPE"]
    assert rows[8].errors == ["ROW_VALID_UNTIL_PAST"]
    assert rows[9].errors == ["ROW_COLUMN_COUNT"]
    assert confirmed.counts.model_dump() == {
        "new": 1,
        "update": 0,
        "unchanged": 0,
        "error": 7,
        "remove": 0,
        "notes": 3,
    }
    assert confirmed.blockers == ["ERROR_ROWS_PRESENT"]
    with pytest.raises(ContractViolation, match="cannot be committed"):
        commit(state, head, text, confirmed, delimiter=";", default_category="General")
    with pytest.raises(Conflict, match="after the preview"):
        commit(
            state,
            head,
            text + ";Empresa Cuatro;;Fraude;;\n",
            confirmed,
            key="changed-file",
            delimiter=";",
            default_category="General",
            skip_invalid_rows=True,
        )
    options = dict(delimiter=";", default_category="General", skip_invalid_rows=True)
    result = commit(state, head, text, confirmed, **options)
    assert commit(state, head, text, confirmed, **options) == result
    receipt = result.version.import_receipt
    assert (result.version.added, receipt.skipped_total, receipt.rows_total) == (1, 7, 8)
    assert [s.row for s in receipt.skipped] == [3, 4, 5, 6, 7, 8, 9]
    assert "Empresa" not in json.dumps(receipt.model_dump(mode="json"))
    (entry,) = entries(state, result.list).items
    assert entry.content.aliases == ["E1", "Uno SAS"]
    replace = f"nit,nombre,categoria\n{other},Empresa Dos,Fraude\n"
    shown = preview(state, result.list, replace, mapping=["identifier", "primary_name", "category"])
    assert [r.primary_name for r in shown.removals] == []
    shown = preview(
        state,
        result.list,
        replace,
        mapping=["identifier", "primary_name", "category"],
        mode="replace",
    )
    assert [r.primary_name for r in shown.removals] == ["Empresa Uno"]
    replaced = commit(state, result.list, replace, shown, key="replace", mode="replace")
    assert (replaced.version.added, replaced.version.removed, replaced.list.active_entries) == (
        1,
        1,
        1,
    )
    unchanged = preview(state, replaced.list, replace, mapping=shown.mapping, mode="replace")
    assert unchanged.blockers == ["NO_CHANGES"] and unchanged.counts.unchanged == 1


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("nombre\nEmpresa\x00Uno\n", "PRIVATE_LIST_ENCODING_INVALID"),
        ("nombre\nEmpresa \N{RIGHT-TO-LEFT OVERRIDE}Uno\n", "PRIVATE_LIST_ENCODING_INVALID"),
        ("nombre\nEmpresa \N{REPLACEMENT CHARACTER}\n", "PRIVATE_LIST_ENCODING_INVALID"),
        ("nombre\n" + "A" * 1001 + "\n", "PRIVATE_LIST_IMPORT_SHAPE_INVALID"),
        (",".join(["c"] * 21) + "\n", "PRIVATE_LIST_IMPORT_SHAPE_INVALID"),
        ('nombre\n"sin cierre\n', "PRIVATE_LIST_CSV_INVALID"),
        ("nombre\n" + "Empresa\n" * 5001, "PRIVATE_LIST_IMPORT_TOO_LARGE"),
    ],
)
def test_unsafe_encoding_or_bounds_reject_the_whole_file(tmp_path, text, code):
    state = initialized_state(tmp_path)
    head = create_list(state)
    with pytest.raises(ContractViolation) as caught:
        preview(state, head, text, mapping=["primary_name"], default_category="General")
    assert caught.value.to_error_detail().code == code


def test_unpaired_surrogate_is_rejected_before_parsing():
    with pytest.raises(ValueError, match="string_unicode"):
        ImportOptions(expected_version=0, csv_text="nombre\n" + chr(0xD800) + "\n")


def test_export_neutralizes_formulas_and_round_trips_without_change(tmp_path):
    state = initialized_state(tmp_path)
    head = edit(
        state,
        create_list(state),
        "add-formula",
        primary_name="=Empresa Formula",
        category="+Categoría",
        private_note="@nota",
        identifier=NIT,
    ).list
    context = mutation(key="export-one")
    with state.write(context) as session:
        exported = session.private_lists.export(head.list_id, None, context)
    assert exported.neutralized_cells == 3 and exported.rows == 1
    assert '"\'=Empresa Formula"' in exported.csv and '"\'+Categoría"' in exported.csv
    shown = preview(
        state,
        head,
        exported.csv,
        mapping=[
            "identifier",
            "ignore",
            "primary_name",
            "alias",
            "category",
            "private_note",
            "source_reference",
            "valid_until",
        ],
        mode="replace",
    )
    assert shown.counts.unchanged == 1 and shown.blockers == ["NO_CHANGES"]
    assert "FORMULA_ESCAPE_REMOVED" in shown.rows[0].notes
    with state.read(read()) as session:
        events = session.audit.list_for_object(_resource(head.list_id), _page(), read()).items
    assert events[0].event.event_type == "private_list.exported"


def _resource(list_id):
    from cpdi_contracts import ResourceRef

    return ResourceRef(resource_type="private_list", resource_id=list_id, tenant_id="tenant-a")


def _page():
    from cpdi_contracts import CursorPageRequest

    return CursorPageRequest(limit=5)


def test_administration_reading_and_screening_are_separate_and_tenant_isolated(tmp_path):
    state = initialized_state(tmp_path)
    head = edit(state, create_list(state), "add", primary_name="Empresa Uno", identifier=NIT).list
    analyst = api_client(state, "analyst", "issue-analyst")
    reviewer = api_client(state, "reviewer", "issue-reviewer")
    with pytest.raises(Forbidden):
        entries(state, head, principal=analyst)
    assert len(entries(state, head, principal=reviewer).items) == 1
    with pytest.raises(Forbidden):
        edit(state, head, "reviewer-edit", principal=reviewer, primary_name="Otra")
    with pytest.raises(Forbidden):
        create_list(state, key="analyst-create", principal=analyst)
    other = create_list(state, key="tenant-b-list", principal="admin-b", tenant="tenant-b")
    context = read(tenant="tenant-b", principal="admin-b")
    with state.read(context) as session:
        with pytest.raises(NotFound):
            session.private_lists.get(head.list_id, context)
        with pytest.raises(NotFound):
            session.private_lists.search(head.list_id, EntrySearch(), context)
        assert [item.list_id for item in session.private_lists.list(context).items] == [
            other.list_id
        ]
    context = mutation(tenant="tenant-b", principal="admin-b", key="foreign-policy")
    foreign = {
        "check_id": "private-list-" + head.list_id,
        "source_id": head.list_id,
        "label": "Lista ajena",
        "requirement": "required",
        "collection": "private_list",
        "freshness_hours": 24,
        "rationale": "Intento de prueba entre espacios",
    }
    with state.write(context) as session:
        with pytest.raises(ContractViolation, match="active private list"):
            session.policies.create(policy_content(checks=[foreign]), context)


def test_purpose_is_immutable_and_expired_lists_withhold_content(tmp_path):
    state = initialized_state(tmp_path)
    head = edit(state, create_list(state), "add", primary_name="Empresa Uno").list
    context = mutation(key="repurpose")
    with state.write(context) as session:
        with pytest.raises(ContractViolation, match="purpose cannot change"):
            session.private_lists.change(
                head.list_id,
                ChangePrivateList(
                    expected_revision=head.revision,
                    action="update",
                    metadata=metadata(purpose_code="customer_exclusion"),
                    reason="Cambio de propósito",
                ),
                context,
            )
    state._clock.value = datetime(2028, 1, 2, tzinfo=UTC)
    with pytest.raises(Forbidden, match="withheld"):
        entries(state, head)
    with pytest.raises(Conflict, match="retention"):
        edit(state, head, "after-expiry", primary_name="Nueva")
    context = mutation(key="retire-expired")
    with state.write(context) as session:
        retired = session.private_lists.change(
            head.list_id,
            ChangePrivateList(
                expected_revision=head.revision, action="retire", reason="Fin de retención"
            ),
            context,
        ).list
    assert retired.status == "retired"


def test_version_scoped_matching_reopens_and_keeps_historical_evidence(tmp_path):
    state = initialized_state(tmp_path)
    head = edit(state, create_list(state), "unrelated", primary_name="Empresa Ajena").list
    work = case_with_list_policy(state, head)
    first = run_lists(state, work, "run-one")
    check = first.content.checks[0]
    evidence = next(e for e in first.evidence if e.kind == "private_list")
    assert (check.execution, check.outcome, check.provenance) == (
        "succeeded",
        "no_match_within_scope",
        "customer_record",
    )
    assert evidence.payload["status"] == "no_match_in_version"
    assert evidence.payload["list"]["version"] == 1 and evidence.payload["clearance"] is False
    assert run_lists(state, work, "run-one") == first
    assert [u.state for u in uses(state, first)] == ["current"]
    content = first.content.model_copy(deep=True)
    content.checks[0].identity = "corroborated"
    content.checks[0].review = "rejected_match"
    content.checks[0].receipt = "Sin coincidencia en la versión 1"
    content.checks[0].rationale = "Revisión aislada de prueba"
    reviewed = _save(state, first, content, "review-one")
    same = run_lists(state, reviewed, "run-same")
    assert same.content.checks[0].review == "rejected_match"  # Unchanged version keeps review.
    newer = edit(state, head, "add-subject", primary_name="Nombre Distinto", identifier=NIT)
    assert [u.state for u in uses(state, same)] == ["superseded"]
    second = run_lists(state, same, "run-two")
    check = second.content.checks[0]
    evidence = next(e for e in second.evidence if e.kind == "private_list")
    (candidate,) = evidence.payload["candidates"]
    assert evidence.payload["status"] == "exact_identifier_match"
    assert (candidate["method"], candidate["identifier_masked"]) == (
        "exact_identifier",
        "******456",
    )
    assert "private_note" not in candidate and NIT not in json.dumps(evidence.payload)
    assert (check.outcome, check.review) == ("candidate_finding", "unreviewed")
    assert second.reopened_reason == "PRIVATE_LIST_EVIDENCE_CHANGED"
    assert any(task.title.startswith("Revisar cambio") for task in second.content.tasks)
    alias = edit(
        state,
        newer.list,
        "alias-conflict",
        primary_name="Tercera",
        aliases=[NAME],
        identifier="800197268",
    )
    third = run_lists(state, second, "run-three")
    methods = {
        c["method"]: c["identifier_conflict"]
        for c in next(e for e in third.evidence if e.kind == "private_list").payload["candidates"]
    }
    assert methods == {"exact_identifier": False, "normalized_alias": True}
    subject_entry = next(
        e for e in entries(state, alias.list).items if e.content.primary_name == "Nombre Distinto"
    )
    removal = edit(state, alias.list, "remove-subject", remove=subject_entry.entry_id)
    fourth = run_lists(state, third, "run-four")
    assert next(e for e in fourth.evidence if e.kind == "private_list").payload["list"][
        "version"
    ] == (removal.list.content_version)
    with state.read(read()) as session:
        history = session.workflows.get(first.case_id, read(), second.revision)
    assert history == second  # Historical revisions keep their exact list evidence.


def _save(state, work, content, key):
    context = mutation(key=key)
    with state.write(context) as session:
        return session.workflows.update(
            work.case_id,
            UpdateWorkRequest(expected_revision=work.revision, content=content),
            context,
        )


def test_superseded_or_expired_match_blocks_approval_and_queues_attention(tmp_path):
    state = initialized_state(tmp_path)
    head = edit(state, create_list(state), "unrelated", primary_name="Empresa Ajena").list
    work = run_lists(state, case_with_list_policy(state, head), "run")
    content = work.content.model_copy(deep=True)
    content.scope.relationship = "Proveedor"
    content.scope.activity = "Servicio aislado"
    check = content.checks[0]
    check.identity, check.review = "corroborated", "rejected_match"
    check.receipt, check.rationale = "Revisión aislada", "Sin coincidencia en la versión 1"
    check.valid_until = date(2026, 12, 31)
    prepared = _save(state, work, content, "prepare")
    edit(state, head, "new-version", primary_name="Empresa Nueva")
    reviewer = api_client(state, "reviewer", "issue-reviewer")
    approval = prepared.content.model_copy(deep=True)
    approval.decision = WorkDecision(disposition="approved", rationale="Revisión independiente")
    context = mutation(principal=reviewer, key="approve-superseded")
    with state.write(context) as session:
        with pytest.raises(ContractViolation, match="missing or outdated"):
            session.workflows.update(
                prepared.case_id,
                UpdateWorkRequest(expected_revision=prepared.revision, content=approval),
                context,
            )
        assert session.private_lists.approval_gaps(
            "tenant-a", prepared.content, prepared.evidence
        ) == ["PRIVATE_LIST_RECHECK_REQUIRED:private-list-" + head.list_id]
    context = read()
    with state.read(context) as session:
        (item,) = session.review_queue.list(
            QueueFilters(assignment="all", acknowledged="all"), context
        ).items
        assert (item.stale_required, item.priority) == (1, "mandatory_evidence")
        page = session.private_lists.affected(head.list_id, context)
        assert [(a.case_id, a.state, a.used_version) for a in page.items] == [
            (prepared.case_id, "superseded", 1)
        ]


def test_matched_entry_expiry_and_owner_review_cadence(tmp_path):
    state = initialized_state(tmp_path)
    head = create_list(state)
    head = edit(state, head, "expiring", primary_name=NAME, valid_until="2026-09-10").list
    work = run_lists(state, case_with_list_policy(state, head), "run")
    evidence = next(e for e in work.evidence if e.kind == "private_list")
    assert evidence.payload["status"] == "name_candidates_require_review"
    assert evidence.payload["valid_until"] == "2026-09-11T00:00:00Z"
    state._clock.value = datetime(2026, 9, 11, tzinfo=UTC)
    assert [u.state for u in uses(state, work)] == ["entry_expired"]
    later = run_lists(state, work, "run-after-expiry")
    payload = next(e for e in later.evidence if e.kind == "private_list").payload
    assert (payload["status"], payload["list"]["expired_entries_excluded"]) == (
        "no_match_in_version",
        1,
    )
    state._clock.value = datetime(2026, 12, 1, tzinfo=UTC)
    overdue = run_lists(state, later, "run-overdue")
    check = overdue.content.checks[0]
    assert (check.execution, check.outcome) == ("partial", "stale")
    assert next(e for e in overdue.evidence if e.kind == "private_list").complete is False


def test_retired_list_is_unavailable_and_subject_binding_is_exact(tmp_path):
    state = initialized_state(tmp_path)
    head = create_list(state)
    work = case_with_list_policy(state, head)
    empty = run_lists(state, work, "run-empty")
    assert empty.content.checks[0].outcome == "unavailable"
    with pytest.raises(ContractViolation, match="Refresh the selected directory"):
        run_lists(state, empty, "run-wrong", nit_base="800197268")
    with pytest.raises(ContractViolation, match="Refresh the selected directory"):
        run_lists(state, empty, "run-renamed", name="Otra")
    analyst = api_client(state, "viewer", "issue-viewer")
    with pytest.raises(Forbidden):
        run_lists(state, empty, "viewer-run", principal=analyst)


def test_policy_requires_active_retained_list(tmp_path):
    state = initialized_state(tmp_path)
    head = create_list(state)
    context = mutation(key="retire")
    with state.write(context) as session:
        session.private_lists.change(
            head.list_id,
            ChangePrivateList(expected_revision=1, action="retire", reason="Retiro de prueba"),
            context,
        )
    with pytest.raises(ContractViolation):
        case_with_list_policy(state, head)


def test_directory_source_without_declared_digit_keeps_that_disposition(tmp_path):
    state = initialized_state(tmp_path)
    head = edit(state, create_list(state), "exact", primary_name="Otro Nombre", identifier=NIT).list
    work = run_lists(state, case_with_list_policy(state, head, declared=False), "run-undeclared")
    payload = next(e for e in work.evidence if e.kind == "private_list").payload
    assert payload["subject"]["check_digit"] is None
    assert payload["subject"]["check_digit_status"] == "not_declared_by_source"
    assert payload["status"] == "exact_identifier_match"
    with pytest.raises(ContractViolation, match="Refresh the selected directory"):
        run_lists(state, work, "run-other-base", nit_base="800197268")
