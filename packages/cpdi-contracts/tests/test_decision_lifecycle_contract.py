"""Structured alternatives, routing diffs, lapsed approvals and selectable queue rules.

All records are isolated synthetic fixtures; none describes a real case or company.
"""

import copy
import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.decision_expiry import (
    DecisionExpiryReceipt,
    DecisionExpiryResult,
    DecisionExpiryTicket,
    expired_content,
    expiry_operation_key,
    expiry_task_id,
)
from cpdi_contracts.policy import (
    DEFAULT_PRIORITY_RULE,
    PolicyContent,
    PolicyRevision,
    preview_policy,
    priority_category,
)
from cpdi_contracts.review_queue import QueuePage, project_review
from cpdi_contracts.workflows import (
    OwnerChange,
    WorkContent,
    WorkDecision,
    WorkEvidence,
    WorkRevision,
    WorkTask,
    decision_lapsed,
    owner_changes,
)

LEGACY = Path(__file__).resolve().parents[3] / "fixtures/contracts/workflow-task-legacy.json"


def legacy(**decision):
    raw = json.loads(LEGACY.read_text())
    raw["content"]["decision"].update(decision)
    raw.pop("sha256")
    return WorkRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})


def alternative(option="Second supplier"):
    return {
        "option": option,
        "rationale": "Comparable delivery terms",
        "rejected_reason": "No customer quotation was provided",
    }


def test_retained_free_text_alternatives_keep_their_exact_hash():
    raw = json.loads(LEGACY.read_text())
    raw["content"]["decision"]["alternatives"] = "Isolated legacy text about a rejected option"
    raw.pop("sha256")
    raw["sha256"] = canonical_json_hash(raw)
    work = WorkRevision.model_validate(raw)
    assert work.content.decision.alternatives == "Isolated legacy text about a rejected option"
    assert work.model_dump(mode="json") == raw
    # The committed legacy fixture (empty text) still verifies byte for byte.
    original = json.loads(LEGACY.read_text())
    assert WorkRevision.model_validate(original).model_dump(mode="json") == original


def test_structured_alternatives_are_bounded_complete_and_distinct():
    decision = WorkDecision(
        disposition="declined", rationale="Isolated", alternatives=[alternative()]
    )
    assert decision.model_dump(mode="json")["alternatives"] == [alternative()]
    assert WorkDecision().alternatives == []
    for broken in (
        [alternative(), alternative("second SUPPLIER")],
        [alternative(str(index)) for index in range(11)],
        [{**alternative(), "rejected_reason": ""}],
        [{**alternative(), "score": 0.4}],
    ):
        with pytest.raises(ValidationError):
            WorkDecision(disposition="declined", rationale="Isolated", alternatives=broken)


def test_owner_changes_cover_case_and_task_reassignment_only():
    before = WorkContent.model_validate(json.loads(LEGACY.read_text())["content"])
    after = before.model_copy(deep=True)
    after.owner = "next-owner"
    after.tasks[0].owner = "task-reviewer"
    after.tasks.append(WorkTask(task_id="new-task", title="New assignment", owner="someone"))
    assert owner_changes(before, after) == [
        OwnerChange(scope="case", before="legacy-owner", after="next-owner"),
        OwnerChange(
            scope="task", task_id="legacy-task", before="legacy-owner", after="task-reviewer"
        ),
    ]
    assert owner_changes(None, after) == [] and owner_changes(before, before) == []
    with pytest.raises(ValidationError):
        OwnerChange(scope="case", task_id="legacy-task", before="a", after="b")
    with pytest.raises(ValidationError):
        OwnerChange(scope="task", task_id="legacy-task", before="a", after="a")


def test_only_dated_approvals_lapse_on_their_utc_day():
    day = date(2026, 9, 30)
    approval = WorkDecision(
        disposition="conditionally_approved",
        rationale="Isolated",
        conditions="Provide renewed evidence",
        expires_on=day,
    )
    assert decision_lapsed(approval, day) and not decision_lapsed(approval, date(2026, 9, 29))
    for undated in (
        WorkDecision(disposition="approved", rationale="Isolated"),
        WorkDecision(disposition="declined", rationale="Isolated", expires_on=day),
    ):
        assert not decision_lapsed(undated, date(2027, 1, 1))


def test_expired_content_retains_the_decision_record_and_adds_an_owned_task():
    work = legacy(
        disposition="conditionally_approved",
        conditions="Provide renewed evidence",
        expires_on="2026-09-30",
        alternatives="Isolated legacy text about a rejected option",
    )
    ticket = DecisionExpiryTicket(
        tenant_id=work.tenant_id,
        case_id=work.case_id,
        revision=work.revision,
        work_sha256=work.sha256,
        expires_on=date(2026, 9, 30),
    )
    content = expired_content(work, ticket, date(2026, 10, 2))
    assert content.decision.disposition == "expired"
    assert (content.decision.conditions, content.decision.expires_on) == (
        "Provide renewed evidence",
        date(2026, 9, 30),
    )
    assert content.decision.alternatives == work.content.decision.alternatives
    assert "revisión 1" in content.decision.rationale
    task = content.tasks[-1]
    assert (task.task_id, task.owner, task.due_date, task.status) == (
        expiry_task_id(ticket),
        "legacy-owner",
        date(2026, 9, 30),
        "open",
    )
    assert work.content.decision.disposition == "conditionally_approved"
    assert expiry_operation_key(ticket).startswith("decision-expiry:")
    assert len(expiry_operation_key(ticket)) <= 200
    with pytest.raises(ValueError, match="STALE"):
        expired_content(work, ticket, date(2026, 9, 29))
    with pytest.raises(ValueError, match="STALE"):
        expired_content(work, ticket.model_copy(update={"revision": 2}), date(2026, 10, 2))


