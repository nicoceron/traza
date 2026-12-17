"""Policy-selected readers use actual runtime parsing/cache and isolated state."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from apps.api.tests.conftest import api_bundle as api_bundle
from apps.api.tests.test_policy_routes import policy_body
from ops.runtime import organization_reads as runtime
from tests.e2e.asgi_client import ASGIClient as TestClient
from tests.e2e.test_multisource_organization_screening import SourceFetcher

from cpdi_api import create_app
from cpdi_contracts import ContractViolation, MutationContext, canonical_json_hash
from cpdi_contracts.policy import ApplyPolicyRequest, PolicyContent, PublishPolicy
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    WorkContent,
    WorkEvidence,
    WorkRevision,
    WorkScope,
)


def context(key):
    return MutationContext(
        trace_id="policy-source-test",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key=key,
    )


def case_with_policy(state, source_id="OFAC_SDN", requirement="required", additional_source=None):
    body = policy_body()
    body["checks"][0].update(
        source_id=source_id, check_id="source-" + source_id, requirement=requirement
    )
    if additional_source:
        body["checks"].append(
            {
                **body["checks"][0],
                "source_id": additional_source,
                "check_id": "source-" + additional_source,
            }
        )
    ctx = context("create-scope-policy")
    with state.write(ctx) as session:
        draft = session.policies.create(PolicyContent.model_validate(body), ctx)
    ctx = context("publish-scope-policy")
    with state.write(ctx) as session:
        policy = session.policies.publish(
            draft.policy_id,
            PublishPolicy(
                expected_revision=draft.revision, content_sha256=canonical_json_hash(draft.content)
            ),
            ctx,
        )
    payload = {"name": "Synthetic Corp"}
    ctx = context("create-scope-work")
    with state.write(ctx) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="relationship",
                title="Isolated source selection",
                candidate_ids=["company-candidate-" + "a" * 64],
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(
                        question="Test scope",
                        geography="National",
                        as_of=datetime(2026, 9, 7).date(),
                    ),
                ),
            ),
            [
                WorkEvidence(
                    evidence_id="selected-test-company",
                    kind="directory",
                    source_identity="isolated-test-company",
                    source_revision="test-only",
                    observed_at=datetime(2026, 9, 7, tzinfo=UTC),
                    complete=True,
                    payload=payload,
                    sha256=canonical_json_hash(payload),
                )
            ],
            ctx,
        )
    ctx = context("apply-scope-policy")
    with state.write(ctx) as session:
        return session.workflows.apply_policy(
            work.case_id,
            ApplyPolicyRequest(
                expected_revision=work.revision,
                policy_id=policy.policy_id,
                policy_revision=policy.revision,
                policy_sha256=policy.sha256,
            ),
            ctx,
        )


def refresh_request(bundle, reads, work, key):
    services = replace(bundle.services, organization_reads=reads)
    client = TestClient(create_app(bundle.settings, services))
    return client.post(
        f"/v1/workflows/{work.case_id}/screening",
        json={"expected_revision": work.revision},
        headers={**bundle.auth, "Idempotency-Key": key},
    )


@pytest.mark.parametrize(
    "source_id,urls,expected_execution",
    [
        ("OFAC_SDN", [runtime.SDN_URL, runtime.ALT_URL], "succeeded"),
        ("UN_SECURITY_COUNCIL", [], "failed"),
    ],
)
def test_policy_executes_and_retains_only_its_selected_reader(
    api_bundle, tmp_path, source_id, urls, expected_execution
):
    fetch = SourceFetcher()
    runtime_reads = runtime.OrganizationReads(tmp_path / "selected-runtime", fetcher=fetch)
    work = case_with_policy(api_bundle.state, source_id)
    response = refresh_request(api_bundle, runtime_reads, work, "selected-source-refresh")
    assert response.status_code == 200, response.text
    result = WorkRevision.model_validate(response.json())
    assert [str(request.url) for request, _ in fetch.calls] == urls
    assert [
        item.payload["check"]["source_id"] for item in result.evidence if item.kind == "screening"
    ] == [source_id]
    assert result.content.checks[0].execution == expected_execution
    assert not list(runtime_reads.scratch.iterdir())


def test_not_applicable_policy_does_not_fetch_sources(api_bundle, tmp_path):
    fetch = SourceFetcher()
    work = case_with_policy(api_bundle.state, requirement="not_applicable")
    response = refresh_request(
        api_bundle,
        runtime.OrganizationReads(tmp_path / "not-applicable", fetcher=fetch),
        work,
        "not-applicable-refresh",
    )
    assert response.status_code == 400, response.text
    assert "WORK_POLICY_NO_AUTOMATIC_CHECKS" in response.text
    assert fetch.calls == []


def test_reader_cannot_return_a_source_outside_published_selection(api_bundle, tmp_path):
    reads = runtime.OrganizationReads(tmp_path / "wrong-selection", fetcher=SourceFetcher())

    class IncorrectSelector:
        async def screening_sources(self, name, source_ids):
            assert source_ids == ["OFAC_SDN"]
            return await reads.screening_sources(name, ["UN_SECURITY_COUNCIL"])

    work = case_with_policy(api_bundle.state)
    response = refresh_request(api_bundle, IncorrectSelector(), work, "mismatched-source-refresh")
    assert response.status_code == 400, response.text
    assert "WORK_POLICY_SOURCE_SCOPE_INVALID" in response.text
    with api_bundle.state.read(context("verify-source-failure")) as session:
        assert session.workflows.get(work.case_id, context("verify-source-failure")) == work


@pytest.mark.parametrize(
    "source_ids", [[], ["OFAC_SDN", "OFAC_SDN"], ["UNKNOWN"], ["OFAC_SDN", "UNKNOWN"]]
)
def test_invalid_source_selection_rejected_before_fetch(tmp_path, source_ids):
    fetch = SourceFetcher()
    service = runtime.OrganizationReads(tmp_path, fetcher=fetch)
    with pytest.raises(ContractViolation, match="distinct supported"):
        asyncio.run(service.screening_sources("Synthetic Corp", source_ids))
    assert fetch.calls == []
