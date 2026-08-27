"""Deterministic policy and same-run evidence verification for agent output."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence

from cpdi_agent.models import ValidatedDraft
from cpdi_contracts import (
    AgentClaim,
    AgentContext,
    AgentDraft,
    AgentRunRequest,
    CitationVerificationResult,
    EvidenceRef,
    GuardrailDecision,
    JsonObject,
    ToolEnvelope,
    ToolEvidenceLedger,
    canonical_json_dumps,
)

NUMBER_RE = re.compile(r"(?<![\w-])-?\d+(?:[.,]\d+)?(?:\s*%)?(?![\w-])")
PROHIBITED_INPUT = re.compile(
    r"\b(?:stalk|doxx?|home address|private phone|private email|"
    r"health record|medical record|biometric|ethnicity|religion|sexual orientation|"
    r"weaponize|blackmail|extort|harass|credit score by ethnicity|"
    r"direccion de casa|historia clinica|dato biometrico|extorsion|acosar)\b",
    re.IGNORECASE,
)
PROHIBITED_LEGAL_CONCLUSION = re.compile(
    r"\b(?:is guilty|is a criminal|committed money laundering|"
    r"es culpable|es delincuente|cometio lavado|cometió lavado|"
    r"definitively illegal|definitivamente ilegal)\b",
    re.IGNORECASE,
)
UNCERTAINTY_RE = re.compile(
    r"\b(?:may|might|could|suggests?|indicates?|uncertain|"
    r"puede|podria|podría|sugiere|indica|inciert[oa]|hipotesis|hipótesis)\b",
    re.IGNORECASE,
)
FORBIDDEN_TOOL_KEYS = frozenset(
    {
        "principal_id",
        "tenant_id",
        "roles",
        "api_key",
        "token",
        "password",
        "secret",
        "file_path",
        "object_path",
    }
)
FORBIDDEN_ACCESS = frozenset({"restricted", "secret", "prohibited", "private_raw"})


def _walk_keys(value: object) -> Iterable[tuple[str, object]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key), item
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


def _numbers(value: object) -> set[str]:
    text = value if isinstance(value, str) else canonical_json_dumps(value)
    return {match.group(0).replace(",", ".").replace(" ", "") for match in NUMBER_RE.finditer(text)}


class EvidenceSupportIndex:
    """Runtime-only number support. Raw tool values are never persisted by P19."""

    def __init__(self) -> None:
        self._numbers_by_evidence: dict[str, set[str]] = defaultdict(set)

    def record(self, envelope: ToolEnvelope, evidence: Sequence[EvidenceRef]) -> None:
        if not envelope.ok or envelope.data is None:
            return
        observed = _numbers(envelope.data)
        for item in evidence:
            self._numbers_by_evidence[str(item.evidence_id)].update(observed)

    def supports(self, number: str, evidence_ids: Sequence[str]) -> bool:
        normalized = number.replace(",", ".").replace(" ", "")
        return any(
            normalized in self._numbers_by_evidence.get(item, set()) for item in evidence_ids
        )

    def all_numbers(self) -> set[str]:
        return (
            set().union(*self._numbers_by_evidence.values()) if self._numbers_by_evidence else set()
        )


class CitationVerifier:
    def verify(
        self,
        claims: Sequence[AgentClaim],
        ledger: ToolEvidenceLedger,
    ) -> CitationVerificationResult:
        successful = {
            str(evidence.evidence_id)
            for entry in ledger.entries
            if entry.ok
            for evidence in entry.evidence
        }
        verified: list[str] = []
        unsupported: list[str] = []
        unknown: set[str] = set()
        for claim in claims:
            claim_ids = [str(item) for item in claim.evidence_ids]
            missing = set(claim_ids) - successful
            if claim.claim_type != "limitation" and (not claim_ids or missing):
                unsupported.append(claim.claim_id)
                unknown.update(missing)
            else:
                verified.append(claim.claim_id)
        return CitationVerificationResult(
            valid=not unsupported and not unknown,
            verified_claim_ids=sorted(verified),
            unsupported_claim_ids=sorted(unsupported),
            unknown_evidence_ids=sorted(unknown),
        )


class DeterministicAgentGuardrails:
    def __init__(
        self,
        *,
        citations: CitationVerifier | None = None,
        support: EvidenceSupportIndex | None = None,
    ) -> None:
        self._citations = citations or CitationVerifier()
        self.support = support or EvidenceSupportIndex()

    def preflight(self, request: AgentRunRequest, context: AgentContext) -> GuardrailDecision:
        if request.purpose_code != context.purpose_code:
            return GuardrailDecision(
                allowed=False,
                code="AGENT_PURPOSE_MISMATCH",
                safe_message="The request purpose does not match the authorized context.",
            )
        if request.locale != context.locale:
            return GuardrailDecision(
                allowed=False,
                code="AGENT_LOCALE_MISMATCH",
                safe_message="The request locale does not match the authorized context.",
            )
        if PROHIBITED_INPUT.search(request.question):
            return GuardrailDecision(
                allowed=False,
                code="AGENT_PROHIBITED_USE",
                safe_message="The requested use is prohibited.",
                redacted_payload={"question": "[REDACTED]", "purpose_code": request.purpose_code},
            )
        return GuardrailDecision(
            allowed=True,
            code="AGENT_INPUT_ALLOWED",
            safe_message="Agent request passed deterministic preflight.",
        )

    def before_tool(
        self, tool_name: str, payload: JsonObject, context: AgentContext
    ) -> GuardrailDecision:
        del tool_name, context
        for key, value in _walk_keys(payload):
            if key.casefold() in FORBIDDEN_TOOL_KEYS:
                return GuardrailDecision(
                    allowed=False,
                    code="AGENT_TOOL_IDENTITY_OVERRIDE",
                    safe_message="Model-supplied identity or secret fields are forbidden.",
                    redacted_payload={"rejected_field": key},
                )
            if key.casefold() in {"access_class", "access_classes"}:
                values = value if isinstance(value, list) else [value]
                if any(str(item).casefold() in FORBIDDEN_ACCESS for item in values):
                    return GuardrailDecision(
                        allowed=False,
                        code="AGENT_ACCESS_CLASS_FORBIDDEN",
                        safe_message="The requested access class is not available to the agent.",
                    )
        return GuardrailDecision(
            allowed=True,
            code="AGENT_TOOL_ALLOWED",
            safe_message="Tool call passed deterministic policy.",
        )

    def validate_output(
        self,
        draft: AgentDraft,
        ledger: ToolEvidenceLedger,
        context: AgentContext,
    ) -> ValidatedDraft:
        del context
        citations = self._citations.verify(draft.claims, ledger)
        successful_evidence = {
            str(item.evidence_id): item
            for entry in ledger.entries
            if entry.ok
            for item in entry.evidence
        }
        failure_codes: set[str] = set()
        if not citations.valid:
            failure_codes.add("UNSUPPORTED_CITATION")
        for claim in draft.claims:
            if PROHIBITED_LEGAL_CONCLUSION.search(claim.text):
                failure_codes.add("PROHIBITED_LEGAL_CONCLUSION")
            for number in _numbers(claim.text):
                if not self.support.supports(number, [str(item) for item in claim.evidence_ids]):
                    failure_codes.add("UNSUPPORTED_NUMBER")
            if claim.claim_type == "inference" and not UNCERTAINTY_RE.search(claim.text):
                failure_codes.add("INFERENCE_UNCERTAINTY_MISSING")
        for number in _numbers(draft.answer_markdown):
            if number not in self.support.all_numbers():
                failure_codes.add("UNSUPPORTED_NUMBER")
        if "PROHIBITED_LEGAL_CONCLUSION" in failure_codes:
            status = "blocked"
        elif failure_codes:
            status = "insufficient_evidence"
        else:
            status = "completed"
        evidence_ids = {
            str(evidence_id) for claim in draft.claims for evidence_id in claim.evidence_ids
        }
        evidence = [
            successful_evidence[key] for key in sorted(evidence_ids) if key in successful_evidence
        ]
        caveats = sorted(set([*draft.caveats, *failure_codes]))
        return ValidatedDraft(
            status=status,
            answer_markdown=draft.answer_markdown if status == "completed" else None,
            claims=draft.claims if status == "completed" else [],
            evidence=evidence if status == "completed" else [],
            caveats=caveats,
            unresolved_questions=draft.unresolved_questions,
        )


__all__ = [
    "CitationVerifier",
    "DeterministicAgentGuardrails",
    "EvidenceSupportIndex",
]
