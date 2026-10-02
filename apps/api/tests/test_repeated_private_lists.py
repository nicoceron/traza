"""Real repeated-work service, isolated public parser and tenant-private P05 lists."""

import asyncio
from datetime import UTC, datetime

import pytest
from ops.runtime.organization_reads import OrganizationReads
from test_policy_routes import policy_body
from test_private_list_routes import CANDIDATE, LIST, NAME, NIT, Directory
from tests.e2e.test_multisource_organization_screening import SourceFetcher

from cpdi_api.repeated_work_execution import RepeatedWorkService
from cpdi_contracts import ContractViolation, MutationContext, canonical_json_hash
from cpdi_contracts.policy import ApplyPolicyRequest, PolicyContent, PublishPolicy
from cpdi_contracts.private_lists import CreatePrivateList, EditEntry, EntryDraft
from cpdi_contracts.repeated_work import WatchContent
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    RefreshWorkRequest,
    WorkContent,
    WorkEvidence,
    WorkScope,
)


def context(key):
    return MutationContext(
        trace_id="isolated-repeat-private",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key=key,
    )


def prepare(state, *, mixed=False):
    body = CreatePrivateList.model_validate(
        {**LIST, "metadata": {**LIST["metadata"], "owner_id": "admin-a"}}
    )
    ctx = context("private-list-create")
    with state.write(ctx) as session:
        head = session.private_lists.create(body, ctx).list
    ctx = context("private-list-entry")
    with state.write(ctx) as session:
        head = session.private_lists.edit(
            head.list_id,
            EditEntry(
                expected_version=0,
                action="upsert",
                reason="Isolated test entry",
                entry=EntryDraft(identifier=NIT, primary_name=NAME, category="Test only"),
            ),
            ctx,
        ).list
    policy = policy_body()
    policy["checks"] = (policy["checks"] if mixed else []) + [
        {
            "check_id": "private-list-" + head.list_id,
            "source_id": head.list_id,
            "label": "Customer private list",
            "requirement": "required",
            "collection": "private_list",
            "freshness_hours": 24,
            "rationale": "Isolated explicit test policy",
        }
    ]
    ctx = context("repeat-policy-create")
    with state.write(ctx) as session:
        draft = session.policies.create(PolicyContent.model_validate(policy), ctx)
    ctx = context("repeat-policy-publish")
    with state.write(ctx) as session:
        policy = session.policies.publish(
            draft.policy_id,
            PublishPolicy(
                expected_revision=draft.revision, content_sha256=canonical_json_hash(draft.content)
            ),
            ctx,
        )
    payload = Directory().lookup_candidate(CANDIDATE)
    for key in ("nit_base", "calculated_check_digit"):
        payload.pop(key)
    ctx = context("repeat-case-create")
    with state.write(ctx) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="relationship",
                title="Isolated repeat review",
                candidate_ids=[CANDIDATE],
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(
                        question="Review", geography="National", as_of=datetime(2026, 8, 27).date()
                    ),
                ),
            ),
            [
                WorkEvidence(
                    evidence_id="isolated-directory",
                    kind="directory",
                    source_identity=CANDIDATE,
                    source_revision="test-directory-v1",
                    observed_at=datetime(2026, 8, 27, tzinfo=UTC),
                    complete=True,
                    payload=payload,
                    sha256=canonical_json_hash(payload),
                )
            ],
            ctx,
        )
    ctx = context("repeat-policy-apply")
    with state.write(ctx) as session:
        work = session.workflows.apply_policy(
            work.case_id,
            ApplyPolicyRequest(
                expected_revision=work.revision,
                policy_id=policy.policy_id,
                policy_revision=policy.revision,
                policy_sha256=policy.sha256,
            ),
            ctx,
        )
    ctx = context("repeat-watch-create")
    with state.write(ctx) as session:
        watch = session.repeated_work.create_watch(
            WatchContent(
                title="Isolated watch",
                case_id=work.case_id,
                owner="admin-a",
                policy_version=work.content.scope.policy_version,
                interval_hours=1,
                freshness_hours=24,
            ),
            ctx,
        )
    return head, work, watch


class Gate:
    def __init__(self, blocked=None):
        self.calls, self.blocked = [], blocked

    async def require_async(self, capability):
        self.calls.append(capability)
        if capability == self.blocked:
            raise ContractViolation("Isolated quarantine", code="CAPABILITY_QUARANTINED")


