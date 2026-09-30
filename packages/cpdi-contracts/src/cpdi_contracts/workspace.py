"""Workspace productivity contracts: typed search, the case library and private drafts.

Search results are bounded pointers to what can be opened, never answers. A
failed group is ``unavailable`` rather than empty. Drafts are disposable private
scratch owned by one actor; only their hash-only operation receipts are retained.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_dumps, canonical_json_hash

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
LibraryDate = Annotated[date, Field(ge=date(2000, 1, 1), le=date(2100, 12, 31))]
PrincipalFilter = Annotated[
    str, Field(max_length=160, pattern=r"^(?:[A-Za-z0-9][A-Za-z0-9._:-]*)?$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
DraftId = Annotated[str, Field(pattern=r"^draft-[a-f0-9]{40}$")]
Label = Annotated[str, Field(max_length=500)]
WorkKind = Literal["opportunity", "shortlist", "relationship", "market"]
Disposition = Literal[
    "pending", "needs_information", "conditionally_approved", "approved", "declined", "expired"
]

DRAFT_PAYLOAD_BYTES = 49_152
DRAFT_TTL_DAYS = 7
DRAFTS_PER_ACTOR = 50
SEARCH_GROUP_LIMIT = 5


class WorkspaceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


# Typed global search -----------------------------------------------------------------

GroupStatus = Literal["ok", "unavailable", "not_authorized", "not_configured", "query_too_short"]


class CompanyHit(WorkspaceModel):
    candidate_id: Annotated[str, Field(pattern=r"^company-candidate-[a-f0-9]{64}$")]
    name: Annotated[str, Field(min_length=1, max_length=500)]
    identifier_masked: Annotated[str, Field(pattern=r"^\*{6}\d{3}$")]
    source_ids: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=120)]],
        Field(min_length=1, max_length=10),
    ]
    match_method: Literal["exact_nit", "exact_name", "token_prefix", "typo_suggestion"]
    identity_status: Literal["source_observation_not_canonical"] = (
        "source_observation_not_canonical"
    )


class TerritoryHit(WorkspaceModel):
    geography_id: Annotated[str, Field(min_length=1, max_length=256)]
    scheme: Literal["DIVIPOLA"]
    level: Literal["department", "municipality"]
    code: Annotated[str, Field(pattern=r"^[0-9]{2}(?:[0-9]{3})?$")]
    name: Annotated[str, Field(min_length=1, max_length=300)]
    parent_geography_id: Annotated[str, Field(max_length=256)] | None
    geography_version_id: Annotated[str, Field(min_length=1, max_length=256)]


QuestionRoute = Literal[
    "/customers", "/suppliers", "/screening", "/markets", "/scenarios", "/investigations"
]


class QuestionHit(WorkspaceModel):
    capability_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]{2,80}$")]
    title: Annotated[str, Field(min_length=1, max_length=300)]
    answers: Label
    limitation: Label
    route: QuestionRoute
    kind: Literal["workflow", "reviewed_recipe", "scenario_template"]


CaseLibraryKind = WorkKind | Literal["case"]


class CaseHit(WorkspaceModel):
    case_id: Identifier
    title: Annotated[str, Field(min_length=1, max_length=300)]
    kind: CaseLibraryKind
    status: Annotated[str, Field(max_length=80)]
    revision: Annotated[int, Field(ge=1)] | None
    owner: Identifier | None
    updated_at: AwareDatetime


class SourceHit(WorkspaceModel):
    asset_id: Annotated[str, Field(min_length=1, max_length=256)]
    title: Annotated[str, Field(min_length=1, max_length=500)]
    resource_kind: Annotated[str, Field(max_length=120)]
    source_system_id: Annotated[str, Field(max_length=160)]
    publisher_name: Annotated[str, Field(max_length=500)] | None
    status: Annotated[str, Field(max_length=80)]
    access_class: Annotated[str, Field(max_length=80)]


class _Group(WorkspaceModel):
    status: GroupStatus
    limit: Annotated[int, Field(ge=1, le=SEARCH_GROUP_LIMIT)] = SEARCH_GROUP_LIMIT
    truncated: bool = False
    safe_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,80}$")] | None = None

    @model_validator(mode="after")
    def honest_state(self) -> Self:
        items = self.items  # type: ignore[attr-defined]
        if len(items) > self.limit:
            raise ValueError("SEARCH_GROUP_LIMIT_EXCEEDED")
        if self.status == "ok" and self.safe_code is not None:
            raise ValueError("SEARCH_GROUP_CODE_UNEXPECTED")
        if self.status != "ok" and (items or self.truncated or self.safe_code is None):
            # An unavailable group never pretends to be an empty match.
            raise ValueError("SEARCH_GROUP_STATE_INVALID")
        return self


class CompanyGroup(_Group):
    kind: Literal["companies"] = "companies"
    items: list[CompanyHit] = []
    partial: bool = False


class TerritoryGroup(_Group):
    kind: Literal["territories"] = "territories"
    items: list[TerritoryHit] = []


class QuestionGroup(_Group):
    kind: Literal["questions"] = "questions"
    items: list[QuestionHit] = []


class CaseGroup(_Group):
    kind: Literal["cases"] = "cases"
    items: list[CaseHit] = []


class SourceGroup(_Group):
    kind: Literal["sources"] = "sources"
    items: list[SourceHit] = []


SearchGroup = Annotated[
    CompanyGroup | TerritoryGroup | QuestionGroup | CaseGroup | SourceGroup,
    Field(discriminator="kind"),
]
PUBLIC_GROUPS = ("companies", "territories", "questions", "sources")
PRIVATE_GROUPS = ("companies", "territories", "questions", "cases", "sources")


class WorkspaceSearch(WorkspaceModel):
    schema_version: Literal["workspace-search/1"] = "workspace-search/1"
    query: Annotated[str, Field(min_length=2, max_length=120)]
    scope: Literal["public", "private"]
    groups: list[SearchGroup]
    deadline_ms: Annotated[int, Field(ge=1, le=10_000)]

    @model_validator(mode="after")
    def fixed_groups(self) -> Self:
        expected = PRIVATE_GROUPS if self.scope == "private" else PUBLIC_GROUPS
        if tuple(group.kind for group in self.groups) != expected:
            raise ValueError("SEARCH_GROUPS_INVALID")
        return self


# Case library ------------------------------------------------------------------------


class LibraryFilters(WorkspaceModel):
    query: Annotated[str, Field(max_length=120)] = ""
    kind: CaseLibraryKind | Literal[""] = ""
    owner: PrincipalFilter = ""
    assignee: PrincipalFilter = ""
    reviewer: PrincipalFilter = ""
    review: Literal["", "unreviewed", "escalated", "needs_information", "complete"] = ""
    disposition: Disposition | Literal[""] = ""
    freshness: Literal["all", "missing", "stale", "current"] = "all"
    updated_from: LibraryDate | None = None
    updated_to: LibraryDate | None = None

    @model_validator(mode="after")
    def ordered_range(self) -> Self:
        if self.updated_from and self.updated_to and self.updated_from > self.updated_to:
            raise ValueError("LIBRARY_RANGE_INVALID")
        if self.kind == "case" and any(
            (self.owner, self.assignee, self.reviewer, self.review, self.disposition)
        ):
            raise ValueError("LIBRARY_WORK_FILTER_NOT_APPLICABLE")
        return self


class LibraryItem(WorkspaceModel):
    case_id: Identifier
    title: Annotated[str, Field(min_length=1, max_length=300)]
    kind: CaseLibraryKind
    status: Annotated[str, Field(max_length=80)]
    revision: Annotated[int, Field(ge=1)] | None
    work_sha256: Digest | None
    owner: Identifier | None
    disposition: Disposition | None
    decided_by: Identifier | None
    subjects: Annotated[list[Label], Field(max_length=5)]
    subject_count: Annotated[int, Field(ge=0)]
    missing_required: Annotated[int, Field(ge=0)]
    stale_required: Annotated[int, Field(ge=0)]
    unreviewed_checks: Annotated[int, Field(ge=0)]
    candidate_findings: Annotated[int, Field(ge=0)]
    open_tasks: Annotated[int, Field(ge=0)]
    assigned_to_me: bool
    has_opportunity_evidence: bool
    updated_at: AwareDatetime


class LibraryPage(WorkspaceModel):
    items: Annotated[list[LibraryItem], Field(max_length=50)]
    next_cursor: str | None
    as_of: AwareDatetime
    projection_watermark: Annotated[int, Field(ge=0)]
    order: Literal["updated_desc_case_id/1"] = "updated_desc_case_id/1"


# Recoverable drafts ------------------------------------------------------------------

DraftForm = Literal["workflow", "case_note"]


class DraftTarget(WorkspaceModel):
    """The exact thing a draft edits; one current draft per actor and target."""

    kind: Literal["new_case", "case_revision"]
    form: DraftForm
    case_id: Identifier | None = None
    work_kind: WorkKind | None = None
    selection_sha256: Digest | None = None

    @model_validator(mode="after")
    def exact_target(self) -> Self:
        if self.kind == "case_revision":
            if (
                self.form != "workflow"
                or not self.case_id
                or self.work_kind
                or self.selection_sha256
            ):
                raise ValueError("DRAFT_TARGET_INVALID")
        elif self.case_id or (
            (self.form == "workflow") != bool(self.work_kind and self.selection_sha256)
        ):
            raise ValueError("DRAFT_TARGET_INVALID")
        elif self.form == "case_note" and (self.work_kind or self.selection_sha256):
            raise ValueError("DRAFT_TARGET_INVALID")
        return self


def draft_id_for(target: DraftTarget) -> str:
    """Deterministic per-target identity; tenant and actor scope the stored row."""
    return "draft-" + canonical_json_hash(target.model_dump(mode="json"))[:40]


def _plain_json(value: Any, depth: int = 0) -> None:
    # Integers only: fractional numbers have no shared canonical encoding with the browser.
    if depth > 12:
        raise ValueError("DRAFT_PAYLOAD_TOO_DEEP")
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, int):
        if abs(value) > 2**53 - 1:
            raise ValueError("DRAFT_PAYLOAD_NUMBER_INVALID")
        return
    if isinstance(value, list):
        for item in value:
            _plain_json(item, depth + 1)
        return
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        for item in value.values():
            _plain_json(item, depth + 1)
        return
    raise ValueError("DRAFT_PAYLOAD_TYPE_INVALID")


class SaveDraft(WorkspaceModel):
    target: DraftTarget
    expected_version: Annotated[int, Field(ge=0)]
    base_revision: Annotated[int, Field(ge=1)] | None = None
    payload: dict[str, Any]

    @model_validator(mode="after")
    def bounded_payload(self) -> Self:
        _plain_json(self.payload)
        if len(canonical_json_dumps(self.payload).encode()) > DRAFT_PAYLOAD_BYTES:
            raise ValueError("DRAFT_TOO_LARGE")
        if (self.target.kind == "case_revision") != (self.base_revision is not None):
            raise ValueError("DRAFT_BASE_REVISION_INVALID")
        allowed = (
            {"title", "content", "selection"}
            if self.target.form == "workflow"
            else {"title", "body"}
        )
        title = self.payload.get("title", "")
        if set(self.payload) - allowed or not isinstance(title, str) or len(title) > 300:
            raise ValueError("DRAFT_PAYLOAD_SHAPE_INVALID")
        if self.target.form == "workflow" and not isinstance(self.payload.get("content"), dict):
            raise ValueError("DRAFT_PAYLOAD_SHAPE_INVALID")
        if self.target.form == "case_note" and not isinstance(self.payload.get("body", ""), str):
            raise ValueError("DRAFT_PAYLOAD_SHAPE_INVALID")
        selection = self.payload.get("selection")
        if self.target.kind == "new_case" and self.target.form == "workflow":
            # The selection recreates the explicit source choice after a refresh.
            if (
                not isinstance(selection, dict)
                or selection.get("kind") != self.target.work_kind
                or canonical_json_hash(selection) != self.target.selection_sha256
            ):
                raise ValueError("DRAFT_SELECTION_MISMATCH")
        elif selection is not None:
            raise ValueError("DRAFT_PAYLOAD_SHAPE_INVALID")
        return self


class DiscardDraft(WorkspaceModel):
    expected_version: Annotated[int, Field(ge=1)]


class DraftRecord(WorkspaceModel):
    schema_version: Literal["workspace-draft/1"] = "workspace-draft/1"
    draft_id: DraftId
    tenant_id: Identifier
    principal_id: Identifier
    target: DraftTarget
    version: Annotated[int, Field(ge=1)]
    base_revision: Annotated[int, Field(ge=1)] | None
    payload: dict[str, Any]
    payload_sha256: Digest
    previous_sha256: Digest | None
    updated_at: AwareDatetime
    expires_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            self.draft_id != draft_id_for(self.target)
            or canonical_json_hash(self.payload) != self.payload_sha256
            or canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("DRAFT_INTEGRITY_INVALID")
        return self


class DraftSummary(WorkspaceModel):
    draft_id: DraftId
    target: DraftTarget
    label: Annotated[str, Field(max_length=300)]
    version: Annotated[int, Field(ge=1)]
    base_revision: Annotated[int, Field(ge=1)] | None
    payload_sha256: Digest
    sha256: Digest
    updated_at: AwareDatetime
    expires_at: AwareDatetime


class DraftPage(WorkspaceModel):
    items: Annotated[list[DraftSummary], Field(max_length=50)]
    next_cursor: str | None


class DraftReceipt(WorkspaceModel):
    """Hash-only operation evidence; it outlives discarded private text."""

    schema_version: Literal["workspace-draft-receipt/1"] = "workspace-draft-receipt/1"
    draft_id: DraftId
    target: DraftTarget
    action: Literal["save", "discard"]
    version: Annotated[int, Field(ge=1)]
    base_revision: Annotated[int, Field(ge=1)] | None
    payload_sha256: Digest
    sha256: Digest
    recorded_at: AwareDatetime
    expires_at: AwareDatetime | None


class DraftPurgeRequest(WorkspaceModel):
    limit: Annotated[int, Field(ge=1, le=100)] = 100


class DraftPurgeResult(WorkspaceModel):
    purged: Annotated[int, Field(ge=0, le=100)]
    remaining: bool
