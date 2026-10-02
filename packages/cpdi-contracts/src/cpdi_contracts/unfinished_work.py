"""Read-only pointers to four persisted execution owners; never execution authority."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from cpdi_contracts.r1 import ReportRequestState
from cpdi_contracts.workspace import Digest, Identifier, WorkspaceModel

RunKind = Literal["investigation", "batch", "watch", "case_report"]


class RunFilters(WorkspaceModel):
    kind: RunKind | None = None


class PendingRun(WorkspaceModel):
    kind: RunKind
    resource_id: Identifier
    tenant_id: Identifier
    title: Annotated[str, Field(min_length=1, max_length=500)]
    state: Literal["queued", "pending", "running"]
    created_at: AwareDatetime
    updated_at: AwareDatetime | None
    owner_id: Identifier | None
    owner_basis: Literal["creator", "requester", "occurrence_owner", "not_recorded"]


class InvestigationPendingRun(PendingRun):
    kind: Literal["investigation"] = "investigation"
    investigation_id: Identifier
    version: Annotated[int, Field(ge=1)]
    plan_version: Annotated[int, Field(ge=1)]
    plan_sha256: Digest


class BatchPendingRun(PendingRun):
    kind: Literal["batch"] = "batch"
    version: Annotated[int, Field(ge=1)]


class WatchPendingRun(PendingRun):
    kind: Literal["watch"] = "watch"
    watch_id: Identifier
    case_id: Identifier
    due_at: AwareDatetime
    attempt: Annotated[int, Field(ge=0, le=3)]
    configuration_current: bool


class ReportPendingRun(PendingRun):
    kind: Literal["case_report"] = "case_report"
    case_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    version: Annotated[int, Field(ge=0)]


RunItem = Annotated[
    InvestigationPendingRun | BatchPendingRun | WatchPendingRun | ReportPendingRun,
    Field(discriminator="kind"),
]


class UnfinishedWorkPage(WorkspaceModel):
    items: Annotated[list[RunItem], Field(max_length=50)]
    next_cursor: str | None
    as_of: AwareDatetime
    readable_kinds: list[RunKind]


class WatchOccurrence(WorkspaceModel):
    """Exact recorded occurrence plus current configuration compatibility, not watch activity."""

    tenant_id: Identifier
    dispatch_id: Identifier
    watch_id: Identifier
    case_id: Identifier
    title: str
    state: Literal["pending", "running", "completed", "cancelled", "failed"]
    created_by: Identifier
    owner_id: Identifier
    due_at: AwareDatetime
    created_at: AwareDatetime
    completed_at: AwareDatetime | None
    attempt: Annotated[int, Field(ge=0, le=3)]
    lease_until: AwareDatetime | None
    configuration_current: bool
    error_code: str | None


class CaseReportRun(WorkspaceModel):
    tenant_id: Identifier
    case_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    state: ReportRequestState
