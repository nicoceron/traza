"""Retained tables: signed revision manifests and refresh journal records.

A manifest describes one complete, reconciled revision of one source table in
the data node's store: what the definition was, which source revision it read,
how every source row was accounted for, and the exact bytes of each file.
Readers verify the manifest signature and the identity of the files it names;
``status --verify`` re-hashes the files offline.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    model_validator,
)

from cpdi_contracts.canonical import canonical_json_hash

TableId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,30}\.[a-z][a-z0-9_]{0,40}$")]
TableRevisionId = Annotated[str, Field(pattern=r"^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$")]
TableRunId = Annotated[str, Field(pattern=r"^tables-[a-z0-9_.]{3,72}-[a-f0-9]{12}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Count = Annotated[int, Field(ge=0)]
SafeCode = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,119}$")]
Label = Annotated[str, Field(min_length=1, max_length=400)]
FileName = Literal["raw.parquet", "rows.parquet", "serving.duckdb", "changes.parquet"]
FILE_NAMES: tuple[FileName, ...] = (
    "raw.parquet",
    "rows.parquet",
    "serving.duckdb",
    "changes.parquet",
)


class TableModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TableFile(TableModel):
    bytes: Count
    sha256: Digest
    rows: Count | None = None


class TableWindow(TableModel):
    """One count-checked slice of the source (a calendar year of the window field)."""

    window_id: Annotated[str, Field(pattern=r"^(all|null|lt[0-9]{4}|ge[0-9]{4}|[0-9]{4})$")]
    source_rows: Count
    rows: Count
    sha256: Digest

    @model_validator(mode="after")
    def reconciled(self) -> Self:
        if self.rows != self.source_rows:
            raise ValueError("TABLE_WINDOW_UNRECONCILED")
        return self


class TableSourceRevision(TableModel):
    """The publisher's dataset and the exact revision this table read."""

    kind: Literal["socrata"]
    dataset_id: Annotated[str, Field(pattern=r"^[a-z0-9]{4}-[a-z0-9]{4}$")]
    host: Annotated[str, Field(pattern=r"^[a-z0-9.-]{3,100}$")]
    title: Label
    publisher: Label
    licence: Label
    licence_id: Label
    landing_page: Annotated[str, Field(pattern=r"^https://[^\s]+$", max_length=400)]
    rows_updated_at: Count
    view_last_modified: Count | None
    truth_last_modified: Annotated[str, Field(min_length=1, max_length=64)]
    schema_sha256: Digest
    unclassified_fields: list[Annotated[str, Field(max_length=128)]]


class TableAcquisition(TableModel):
    mode: Literal["full", "incremental"]
    scope: Annotated[str, Field(max_length=400)] | None
    updated_since: AwareDatetime | None
    pages: Count
    rows_fetched: Count
    page_receipts_sha256: Digest
    high_water_mark: AwareDatetime | None
    last_full_at: AwareDatetime
    retrieved_from: AwareDatetime
    retrieved_to: AwareDatetime
    attempts: Annotated[int, Field(ge=1, le=2)]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (self.mode == "incremental") != (self.updated_since is not None):
            raise ValueError("TABLE_ACQUISITION_MODE_INVALID")
        if self.retrieved_to < self.retrieved_from or self.last_full_at > self.retrieved_to:
            raise ValueError("TABLE_ACQUISITION_TIME_INVALID")
        return self


class TableQuality(TableModel):
    """Every source row accounted for, plus per-column normalisation counts.

    ``raw_rows`` equals the source count. ``rows`` are served; ``superseded``
    rows are older versions of an entity; ``rejected`` rows lack a required
    value. Missing counts values the source did not publish; invalid counts
    published values a normaliser could not read (kept NULL, never guessed).
    """

    source_rows: Count
    raw_rows: Count
    rows: Count
    superseded: Count
    rejected: Count
    rejected_by_column: dict[str, Count]
    missing: dict[str, Count]
    invalid: dict[str, Count]
    nit_forms: dict[str, dict[str, Count]]
    divipola_unmatched: dict[str, Count]

    @model_validator(mode="after")
    def accounted(self) -> Self:
        if self.raw_rows != self.source_rows:
            raise ValueError("TABLE_QUALITY_SOURCE_MISMATCH")
        if self.rows + self.superseded + self.rejected != self.raw_rows:
            raise ValueError("TABLE_QUALITY_UNACCOUNTED_ROWS")
        return self


class TableChanges(TableModel):
    previous_revision_id: TableRevisionId | None
    added: Count
    changed: Count
    removed: Count


