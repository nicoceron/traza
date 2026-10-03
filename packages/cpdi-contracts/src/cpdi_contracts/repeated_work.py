"""Bounded, tenant-private repeat work and source comparison contracts."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.batch_intake import (
    BatchFile,
    BatchFilePreview as BatchFilePreview,
    preview_batch_file,
)
from cpdi_contracts.tabular_intake import neutralize_cell


class RepeatModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class PortfolioMember(RepeatModel):
    case_id: str = Field(min_length=1, max_length=160)
    owner: str = Field(min_length=1, max_length=160)
    relationship: str = Field(min_length=1, max_length=160)
    tags: list[str] = Field(default_factory=list, max_length=20)
    next_review: AwareDatetime | None = None


class PortfolioContent(RepeatModel):
    title: str = Field(min_length=1, max_length=160)
    owner: str = Field(min_length=1, max_length=160)
    members: list[PortfolioMember] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def distinct_members(self):
        if len({m.case_id for m in self.members}) != len(self.members):
            raise ValueError("Portfolio members must be distinct cases")
        if any(len(tag) > 80 or not tag for m in self.members for tag in m.tags):
            raise ValueError("Tags must contain between 1 and 80 characters")
        return self


class Portfolio(PortfolioContent):
    portfolio_id: str
    tenant_id: str
    version: int = Field(ge=1)
    updated_at: AwareDatetime


class UpdatePortfolio(RepeatModel):
    expected_version: int = Field(ge=1)
    content: PortfolioContent


class BatchRow(RepeatModel):
    row_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
    case_id: str = Field(min_length=1, max_length=160)


class BatchInput(RepeatModel):
    title: str = Field(min_length=1, max_length=160)
    policy_version: str = Field(min_length=1, max_length=256)
    rows: list[BatchRow] = Field(min_length=1, max_length=100)
    import_file: BatchFile | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def unique_rows(self):
        if len({r.row_id for r in self.rows}) != len(self.rows):
            raise ValueError("Original row identifiers must be unique")
        if self.import_file is not None:
            preview = preview_batch_file(self.import_file)
            if preview.blockers:
                raise ValueError("BATCH_IMPORT_INVALID_ROWS")
            if [(row.row_id, row.case_id) for row in self.rows] != [
                (row.row_id, row.case_id) for row in preview.rows
            ]:
                raise ValueError("BATCH_IMPORT_ROWS_MISMATCH")
        return self


class PreviewRow(BatchRow):
    source_identities: list[str] = Field(default_factory=list)
    case_revision: int | None = None
    error: str | None = None
    duplicate_of: str | None = None


class BatchPreview(RepeatModel):
    input: BatchInput
    rows: list[PreviewRow]
    preview_sha256: str
    executable_items: int
    maximum_source_calls: int
    provider_cost: Literal["no_paid_provider_authorized"] = "no_paid_provider_authorized"
    usage_policy: str = (
        "Completed accepted refreshes count once; shared reuse, failed "
        "and cancelled items count zero. No automatic paid source use."
    )


class ConfirmBatch(RepeatModel):
    input: BatchInput
    preview_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class BatchItem(PreviewRow):
    state: Literal["pending", "running", "succeeded", "failed", "cancelled", "duplicate"]
    attempts: int = 0
    ever_started: bool = False
    refresh_generation: int = Field(default=1, ge=1)
    result_revision: int | None = None
    error_code: str | None = None
    lease_until: AwareDatetime | None = None


class Batch(RepeatModel):
    batch_id: str
    tenant_id: str
    title: str
    policy_version: str
    version: int
    state: Literal["queued", "running", "completed", "partial", "cancelled"]
    items: list[BatchItem]
    created_at: AwareDatetime
    updated_at: AwareDatetime


MAX_BATCH_EXPORT_ITEMS = 100
MAX_BATCH_EXPORT_BYTES = 2_000_000
BATCH_ITEM_STATES = ("pending", "running", "succeeded", "failed", "cancelled", "duplicate")
BATCH_EXPORT_HEADERS = (
    "lote_id",
    "lote_version",
    "lote_estado",
    "lote_titulo",
    "politica_version",
    "lote_actualizado",
    "fila",
    "caso_id",
    "caso_revision",
    "identidades_fuente",
    "estado",
    "duplicado_de",
    "intentos",
    "iniciada",
    "generacion_refresco",
    "revision_resultado",
    "codigo_error",
    "error_vista_previa",
    "en_ejecucion_hasta",
)


class BatchResultsExport(RepeatModel):
    """Every persisted row of one exact batch version; never an aggregate success."""

    kind: Literal["batch.results/1"] = "batch.results/1"
    batch_id: str
    tenant_id: str
    title: str
    policy_version: str
    version: int = Field(ge=1)
    state: Literal["queued", "running", "completed", "partial", "cancelled"]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    exported_at: AwareDatetime
    item_count: int = Field(ge=0, le=MAX_BATCH_EXPORT_ITEMS)
    state_counts: dict[
        Literal["pending", "running", "succeeded", "failed", "cancelled", "duplicate"], int
    ]
    items: list[BatchItem] = Field(max_length=MAX_BATCH_EXPORT_ITEMS)

    @model_validator(mode="after")
    def complete_rows(self):
        counts = dict.fromkeys(BATCH_ITEM_STATES, 0)
        for item in self.items:
            counts[item.state] += 1
        if self.item_count != len(self.items) or counts != self.state_counts:
            raise ValueError("BATCH_EXPORT_COUNTS_INCONSISTENT")
        return self


class BatchExportFile(BaseModel):
    """An audited download body; the route returns these exact (unstripped) bytes."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str
    version: int = Field(ge=1)
    format: Literal["csv", "json"]
    filename: str = Field(pattern=r"^lote-[a-z0-9-]{1,120}-v[1-9][0-9]*\.(?:csv|json)$")
    content_type: Literal["text/csv; charset=utf-8", "application/json"]
    rows: int = Field(ge=0, le=MAX_BATCH_EXPORT_ITEMS)
    neutralized_cells: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    body: str


