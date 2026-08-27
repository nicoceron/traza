from __future__ import annotations

import pytest
from conftest import agent_context

from cpdi_agent import TOOL_NAMES
from cpdi_contracts import ContractViolation


def code(error: ContractViolation) -> str:
    return error.to_error_detail().code


def test_registry_contains_exactly_six_tools_with_strict_schemas(registry) -> None:
    assert registry.names() == TOOL_NAMES
    assert tuple(registry.json_schemas()) == TOOL_NAMES
    for schema in registry.json_schemas().values():
        assert schema["additionalProperties"] is False
        assert schema["type"] == "object"
    for name in ("metric_run", "analytics_query", "report_prepare_draft"):
        assert registry.json_schemas()[name]["properties"]["parameters"]["type"] == "array"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("name", "payload", "expected_evidence"),
    [
        ("catalog_search", {"query": "empleo"}, []),
        ("catalog_get_asset", {"asset_id": "asset-1"}, ["evidence-asset-1"]),
        ("document_search", {"query": "PIB", "filters": {}}, []),
        (
            "metric_run",
            {"metric_version_id": "metric-v1", "parameters": {}},
            ["evidence-metric-1"],
        ),
        (
            "analytics_query",
            {"sql": "SELECT 1", "limits": {"max_rows": 1000}},
            ["evidence-query-1"],
        ),
        (
            "report_prepare_draft",
            {
                "template_code": "decision-brief",
                "template_version": 1,
                "parameters": {},
                "idempotency_key": "draft-key-001",
            },
            ["evidence-report-1"],
        ),
    ],
)
async def test_each_tool_invokes_only_its_typed_service(
    registry, context, name, payload, expected_evidence
) -> None:
    result = await registry.invoke(name, payload, context)
    assert result.ok
    assert [str(item.evidence_id) for item in result.evidence] == expected_evidence
    assert result.error is None


@pytest.mark.anyio
async def test_query_rows_are_clamped_to_context(registry, services) -> None:
    result = await registry.invoke(
        "analytics_query",
        {"sql": "SELECT 1", "limits": {"max_rows": 999}},
        agent_context(),
    )
    assert result.ok
    request = services.queries.calls[0][0]
    assert request.limits.max_rows == 25


@pytest.mark.anyio
async def test_strict_parameter_array_is_reconstructed_as_typed_dto_map(registry, services) -> None:
    result = await registry.invoke(
        "analytics_query",
        {
            "sql": "SELECT $code",
            "parameters": [{"name": "code", "value": "11"}],
            "limits": {"max_rows": 10},
        },
        agent_context(),
    )
    assert result.ok
    assert services.queries.calls[0][0].parameters == {"code": "11"}


@pytest.mark.anyio
async def test_unknown_extra_and_identity_fields_fail_strictly(registry, context) -> None:
    with pytest.raises(ContractViolation) as unknown:
        await registry.invoke("catalog_search", {"query": "x", "unexpected": 1}, context)
    assert code(unknown.value) == "AGENT_TOOL_INPUT_INVALID"
    with pytest.raises(ContractViolation) as identity:
        await registry.invoke(
            "catalog_search", {"query": "x", "principal_id": "someone-else"}, context
        )
    assert code(identity.value) == "AGENT_TOOL_INPUT_INVALID"


@pytest.mark.anyio
async def test_unknown_tool_is_rejected(registry, context) -> None:
    with pytest.raises(ContractViolation) as caught:
        await registry.invoke("shell", {}, context)
    assert code(caught.value) == "AGENT_TOOL_NOT_FOUND"