@pytest.mark.parametrize("mixed", [False, True])
def test_private_and_mixed_policy_refresh_once_without_double_billing(api_bundle, tmp_path, mixed):
    state = api_bundle.state
    head, work, watch = prepare(state, mixed=mixed)
    fetch, directory, gate = (
        SourceFetcher(),
        Directory(),
        Gate("organization_screening" if not mixed else None),
    )
    reads = OrganizationReads(
        tmp_path / "public-runtime", fetcher=fetch, now=lambda: state._clock.now_utc().timestamp()
    )
    service = RepeatedWorkService(state, reads, gate, directory)
    finished = asyncio.run(service.execute_watch(watch.watch_id, context("run-one-occurrence")))
    assert finished.last_error is None
    with state.read(context("read-result")) as session:
        saved = session.workflows.get(work.case_id, context("read-result"))
        usage = session.usage.attempts(context("read-result")).items
    assert saved.revision == work.revision + 1
    assert len(usage) == 1 and usage[0].units == 1 and usage[0].workflow == "watch_refresh"
    assert usage[0].source_calls == int(mixed)
    private = next(item for item in saved.evidence if item.kind == "private_list")
    assert private.payload["list"]["version"] == head.content_version
    assert "nit_base" not in private.payload and NIT not in private.model_dump_json()
    assert directory.calls == [CANDIDATE]
    assert len(fetch.calls) == (2 if mixed else 0)
    assert gate.calls == (
        ["organization_screening", "company_directory"] if mixed else ["company_directory"]
    )
    # A completed occurrence is not a new unit and never performs source work again.
    original_calls = list(gate.calls)
    gate.blocked = "company_directory"
    asyncio.run(service.execute_watch(watch.watch_id, context("retry-same-occurrence")))
    assert directory.calls == [CANDIDATE]
    assert len(fetch.calls) == (2 if mixed else 0)
    assert gate.calls == original_calls
    gate.blocked = None
    if mixed:
        ctx = context("create-second-watch")
        with state.write(ctx) as session:
            second = session.repeated_work.create_watch(
                WatchContent(
                    title="Second explicit watch",
                    case_id=work.case_id,
                    owner="admin-a",
                    policy_version=work.content.scope.policy_version,
                    interval_hours=1,
                    freshness_hours=24,
                ),
                ctx,
            )
        asyncio.run(service.execute_watch(second.watch_id, context("run-next-occurrence")))
        with state.read(context("read-new-usage")) as session:
            rows = session.usage.attempts(context("read-new-usage")).items
        assert len(rows) == 2 and sum(item.units for item in rows) == 2
        assert rows[0].source_calls == 0  # Cached public checks, fresh private matching.


def test_private_directory_gate_refuses_before_admission_or_fetch(api_bundle, tmp_path):
    state = api_bundle.state
    _, work, watch = prepare(state)
    directory, gate = Directory(), Gate("company_directory")
    service = RepeatedWorkService(state, None, gate, directory)
    with pytest.raises(ContractViolation, match="quarantine"):
        asyncio.run(service.execute_watch(watch.watch_id, context("blocked-directory")))
    assert directory.calls == []
    with state.read(context("verify-blocked")) as session:
        assert session.workflows.get(work.case_id, context("verify-blocked")) == work
        assert session.usage.attempts(context("verify-blocked")).items == []


def test_accepted_legacy_public_receipt_is_reconciled_without_private_work(api_bundle, tmp_path):
    state = api_bundle.state
    _, work, watch = prepare(state, mixed=True)
    fetch, directory = SourceFetcher(), Directory()
    reads = OrganizationReads(
        tmp_path / "legacy-runtime", fetcher=fetch, now=lambda: state._clock.now_utc().timestamp()
    )
    service = RepeatedWorkService(state, reads, company_directory=directory)
    ctx = context("legacy-original-admission")
    with state.write(ctx) as session:
        claimed = session.repeated_work.claim_watch(watch.watch_id, ctx)
    legacy_context = ctx.model_copy(update={"idempotency_key": claimed.operation_key})
    legacy = asyncio.run(
        service.screening.refresh(
            work.case_id, RefreshWorkRequest(expected_revision=work.revision), legacy_context
        )
    )
    assert legacy.revision == work.revision + 1
    # This is a retained pre-upgrade public completion, never a new private run.
    evidence, subject = asyncio.run(service.refresh(claimed, ctx))
    assert evidence == [] and subject is None
    with state.write(ctx) as session:
        finished = session.repeated_work.complete_refresh(claimed, evidence, subject, ctx)
    assert finished.last_error is None and directory.calls == []
    assert len(fetch.calls) == 2
    with state.read(ctx) as session:
        assert session.workflows.get(work.case_id, ctx) == legacy
        attempt = session.usage.attempts(ctx).items[0]
        assert attempt.units == 1 and attempt.source_calls == 1
        assert attempt.sources == [CANDIDATE + ":OFAC_SDN"]


def test_mixed_private_subject_failure_rolls_back_public_evidence_and_bills_zero(
    api_bundle, tmp_path
):
    state = api_bundle.state
    _, work, watch = prepare(state, mixed=True)
    fetch = SourceFetcher()

    class ChangedDirectory(Directory):
        def lookup_candidate(self, candidate):
            return {**super().lookup_candidate(candidate), "name": "Changed observation"}

    reads = OrganizationReads(
        tmp_path / "failure-runtime", fetcher=fetch, now=lambda: state._clock.now_utc().timestamp()
    )
    service = RepeatedWorkService(state, reads, company_directory=ChangedDirectory())
    result = asyncio.run(service.execute_watch(watch.watch_id, context("mismatch-run")))
    assert result.last_error == "SOURCE_REFRESH_FAILED" and len(fetch.calls) == 2
    ctx = context("verify-failed-composition")
    with state.read(ctx) as session:
        assert session.workflows.get(work.case_id, ctx) == work
        attempt = session.usage.attempts(ctx).items[0]
        assert attempt.outcome == "failed" and attempt.units == 0
        assert attempt.source_calls is None