def batch_export_filename(batch_id: str, version: int, export_format: str) -> str:
    safe = re.sub(r"[^a-z0-9-]", "-", batch_id.lower())[:120]
    return f"lote-{safe}-v{version}.{export_format}"


def batch_results_document(batch: Batch, exported_at: datetime) -> BatchResultsExport:
    """The exact persisted item list; failed, partial, cancelled and duplicate rows stay."""
    if len(batch.items) > MAX_BATCH_EXPORT_ITEMS:
        raise ValueError("BATCH_EXPORT_BOUND")
    counts = dict.fromkeys(BATCH_ITEM_STATES, 0)
    for item in batch.items:
        counts[item.state] += 1
    return BatchResultsExport(
        batch_id=batch.batch_id,
        tenant_id=batch.tenant_id,
        title=batch.title,
        policy_version=batch.policy_version,
        version=batch.version,
        state=batch.state,
        created_at=batch.created_at,
        updated_at=batch.updated_at,
        exported_at=exported_at,
        item_count=len(batch.items),
        state_counts=counts,
        items=batch.items,
    )


def _export_text(value: object) -> str:
    # Missing values stay empty (unknown), never a zero.
    if value is None:
        return ""
    if isinstance(value, bool):
        return "si" if value else "no"
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def batch_results_csv(batch: Batch) -> tuple[str, int]:
    """One row per persisted item in original order; every text cell is neutralized."""
    if len(batch.items) > MAX_BATCH_EXPORT_ITEMS:
        raise ValueError("BATCH_EXPORT_BOUND")
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(BATCH_EXPORT_HEADERS)
    neutralized = 0
    for item in batch.items:
        row = []
        for value in (
            batch.batch_id,
            batch.version,
            batch.state,
            batch.title,
            batch.policy_version,
            batch.updated_at,
            item.row_id,
            item.case_id,
            item.case_revision,
            " | ".join(item.source_identities),
            item.state,
            item.duplicate_of,
            item.attempts,
            item.ever_started,
            item.refresh_generation,
            item.result_revision,
            item.error_code,
            item.error,
            item.lease_until,
        ):
            cell, changed = neutralize_cell(_export_text(value))
            neutralized += changed
            row.append(cell)
        writer.writerow(row)
    return buffer.getvalue(), neutralized


class VersionCommand(RepeatModel):
    expected_version: int = Field(ge=1)


class ExecuteBatch(RepeatModel):
    expected_version: int | None = Field(default=None, ge=1)
    max_items: int = Field(default=10, ge=1, le=10)


