"""Bounded OpenAI Agents SDK adapter with strict tools and non-sensitive traces."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

from agents import Agent, FunctionTool, ModelSettings, RunConfig, Runner

from cpdi_agent.models import AgentRuntimeLimits, ModelRunReceipt, ToolInvoker
from cpdi_contracts import (
    AgentContext,
    AgentDraft,
    AgentRunRequest,
    JsonObject,
    canonical_json_dumps,
    canonical_json_hash,
)

AGENT_INSTRUCTIONS = """You are the constrained CPDI public-data analyst.
Use only the six supplied read/evidence tools. Never invent records, numbers, identities,
relationships, or citations. Every material claim must cite evidence_id values returned by
successful tool calls in this run. Label inferences as uncertain. Do not make legal conclusions.
For compliance work, describe public-record evidence and uncertainty; never declare guilt.
Do not request secrets, local files, arbitrary URLs, shell access, database access, or publication.
Return the exact AgentDraft schema. If evidence is insufficient, say so in caveats and unresolved
questions instead of guessing.
"""


class AgentsSdkModelRuntime:
    def __init__(
        self,
        limits: AgentRuntimeLimits,
        *,
        runner: Any = Runner,
    ) -> None:
        if not limits.model:
            raise ValueError("AGENT_MODEL_REQUIRED")
        self._limits = limits
        self._runner = runner

    async def run(
        self,
        request: AgentRunRequest,
        context: AgentContext,
        invoke_tool: ToolInvoker,
        schemas: Mapping[str, JsonObject],
    ) -> ModelRunReceipt:
        tools: list[FunctionTool] = []
        for name in schemas:
            tools.append(self._tool(name, schemas[name], invoke_tool))
        agent = Agent[AgentContext](
            name="CPDI Public Data Analyst",
            instructions=AGENT_INSTRUCTIONS,
            model=self._limits.model,
            model_settings=ModelSettings(
                parallel_tool_calls=False,
                max_tokens=self._limits.max_output_tokens,
                store=False,
            ),
            tools=tools,
            output_type=AgentDraft,
        )
        trace_id = f"trace_{canonical_json_hash(str(context.agent_run_id))[:32]}"
        run_config = RunConfig(
            trace_include_sensitive_data=False,
            workflow_name="CPDI constrained public-data analysis",
            trace_id=trace_id,
            group_id=str(context.agent_run_id),
            trace_metadata={
                "agent_run_id": str(context.agent_run_id),
                "purpose_code": context.purpose_code,
                "prompt_version": self._limits.prompt_version,
            },
            model_settings=ModelSettings(
                parallel_tool_calls=False,
                max_tokens=self._limits.max_output_tokens,
                store=False,
            ),
        )
        model_input = canonical_json_dumps(
            {
                "question": request.question,
                "locale": request.locale,
                "requested_output": request.requested_output,
                "case_id": request.case_id,
                "purpose_code": request.purpose_code,
            }
        )
        async with asyncio.timeout(self._limits.request_timeout_seconds):
            result = await self._runner.run(
                agent,
                model_input,
                context=context,
                max_turns=self._limits.max_turns,
                run_config=run_config,
            )
        draft = result.final_output_as(AgentDraft, raise_if_incorrect_type=True)
        usage = result.context_wrapper.usage
        return ModelRunReceipt(
            draft=draft,
            requests=int(usage.requests),
            input_tokens=int(usage.input_tokens),
            output_tokens=int(usage.output_tokens),
        )

    def _tool(
        self,
        name: str,
        schema: JsonObject,
        invoke_tool: ToolInvoker,
    ) -> FunctionTool:
        async def invoke(_tool_context: Any, arguments_json: str) -> str:
            try:
                payload = json.loads(arguments_json)
            except json.JSONDecodeError:
                payload = None
            if not isinstance(payload, dict):
                return canonical_json_dumps(
                    {
                        "contract_version": "1.0",
                        "ok": False,
                        "error": {
                            "code": "AGENT_TOOL_INPUT_INVALID",
                            "safe_message": "Tool input is not a JSON object.",
                            "retryable": False,
                        },
                    }
                )
            envelope = await invoke_tool(name, payload)
            return canonical_json_dumps(envelope)

        return FunctionTool(
            name=name,
            description=(
                "CPDI typed service tool. Inputs are strict and outputs include evidence IDs; "
                "failed calls return only a safe error code."
            ),
            params_json_schema=dict(schema),
            on_invoke_tool=invoke,
            strict_json_schema=True,
            timeout_seconds=float(self._limits.request_timeout_seconds),
            timeout_behavior="raise_exception",
        )


__all__ = ["AGENT_INSTRUCTIONS", "AgentsSdkModelRuntime"]
