from __future__ import annotations

import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from cpdi_app_state import (
    ROLE_PERMISSIONS,
    R1AuthorizationService,
    SQLiteApplicationState,
    SQLitePendingReportRequestService,
)
from cpdi_contracts import (
    AddCaseNoteRequest,
    AddCaseSubjectRequest,
    AgentRunRequest,
    AgentRunResult,
    AuditEventInput,
    CaseFilters,
    Conflict,
    ContractViolation,
    CreateAgentRunRequest,
    CreateApiClientRequest,
    CreateCaseRequest,
    CursorPageRequest,
    IntegrityFailure,
    MutationContext,
    NotFound,
    Principal,
    ReadContext,
    ReportRequest,
    ResourceRef,
    Unauthorized,
    UpdateCaseRequest,
)

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = ROOT / "migrations" / "app"
NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class FixedClock:
    def __init__(self) -> None:
        self.value = NOW

    def now_utc(self) -> datetime:
        value = self.value
        self.value += timedelta(microseconds=1)
        return value


class SequentialIds:
    def __init__(self) -> None:
        self.value = 0

    def new_uuid(self) -> str:
        self.value += 1
        return f"{self.value:08d}"


def mutation(
    tenant: str = "tenant-a",
    principal: str = "admin-a",
    key: str = "mutation-0001",
    expected_version: int | None = None,
) -> MutationContext:
    return MutationContext(
        trace_id="trace-test",
        principal_id=principal,
        tenant_id=tenant,
        purpose_code="investigation",
        idempotency_key=key,
        expected_version=expected_version,
    )


def read(tenant: str = "tenant-a", principal: str = "admin-a") -> ReadContext:
    return ReadContext(
        trace_id="trace-test",
        principal_id=principal,
        tenant_id=tenant,
        purpose_code="investigation",
    )


def make_state(
    tmp_path: Path,
    *,
    production: bool = False,
    migrations_dir: Path | None = None,
) -> SQLiteApplicationState:
    pepper = tmp_path / "app-token.pepper"
    if not pepper.exists():
        pepper.write_bytes(b"p" * 32)
        pepper.chmod(0o600)
    return SQLiteApplicationState(
        tmp_path / "app.sqlite",
        clock=FixedClock(),
        id_factory=SequentialIds(),
        pepper_file=pepper,
        migrations_dir=migrations_dir,
        production=production,
        token_factory=lambda: "s" * 43,
    )


def initialized_state(tmp_path: Path, *, production: bool = False) -> SQLiteApplicationState:
    state = make_state(tmp_path, production=production)
    state.initialize()
    state.bootstrap_tenant("tenant-a", "admin-a")
    state.bootstrap_tenant("tenant-b", "admin-b")
    state.register_internal_service("report-callback")
    return state


def test_migrations_integrity_and_production_synchronous_full(tmp_path: Path) -> None:
    state = make_state(tmp_path, production=True)
    first = state.initialize()
    second = state.initialize()
    assert [item.migration_id for item in first.applied] == [
        "p05_0001",
        "p05_0002",
        "p05_0003",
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
    assert first.current_version == "p05_0039"
    assert first.checksum_verified is True
    assert second.applied == []
    assert state.integrity_check().status == "pass"

    with state._database.connection() as connection:
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                "AND tbl_name = 'cases_quarantine_event'"
            )
        } == {"cases_quarantine_no_update", "cases_quarantine_no_delete", "cases_quarantine_scope"}
        assert connection.execute("SELECT COUNT(*) FROM cases_active_quarantine").fetchone()[0] == 0


def test_migration_checksum_drift_is_rejected(tmp_path: Path) -> None:
    migration_dir = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, migration_dir)
    state = make_state(tmp_path, migrations_dir=migration_dir)
    state.initialize()
    path = migration_dir / "p05_0001__identity_cases_reports_agent_audit.sql"
    path.write_text(path.read_text() + "\n-- drift\n")

    with pytest.raises(IntegrityFailure) as error:
        state.initialize()
    assert error.value.to_error_detail().code == "MIGRATION_CHECKSUM_DRIFT"


