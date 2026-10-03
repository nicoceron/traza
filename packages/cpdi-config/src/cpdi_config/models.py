"""Immutable validated settings models for each CPDI process profile."""

from __future__ import annotations

import ipaddress
import re
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)


def _normalize_absolute_path(value: Path) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("PATH_MUST_BE_ABSOLUTE")
    return path.resolve(strict=False)


AbsolutePath = Annotated[
    Path,
    Field(description="normalized absolute filesystem path"),
    AfterValidator(_normalize_absolute_path),
]


class FrozenSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CommonSettings(FrozenSettings):
    environment: Literal["development", "test", "production"]
    release_id: str = Field(min_length=1)
    service_name: str = Field(min_length=1)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    timezone: Literal["America/Bogota"] = "America/Bogota"
    state_dir: AbsolutePath
    work_dir: AbsolutePath
    cache_dir: AbsolutePath
    litestream_enabled: bool = False


# One DNS label of a host name; a tunnel connector host is a name or an IP literal.
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class EdgeSettings(FrozenSettings):
    mode: Literal["direct", "cloudflare"] = "direct"
    public_base_url: AnyHttpUrl
    # In-cluster proxies whose forwarding headers are believed (CEN-141).
    trusted_proxy_cidrs: list[str] = Field(default_factory=list)
    # Names resolving to the tunnel connectors whose CF-Connecting-IP is believed.
    tunnel_connector_hosts: list[str] = Field(default_factory=list)
    cloudflare_origin_cert_file: AbsolutePath | None = None
    cloudflare_origin_key_file: AbsolutePath | None = None

    @model_validator(mode="after")
    def validate_edge_mode(self) -> EdgeSettings:
        if self.mode == "cloudflare":
            if not self.trusted_proxy_cidrs:
                raise ValueError("CLOUDFLARE_TRUSTED_PROXY_CIDRS_REQUIRED")
            if self.cloudflare_origin_cert_file is None or self.cloudflare_origin_key_file is None:
                raise ValueError("CLOUDFLARE_KEY_MATERIAL_REQUIRED")
        elif (
            self.cloudflare_origin_cert_file is not None
            or self.cloudflare_origin_key_file is not None
        ):
            raise ValueError("CLOUDFLARE_KEY_MATERIAL_FORBIDDEN_IN_DIRECT_MODE")
        for value in self.trusted_proxy_cidrs:
            try:
                ipaddress.ip_network(value, strict=False)
            except ValueError as exc:
                raise ValueError("TRUSTED_PROXY_CIDR_INVALID") from exc
        for value in self.tunnel_connector_hosts:
            if not _is_host(value):
                raise ValueError("TUNNEL_CONNECTOR_HOST_INVALID")
        if self.tunnel_connector_hosts and not self.trusted_proxy_cidrs:
            # A connector is only ever reached through a trusted proxy hop.
            raise ValueError("TUNNEL_CONNECTOR_REQUIRES_TRUSTED_PROXIES")
        return self


