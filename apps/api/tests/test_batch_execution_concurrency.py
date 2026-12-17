"""Durable execution admission bounds real SQLite work across retries and races."""

import asyncio
from datetime import UTC, date, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.api.tests.test_policy_routes import policy_body

from cpdi_api.repeated_work_execution import RepeatedWorkService
from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import Conflict, MutationContext, canonical_json_hash
from cpdi_contracts.policy import ApplyPolicyRequest, PolicyContent, PublishPolicy
from cpdi_contracts.repeated_work import (
    Batch,
    BatchInput,
    BatchRow,
    ConfirmBatch,
    ExecuteBatch,
)
from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkEvidence, WorkScope


def context(key):
    return MutationContext(
        trace_id="trace-batch-concurrency",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="isolated_test",
        idempotency_key=key,
    )


def queued(state, count=4):
    body = policy_body()
    body["checks"][0].update(
        source_id="OFAC_SDN", check_id="source-OFAC_SDN", requirement="required"
    )
    policy_ctx = context("concurrency-create-policy")
    with state.write(policy_ctx) as session:
        draft = session.policies.create(PolicyContent.model_validate(body), policy_ctx)
    publish_ctx = context("concurrency-publish-policy")
    with state.write(publish_ctx) as session:
        policy = session.policies.publish(
            draft.policy_id,
            PublishPolicy(
                expected_revision=draft.revision,
                content_sha256=canonical_json_hash(draft.content),
            ),
            publish_ctx,
        )
    cases = {}
    for index in range(count):
        ctx = context(f"concurrency-case-{index}")
        payload = {"name": f"Isolated company {index}"}
        evidence = WorkEvidence(
            evidence_id=f"source-{index}",
            kind="directory",
            source_identity=f"test-{index}",
            source_revision="test-r1",
            observed_at=datetime(2026, 8, 27, tzinfo=UTC),
            complete=True,
            payload=payload,
            sha256=canonical_json_hash(payload),
        )
        request = CreateWorkRequest(
            kind="relationship",
            title="Isolated execution review",
            candidate_ids=["company-candidate-" + "a" * 64],
            content=WorkContent(
                owner="admin-a",
                scope=WorkScope(
                    question="Review",
                    geography="National",
                    as_of=date(2026, 8, 27),
                    policy_name="Isolated",
                    policy_version="test-v1",
                ),
            ),
        )
        with state.write(ctx) as session:
            case = session.workflows.create(request, [evidence], ctx)
        apply_ctx = context(f"concurrency-apply-policy-{index}")
        with state.write(apply_ctx) as session:
            case = session.workflows.apply_policy(
                case.case_id,
                ApplyPolicyRequest(
                    expected_revision=case.revision,
                    policy_id=policy.policy_id,
                    policy_revision=policy.revision,
                    policy_sha256=policy.sha256,
                ),
                apply_ctx,
            )
            cases[case.case_id] = case
    policy_version = next(iter(cases.values())).content.scope.policy_version
    ctx = context("concurrency-create-batch")
    with state.write(ctx) as session:
        preview = session.repeated_work.preview_batch(
            BatchInput(
                title="Isolated queue",
                policy_version=policy_version,
                rows=[
                    BatchRow(row_id=str(index), case_id=identity)
                    for index, identity in enumerate(cases)
                ],
            ),
            ctx,
        )
        value = session.repeated_work.create_batch(
            ConfirmBatch(
                input=preview.input,
                preview_sha256=preview.preview_sha256,
            ),
            ctx,
        )
    return value, cases


class BarrierGate:
    def __init__(self):
        self.count = 0
        self.ready = asyncio.Event()

    async def require_async(self, capability):
        assert capability == "organization_screening"
        self.count += 1
        if self.count == 2:
            self.ready.set()
        await asyncio.wait_for(self.ready.wait(), timeout=5)


class Executor(RepeatedWorkService):
    def __init__(self, state, cases, gate=None):
        from ops.runtime.organization_reads import OrganizationReads
        from tests.e2e.test_multisource_organization_screening import SourceFetcher

        reads = OrganizationReads(
            state._database.path.parent / "isolated-repeat-sources",
            fetcher=SourceFetcher(),
            now=lambda: state._clock.now_utc().timestamp(),
        )
        super().__init__(state, reads, gate)
        self.cases = cases
        self.source_rows = []

    async def refresh(self, claim, ctx):
        self.source_rows.append(claim.row_id)
        return await super().refresh(claim, ctx)


