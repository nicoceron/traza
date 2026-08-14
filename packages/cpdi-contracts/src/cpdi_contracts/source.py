"""Source-system, host-policy, fetch, HTTP, and manifest models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

import ipaddress
from datetime import datetime
from typing import Any, Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator

from cpdi_contracts.ids import (
    AssetId,
    HashRef,
    ObjectRef,
    PipelineRunId,
    RevisionId,
    ScanRunId,
    SourceSystemId,
)

# ---------------------------------------------------------------------------
# Source descriptor
# ---------------------------------------------------------------------------


class SourceSystem(BaseModel):
    """A registered source system descriptor."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["1.0"] = "1.0"
    source_system_id: SourceSystemId
    code: str
    display_name: str
    source_kind: str
    base_urls: list[AnyHttpUrl]
    authoritative_scope: str
    default_access_class: str
    connector_version: str
    supported_resource_kinds: list[str]


# ---------------------------------------------------------------------------
# Host policy
# ---------------------------------------------------------------------------


class HostPolicy(BaseModel):
    """A host-level fetch policy.

    Proxies and automatic redirects are hard-denied via ``Literal[False]``
    defaults.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    host_policy_id: str
    allowed_schemes: set[Literal["https", "http"]]
    allowed_hosts: set[str]
    allowed_redirect_hosts: set[str]
    allowed_ports: set[int]
    max_concurrency: int = Field(ge=1, le=32)
    requests_per_second: float = Field(gt=0)
    burst: int = Field(ge=1)
    connect_timeout_seconds: float
    read_timeout_seconds: float
    write_timeout_seconds: float
    pool_timeout_seconds: float
    max_raw_bytes: int = Field(ge=0)
    max_decoded_bytes: int = Field(ge=0)
    max_decompression_ratio: float = Field(ge=1.0)
    supported_content_encodings: tuple[Literal["identity", "gzip", "deflate"], ...] = (
        "identity",
        "gzip",
        "deflate",
    )
    retryable_status_codes: set[int]
    max_attempts: int = Field(ge=1)
    max_redirects: int = Field(ge=0, le=20)
    user_agent: str
    allow_environment_proxies: Literal[False] = False
    allow_automatic_redirects: Literal[False] = False


# ---------------------------------------------------------------------------
# HTTP observation
# ---------------------------------------------------------------------------


class ResolvedHttpTarget(BaseModel):
    """A resolved HTTP connection target with global-IP enforcement."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    original_url: AnyHttpUrl
    request_url: AnyHttpUrl
    original_host: str
    port: int = Field(ge=1, le=65535)
    resolved_addresses: tuple[str, ...] = Field(min_length=1)
    selected_address: str
    resolved_at: datetime

    @field_validator("resolved_addresses")
    @classmethod
    def _validate_resolved_addresses(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        """Reject non-globally-reachable IP addresses."""
        for addr in v:
            ip = ipaddress.ip_address(addr)
            if not ip.is_global:
                raise ValueError(f"IP address {addr} is not globally reachable")
        return v

    @field_validator("selected_address")
    @classmethod
    def _validate_selected_address(cls, v: str) -> str:
        """Reject non-globally-reachable selected address."""
        ip = ipaddress.ip_address(v)
        if not ip.is_global:
            raise ValueError(f"IP address {v} is not globally reachable")
        return v


class RedirectHop(BaseModel):
    """A single redirect hop in an HTTP observation's redirect chain."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status_code: int
    source_url: AnyHttpUrl
    location: str | None = None
    target_url: AnyHttpUrl | None = None
    resolved_target: ResolvedHttpTarget | None = None
    decision: Literal["followed", "terminal", "rejected"]


class HTTPObservation(BaseModel):
    """An HTTP observation capturing the raw response entity and metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_url: AnyHttpUrl
    final_url: AnyHttpUrl
    status_code: int
    retrieved_at: datetime
    duration_ms: int
    selected_headers: dict[str, str]
    redirect_chain: list[RedirectHop]
    connection_targets: list[ResolvedHttpTarget]
    content_encoding: str | None
    raw_sha256: HashRef
    raw_size_bytes: int = Field(ge=0)
    decoded_sha256: HashRef | None = None
    decoded_size_bytes: int | None = Field(default=None, ge=0)
    parse_input: Literal["raw", "decoded", "none"]
    content_signature: str | None


# ---------------------------------------------------------------------------
# Fetch request
# ---------------------------------------------------------------------------


class FetchRequest(BaseModel):
    """A connector fetch request."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_system_id: SourceSystemId
    asset_id: AssetId
    url: AnyHttpUrl
    method: Literal["GET", "HEAD"] = "GET"
    query: list[tuple[str, str]] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    host_policy_id: str
    expected_content_types: list[str] = Field(default_factory=list)
    max_raw_bytes: int | None = Field(default=None, ge=0)
    max_decoded_bytes: int | None = Field(default=None, ge=0)
    idempotency_key: str


# ---------------------------------------------------------------------------
# Raw artifact manifest and revision summary
# ---------------------------------------------------------------------------

RawObjectReference = ObjectRef
"""Alias for :class:`ObjectRef` used in the source/manifest domain."""


class RawArtifactManifest(BaseModel):
    """A manifest for a raw artifact stored in the object store."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["1.0"] = "1.0"
    source_system_id: SourceSystemId
    asset_id: AssetId
    revision_id: RevisionId
    external_id: str | None = None
    canonical_url: AnyHttpUrl
    access_class: str
    retrieved_at: datetime
    source_updated_at: datetime | None = None
    http: HTTPObservation
    body: ObjectRef
    decoded_body: ObjectRef | None = None
    content_encoding: str | None = None
    parse_body: Literal["body", "decoded_body", "none"]
    source_metadata: ObjectRef | None = None
    software: dict[str, str]
    scan_run_id: ScanRunId | None = None
    pipeline_run_id: PipelineRunId


class SourceRevision(BaseModel):
    """A summary of a source revision (raw or parsed)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    revision_id: RevisionId
    asset_id: AssetId
    body_hash: HashRef
    retrieved_at: datetime
    source_updated_at: datetime | None = None
    status: str
    schema_hash: HashRef | None = None
    source_row_count: int | None = None
    parsed_row_count: int | None = None
    checkpoint: Any | None = None