def _is_host(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        labels = value.split(".")
        return len(value) <= 253 and all(_HOST_LABEL.fullmatch(label) for label in labels)
    return True


class ApiSettings(FrozenSettings):
    common: CommonSettings
    edge: EdgeSettings
    bind_host: str = "0.0.0.0"  # noqa: S104 - exact public contract; production rejects it
    bind_port: int = Field(default=8000, ge=1024, le=65535)
    cors_allowed_origins: list[AnyHttpUrl]
    max_request_bytes: int = Field(default=10_000_000, ge=1024)
    max_concurrent_requests: int = Field(default=64, ge=1, le=512)
    catalog_db_path: AbsolutePath
    app_db_path: AbsolutePath
    internal_callback_secret_file: AbsolutePath
    app_token_pepper_file: AbsolutePath
    agent_enabled: bool = False

    @model_validator(mode="after")
    def validate_production_api(self) -> ApiSettings:
        if not self.cors_allowed_origins:
            raise ValueError("CORS_ALLOWLIST_REQUIRED")
        origins = [str(origin) for origin in self.cors_allowed_origins]
        if any(origin == "*" or "*" in origin for origin in origins):
            raise ValueError("CORS_WILDCARD_FORBIDDEN")
        if self.common.environment == "production":
            if self.bind_host not in {"127.0.0.1", "::1"}:
                raise ValueError("PUBLIC_APPLICATION_LISTENER_FORBIDDEN")
            if str(self.edge.public_base_url).split(":", 1)[0] != "https":
                raise ValueError("PRODUCTION_PUBLIC_URL_REQUIRES_HTTPS")
            if any(not origin.startswith("https://") for origin in origins):
                raise ValueError("PRODUCTION_CORS_REQUIRES_HTTPS")
        return self


class DagsterSettings(FrozenSettings):
    common: CommonSettings
    dagster_home: AbsolutePath
    catalog_db_path: AbsolutePath
    ducklake_catalog_path: AbsolutePath
    internal_callback_url: AnyHttpUrl
    internal_callback_secret_file: AbsolutePath
    max_concurrent_runs: int = Field(default=2, ge=1, le=16)
    free_slots_after_run_end_seconds: int = Field(default=300, ge=30, le=3600)
    catalog_writer_limit: Literal[1] = 1
    ducklake_writer_limit: Literal[1] = 1
    lance_writer_limit: Literal[1] = 1

    @model_validator(mode="after")
    def validate_internal_callback(self) -> DagsterSettings:
        if self.common.environment == "production":
            host = self.internal_callback_url.host
            if host not in {"127.0.0.1", "localhost", "api"}:
                raise ValueError("PUBLIC_INTERNAL_CALLBACK_FORBIDDEN")
        return self


class StorageSettings(FrozenSettings):
    endpoint: AnyHttpUrl
    region: str = Field(min_length=1)
    bucket: str = Field(min_length=1)
    access_key_id_file: AbsolutePath
    secret_access_key_file: AbsolutePath
    raw_prefix: str = "raw/"
    manifest_prefix: str = "manifests/"
    lake_prefix: str = "lake/"
    geoparquet_prefix: str = "geoparquet/"
    search_prefix: str = "search/"
    reports_prefix: str = "reports/"
    release_evidence_prefix: str = "release-evidence/"
    local_spool_dir: AbsolutePath

    @model_validator(mode="after")
    def validate_prefixes(self) -> StorageSettings:
        prefixes = [
            self.raw_prefix,
            self.manifest_prefix,
            self.lake_prefix,
            self.geoparquet_prefix,
            self.search_prefix,
            self.reports_prefix,
            self.release_evidence_prefix,
        ]
        for prefix in prefixes:
            if not prefix or prefix.startswith("/") or not prefix.endswith("/"):
                raise ValueError("OBJECT_PREFIX_INVALID")
            if ".." in prefix.split("/") or "\\" in prefix:
                raise ValueError("OBJECT_PREFIX_INVALID")
        if len(set(prefixes)) != len(prefixes):
            raise ValueError("OBJECT_PREFIX_DUPLICATE")
        return self


class QuerySettings(FrozenSettings):
    ducklake_catalog_path: AbsolutePath
    approved_schemas: tuple[Literal["gold", "report"], ...] = ("gold", "report")
    default_max_rows: int = Field(default=1000, ge=1, le=10000)
    hard_max_rows: int = Field(default=10000, ge=1, le=100000)
    max_result_bytes: int = Field(default=5_000_000, ge=1024)
    timeout_seconds: int = Field(default=15, ge=1, le=60)
    max_threads: int = Field(default=2, ge=1, le=4)
    memory_limit_mb: int = Field(default=1024, ge=128)
    temporary_directory: AbsolutePath

    @model_validator(mode="after")
    def validate_query_limits(self) -> QuerySettings:
        if not self.approved_schemas:
            raise ValueError("APPROVED_QUERY_SCHEMA_REQUIRED")
        if self.default_max_rows > self.hard_max_rows:
            raise ValueError("DEFAULT_QUERY_LIMIT_EXCEEDS_HARD_LIMIT")
        return self


class AgentSettings(FrozenSettings):
    enabled: bool = False
    api_key_file: AbsolutePath | None = None
    model: str | None = None
    max_turns: int = Field(default=8, ge=1, le=20)
    max_tool_calls: int = Field(default=12, ge=1, le=30)
    max_query_rows: int = Field(default=1000, ge=1, le=10000)
    request_timeout_seconds: int = Field(default=90, ge=1, le=300)
    trace_include_sensitive_data: Literal[False] = False
    max_run_cost_usd: Decimal = Field(default=Decimal("1.00"), ge=0)

    @model_validator(mode="after")
    def validate_agent_mode(self) -> AgentSettings:
        if self.enabled and (self.api_key_file is None or not self.model):
            raise ValueError("ENABLED_AGENT_REQUIRES_KEY_AND_MODEL")
        if not self.enabled and (self.api_key_file is not None or self.model is not None):
            raise ValueError("DISABLED_AGENT_FORBIDS_KEY_AND_MODEL")
        return self
