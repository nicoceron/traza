"""Additive commercial discovery contracts; frozen R1 schemas remain unchanged.

Only public-buyer observations belong here. Private specifications belong to a
tenant case, not the shared query, source request or public cache.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cpdi_contracts.buyer_intent import BuyerCommercialContext
from cpdi_contracts.canonical import canonical_json_hash

Stage = Literal["plans", "processes", "contracts"]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
SnapshotId = Annotated[str, Field(pattern=r"^bd-[a-f0-9]{64}$")]
ObservationId = Annotated[str, Field(pattern=r"^bo-[a-f0-9]{64}$")]
Text = Annotated[str, Field(max_length=500)]
SOURCES = {"plans": "9sue-ezhx", "processes": "p6dx-8zbt", "contracts": "jbjy-vk9h"}
DATE_BASES = {"plans": "plan_year", "processes": "first_publication", "contracts": "signature"}


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class BuyerScope(ClosedModel):
    stage: Stage
    term: Annotated[str, Field(min_length=3, max_length=80)]
    year: Annotated[int, Field(ge=2022, le=9998)]
    department: Annotated[str, Field(pattern=r"^[0-9]{2}$")] | None = None
    limit: Annotated[int, Field(ge=1, le=50)] = 20

    # Omit absent extensions so saved /1 evidence and hashes stay byte-compatible.
    order: Literal["recent", "upcoming"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    window_start: str | None = Field(
        default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", exclude_if=lambda v: v is None
    )
    page: int | None = Field(default=None, ge=2, le=10, exclude_if=lambda v: v is None)
    revision: str | None = Field(
        default=None, pattern=r"^[0-9]{1,20}$", exclude_if=lambda v: v is None
    )

    @field_validator("term")
    @classmethod
    def literal_term(cls, value: str) -> str:
        if value != " ".join(value.split()) or any(ord(char) < 32 for char in value):
            raise ValueError("BUYER_TERM_INVALID")
        # A phrase, not a URL, arbitrary query or SQL capability. Apostrophes are
        # legitimate text and must additionally be escaped in the source adapter.
        if (
            any(char in value for char in ("%", "_", "\\", ";", "<", ">", "=", "?", "&"))
            or "://" in value
        ):
            raise ValueError("BUYER_TERM_INVALID")
        return value

    @model_validator(mode="after")
    def stage_scope(self) -> Self:
        if self.stage == "plans" and self.department is not None:
            raise ValueError("BUYER_PLANS_GEOGRAPHY_UNSUPPORTED")
        if self.stage == "plans" and self.order:
            raise ValueError("BUYER_PLANS_ORDER_UNSUPPORTED")
        if (self.page is None) != (self.revision is None):
            raise ValueError("BUYER_PAGE_REVISION_REQUIRED")
        if (self.order == "upcoming") != (self.window_start is not None):
            raise ValueError("BUYER_WINDOW_REQUIRED")
        if self.window_start:
            start = date.fromisoformat(self.window_start)
            if not self.year <= start.year <= 9998:
                raise ValueError("BUYER_WINDOW_INVALID")
        return self

    def window_end(self) -> str:
        if not self.window_start:
            raise ValueError("BUYER_WINDOW_REQUIRED")
        return (date.fromisoformat(self.window_start) + timedelta(days=90)).isoformat()


class BuyerObservation(ClosedModel):
    observation_id: ObservationId
    source_row_id: Annotated[str, Field(min_length=1, max_length=150)]
    record_id: Annotated[str, Field(min_length=1, max_length=300)]
    buyer_name: Annotated[str, Field(min_length=1, max_length=500)]
    buyer_identifier: Text | None
    buyer_department: Text | None
    buyer_city: Text | None
    description: Annotated[str, Field(min_length=1, max_length=12000)]
    classification: Annotated[str, Field(max_length=4000)] | None
    source_status: Text | None
    reference_date: Text | None
    end_date: Text | None
    source_url: Annotated[str, Field(max_length=2000)] | None

    @field_validator("source_url")
    @classmethod
    def official_record(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            raise ValueError("BUYER_SOURCE_URL_INVALID")
        if parsed.hostname not in {
            "community.secop.gov.co",
            "www.colombiacompra.gov.co",
            "www.datos.gov.co",
        }:
            raise ValueError("BUYER_SOURCE_URL_INVALID")
        return value


class BuyerSnapshot(ClosedModel):
    schema_version: Literal["buyer-discovery/1"] = "buyer-discovery/1"
    snapshot_id: SnapshotId
    scope: BuyerScope
    dataset_id: Annotated[str, Field(pattern=r"^[a-z0-9]{4}-[a-z0-9]{4}$")]
    source_url: str
    source_revision: Annotated[str, Field(min_length=1, max_length=100)]
    date_basis: Literal["plan_year", "first_publication", "signature"]
    geography_basis: Literal["buyer_registration", "national_only"]
    observed_at: str
    query_sha256: Digest
    schema_sha256: Digest
    projection_sha256: Digest
    rows: Annotated[list[BuyerObservation], Field(max_length=50)]
    returned_count: Annotated[int, Field(ge=0, le=50)]
    truncated: bool
    limitations: Annotated[list[Text], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            self.dataset_id != SOURCES[self.scope.stage]
            or self.source_url != f"https://www.datos.gov.co/d/{self.dataset_id}"
        ):
            raise ValueError("BUYER_SOURCE_MISMATCH")
        if self.scope.revision and self.scope.revision != self.source_revision:
            raise ValueError("BUYER_SOURCE_CHANGED")
        if self.date_basis != DATE_BASES[self.scope.stage] or self.geography_basis != (
            "national_only" if self.scope.stage == "plans" else "buyer_registration"
        ):
            raise ValueError("BUYER_SCOPE_MISMATCH")
        stamp = datetime.fromisoformat(self.observed_at.replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("BUYER_TIME_INVALID")
        if (
            self.returned_count != len(self.rows)
            or len(self.rows) > self.scope.limit
            or (self.truncated and len(self.rows) != self.scope.limit)
        ):
            raise ValueError("BUYER_COUNT_MISMATCH")
        ids = [row.source_row_id for row in self.rows]
        if len(set(ids)) != len(ids):
            raise ValueError("BUYER_DUPLICATE_ROWS")
        for row in self.rows:
            if row.observation_id != observation_id(self.dataset_id, row.source_row_id):
                raise ValueError("BUYER_OBSERVATION_ID_MISMATCH")
        dumped = self.model_dump(mode="json")
        if self.projection_sha256 != canonical_json_hash(dumped["rows"]):
            raise ValueError("BUYER_PROJECTION_HASH_MISMATCH")
        if self.snapshot_id != snapshot_id(dumped):
            raise ValueError("BUYER_SNAPSHOT_HASH_MISMATCH")
        return self


def observation_id(dataset_id: str, source_row_id: str) -> str:
    return "bo-" + canonical_json_hash({"dataset_id": dataset_id, "source_row_id": source_row_id})


def snapshot_id(payload: dict) -> str:
    return "bd-" + canonical_json_hash(
        {key: value for key, value in payload.items() if key != "snapshot_id"}
    )


class BuyerResult(ClosedModel):
    snapshot: BuyerSnapshot
    cache_state: Literal["fetched", "reused"]


class SaveOpportunityRequest(ClosedModel):
    snapshot_id: SnapshotId
    observation_ids: Annotated[list[ObservationId], Field(min_length=1, max_length=10)]
    title: Annotated[str, Field(min_length=3, max_length=300)]
    offering_kind: Literal["goods", "service", "mixed"]
    # Omit absent legacy context so retained v1 intent/evidence hashes remain exact.
    commercial_context: BuyerCommercialContext | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    specification: Annotated[str, Field(max_length=5000)] = ""
    note: Annotated[str, Field(max_length=5000)] = ""

    @model_validator(mode="after")
    def unique_selection(self) -> Self:
        if (
            self.commercial_context
            and self.commercial_context.buyer_channel != "public_institutions"
        ):
            raise ValueError("BUYER_CHANNEL_UNSUPPORTED")
        if len(set(self.observation_ids)) != len(self.observation_ids):
            raise ValueError("BUYER_SELECTION_DUPLICATE")
        if not self.title.strip():
            raise ValueError("BUYER_CASE_TITLE_REQUIRED")
        return self


class OpportunityCaseEvidence(ClosedModel):
    case_id: str
    tenant_id: str
    case_version: Annotated[int, Field(ge=1)]
    snapshot: BuyerSnapshot
    intent: SaveOpportunityRequest
    saved_at: str
    # Immutable source snapshot is retained independently of disposable cache.
    # Selection is explicit; the full <=50-row public result pins its hash.
    evidence_sha256: Digest

    @model_validator(mode="after")
    def binding(self) -> Self:
        if self.intent.snapshot_id != self.snapshot.snapshot_id or not set(
            self.intent.observation_ids
        ).issubset({row.observation_id for row in self.snapshot.rows}):
            raise ValueError("BUYER_CASE_SELECTION_MISMATCH")
        expected = canonical_json_hash(
            {
                "snapshot": self.snapshot.model_dump(mode="json"),
                "intent": self.intent.model_dump(mode="json"),
            }
        )
        if self.evidence_sha256 != expected:
            raise ValueError("BUYER_CASE_EVIDENCE_HASH_MISMATCH")
        return self