class BatchExecution(RepeatModel):
    """Durable command admission; retries observe this receipt without adding work."""

    kind: Literal["batch.execution/1"] = "batch.execution/1"
    batch: Batch
    row_ids: list[str] = Field(max_length=10)
    completed_rows: list[str] = Field(default_factory=list, max_length=10)
    next_version: int = Field(ge=1)
    finished: bool = False


class SnapshotCollection(RepeatModel):
    """Only a trusted source producer may construct this accepted observation.

    Records are stable native source identities to semantic payload hashes. The
    comparison key includes source, projection/schema, filters and rights domain;
    only a complete accepted pair permits a removal claim.
    """

    source_identity: str = Field(min_length=1, max_length=500)
    comparison_key: str = Field(min_length=1, max_length=500)
    revision: str = Field(min_length=1, max_length=500)
    complete: bool
    accepted: bool
    records: dict[str, str] = Field(max_length=1000)

    @model_validator(mode="after")
    def record_hashes(self):
        import re

        if any(
            not key or len(key) > 500 or not re.fullmatch(r"[a-f0-9]{64}", digest)
            for key, digest in self.records.items()
        ):
            raise ValueError("Records require bounded native identities and SHA256 values")
        return self


class RefreshResult(RepeatModel):
    case_id: str
    case_revision: int = Field(ge=1)
    observed_at: AwareDatetime
    policy_version: str = Field(min_length=1, max_length=256)
    collections: list[SnapshotCollection] = Field(min_length=1, max_length=20)
    shared_reuse: bool = False
    source_calls: int = Field(ge=0, le=2)
    source_cost: Decimal = Field(default=Decimal("0"), ge=0, max_digits=18, decimal_places=6)
    cost_currency: Literal["USD", "COP"] = "USD"

    @model_validator(mode="after")
    def unique_sources(self):
        if len({c.source_identity for c in self.collections}) != len(self.collections):
            raise ValueError("Source observations must be unique")
        if sum(len(collection.records) for collection in self.collections) > 1000:
            raise ValueError("A refresh comparison is limited to 1000 retained records")
        if len(self.model_dump_json().encode("utf-8")) > 524288:
            raise ValueError("A refresh comparison exceeds the retained evidence limit")
        return self


class WatchContent(RepeatModel):
    title: str = Field(min_length=1, max_length=160)
    case_id: str = Field(min_length=1, max_length=160)
    owner: str = Field(min_length=1, max_length=160)
    policy_version: str = Field(min_length=1, max_length=256)
    interval_hours: int = Field(ge=1, le=8760)
    freshness_hours: int = Field(ge=1, le=8760)
    enabled: bool = True


class Watch(WatchContent):
    watch_id: str
    tenant_id: str
    version: int
    next_due: AwareDatetime
    last_attempt: AwareDatetime | None = None
    last_success: AwareDatetime | None = None
    last_error: str | None = None
    source_revisions: dict[str, str] = Field(default_factory=dict)
    activity: Literal["paused", "never_succeeded", "current", "overdue", "failed"]


class UpdateWatch(RepeatModel):
    expected_version: int = Field(ge=1)
    content: WatchContent


MAX_PORTFOLIO_COVERAGE_WATCHES = 200


class PortfolioMemberWatches(RepeatModel):
    case_id: str
    watches: list[Watch]


class PortfolioWatchCoverage(RepeatModel):
    """Every current watch of each saved member; refused rather than truncated."""

    portfolio_id: str
    tenant_id: str
    portfolio_version: int = Field(ge=1)
    members: list[PortfolioMemberWatches] = Field(max_length=100)

    @model_validator(mode="after")
    def bounded_and_subject_bound(self):
        if sum(len(member.watches) for member in self.members) > MAX_PORTFOLIO_COVERAGE_WATCHES:
            raise ValueError("PORTFOLIO_WATCH_COVERAGE_BOUND")
        if len({member.case_id for member in self.members}) != len(self.members) or any(
            watch.case_id != member.case_id or watch.tenant_id != self.tenant_id
            for member in self.members
            for watch in member.watches
        ):
            raise ValueError("PORTFOLIO_WATCH_COVERAGE_SCOPE")
        return self