def test_api_tokens_are_salted_peppered_and_returned_once(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    context = mutation(key="client-create-01")
    with state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Decision API",
                roles=["api_client"],
            ),
            context,
        )
    token = issued.bearer_token.get_secret_value()
    assert token.startswith(f"{issued.client.api_client_id}.")

    database_bytes = (tmp_path / "app.sqlite").read_bytes()
    assert token.encode() not in database_bytes
    assert (tmp_path / "app-token.pepper").read_bytes() not in database_bytes
    with sqlite3.connect(tmp_path / "app.sqlite") as connection:
        verifier = connection.execute(
            "SELECT token_verifier FROM identity_api_client WHERE api_client_id = ?",
            (issued.client.api_client_id,),
        ).fetchone()[0]
        assert verifier.startswith("$argon2")

    with state.read(read()) as session:
        principal = session.principals.resolve_bearer(SecretStr(token))
        assert principal.tenant_id == "tenant-a"
        assert principal.principal_id == issued.client.api_client_id
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(SecretStr(token + "wrong"))

    revoke_context = mutation(key="client-revoke-01")
    with state.write(revoke_context) as session:
        revoked = session.principals.revoke_api_client(issued.client.api_client_id, revoke_context)
        assert not revoked.active
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(SecretStr(token))


def test_role_matrix_and_tenant_decision_are_framework_independent() -> None:
    service = R1AuthorizationService()
    resource = ResourceRef(resource_type="case", resource_id="case-1", tenant_id="tenant-a")
    expected = {
        "platform_admin": ("case:write", True),
        "organization_provisioner": ("organization:create", True),
        "workspace_admin": ("membership:manage", True),
        "data_steward": ("case:write", False),
        "analyst": ("case:write", True),
        "reviewer": ("report:review", True),
        "viewer": ("report:review", False),
        "api_client": ("query:run", True),
        "internal_service": ("query:execute", True),
    }
    assert set(expected) == set(ROLE_PERMISSIONS)
    for role, (action, allowed) in expected.items():
        principal = Principal(
            principal_id=role,
            principal_type="internal_service" if role == "internal_service" else "user",
            tenant_id=None if role == "internal_service" else "tenant-a",
            roles=[role],
            permissions=sorted(ROLE_PERMISSIONS[role]),
            active=True,
            authenticated_at=NOW,
        )
        assert service.authorize(principal, action, resource).allowed is allowed

    analyst = Principal(
        principal_id="analyst",
        principal_type="user",
        tenant_id="tenant-b",
        roles=["analyst"],
        permissions=sorted(ROLE_PERMISSIONS["analyst"]),
        active=True,
        authenticated_at=NOW,
    )
    decision = service.authorize(analyst, "case:read", resource)
    assert not decision.allowed
    assert decision.reason_code == "TENANT_SCOPE_MISMATCH"