class TableServing(TableModel):
    tables: dict[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")], Count]
    full_text: bool


class RetainedTableManifest(TableModel):
    schema_version: Literal["retained-table/1"] = "retained-table/1"
    table_id: TableId
    revision_id: TableRevisionId
    definition_sha256: Digest
    normalisers_sha256: Digest
    definition: dict[str, Any]
    source: TableSourceRevision
    acquisition: TableAcquisition
    windows: Annotated[list[TableWindow], Field(min_length=1, max_length=200)]
    references: dict[str, dict[str, Any]]
    quality: TableQuality
    changes: TableChanges
    serving: TableServing
    files: dict[FileName, TableFile]
    built_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self, info: ValidationInfo) -> Self:
        signing = bool(info.context and info.context.get("signing"))
        if not signing and (
            canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("TABLE_MANIFEST_HASH_MISMATCH")
        if set(self.files) != set(FILE_NAMES):
            raise ValueError("TABLE_MANIFEST_FILES_INVALID")
        if sum(window.source_rows for window in self.windows) != self.quality.source_rows:
            raise ValueError("TABLE_MANIFEST_WINDOWS_UNRECONCILED")
        if len({window.window_id for window in self.windows}) != len(self.windows):
            raise ValueError("TABLE_MANIFEST_WINDOWS_INVALID")
        if (
            self.files["raw.parquet"].rows != self.quality.raw_rows
            or self.files["rows.parquet"].rows != self.quality.rows
        ):
            raise ValueError("TABLE_MANIFEST_ROWS_MISMATCH")
        if self.changes.previous_revision_id == self.revision_id:
            raise ValueError("TABLE_MANIFEST_CHANGES_INVALID")
        if self.acquisition.retrieved_to > self.built_at:
            raise ValueError("TABLE_MANIFEST_TIME_INVALID")
        return self

    @classmethod
    def sign(cls, body: dict[str, Any]) -> Self:
        """Validate an unsigned body, then bind the hash of its serialized form."""

        unsigned = cls.model_validate({**body, "sha256": "0" * 64}, context={"signing": True})
        payload = unsigned.model_dump(mode="json", exclude={"sha256"})
        return cls.model_validate({**payload, "sha256": canonical_json_hash(payload)})


class TableRevisionRef(TableModel):
    table_id: TableId
    revision_id: TableRevisionId
    manifest_sha256: Digest


class TableRefreshRecord(TableModel):
    """One immutable step of a refresh attempt; each binds the previous one's hash.

    ``admitted`` → ``prepared`` (a verified candidate exists) → ``published``;
    or ``admitted`` → ``failed`` (the previous revision keeps serving, with the
    reason) or ``unchanged`` (the source revision was already published).
    """

    schema_version: Literal["retained-table-refresh/1"] = "retained-table-refresh/1"
    run_id: TableRunId
    table_id: TableId
    definition_sha256: Digest
    started_at: AwareDatetime
    recorded_at: AwareDatetime
    phase: Literal["admitted", "prepared", "published", "failed", "unchanged"]
    prior: TableRevisionRef | None
    candidate: TableRevisionRef | None
    previous_sha256: Digest | None
    code: SafeCode | None
    detail: dict[str, Annotated[str, Field(max_length=200)] | int | None] = Field(
        default_factory=dict
    )
    sha256: Digest

    @model_validator(mode="after")
    def valid(self, info: ValidationInfo) -> Self:
        if not self.run_id.startswith(f"tables-{self.table_id}-"):
            raise ValueError("TABLE_REFRESH_RUN_BINDING")
        if any(ref.table_id != self.table_id for ref in (self.prior, self.candidate) if ref):
            raise ValueError("TABLE_REFRESH_TABLE_BINDING")
        if self.recorded_at < self.started_at:
            raise ValueError("TABLE_REFRESH_TIME_BINDING")
        if (self.phase == "admitted") != (self.previous_sha256 is None):
            raise ValueError("TABLE_REFRESH_CHAIN_BINDING")
        if self.phase == "admitted" and (self.candidate is not None or self.code is not None):
            raise ValueError("TABLE_REFRESH_ADMISSION_BINDING")
        if self.phase in {"prepared", "published"} and (
            self.candidate is None or self.code is not None
        ):
            raise ValueError("TABLE_REFRESH_CANDIDATE_REQUIRED")
        if self.candidate is not None and self.prior == self.candidate:
            raise ValueError("TABLE_REFRESH_CANDIDATE_REUSED")
        if self.phase == "failed" and self.code is None:
            raise ValueError("TABLE_REFRESH_FAILURE_CODE_REQUIRED")
        if len(self.detail) > 16:
            raise ValueError("TABLE_REFRESH_DETAIL_BOUND")
        if (
            not (info.context or {}).get("signing")
            and canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256
        ):
            raise ValueError("TABLE_REFRESH_HASH_INVALID")
        return self

    @classmethod
    def sign(cls, **payload: Any) -> Self:
        unsigned = cls.model_validate({**payload, "sha256": "0" * 64}, context={"signing": True})
        body = unsigned.model_dump(mode="json", exclude={"sha256"})
        return cls.model_validate({**body, "sha256": canonical_json_hash(body)})