class Change(RepeatModel):
    change_id: str
    watch_id: str
    case_id: str
    owner: str
    version: int
    kind: Literal["evidence", "policy", "source_scope"]
    before: RefreshResult
    after: RefreshResult
    added: list[str]
    changed: list[str]
    removed: list[str]
    unknown: list[str]
    state: Literal["open", "acknowledged"]
    receipt: str | None = None
    acknowledged_by: str | None = None
    acknowledged_at: AwareDatetime | None = None
    created_at: AwareDatetime


class ChangeCommand(VersionCommand):
    state: Literal["open", "acknowledged"]
    owner: str = Field(min_length=1, max_length=160)
    receipt: str = Field(min_length=1, max_length=2000)


class ChangeHistoryEntry(RepeatModel):
    tenant_id: str
    change_id: str
    case_id: str
    version: int = Field(ge=1)
    event: Literal["legacy_baseline", "detected", "reviewed", "recurred"]
    principal_id: str | None
    recorded_at: AwareDatetime | None
    state: Literal["open", "acknowledged"]
    owner: str
    receipt: str | None
    acknowledged_by: str | None
    acknowledged_at: AwareDatetime | None
    before_revision: int
    after_revision: int
    change_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class ChangeRevision(RepeatModel):
    entry: ChangeHistoryEntry
    value: Change


class ClaimedItem(RepeatModel):
    batch_id: str
    row_id: str
    case_id: str
    case_revision: int
    policy_version: str
    lease_token: str
    lease_until: AwareDatetime
    operation_key: str


class ClaimedWatch(RepeatModel):
    watch_id: str
    case_id: str
    case_revision: int = Field(ge=1)
    policy_version: str
    lease_token: str
    lease_until: AwareDatetime
    operation_key: str


class UsageEntry(RepeatModel):
    operation_key: str
    case_id: str
    case_revision: int
    completed_at: AwareDatetime
    units: int = Field(ge=0, le=1)
    shared_reuse: bool
    source_calls: int
    source_cost: Decimal
    cost_currency: str


class RepeatPage[T](RepeatModel):
    items: list[T]
    next_cursor: str | None = None


class UsagePage(RepeatPage[UsageEntry]):
    policy: str


def compare_observations(before: RefreshResult, after: RefreshResult) -> dict:
    """No unavailable, partial, incomparable or unaccepted absence is a removal."""
    added, changed, removed, unknown = [], [], [], []
    old = {c.source_identity: c for c in before.collections}
    new = {c.source_identity: c for c in after.collections}
    kind = "policy" if before.policy_version != after.policy_version else "evidence"
    for source in sorted(old.keys() | new.keys()):
        a, b = old.get(source), new.get(source)
        if a is None or b is None or a.comparison_key != b.comparison_key:
            unknown.append(source)
            kind = "source_scope" if kind == "evidence" else kind
            continue
        if not a.accepted or not b.accepted:
            unknown.append(source)
            continue
        for key in sorted(b.records.keys() - a.records.keys()):
            added.append(f"{source}:{key}")
        for key in sorted(a.records.keys() & b.records.keys()):
            if a.records[key] != b.records[key]:
                changed.append(f"{source}:{key}")
        absent = a.records.keys() - b.records.keys()
        if a.complete and b.complete:
            removed.extend(f"{source}:{key}" for key in sorted(absent))
        elif absent:
            unknown.extend(f"{source}:{key}" for key in sorted(absent))
    return {
        "kind": kind,
        "added": added,
        "changed": changed,
        "removed": removed,
        "unknown": unknown,
    }


class ScheduledPollRequest(RepeatModel):
    cursor: str | None = Field(default=None, max_length=2048)
    limit: int = Field(default=10, ge=1, le=10)


class ScheduledDispatch(RepeatModel):
    dispatch_id: str = Field(pattern=r"^dispatch_[A-Za-z0-9-]{8,64}$")
    attempt: int = Field(ge=0, le=3)


class ScheduledDispatchPage(RepeatModel):
    items: list[ScheduledDispatch] = Field(max_length=10)
    next_cursor: str | None = None


class ScheduledExecuteRequest(RepeatModel):
    dispatch_id: str = Field(pattern=r"^dispatch_[A-Za-z0-9-]{8,64}$")
    attempt: int = Field(ge=1, le=3)


class ScheduledDispatchResult(RepeatModel):
    dispatch_id: str
    state: Literal["pending", "running", "completed", "cancelled", "failed"]
    error_code: str | None = None
