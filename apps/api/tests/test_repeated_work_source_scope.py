"""Repeated-work accounting uses selected sources from the exact retained revision."""

import asyncio

from apps.api.tests.test_policy_routes import policy_body
from ops.runtime import organization_reads as runtime
from tests.e2e.test_multisource_organization_screening import SourceFetcher
from tests.e2e.test_policy_source_selection import case_with_policy, context, refresh_request

from cpdi_api.repeated_work_execution import RepeatedWorkService
from cpdi_contracts import canonical_json_hash
from cpdi_contracts.policy import ApplyPolicyRequest, PolicyContent, PublishPolicy
from cpdi_contracts.repeated_work import BatchInput, BatchRow, ConfirmBatch
from cpdi_contracts.workflows import WorkRevision


def test_repeated_refresh_counts_only_selected_sources_after_policy_narrowing(api_bundle, tmp_path):
    from cpdi_contracts.workflow_policy import pinned_policy

    fetch = SourceFetcher()
    reads = runtime.OrganizationReads(
        tmp_path / "narrowed-runtime",
        fetcher=fetch,
        now=lambda: api_bundle.state._clock.now_utc().timestamp(),
    )
    work = case_with_policy(api_bundle.state, additional_source="UN_SECURITY_COUNCIL")
    response = refresh_request(api_bundle, reads, work, "initial-two-sources")
    assert response.status_code == 200, response.text
    initial = WorkRevision.model_validate(response.json())
    broad_policy = pinned_policy(initial.evidence)
    assert len(fetch.calls) == 3
    body = policy_body()
    body["checks"][0].update(source_id="UN_SECURITY_COUNCIL", check_id="source-UN_SECURITY_COUNCIL")
    ctx = context("narrow-policy-draft")
    with api_bundle.state.write(ctx) as session:
        draft = session.policies.create(PolicyContent.model_validate(body), ctx)
    ctx = context("narrow-policy-publish")
    with api_bundle.state.write(ctx) as session:
        policy = session.policies.publish(
            draft.policy_id,
            PublishPolicy(
                expected_revision=draft.revision, content_sha256=canonical_json_hash(draft.content)
            ),
            ctx,
        )
    ctx = context("narrow-policy-apply")
    with api_bundle.state.write(ctx) as session:
        narrowed = session.workflows.apply_policy(
            initial.case_id,
            ApplyPolicyRequest(
                expected_revision=initial.revision,
                policy_id=policy.policy_id,
                policy_revision=policy.revision,
                policy_sha256=policy.sha256,
            ),
            ctx,
        )
    ctx = context("narrowed-batch")
    with api_bundle.state.write(ctx) as session:
        preview = session.repeated_work.preview_batch(
            BatchInput(
                title="Narrowed source batch",
                policy_version=narrowed.content.scope.policy_version,
                rows=[BatchRow(row_id="one", case_id=narrowed.case_id)],
            ),
            ctx,
        )
        batch = session.repeated_work.create_batch(
            ConfirmBatch(input=preview.input, preview_sha256=preview.preview_sha256), ctx
        )
    service = RepeatedWorkService(api_bundle.state, reads)
    request = context("repeat-request")
    result = asyncio.run(service.execute_batch(batch.batch_id, request, max_items=1))
    assert result.items[0].state == "succeeded"
    with api_bundle.state.read(request) as session:
        attempt = session.usage.attempts(request).items[0]
        assert attempt.source_calls == 0 and attempt.outcome == "reused"
        assert attempt.sources == ["isolated-test-company:UN_SECURITY_COUNCIL"]
    assert len(fetch.calls) == 3
    ctx = context("restore-broad-policy")
    with api_bundle.state.write(ctx) as session:
        refreshed = session.workflows.get(initial.case_id, ctx)
        assert len([item for item in refreshed.evidence if item.kind == "screening"]) == 2
        session.workflows.apply_policy(
            refreshed.case_id,
            ApplyPolicyRequest(
                expected_revision=refreshed.revision,
                policy_id=broad_policy.policy_id,
                policy_revision=broad_policy.revision,
                policy_sha256=broad_policy.sha256,
            ),
            ctx,
        )

    # A retry uses its retained result and policy, even though today's head widened.
    class ClosedGate:
        async def require_async(self, _capability):
            raise AssertionError("A retained replay must not consult a source gate")

    service.gate = ClosedGate()
    assert asyncio.run(service.execute_batch(batch.batch_id, request, max_items=1)) == result
    assert len(fetch.calls) == 3
