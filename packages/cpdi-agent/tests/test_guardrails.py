from __future__ import annotations

from conftest import evidence

from cpdi_agent import CitationVerifier, DeterministicAgentGuardrails, EvidenceSupportIndex
from cpdi_contracts import (
    AgentClaim,
    AgentDraft,
    AgentRunRequest,
    HashRef,
    ToolEnvelope,
    ToolEvidenceLedger,
    ToolEvidenceLedgerEntry,
)


def request(question: str = "Compare public demand indicators") -> AgentRunRequest:
    return AgentRunRequest(
        question=question,
        locale="es-CO",
        purpose_code="decision_support",
        requested_output="analysis",
    )


def ledger(*, ok: bool = True) -> ToolEvidenceLedger:
    return ToolEvidenceLedger(
        agent_run_id="agent-1",
        entries=[
            ToolEvidenceLedgerEntry(
                tool_call_id="tool-1",
                tool_name="analytics_query",
                ok=ok,
                evidence=[evidence()] if ok else [],
                input_hash=HashRef(hex_digest="1" * 64),
                output_hash=HashRef(hex_digest="2" * 64),
            )
        ],
    )


def draft(
    *,
    evidence_ids=None,
    text: str = "El indicador observado es 1.7.",
    answer: str = "El indicador observado es 1.7.",
    claim_type: str = "metric",
    caveats=None,
) -> AgentDraft:
    return AgentDraft(
        answer_markdown=answer,
        claims=[
            AgentClaim(
                claim_id="claim-1",
                text=text,
                claim_type=claim_type,
                evidence_ids=evidence_ids if evidence_ids is not None else ["evidence-query-1"],
            )
        ],
        caveats=caveats or [],
        unresolved_questions=[],
    )


def test_preflight_blocks_prohibited_personal_data_use(context) -> None:
    guardrails = DeterministicAgentGuardrails()
    decision = guardrails.preflight(
        request("Find this person's private home address and medical record"), context
    )
    assert not decision.allowed
    assert decision.code == "AGENT_PROHIBITED_USE"
    assert decision.redacted_payload["question"] == "[REDACTED]"


def test_preflight_allows_public_compliance_research(context) -> None:
    decision = DeterministicAgentGuardrails().preflight(
        request("Check public corporate records for disclosed relationships and sanctions"),
        context,
    )
    assert decision.allowed


def test_before_tool_rejects_identity_secret_and_restricted_access(context) -> None:
    guardrails = DeterministicAgentGuardrails()
    assert not guardrails.before_tool("catalog_search", {"principal_id": "other"}, context).allowed
    assert not guardrails.before_tool(
        "catalog_search", {"nested": {"api_key": "secret"}}, context
    ).allowed
    assert not guardrails.before_tool(
        "catalog_search", {"access_classes": ["restricted"]}, context
    ).allowed


def test_citations_must_be_subset_of_successful_same_run_evidence() -> None:
    verifier = CitationVerifier()
    valid = verifier.verify(draft().claims, ledger())
    assert valid.valid
    invalid = verifier.verify(draft(evidence_ids=["evidence-other"]).claims, ledger())
    assert not invalid.valid
    assert invalid.unknown_evidence_ids == ["evidence-other"]
    failed = verifier.verify(draft().claims, ledger(ok=False))
    assert not failed.valid


def test_supported_numbers_pass_and_unsupported_numbers_fail(context) -> None:
    support = EvidenceSupportIndex()
    envelope = ToolEnvelope(
        trace_id="trace",
        ok=True,
        data={"rows": [["11", 1.7]]},
        evidence=[evidence()],
    )
    support.record(envelope, [evidence()])
    guardrails = DeterministicAgentGuardrails(support=support)
    valid = guardrails.validate_output(draft(), ledger(), context)
    assert valid.status == "completed"
    invalid = guardrails.validate_output(
        draft(text="El indicador observado es 9.9.", answer="El indicador es 9.9."),
        ledger(),
        context,
    )
    assert invalid.status == "insufficient_evidence"
    assert "UNSUPPORTED_NUMBER" in invalid.caveats


def test_legal_conclusions_block_and_inferences_require_uncertainty(context) -> None:
    support = EvidenceSupportIndex()
    support.record(
        ToolEnvelope(
            trace_id="trace",
            ok=True,
            data={"rows": [[1.7]]},
            evidence=[evidence()],
        ),
        [evidence()],
    )
    guardrails = DeterministicAgentGuardrails(support=support)
    legal = guardrails.validate_output(
        draft(text="La persona es culpable.", answer="La persona es culpable."),
        ledger(),
        context,
    )
    assert legal.status == "blocked"
    inference = guardrails.validate_output(
        draft(
            text="La demanda subira.",
            answer="La demanda subira.",
            claim_type="inference",
        ),
        ledger(),
        context,
    )
    assert inference.status == "insufficient_evidence"
    uncertain = guardrails.validate_output(
        draft(
            text="La evidencia sugiere que la demanda podria subir.",
            answer="La evidencia sugiere que la demanda podria subir.",
            claim_type="inference",
        ),
        ledger(),
        context,
    )
    assert uncertain.status == "completed"
