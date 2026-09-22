"""Independent negative feedback review: revocation and historical evidence scope."""

import json

import pytest
from test_app_state import initialized_state, mutation, read
from test_feedback import body, submit
from test_workflows import create

from cpdi_contracts import CreateApiClientRequest, Forbidden, NotFound, canonical_json_hash
from cpdi_contracts.feedback import TriageFeedback
from cpdi_contracts.lifecycle import LifecycleCommand


def test_triage_receipt_and_replay_recheck_revoked_review_permission(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    feedback = submit(state, body(work))
    context = mutation(key="feedback-review-actor")
    with state.write(context) as session:
        reviewer = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Test quality reviewer", roles=["reviewer"]
            ),
            context,
        ).client.api_client_id
    request = TriageFeedback(
        expected_revision=1, status="resolved", rationale="Separate reviewed test conclusion"
    )
    context = mutation(principal=reviewer, key="quality-review-receipt")
    with state.write(context) as session:
        resolved = session.feedback.triage(feedback.feedback_id, request, context)
    with state._database.connection() as db:
        row = db.execute(
            "SELECT permissions_json FROM identity_principal WHERE principal_id=?", (reviewer,)
        ).fetchone()
        permissions = [
            permission for permission in json.loads(row[0]) if permission != "quality:review"
        ]
        db.execute(
            "UPDATE identity_principal SET permissions_json=? WHERE principal_id=?",
            (json.dumps(permissions), reviewer),
        )
    reader = read(principal=reviewer)
    with state.read(reader) as session:
        assert session.feedback.get(feedback.feedback_id, reader) == resolved
        with pytest.raises(Forbidden):
            session.feedback.operation(
                "quality-review-receipt",
                canonical_json_hash(
                    {
                        "action": "triage:" + feedback.feedback_id,
                        "body": request.model_dump(mode="json"),
                    }
                ),
                reader,
            )
    with state.write(context) as session:
        with pytest.raises(Forbidden):
            session.feedback.triage(feedback.feedback_id, request, context)


def test_restricted_case_cannot_be_recovered_or_resubmitted_by_original_actor(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    request = body(work)
    original = submit(state, request)
    context = mutation(key="restrict-feedback-review-case")
    with state.write(context) as session:
        session.lifecycle.update(
            work.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Independent privacy restriction test",
            ),
            context,
        )
    with state.read(read()) as session:
        for action in (
            lambda: session.feedback.history(original.feedback_id, read()),
            lambda: session.feedback.operation(
                "feedback-submit-one",
                canonical_json_hash({"action": "submit", "body": request.model_dump(mode="json")}),
                read(),
            ),
        ):
            with pytest.raises(NotFound):
                action()
    with pytest.raises(NotFound):
        submit(state, request)
