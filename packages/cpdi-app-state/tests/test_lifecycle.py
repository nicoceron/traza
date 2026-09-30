"""Lifecycle and capability tests operate only in temporary application databases."""

import hashlib
import json
import shutil
from datetime import timedelta

import pytest
from test_app_state import MIGRATIONS, NOW, initialized_state, make_state, mutation, read
from test_workflows import create, save

from cpdi_contracts import (
    Conflict,
    HashRef,
    NotFound,
    ObjectRef,
    ReportArtifact,
    ReportResult,
    Unauthorized,
)
from cpdi_contracts.lifecycle import (
    CreateReportShare,
    HoldCommand,
    LifecycleCommand,
    OffboardWorkspace,
)
from cpdi_contracts.workflows import IssueWorkReport, WorkDecision


def completed(state):
    work = create(state)
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Required source unavailable"
    )
    work = save(state, work, content)
    ctx = mutation(key="report-for-share")
    with state.write(ctx) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=work.revision), ctx
        )
    digest = HashRef(hex_digest=hashlib.sha256(b"isolated report").hexdigest())
    result = ReportResult(
        report_id=report.report_id,
        status="ready_for_review",
        input_hash=digest,
        artifacts=[
            ReportArtifact(
                kind="pdf",
                object=ObjectRef(
                    bucket="test",
                    key="test/report.pdf",
                    sha256=digest,
                    size_bytes=15,
                    content_type="application/pdf",
                ),
                artifact_hash=digest,
            )
        ],
        warnings=[],
        completed_at=NOW,
    )
    callback = mutation(principal="report-callback", key="report-complete")
    with state.write(callback) as session:
        session.reports.complete(result, callback)
    return work, report


def issued(state):
    work, report = completed(state)
    body = CreateReportShare(
        report_id=str(report.report_id),
        expected_case_revision=work.revision,
        title="Retained review",
        audience="External reviewer",
        rationale="Review of the retained outcome",
        artifact_kinds=["pdf"],
        expires_in_hours=1,
        full_report_acknowledged=True,
    )
    ctx = mutation(key="create-report-share")
    with state.write(ctx) as session:
        share = session.lifecycle.create_share(work.case_id, body, ctx)
    return work, share, body


def visitor(share, key="visitor-exchange"):
    return mutation(principal=f"share:{share.share.share_id}", key=key)


