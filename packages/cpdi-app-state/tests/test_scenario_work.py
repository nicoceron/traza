"""Real retained revisions and command rollback; no source I/O or synthetic provider claims."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from test_app_state import initialized_state, make_state, mutation, read

from cpdi_contracts import Conflict, ContractViolation, NotFound, canonical_json_hash
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.scenario_comparison import (
    CompareRetainedScenarios,
    ReviseScenario,
    ScenarioEditPreview,
    ScenarioSelector,
)
from cpdi_contracts.scenarios import evaluate_scenario, scenario_request_adapter
from cpdi_contracts.workflows import CreateScenarioWorkRequest, UpdateWorkRequest, WorkEvidence


def saved(state, *, source_reference=False):
    root = Path(__file__).resolve().parents[3]
    result = json.loads((root / "apps/web/tests/scenarios.fixture.json").read_text())["paint"]
    if source_reference:
        result["request"]["inputs"]["area"].update(
            origin="source_reference",
            source_id="isolated-declared-source",
            source_revision="isolated-source-revision",
        )
        result = evaluate_scenario(
            scenario_request_adapter.validate_python(result["request"])
        ).model_dump(mode="json")
    body = CreateScenarioWorkRequest(
        title=result["request"]["title"],
        scenario=result["request"],
        content={
            "owner": "admin-a",
            "scope": {k: result["request"]["scope"][k] for k in ("question", "geography", "as_of")},
        },
    )
    evidence = WorkEvidence(
        evidence_id="scenario-" + result["sha256"],
        kind="scenario",
        source_identity="scenario:paint",
        source_revision=result["input_sha256"],
        payload=result,
        sha256=canonical_json_hash(result),
        complete=True,
        observed_at=state._clock.value,
    )
    ctx = mutation(key="create-scenario-case")
    with state.write(ctx) as session:
        return session.workflows.create(body, [evidence], ctx)


def selector(work):
    evidence = next(e for e in work.evidence if e.kind == "scenario")
    return ScenarioSelector(
        revision=work.revision,
        work_sha256=work.sha256,
        evidence_id=evidence.evidence_id,
        evidence_sha256=evidence.sha256,
    )


def preview(state, work, amount="200"):
    request = deepcopy(work.evidence[0].payload["request"])
    request["inputs"]["area"]["value"] = amount
    body = ScenarioEditPreview(baseline=selector(work), scenario=request)
    with state.read(read()) as session:
        result = session.workflows.scenario_preview(work.case_id, body, read())
    return ReviseScenario(
        **body.model_dump(),
        preview_sha256=result.sha256,
        reviewed_input_keys=result.difference.review_input_keys,
    ), result


def revise(state, work, body, key="revise-scenario-case"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.workflows.revise_scenario(work.case_id, body, ctx)


def test_exact_revision_edit_reopens_outcome_keeps_history_and_replays_after_restart(tmp_path):
    state = initialized_state(tmp_path)
    original = saved(state)
    ctx = mutation(key="record-scenario-outcome")
    content = original.content.model_copy(deep=True)
    content.decision.disposition, content.decision.rationale = (
        "needs_information",
        "Review assumptions before use.",
    )
    with state.write(ctx) as session:
        original = session.workflows.update(
            original.case_id, UpdateWorkRequest(expected_revision=1, content=content), ctx
        )
    body, compared = preview(state, original)
    assert compared.difference.delta == "44"
    revised = revise(state, original, body)
    assert revised.revision == 3 and revised.previous_sha256 == original.sha256
    assert revised.content.decision.disposition == "pending"
    assert revised.evidence[0].payload["result"] == "88"
    with state.read(read()) as session:
        assert session.workflows.get(original.case_id, read(), original.revision) == original
        comparison = session.workflows.scenario_comparison(
            original.case_id,
            CompareRetainedScenarios(baseline=selector(original), candidate=selector(revised)),
            read(),
        )
        assert comparison.difference == compared.difference
    restarted = make_state(tmp_path)
    restarted._clock.value = state._clock.value
    restarted._id_factory = state._id_factory
    assert revise(restarted, original, body) == revised
    altered = body.model_copy(update={"preview_sha256": "0" * 64})
    with pytest.raises(Conflict, match="different request"):
        revise(restarted, original, altered)


def test_stale_preview_exact_bindings_current_access_and_atomic_rollback(tmp_path, monkeypatch):
    state = initialized_state(tmp_path)
    original = saved(state)
    body, _ = preview(state, original)
    ctx = mutation(key="failed-scenario-write")
    with state.write(ctx) as session:
        monkeypatch.setattr(
            session.workflows,
            "_audit",
            lambda *a: (_ for _ in ()).throw(RuntimeError("audit failed")),
        )
        with pytest.raises(RuntimeError, match="audit failed"):
            session.workflows.revise_scenario(original.case_id, body, ctx)
    with state.read(read()) as session:
        assert session.workflows.get(original.case_id, read()) == original
        assert session.workflows.operation(ctx.idempotency_key, "0" * 64, read()) is None
    with pytest.raises(Conflict, match="exact changed"):
        revise(state, original, body.model_copy(update={"preview_sha256": "0" * 64}))
    revised = revise(state, original, body)
    with pytest.raises(Conflict, match="current case"):
        revise(state, original, body, key="different-stale-command")
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.workflows.scenario_comparison(
                original.case_id,
                CompareRetainedScenarios(baseline=selector(original), candidate=selector(revised)),
                read("tenant-b", "admin-b"),
            )
    ctx = mutation(key="restrict-scenario-case")
    with state.write(ctx) as session:
        session.lifecycle.update(
            original.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Restrict retained scenario access.",
            ),
            ctx,
        )
    with pytest.raises(NotFound):
        revise(state, original, body)


def test_explicit_scope_change_saves_without_claiming_a_comparable_difference(tmp_path):
    state = initialized_state(tmp_path)
    original = saved(state)
    request = deepcopy(original.evidence[0].payload["request"])
    request["scope"]["question"] = "A different declared question"
    body = ScenarioEditPreview(baseline=selector(original), scenario=request)
    with state.read(read()) as session:
        result = session.workflows.scenario_preview(original.case_id, body, read())
    assert result.difference.delta is None and not result.difference.comparable
    work = revise(
        state,
        original,
        ReviseScenario(
            **body.model_dump(),
            preview_sha256=result.sha256,
            reviewed_input_keys=result.difference.review_input_keys,
        ),
    )
    assert work.content.scope.question == request["scope"]["question"]


def test_changed_value_requires_exact_provenance_review_before_any_revision(tmp_path):
    state = initialized_state(tmp_path)
    original = saved(state, source_reference=True)
    body, compared = preview(state, original)
    assert compared.difference.review_input_keys == ["area"]
    assert body.scenario.inputs["area"].origin == "source_reference"
    assert (
        body.scenario.inputs["area"].locator
        == original.evidence[0].payload["request"]["inputs"]["area"]["locator"]
    )
    for keys in ([], ["coats"], ["area", "area"]):
        with pytest.raises(ContractViolation) as denied:
            revise(
                state,
                original,
                body.model_copy(update={"reviewed_input_keys": keys}),
                key="review-declined",
            )
        assert denied.value.to_error_detail().code == "SCENARIO_INPUT_REVIEW_REQUIRED"
        with state.read(read()) as session:
            assert session.workflows.get(original.case_id, read()) == original
    accepted = revise(state, original, body, key="reviewed-input-command")
    assert accepted.revision == 2
    with pytest.raises(Conflict, match="different request"):
        revise(
            state,
            original,
            body.model_copy(update={"reviewed_input_keys": []}),
            key="reviewed-input-command",
        )
