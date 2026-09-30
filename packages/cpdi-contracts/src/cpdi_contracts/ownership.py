"""Dated, typed ownership declarations with explicit gaps.

A declaration records what a counterparty, the customer or a cited official record
states about holders. CPDI has no access to the RUB (registro único de beneficiarios
finales) or any private registry; nothing here is a verified beneficial-owner fact.
Totals above 100 % are rejected per basis; undeclared remainders and incomplete
chains are shown as gaps, never as zero.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.documents import Corroboration, CorroborationLink, Review, verify_hash

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Percentage = Annotated[Decimal, Field(gt=0, le=100, max_digits=7, decimal_places=4)]
HUNDRED = Decimal(100)


class OwnershipModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class DeclaredParty(OwnershipModel):
    party_id: Key
    kind: Literal["entity", "natural_person"]
    name: Annotated[str, Field(min_length=1, max_length=300)]
    identifier_scheme: Literal["nit", "cc", "ce", "passport", "foreign_tax_id", "other"] | None = (
        None
    )
    identifier_value: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    chain_complete: bool | None = None

    @model_validator(mode="after")
    def typed(self) -> Self:
        if (self.identifier_scheme is None) != (self.identifier_value is None):
            raise ValueError("OWNERSHIP_IDENTIFIER_INCOMPLETE")
        if (self.kind == "entity") != (self.chain_complete is not None):
            raise ValueError("OWNERSHIP_CHAIN_MARKER_INVALID")
        return self


class Holding(OwnershipModel):
    holder: Key
    target: Key | None = None
    directness: Literal["direct", "indirect"]
    measure: Literal["economic", "voting"]
    percentage: Percentage
    note: Annotated[str, Field(max_length=500)] = ""


class OwnershipTable(OwnershipModel):
    """Parties and their declared holdings in the subject (target None) or an entity."""

    parties: Annotated[list[DeclaredParty], Field(max_length=100)] = []
    holdings: Annotated[list[Holding], Field(max_length=200)] = []


class BasisTotal(OwnershipModel):
    target: Key | None
    directness: Literal["direct", "indirect"]
    measure: Literal["economic", "voting"]
    declared: Annotated[str, Field(pattern=r"^\d{1,3}(?:\.\d{1,4})?$")]
    undeclared: Annotated[str, Field(pattern=r"^\d{1,3}(?:\.\d{1,4})?$")]


class ChainGap(OwnershipModel):
    party_id: Key
    reason: Literal["declared_incomplete", "declared_complete_without_holders"]


class EffectiveInterest(OwnershipModel):
    party_id: Key
    measure: Literal["economic", "voting"]
    percentage: Annotated[str, Field(pattern=r"^\d{1,3}(?:\.\d{1,4})?$")]
    basis: Literal["product_of_declared_direct_chain"] = "product_of_declared_direct_chain"


class OwnershipSummary(OwnershipModel):
    totals: list[BasisTotal]
    chain_gaps: list[ChainGap]
    effective: list[EffectiveInterest]
    natural_persons: int
    disclosure: Literal["declared_not_registry_verified"] = "declared_not_registry_verified"


def _text(value: Decimal) -> str:
    quantized = value.quantize(Decimal("0.0001"))
    text = format(quantized, "f").rstrip("0").rstrip(".")
    return text or "0"


def ownership_summary(table: OwnershipTable) -> OwnershipSummary:
    """Validate structure and derive totals, gaps and chain products deterministically."""
    parties = {party.party_id: party for party in table.parties}
    if len(parties) != len(table.parties):
        raise ValueError("OWNERSHIP_PARTY_DUPLICATE")
    keys = set()
    edges: dict[str, set[str]] = defaultdict(set)
    totals: dict[tuple[str | None, str, str], Decimal] = defaultdict(Decimal)
    for holding in table.holdings:
        holder = parties.get(holding.holder)
        target = parties.get(holding.target) if holding.target else None
        if holder is None or (holding.target and target is None):
            raise ValueError("OWNERSHIP_PARTY_UNKNOWN")
        if target is not None and target.kind != "entity":
            raise ValueError("OWNERSHIP_TARGET_NOT_ENTITY")
        if holding.holder == holding.target:
            raise ValueError("OWNERSHIP_SELF_HOLDING")
        key = (holding.holder, holding.target, holding.directness, holding.measure)
        if key in keys:
            raise ValueError("OWNERSHIP_HOLDING_DUPLICATE")
        keys.add(key)
        if holding.target:
            edges[holding.holder].add(holding.target)
        totals[(holding.target, holding.directness, holding.measure)] += holding.percentage
    if any(value > HUNDRED for value in totals.values()):
        raise ValueError("OWNERSHIP_TOTAL_EXCEEDS_100")
    state: dict[str, int] = {}

    def visit(node: str) -> None:
        if state.get(node) == 1:
            raise ValueError("OWNERSHIP_CYCLE")
        if state.get(node) == 2:
            return
        state[node] = 1
        for following in edges.get(node, ()):
            visit(following)
        state[node] = 2

    for party_id in sorted(parties):
        visit(party_id)
    held = {holding.target for holding in table.holdings if holding.target}
    gaps = []
    for party in table.parties:
        if party.kind != "entity":
            continue
        if party.chain_complete is False:
            gaps.append(ChainGap(party_id=party.party_id, reason="declared_incomplete"))
        elif party.party_id not in held:
            gaps.append(
                ChainGap(party_id=party.party_id, reason="declared_complete_without_holders")
            )
    direct: dict[tuple[str, str], list[tuple[str | None, Decimal]]] = defaultdict(list)
    for holding in table.holdings:
        if holding.directness == "direct":
            direct[(holding.holder, holding.measure)].append((holding.target, holding.percentage))

    def interest(party_id: str, measure: str) -> Decimal:
        # Acyclicity was proven above; each path multiplies declared direct shares only.
        total = Decimal(0)
        for target, share in direct.get((party_id, measure), []):
            fraction = share / HUNDRED
            total += fraction if target is None else fraction * interest(target, measure)
        return total

    effective = []
    for party in table.parties:
        if party.kind != "natural_person":
            continue
        for measure in ("economic", "voting"):
            value = interest(party.party_id, measure) * HUNDRED
            if value > 0:
                effective.append(
                    EffectiveInterest(
                        party_id=party.party_id,
                        measure=measure,
                        percentage=_text(min(value, HUNDRED)),
                    )
                )
    return OwnershipSummary(
        totals=[
            BasisTotal(
                target=target,
                directness=directness,
                measure=measure,
                declared=_text(value),
                undeclared=_text(HUNDRED - value),
            )
            for (target, directness, measure), value in sorted(
                totals.items(), key=lambda item: (item[0][0] or "", item[0][1], item[0][2])
            )
        ],
        chain_gaps=gaps,
        effective=effective,
        natural_persons=sum(party.kind == "natural_person" for party in table.parties),
    )


class OwnershipSource(OwnershipModel):
    kind: Literal["submission", "document", "case_evidence", "citation_only"]
    reference_id: Identifier | None = None
    reference_sha256: Digest | None = None
    citation: Annotated[str, Field(max_length=500)] = ""

    @model_validator(mode="after")
    def reference(self) -> Self:
        cited = self.kind == "citation_only"
        if cited == (self.reference_id is not None or self.reference_sha256 is not None):
            raise ValueError("OWNERSHIP_SOURCE_REFERENCE_INVALID")
        if not cited and (self.reference_id is None or self.reference_sha256 is None):
            raise ValueError("OWNERSHIP_SOURCE_REFERENCE_INVALID")
        if cited and len(self.citation) < 10:
            raise ValueError("OWNERSHIP_CITATION_REQUIRED")
        return self


class OwnershipContent(OwnershipModel):
    subject_name: Annotated[str, Field(min_length=1, max_length=300)]
    as_of: date
    provenance: Literal["counterparty_declaration", "customer_record", "official_record_reference"]
    source: OwnershipSource
    table: OwnershipTable
    notes: Annotated[str, Field(max_length=2000)] = ""

    @model_validator(mode="after")
    def provenance_source(self) -> Self:
        if not self.table.parties or not self.table.holdings:
            raise ValueError("OWNERSHIP_TABLE_EMPTY")
        if self.source.kind == "submission" and self.provenance != "counterparty_declaration":
            raise ValueError("OWNERSHIP_PROVENANCE_SOURCE_MISMATCH")
        if self.provenance == "official_record_reference" and len(self.source.citation) < 10:
            raise ValueError("OWNERSHIP_CITATION_REQUIRED")
        ownership_summary(self.table)
        return self


class CreateOwnership(OwnershipModel):
    case_id: Identifier
    content: OwnershipContent


class ReviseOwnership(OwnershipModel):
    expected_revision: Annotated[int, Field(ge=1)]
    content: OwnershipContent


class ReviewOwnership(OwnershipModel):
    expected_revision: Annotated[int, Field(ge=1)]
    review: Review
    corroboration: Corroboration
    links: Annotated[list[CorroborationLink], Field(max_length=10)] = []
    rationale: Annotated[str, Field(min_length=10, max_length=2000)]


class OwnershipRevision(OwnershipModel):
    schema_version: Literal["ownership-declaration/1"] = "ownership-declaration/1"
    tenant_id: Identifier
    declaration_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    case_id: Identifier
    content: OwnershipContent
    summary: OwnershipSummary
    review: Review = "unreviewed"
    corroboration: Corroboration = "not_corroborated"
    links: Annotated[list[CorroborationLink], Field(max_length=10)] = []
    rationale: Annotated[str, Field(max_length=2000)] = ""
    recorded_by: Identifier
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if self.summary != ownership_summary(self.content.table):
            raise ValueError("OWNERSHIP_SUMMARY_MISMATCH")
        if self.corroboration != "not_corroborated" and not self.links:
            raise ValueError("CORROBORATION_EVIDENCE_REQUIRED")
        reviewed = self.review != "unreviewed" or self.corroboration != "not_corroborated"
        if reviewed and len(self.rationale) < 10:
            raise ValueError("REVIEW_RATIONALE_REQUIRED")
        verify_hash(self, "OWNERSHIP_HASH_MISMATCH")
        return self


class OwnershipPage(OwnershipModel):
    items: Annotated[list[OwnershipRevision], Field(max_length=50)]
    next_cursor: str | None


class ValidateOwnership(OwnershipModel):
    table: OwnershipTable


__all__ = [
    "BasisTotal",
    "ChainGap",
    "CreateOwnership",
    "DeclaredParty",
    "EffectiveInterest",
    "Holding",
    "OwnershipContent",
    "OwnershipPage",
    "OwnershipRevision",
    "OwnershipSource",
    "OwnershipSummary",
    "OwnershipTable",
    "ReviewOwnership",
    "ReviseOwnership",
    "ValidateOwnership",
    "ownership_summary",
]