def test_hold_restriction_conflict_replay_and_retention(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    ctx = mutation(key="hold-create-first")
    body = HoldCommand(expected_version=0, reason="Preserve the review evidence")
    with state.write(ctx) as session:
        held = session.lifecycle.hold(work.case_id, body, ctx)
        assert session.lifecycle.hold(work.case_id, body, ctx) == held
    update = mutation(key="restrict-review")
    with state.write(update) as session:
        restricted = session.lifecycle.update(
            work.case_id,
            LifecycleCommand(
                expected_version=1,
                access="restricted",
                retain_until=NOW - timedelta(days=1),
                reason="Retention period has concluded",
            ),
            update,
        )
    with state.read(read()) as session:
        with pytest.raises(NotFound):
            session.cases.get(work.case_id, read())
        plan = session.lifecycle.retention_plan(work.case_id, read())
        assert plan.blockers == ["ACTIVE_HOLD"] and not plan.physical_deletion_enabled
        assert plan.retained_record_counts["work_revision"] == 1
    ctx = mutation(key="hold-release-final")
    with state.write(ctx) as session:
        session.lifecycle.hold(
            work.case_id,
            HoldCommand(
                expected_version=restricted.version, reason="Preservation review has concluded"
            ),
            ctx,
            release_id=held.holds[0].hold_id,
        )
    with state.read(read()) as session:
        assert session.lifecycle.retention_plan(work.case_id, read()).eligible_for_review
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.lifecycle.get(work.case_id, read("tenant-b", "admin-b"))
    ctx = mutation(key="stale-lifecycle-write")
    with state.write(ctx) as session:
        with pytest.raises(Conflict):
            session.lifecycle.hold(work.case_id, body, ctx)
    with state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM work_revision").fetchone()[0] == 1


def test_share_scoped_session_revocation_no_secret_storage(tmp_path):
    state = initialized_state(tmp_path)
    work, created, body = issued(state)
    token = created.token.get_secret_value()
    ctx = visitor(created)
    with state.write(ctx) as session:
        share, capability, until = session.lifecycle.exchange(token, ctx)
        assert until <= NOW + timedelta(minutes=11)
        assert session.lifecycle.resolve_shared_session(capability) == share
        public = session.lifecycle.shared_view(share).model_dump()
        assert not {"tenant_id", "case_id", "report_id", "created_by", "audience"} & public.keys()
        with pytest.raises(NotFound):
            session.lifecycle.record_shared_access(capability, "input_json", ctx)
    ctx = mutation(key="create-report-share")
    with state.write(ctx) as session:
        with pytest.raises(Conflict, match="shown once"):
            session.lifecycle.create_share(work.case_id, body, ctx)
    with state._database.connection() as db:
        dump = "".join(db.iterdump())
        assert token not in dump and capability not in dump
    ctx = mutation(key="revoke-report-share")
    with state.write(ctx) as session:
        session.lifecycle.revoke_share(share.share_id, "The intended review has concluded", ctx)
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.lifecycle.resolve_shared_session(capability)
        with pytest.raises(Unauthorized):
            session.lifecycle.resolve_secret(token)


@pytest.mark.parametrize("cause", ["expiry", "restriction", "offboarding", "grantor", "artifact"])
def test_share_fails_closed_after_authority_changes(tmp_path, cause):
    state = initialized_state(tmp_path)
    work, created, _ = issued(state)
    if cause == "restriction":
        ctx = mutation(key="restrict-share-case")
        with state.write(ctx) as session:
            session.lifecycle.update(
                work.case_id,
                LifecycleCommand(
                    expected_version=0,
                    access="restricted",
                    retain_until=None,
                    reason="Access review is in progress",
                ),
                ctx,
            )
    elif cause == "offboarding":
        ctx = mutation(key="offboard-test-tenant")
        with state.write(ctx) as session:
            value = session.lifecycle.offboard(
                OffboardWorkspace(
                    confirm_tenant_id="tenant-a", reason="Organization has completed its work"
                ),
                ctx,
            )
            assert value["physical_deletion"] is False
    else:
        with state._database.connection() as db:
            if cause == "expiry":
                db.execute("UPDATE lifecycle_report_share SET expires_at='2000-01-01'")
            if cause == "grantor":
                db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
            if cause == "artifact":
                db.execute(
                    "UPDATE reports_report_request SET payload_json="
                    "json_set(payload_json,'$.result.artifacts[0].object.size_bytes',99)"
                )
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.lifecycle.resolve_secret(created.token.get_secret_value())


def test_committed_operation_is_actor_bound_and_sessions_reclaim_only_opaque_verifiers(tmp_path):
    state = initialized_state(tmp_path)
    _, created, _ = issued(state)
    with state.read(read()) as session:
        result = session.lifecycle.operation("create-report-share", read())
        assert result["share_id"] == created.share.share_id and "token" not in result
        assert session.lifecycle.share(created.share.share_id, read()) == created.share
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.lifecycle.operation("create-report-share", read("tenant-b", "admin-b"))
    for number in range(3):
        ctx = visitor(created, f"share-session-{number}")
        with state.write(ctx) as session:
            _, secret, _ = session.lifecycle.exchange(created.token.get_secret_value(), ctx)
            session.lifecycle.close_shared_session(secret, ctx)
    with state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM lifecycle_share_session").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM lifecycle_report_share").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM work_revision").fetchone()[0] == 2
        assert (
            db.execute(
                "SELECT count(*) FROM audit_audit_event "
                "WHERE json_extract(payload_json,'$.event.event_type')='report_share_exchanged'"
            ).fetchone()[0]
            == 3
        )


def test_additive_permission_upgrade_preserves_disabled_and_unrelated_roles(tmp_path):
    previous = tmp_path / "previous-migrations"
    previous.mkdir()
    for path in MIGRATIONS.glob("*.sql"):
        if path.name < "p05_0012":
            shutil.copy(path, previous / path.name)
    state = make_state(tmp_path, migrations_dir=previous)
    state.initialize()
    for tenant in ("a", "b", "c"):
        state.bootstrap_tenant(f"tenant-{tenant}", f"admin-{tenant}")
    with state._database.connection() as db:
        for actor, role in (
            ("admin-a", "reviewer"),
            ("admin-b", "workspace_admin"),
            ("admin-c", "viewer"),
        ):
            db.execute(
                "UPDATE identity_principal SET roles_json=?, "
                "permissions_json='[\"custom:read\"]' WHERE principal_id=?",
                (json.dumps([role]), actor),
            )
        db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
    upgraded = make_state(tmp_path)
    upgraded.initialize()
    with upgraded._database.connection() as db:
        rows = {row["principal_id"]: row for row in db.execute("SELECT * FROM identity_principal")}
        assert json.loads(rows["admin-c"]["permissions_json"]) == [
            "custom:read",
            "investigation:read",
            "support:write",
        ]
        assert set(json.loads(rows["admin-a"]["permissions_json"])) == {
            "case:review",
            "custom:read",
            "report:share",
            "case:lifecycle",
            "identity:review",
            "private_list:read",
            "private_list:screen",
            "investigation:read",
            "support:write",
            "usage:read",
            "kyb:request",
        }
        assert rows["admin-a"]["active"] == 0
        assert set(json.loads(rows["admin-b"]["permissions_json"])) == {
            "custom:read",
            "report:share",
            "case:lifecycle",
            "policy:manage",
            "identity:review",
            "service_account:manage",
            "api_client:create",
            "api_client:revoke",
            "webhook:manage",
            "private_list:manage",
            "private_list:read",
            "private_list:screen",
            "investigation:read",
            "investigation:run",
            "support:write",
            "usage:read",
            "usage:manage",
            "kyb:request",
            "kyb:template",
        }