def test_expiry_receipts_and_results_are_internally_consistent():
    ticket = DecisionExpiryTicket(
        tenant_id="tenant-test",
        case_id="case-test",
        revision=4,
        work_sha256="a" * 64,
        expires_on=date(2026, 9, 30),
    )
    assert DecisionExpiryReceipt(ticket=ticket, outcome="superseded").error_code is None
    DecisionExpiryReceipt(
        ticket=ticket, outcome="expired", expired_revision=5, expired_sha256="b" * 64, task_id="t"
    )
    for invalid in (
        {"outcome": "expired", "expired_revision": 7, "expired_sha256": "b" * 64, "task_id": "t"},
        {"outcome": "expired"},
        {"outcome": "blocked"},
        {"outcome": "superseded", "error_code": "WORK_OWNER_INVALID"},
    ):
        with pytest.raises(ValidationError):
            DecisionExpiryReceipt(ticket=ticket, **invalid)
    DecisionExpiryResult(
        expired=1,
        superseded=0,
        blocked=2,
        blocked_codes=["WORK_OWNER_INVALID", "WORK_TASK_LIMIT"],
        next_cursor=None,
        index_pending=False,
    )
    for invalid in (
        {"blocked": 1, "blocked_codes": []},
        {"blocked": 0, "blocked_codes": ["WORK_OWNER_INVALID"]},
        {"blocked": 2, "blocked_codes": ["WORK_TASK_LIMIT", "WORK_OWNER_INVALID"]},
        {"expired": 100, "blocked": 1, "blocked_codes": ["WORK_OWNER_INVALID"]},
    ):
        values = {"expired": 0, "superseded": 0, "blocked": 0, **invalid}
        with pytest.raises(ValidationError):
            DecisionExpiryResult(**values, next_cursor=None, index_pending=False)


def policy_content(rule=None):
    payload = {
        "name": "Isolated policy",
        "purpose": "Isolated test purpose",
        "subject_type": "legal_entity",
        "jurisdiction": "Colombia",
        "change_reason": "Isolated rule",
        "checks": [
            {
                "check_id": "source-OFAC_SDN",
                "source_id": "OFAC_SDN",
                "label": "Test list",
                "requirement": "required",
                "collection": "existing_reader",
                "freshness_hours": 24,
                "rationale": "Only a test requirement",
            }
        ],
    }
    return PolicyContent.model_validate({**payload, **({"priority_rule": rule} if rule else {})})


def test_priority_rules_are_closed_versioned_and_explained():
    assert policy_content().priority_rule == DEFAULT_PRIORITY_RULE
    findings_first = "candidate_findings_then_mandatory_gaps_then_routine/1"
    assert preview_policy(policy_content(findings_first)).priority_explanation.startswith(
        "Primero, hallazgos candidatos"
    )
    assert preview_policy(policy_content()).priority_explanation == (
        "Primero, información obligatoria faltante o vencida; después, hallazgos candidatos "
        "pendientes de revisión; en otro caso, revisión ordinaria. "
        "Es orden de trabajo, no probabilidad de riesgo ni decisión empresarial."
    )
    with pytest.raises(ValidationError):
        policy_content("risk_score_descending/1")
    both = {"mandatory_gaps": 2, "candidate_findings": 1}
    assert priority_category(DEFAULT_PRIORITY_RULE, **both) == (0, "mandatory_evidence")
    assert priority_category(findings_first, **both) == (0, "candidate_findings")
    assert priority_category(findings_first, mandatory_gaps=1, candidate_findings=0) == (
        1,
        "mandatory_evidence",
    )
    assert priority_category(findings_first, mandatory_gaps=0, candidate_findings=0) == (
        2,
        "routine",
    )


def pinned(rule=None):
    content = policy_content(rule)
    raw = {
        "schema_version": "review-policy/1",
        "policy_id": "policy-test",
        "tenant_id": "tenant-legacy",
        "revision": 1,
        "status": "published",
        "content": content.model_dump(mode="json"),
        "updated_by": "legacy-owner",
        "updated_at": "2026-09-01T00:00:00Z",
        "previous_sha256": None,
    }
    policy = PolicyRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
    payload = policy.model_dump(mode="json")
    raw = json.loads(LEGACY.read_text())
    raw["evidence"] = [
        WorkEvidence(
            evidence_id="policy-" + policy.sha256,
            kind="policy",
            source_identity=policy.policy_id,
            source_revision="1",
            observed_at=policy.updated_at,
            complete=True,
            payload=payload,
            sha256=canonical_json_hash(payload),
        ).model_dump(mode="json")
    ]
    raw.pop("sha256")
    return WorkRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})


def test_projection_records_only_a_pinned_non_default_rule():
    default = project_review(pinned())
    assert default.priority_rule is None
    assert "priority_rule" not in default.model_dump(mode="json")
    retained = copy.deepcopy(default.model_dump(mode="json"))
    assert type(default).model_validate(retained) == default
    selected = project_review(pinned("candidate_findings_then_mandatory_gaps_then_routine/1"))
    assert selected.model_dump(mode="json")["priority_rule"] == (
        "candidate_findings_then_mandatory_gaps_then_routine/1"
    )
    page = QueuePage(
        items=[], next_cursor=None, as_of="2026-10-02T00:00:00Z", projection_watermark=0
    )
    assert page.ordering == "case_policy_priority_tier_then_newest_revision_then_case_id/1"
    assert page.default_priority_rule == DEFAULT_PRIORITY_RULE
