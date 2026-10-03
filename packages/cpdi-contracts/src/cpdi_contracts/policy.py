"""Tenant review policies: customer rules, not legal or provider-access approval."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Text = Annotated[str, Field(min_length=1, max_length=1000)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]

# Versioned work-ordering rules. Each orders the same two attention categories ahead of
# routine review, so a tier means the same depth under every rule in one shared queue.
PriorityRule = Literal[
    "mandatory_gaps_then_candidate_findings_then_routine/1",
    "candidate_findings_then_mandatory_gaps_then_routine/1",
]
DEFAULT_PRIORITY_RULE: PriorityRule = "mandatory_gaps_then_candidate_findings_then_routine/1"
PRIORITY_TIERS: dict[str, tuple[str, str, str]] = {
    "mandatory_gaps_then_candidate_findings_then_routine/1": (
        "mandatory_evidence",
        "candidate_findings",
        "routine",
    ),
    "candidate_findings_then_mandatory_gaps_then_routine/1": (
        "candidate_findings",
        "mandatory_evidence",
        "routine",
    ),
}
PRIORITY_EXPLANATIONS = {
    "mandatory_gaps_then_candidate_findings_then_routine/1": (
        "Primero, información obligatoria faltante o vencida; después, hallazgos candidatos "
        "pendientes de revisión; en otro caso, revisión ordinaria."
    ),
    "candidate_findings_then_mandatory_gaps_then_routine/1": (
        "Primero, hallazgos candidatos pendientes de revisión; después, información obligatoria "
        "faltante o vencida; en otro caso, revisión ordinaria."
    ),
}


def priority_category(
    rule: str, *, mandatory_gaps: int, candidate_findings: int
) -> tuple[int, str]:
    """Tier and category of one case's current attention under its pinned rule."""
    present = {
        "mandatory_evidence": mandatory_gaps > 0,
        "candidate_findings": candidate_findings > 0,
        "routine": True,
    }
    for tier, category in enumerate(PRIORITY_TIERS[rule]):
        if present[category]:
            return tier, category
    raise ValueError("PRIORITY_RULE_INCOMPLETE")


class PolicyModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PolicyCheck(PolicyModel):
    check_id: Identifier
    source_id: Identifier
    label: Annotated[str, Field(min_length=1, max_length=200)]
    requirement: Literal["required", "optional", "not_applicable"]
    collection: Literal["existing_reader", "manual_evidence", "private_list"]
    freshness_hours: Annotated[int, Field(ge=1, le=8760)]
    rationale: Text

    @model_validator(mode="after")
    def reader(self) -> Self:
        if self.collection == "existing_reader":
            if self.source_id not in {"OFAC_SDN", "UN_SECURITY_COUNCIL"}:
                raise ValueError("POLICY_SOURCE_READER_UNSUPPORTED")
            if self.check_id != "source-" + self.source_id:
                raise ValueError("POLICY_SOURCE_CHECK_ID_MISMATCH")
        elif self.check_id.startswith("source-"):
            raise ValueError("POLICY_MANUAL_CHECK_ID_RESERVED")
        # A tenant list is selected by its exact ID; P05 verifies tenant ownership,
        # active status and retention whenever the policy is saved or published.
        if self.collection == "private_list" and (
            not self.source_id.startswith("plist_")
            or self.check_id != "private-list-" + self.source_id
        ):
            raise ValueError("POLICY_PRIVATE_LIST_CHECK_ID_MISMATCH")
        return self


class PolicyContent(PolicyModel):
    name: Annotated[str, Field(min_length=3, max_length=200)]
    purpose: Text
    subject_type: Literal["legal_entity", "establishment", "project"]
    jurisdiction: Annotated[str, Field(min_length=2, max_length=100)]
    checks: Annotated[list[PolicyCheck], Field(min_length=1, max_length=20)]
    independent_reviewer: Literal[True] = True
    review_role: Literal["reviewer"] = "reviewer"
    priority_rule: PriorityRule = DEFAULT_PRIORITY_RULE
    change_reason: Text

    @model_validator(mode="after")
    def unique_checks(self) -> Self:
        if len({c.check_id for c in self.checks}) != len(self.checks):
            raise ValueError("POLICY_DUPLICATE_CHECK")
        for collection in ("existing_reader", "private_list"):
            readers = [c.source_id for c in self.checks if c.collection == collection]
            if len(set(readers)) != len(readers):
                raise ValueError("POLICY_DUPLICATE_SOURCE")
        return self


class UpdatePolicyDraft(PolicyModel):
    expected_revision: Annotated[int, Field(ge=1)]
    content: PolicyContent


class PublishPolicy(PolicyModel):
    expected_revision: Annotated[int, Field(ge=1)]
    content_sha256: Digest


class ApplyPolicyRequest(PolicyModel):
    expected_revision: Annotated[int, Field(ge=1)]
    policy_id: Identifier
    policy_revision: Annotated[int, Field(ge=1)]
    policy_sha256: Digest


class PolicyRevision(PolicyModel):
    schema_version: Literal["review-policy/1"] = "review-policy/1"
    policy_id: Identifier
    tenant_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    status: Literal["draft", "published"]
    content: PolicyContent
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("POLICY_HASH_MISMATCH")
        return self


class PolicyPage(PolicyModel):
    items: list[PolicyRevision]
    next_cursor: str | None


class PolicyPreview(PolicyModel):
    content: PolicyContent
    content_sha256: Digest
    required_checks: list[str]
    manual_requirements: list[str]
    readers: list[str]
    private_lists: list[str] = []
    not_applicable: list[str]
    priority_explanation: str
    limitations: list[str]


def preview_policy(content: PolicyContent) -> PolicyPreview:
    return PolicyPreview(
        content=content,
        content_sha256=canonical_json_hash(content),
        required_checks=[c.check_id for c in content.checks if c.requirement == "required"],
        manual_requirements=[
            c.check_id
            for c in content.checks
            if c.collection == "manual_evidence" and c.requirement == "required"
        ],
        readers=[
            c.source_id
            for c in content.checks
            if c.collection == "existing_reader" and c.requirement != "not_applicable"
        ],
        private_lists=[
            c.source_id
            for c in content.checks
            if c.collection == "private_list" and c.requirement != "not_applicable"
        ],
        not_applicable=[c.check_id for c in content.checks if c.requirement == "not_applicable"],
        priority_explanation=(
            PRIORITY_EXPLANATIONS[content.priority_rule]
            + " Es orden de trabajo, no probabilidad de riesgo ni decisión empresarial."
        ),
        limitations=[
            "La prueba verifica la configuración; no ejecuta fuentes ni aprueba sujetos.",
            "Publicar no acredita vigencia legal, licencia ni disponibilidad de un proveedor.",
            "Una fuente no disponible sigue pendiente; no se sustituye por ausencia de hallazgos.",
            "Toda aprobación requiere un revisor independiente con permiso vigente.",
        ]
        + (
            [
                "Una lista privada es un registro del cliente: sin coincidencia en una versión "
                "no equivale a aprobación, y una versión nueva exige volver a verificar."
            ]
            if any(c.collection == "private_list" for c in content.checks)
            else []
        ),
    )
