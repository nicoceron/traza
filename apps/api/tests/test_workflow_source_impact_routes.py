"""Private exact-revision operational annotations; no upstream calls or live writes."""

import pytest
from fastapi.testclient import TestClient
from test_operations_routes import client_for, relationship_case

from cpdi_contracts import CreateApiClientRequest, MutationContext
from cpdi_contracts.workflows import UpdateWorkRequest


def test_source_impact_requires_exact_revision_and_binds_the_saved_work(api_bundle):
    work = relationship_case(api_bundle)
    context = MutationContext(
        trace_id="impact-new-head",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="impact-new-head",
    )
    content = work.content.model_copy(deep=True)
    content.note = "A later isolated revision must not substitute the requested report cutoff."
    with api_bundle.state.write(context) as session:
        head = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=1, content=content), context
        )
    assert head.revision == 2 and head.sha256 != work.sha256
    client = TestClient(api_bundle.public)
    path = f"/v1/workflows/{work.case_id}/source-impact"
    assert client.get(path + "?revision=1").status_code == 401
    result = client.get(path + "?revision=1", headers=api_bundle.auth)
    assert result.status_code == 200, result.text
    value = result.json()
    assert (value["tenant_id"], value["case_id"], value["revision"], value["work_sha256"]) == (
        work.tenant_id,
        work.case_id,
        1,
        work.sha256,
    )
    assert len(value["capabilities"]) == 1
    assert value["capabilities"][0]["evidence_ids"] == ["test-directory"]
    assert client.get(path + "?revision=999", headers=api_bundle.auth).status_code == 404


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?revision=0",
        "?revision=-1",
        "?revision=head",
        "?revision=1&revision=2",
        "?revision=1&tenant_id=tenant-b",
    ],
)
def test_source_impact_rejects_ambiguous_or_missing_revision(api_bundle, query):
    work = relationship_case(api_bundle)
    result = TestClient(api_bundle.public).get(
        f"/v1/workflows/{work.case_id}/source-impact{query}", headers=api_bundle.auth
    )
    assert result.status_code in {400, 422}, result.text


def test_source_impact_does_not_disclose_foreign_cases_or_grant_steward_private_access(api_bundle):
    work = relationship_case(api_bundle)
    client = TestClient(api_bundle.public)
    path = f"/v1/workflows/{work.case_id}/source-impact?revision=1"
    steward = client_for(api_bundle, "data_steward", "impact-route-steward")
    assert client.get(path, headers=steward).status_code == 403
    context = MutationContext(
        trace_id="impact-foreign",
        principal_id="admin-b",
        tenant_id="tenant-b",
        purpose_code="test",
        idempotency_key="impact-foreign",
    )
    with api_bundle.state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-b", display_name="Isolated reader", roles=["analyst"]
            ),
            context,
        )
    foreign = {"Authorization": f"Bearer {issued.bearer_token.get_secret_value()}"}
    assert client.get(path, headers=foreign).status_code == 404