@pytest.mark.parametrize("same_key", [True, False])
def test_simultaneous_confirmation_cannot_expand_its_bound(api_bundle, same_key):
    value, cases = queued(api_bundle.state)
    service = Executor(api_bundle.state, cases, BarrierGate())

    async def run():
        return await asyncio.gather(
            *[
                service.execute_batch(
                    value.batch_id, context(key), max_items=1, expected_version=value.version
                )
                for key in ("same-execution", "same-execution" if same_key else "other-execution")
            ],
            return_exceptions=True,
        )

    outputs = asyncio.run(run())
    assert len(service.source_rows) == 1
    if same_key:
        assert all(isinstance(output, Batch) for output in outputs)
    else:
        assert sum(isinstance(output, Batch) for output in outputs) == 1
        errors = [output for output in outputs if isinstance(output, Conflict)]
        assert len(errors) == 1
        assert errors[0].to_error_detail().code == "REPEAT_VERSION_CONFLICT"


def test_legacy_retry_replays_and_rejects_changed_count_or_version(api_bundle):
    value, cases = queued(api_bundle.state)
    service, ctx = Executor(api_bundle.state, cases), context("legacy-execution")
    first = asyncio.run(service.execute_batch(value.batch_id, ctx, max_items=1))
    assert asyncio.run(service.execute_batch(value.batch_id, ctx, max_items=1)) == first
    assert len(service.source_rows) == 1
    for args in ({"max_items": 2}, {"max_items": 1, "expected_version": first.version}):
        with pytest.raises(Conflict) as error:
            asyncio.run(service.execute_batch(value.batch_id, ctx, **args))
        assert error.value.to_error_detail().code == "REPEAT_IDEMPOTENCY_CONFLICT"
    assert len(service.source_rows) == 1


def test_cancel_then_resume_between_items_stops_the_old_execution(api_bundle, monkeypatch):
    value, cases = queued(api_bundle.state)
    service = Executor(api_bundle.state, cases)
    transaction, interrupted = service._transaction, False

    def inject_command(ctx, method, *args):
        nonlocal interrupted
        result = transaction(ctx, method, *args)
        if method == "complete_refresh" and not interrupted:
            interrupted = True
            cancel = context("separate-cancel")
            with api_bundle.state.write(cancel) as session:
                cancelled = session.repeated_work.command_batch(
                    value.batch_id,
                    "cancel",
                    result.version,
                    cancel,
                )
            resume = context("separate-resume")
            with api_bundle.state.write(resume) as session:
                session.repeated_work.command_batch(
                    value.batch_id,
                    "resume",
                    cancelled.version,
                    resume,
                )
        return result

    monkeypatch.setattr(service, "_transaction", inject_command)
    result = asyncio.run(
        service.execute_batch(
            value.batch_id,
            context("old-execution"),
            max_items=2,
            expected_version=value.version,
        )
    )
    assert result.state == "queued"
    assert [item.state for item in result.items] == ["succeeded", "pending", "pending", "pending"]
    replay = asyncio.run(
        service.execute_batch(
            value.batch_id,
            context("old-execution"),
            max_items=2,
            expected_version=value.version,
        )
    )
    assert replay == result
    assert len(service.source_rows) == 1


def test_restart_after_admission_requires_a_new_command_to_continue(api_bundle, tmp_path):
    value, cases = queued(api_bundle.state)
    ctx = context("admitted-before-crash")
    request = ExecuteBatch(expected_version=value.version, max_items=1)
    with api_bundle.state.write(ctx) as session:
        admitted = session.repeated_work.begin_batch_execution(value.batch_id, request, ctx)
    # A new service and database facade share only durable state, with no running loop.
    reopened = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        pepper_file=tmp_path / "pepper",
        clock=SimpleNamespace(now_utc=lambda: datetime(2026, 8, 28, tzinfo=UTC)),
        id_factory=SimpleNamespace(new_uuid=lambda: str(uuid4())),
    )
    reopened.initialize()
    service = Executor(reopened, cases)
    replay = asyncio.run(
        service.execute_batch(value.batch_id, ctx, max_items=1, expected_version=value.version)
    )
    assert replay == admitted.batch
    assert not service.source_rows
    result = asyncio.run(
        service.execute_batch(
            value.batch_id,
            context("fresh-confirmation"),
            max_items=1,
            expected_version=replay.version,
        )
    )
    assert len(service.source_rows) == 1
    assert sum(item.state == "succeeded" for item in result.items) == 1