def test_cases_are_tenant_scoped_append_notes_and_rollback(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    create_context = mutation(key="case-create-0001")
    with state.write(create_context) as session:
        case = session.cases.create(
            CreateCaseRequest(
                title="Potential supplier",
                description="Review public evidence",
                purpose_code="compliance",
                classification="sensitive",
            ),
            create_context,
        )
        note = session.cases.add_note(
            case.case_id,
            AddCaseNoteRequest(body="Initial public-source review", evidence=[]),
            create_context,
        )
        subject = session.cases.add_subject(
            case.case_id,
            AddCaseSubjectRequest(
                subject_type="entity",
                subject_id="entity-1",
                label="Supplier SAS",
                reason="Counterparty",
            ),
            create_context,
        )
    with state.read(read()) as session:
        detail = session.cases.get(case.case_id, read())
        assert detail.subjects == [subject]
        assert detail.recent_notes == [note]
        assert detail.version == 2
        assert (
            session.cases.list(
                CaseFilters(subject_type="entity"), CursorPageRequest(limit=10), read()
            )
            .items[0]
            .subject_count
            == 1
        )

    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.cases.get(case.case_id, read("tenant-b", "admin-b"))

    with pytest.raises(RuntimeError):
        rollback_context = mutation(key="case-rollback-01")
        with state.write(rollback_context) as session:
            session.cases.update(
                case.case_id,
                UpdateCaseRequest(status="closed"),
                rollback_context.model_copy(update={"expected_version": 2}),
            )
            raise RuntimeError("rollback")
    with state.read(read()) as session:
        assert session.cases.get(case.case_id, read()).status == "open"


def test_read_sessions_reject_mutations_and_expire(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    context = read()
    with state.read(context) as session:
        retained = session.cases
        with pytest.raises(ContractViolation) as error:
            retained.create(
                CreateCaseRequest(title="x", purpose_code="test"),
                mutation(key="read-mutation-01"),
            )
        assert error.value.to_error_detail().code == "READ_SESSION_MUTATION"
    with pytest.raises(ContractViolation) as closed:
        retained.list(CaseFilters(), CursorPageRequest(), context)
    assert closed.value.to_error_detail().code == "SESSION_CLOSED"


def test_report_idempotency_pending_facade_and_callback_ownership(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    context = mutation(key="report-create-01")
    request = ReportRequest(
        report_id="report-1",
        template_code="investment-brief",
        template_version=1,
        tenant_id="tenant-a",
        requested_by="admin-a",
        parameters={"department": "11"},
        idempotency_key="report-idempotency-1",
    )
    with state.write(context) as session:
        first = session.reports.create(request, context)
        replay = session.reports.create(request, context)
        assert replay == first
        with pytest.raises(Conflict):
            session.reports.create(request.model_copy(update={"report_id": "report-2"}), context)

    sensor_context = ReadContext(
        trace_id="sensor-trace", principal_id="report-callback", tenant_id=None
    )
    pending = SQLitePendingReportRequestService(state, sensor_context)
    assert pending.list_pending(CursorPageRequest(limit=10), sensor_context).items == [first]
    durable_request = pending.get_request("report-1", sensor_context)
    assert durable_request.parameters == request.parameters
    assert durable_request.idempotency_key != request.idempotency_key

    callback = mutation(
        tenant="tenant-a",
        principal="report-callback",
        key="callback-running-01",
    )
    with state.write(callback) as session:
        running = session.reports.mark_running("report-1", "dagster-1", callback)
        assert running.status == "running"
    assert pending.get_request("report-1", sensor_context).parameters == request.parameters
    assert pending.list_pending(CursorPageRequest(limit=10), sensor_context).items == []

    wrong = mutation(tenant="tenant-b", principal="report-callback", key="wrong-callback-01")
    with state.write(wrong) as session:
        with pytest.raises(NotFound):
            session.reports.mark_running("report-1", "dagster-2", wrong)


def test_agent_state_stores_request_hash_not_prompt_and_completes(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    secret_question = "Should we invest in department 11? private marker 123"
    context = mutation(key="agent-create-001")
    request = CreateAgentRunRequest(
        request=AgentRunRequest(
            question=secret_question,
            purpose_code="investment",
            requested_output="analysis",
        ),
        idempotency_key="agent-idempotency-1",
    )
    with state.write(context) as session:
        run = session.agent_runs.create(request, context)
        assert session.agent_runs.create(request, context) == run
        running = session.agent_runs.mark_running(run.agent_run_id, "model-1", "prompt-v1")
        result = AgentRunResult(
            agent_run_id=run.agent_run_id,
            status="completed",
            answer_markdown="Evidence-backed answer.",
            claims=[],
            evidence=[],
            caveats=[],
            unresolved_questions=[],
            model="model-1",
            prompt_version="prompt-v1",
            tool_call_count=0,
            duration_ms=10,
            estimated_cost_usd=Decimal("0.01"),
        )
        completed = session.agent_runs.complete(run.agent_run_id, result)
        assert running.status == "running"
        assert completed.status == "completed"
    assert secret_question.encode() not in (tmp_path / "app.sqlite").read_bytes()
    with state.read(read()) as session:
        assert session.agent_runs.get(run.agent_run_id, read()) == completed


def test_audit_chain_is_append_only_and_detects_tampering(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    context = mutation(key="audit-append-001")
    resource = ResourceRef(resource_type="case", resource_id="case-1", tenant_id="tenant-a")
    with state.write(context) as session:
        first = session.audit.append(
            AuditEventInput(
                event_type="authorization",
                action="case:read",
                resource=resource,
                decision="allowed",
            ),
            context,
        )
        second = session.audit.append(
            AuditEventInput(
                event_type="access",
                action="case:read",
                resource=resource,
                decision="completed",
            ),
            context,
        )
    with state.read(read()) as session:
        assert session.audit.verify_chain("tenant-a").status == "pass"
        assert session.audit.list_for_object(
            resource, CursorPageRequest(limit=10), read()
        ).items == [second, first]

    with sqlite3.connect(tmp_path / "app.sqlite") as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE audit_audit_event SET event_hash = ? WHERE audit_event_id = ?",
                ("0" * 64, first.audit_event_id),
            )
        connection.execute("DROP TRIGGER audit_event_no_update")
        connection.execute(
            "UPDATE audit_audit_event SET event_hash = ? WHERE audit_event_id = ?",
            ("0" * 64, first.audit_event_id),
        )
        connection.commit()
    with state.read(read()) as session:
        result = session.audit.verify_chain("tenant-a")
        assert result.status == "fail"
        assert result.first_failure_id == first.audit_event_id


def test_case_notes_are_database_append_only(tmp_path: Path) -> None:
    state = initialized_state(tmp_path)
    context = mutation(key="note-append-only")
    with state.write(context) as session:
        case = session.cases.create(
            CreateCaseRequest(title="Review", purpose_code="compliance"), context
        )
        note = session.cases.add_note(
            case.case_id, AddCaseNoteRequest(body="Evidence", evidence=[]), context
        )
    with sqlite3.connect(tmp_path / "app.sqlite") as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE cases_case_note SET author_id = 'other' WHERE note_id = ?",
                (note.note_id,),
            )


def test_production_rejects_weak_or_permissive_pepper(tmp_path: Path) -> None:
    pepper = tmp_path / "weak-pepper"
    pepper.write_bytes(b"short")
    pepper.chmod(0o644)
    state = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        clock=FixedClock(),
        id_factory=SequentialIds(),
        pepper_file=pepper,
        production=True,
        token_factory=lambda: "s" * 43,
    )
    state.initialize()
    state.bootstrap_tenant("tenant-a", "admin-a")
    context = mutation(key="weak-pepper-client")
    with state.write(context) as session:
        with pytest.raises(IntegrityFailure) as error:
            session.principals.create_api_client(
                CreateApiClientRequest(
                    tenant_id="tenant-a", display_name="client", roles=["api_client"]
                ),
                context,
            )
        assert error.value.to_error_detail().code in {
            "TOKEN_PEPPER_WEAK",
            "TOKEN_PEPPER_PERMISSIONS_INVALID",
        }


def test_migration_file_header_is_exact() -> None:
    first_lines = (
        (MIGRATIONS / "p05_0001__identity_cases_reports_agent_audit.sql")
        .read_text()
        .splitlines()[:5]
    )
    assert first_lines == [
        "-- database: app",
        "-- package: P05",
        "-- migration: p05_0001",
        "-- depends-on: none",
        "-- reversible: no",
    ]
