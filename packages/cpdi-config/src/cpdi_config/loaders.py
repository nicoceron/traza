"""Single-read environment loaders and external secret-file validation."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from cpdi_config.models import (
    AgentSettings,
    ApiSettings,
    CommonSettings,
    DagsterSettings,
    EdgeSettings,
    QuerySettings,
    StorageSettings,
)
from cpdi_config.redaction import register_secret

PLACEHOLDER_SECRET_MARKERS = ("change-me", "changeme", "example", "placeholder", "default")


def _snapshot_environment() -> dict[str, str]:
    return dict(os.environ)


def _required(environment: Mapping[str, str], key: str) -> str:
    value = environment.get(key)
    if value is None or not value.strip():
        raise ValueError(f"CONFIG_REQUIRED:{key}")
    return value.strip()


def _optional(environment: Mapping[str, str], key: str) -> str | None:
    value = environment.get(key)
    return value.strip() if value is not None and value.strip() else None


def _boolean(value: str, key: str) -> bool:
    normalized = value.casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"CONFIG_BOOLEAN_INVALID:{key}")


def _optional_boolean(environment: Mapping[str, str], key: str, default: bool) -> bool:
    value = _optional(environment, key)
    return default if value is None else _boolean(value, key)


def _optional_integer(environment: Mapping[str, str], key: str) -> int | None:
    value = _optional(environment, key)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"CONFIG_INTEGER_INVALID:{key}") from exc


def _list(environment: Mapping[str, str], key: str, *, required: bool = False) -> list[str]:
    value = _required(environment, key) if required else _optional(environment, key)
    if value is None:
        return []
    if value.startswith("["):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"CONFIG_LIST_INVALID:{key}") from exc
        if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
            raise ValueError(f"CONFIG_LIST_INVALID:{key}")
        return [item.strip() for item in parsed if item.strip()]
    return [item.strip() for item in value.split(",") if item.strip()]


def _production(environment: Mapping[str, str]) -> bool:
    return _required(environment, "CPDI_ENVIRONMENT") == "production"


def _validated_external_file(
    raw_path: str,
    *,
    production: bool,
    secret: bool,
) -> tuple[Path, str]:
    path = Path(raw_path)
    if not path.is_absolute():
        raise ValueError(
            "SECRET_FILE_PATH_MUST_BE_ABSOLUTE" if secret else "FILE_PATH_MUST_BE_ABSOLUTE"
        )
    try:
        file_stat = path.stat()
        if secret and file_stat.st_size > 16_384:
            raise ValueError("SECRET_FILE_TOO_LARGE")
        content = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        raise ValueError("SECRET_FILE_UNREADABLE" if secret else "FILE_UNREADABLE") from exc
    if not stat.S_ISREG(file_stat.st_mode) or not content:
        raise ValueError("SECRET_FILE_INVALID" if secret else "FILE_INVALID")
    if secret:
        if production and file_stat.st_mode & 0o077:
            raise ValueError("PRODUCTION_SECRET_FILE_PERMISSIONS_INVALID")
        lowered = content.casefold()
        if production and (
            len(content) < 16 or any(marker in lowered for marker in PLACEHOLDER_SECRET_MARKERS)
        ):
            raise ValueError("PRODUCTION_SECRET_VALUE_INVALID")
        register_secret(content)
    return path.resolve(strict=True), content


def _read_external_file(raw_path: str, *, production: bool, secret: bool) -> Path:
    return _validated_external_file(raw_path, production=production, secret=secret)[0]


def read_secret_file(raw_path: str | Path, *, production: bool) -> SecretStr:
    """Read a bounded external secret once, applying the common production policy.

    Requires an absolute regular UTF-8 file. Production files must deny group/other
    access and contain a non-placeholder value of at least 16 characters. The value
    is registered with structured-log redaction and never returned as a plain str.
    """
    _, content = _validated_external_file(str(raw_path), production=production, secret=True)
    return SecretStr(content)


def _common(environment: Mapping[str, str], service_name: str) -> CommonSettings:
    return CommonSettings(
        environment=_required(environment, "CPDI_ENVIRONMENT"),
        release_id=_required(environment, "CPDI_RELEASE_ID"),
        service_name=service_name,
        log_level=environment.get("CPDI_LOG_LEVEL", "INFO"),
        state_dir=_required(environment, "CPDI_STATE_DIR"),
        work_dir=_required(environment, "CPDI_WORK_DIR"),
        cache_dir=_required(environment, "CPDI_CACHE_DIR"),
        litestream_enabled=_boolean(
            _required(environment, "LITESTREAM_ENABLED"), "LITESTREAM_ENABLED"
        ),
    )


def _edge(environment: Mapping[str, str], production: bool) -> EdgeSettings:
    mode = environment.get("EDGE_MODE", "direct")
    cert_path = _optional(environment, "CLOUDFLARE_ORIGIN_CERT_FILE")
    key_path = _optional(environment, "CLOUDFLARE_ORIGIN_KEY_FILE")
    if cert_path is not None:
        cert_path = str(_read_external_file(cert_path, production=production, secret=False))
    if key_path is not None:
        key_path = str(_read_external_file(key_path, production=production, secret=True))
    return EdgeSettings(
        mode=mode,
        public_base_url=_required(environment, "PUBLIC_BASE_URL"),
        trusted_proxy_cidrs=_list(environment, "TRUSTED_PROXY_CIDRS"),
        tunnel_connector_hosts=_list(environment, "TUNNEL_CONNECTOR_HOSTS"),
        cloudflare_origin_cert_file=cert_path,
        cloudflare_origin_key_file=key_path,
    )


def _with_optional_integers(
    payload: dict[str, Any], environment: Mapping[str, str], mapping: Mapping[str, str]
) -> None:
    for field_name, environment_name in mapping.items():
        value = _optional_integer(environment, environment_name)
        if value is not None:
            payload[field_name] = value


def load_api_settings() -> ApiSettings:
    environment = _snapshot_environment()
    production = _production(environment)
    callback = _read_external_file(
        _required(environment, "INTERNAL_CALLBACK_SECRET_FILE"),
        production=production,
        secret=True,
    )
    pepper = _read_external_file(
        _required(environment, "APP_TOKEN_PEPPER_FILE"),
        production=production,
        secret=True,
    )
    payload: dict[str, Any] = {
        "common": _common(environment, "api"),
        "edge": _edge(environment, production),
        "bind_host": environment.get(
            "API_BIND_HOST",
            "0.0.0.0",  # noqa: S104 - production validation rejects it
        ),
        "cors_allowed_origins": _list(environment, "CORS_ALLOWED_ORIGINS", required=True),
        "catalog_db_path": _required(environment, "CATALOG_DB_PATH"),
        "app_db_path": _required(environment, "APP_DB_PATH"),
        "internal_callback_secret_file": callback,
        "app_token_pepper_file": pepper,
        "agent_enabled": _optional_boolean(environment, "AGENT_ENABLED", False),
    }
    _with_optional_integers(
        payload,
        environment,
        {
            "bind_port": "API_BIND_PORT",
            "max_request_bytes": "API_MAX_REQUEST_BYTES",
            "max_concurrent_requests": "API_MAX_CONCURRENT_REQUESTS",
        },
    )
    return ApiSettings.model_validate(payload)


def load_dagster_settings() -> DagsterSettings:
    environment = _snapshot_environment()
    production = _production(environment)
    callback = _read_external_file(
        _required(environment, "INTERNAL_CALLBACK_SECRET_FILE"),
        production=production,
        secret=True,
    )
    payload: dict[str, Any] = {
        "common": _common(environment, "dagster"),
        "dagster_home": _required(environment, "DAGSTER_HOME"),
        "catalog_db_path": _required(environment, "CATALOG_DB_PATH"),
        "ducklake_catalog_path": _required(environment, "DUCKLAKE_CATALOG_PATH"),
        "internal_callback_url": _required(environment, "INTERNAL_CALLBACK_URL"),
        "internal_callback_secret_file": callback,
    }
    _with_optional_integers(
        payload,
        environment,
        {
            "max_concurrent_runs": "DAGSTER_MAX_CONCURRENT_RUNS",
            "free_slots_after_run_end_seconds": "DAGSTER_FREE_SLOTS_AFTER_RUN_END_SECONDS",
            "catalog_writer_limit": "CATALOG_WRITER_LIMIT",
            "ducklake_writer_limit": "DUCKLAKE_WRITER_LIMIT",
            "lance_writer_limit": "LANCE_WRITER_LIMIT",
        },
    )
    return DagsterSettings.model_validate(payload)


def load_storage_settings() -> StorageSettings:
    environment = _snapshot_environment()
    production = _production(environment)
    access_key = _read_external_file(
        _required(environment, "HETZNER_S3_ACCESS_KEY_ID_FILE"),
        production=production,
        secret=True,
    )
    secret_key = _read_external_file(
        _required(environment, "HETZNER_S3_SECRET_ACCESS_KEY_FILE"),
        production=production,
        secret=True,
    )
    fields = {
        "endpoint": _required(environment, "HETZNER_S3_ENDPOINT"),
        "region": _required(environment, "HETZNER_S3_REGION"),
        "bucket": _required(environment, "HETZNER_S3_BUCKET"),
        "access_key_id_file": access_key,
        "secret_access_key_file": secret_key,
        "local_spool_dir": _required(environment, "OBJECT_STORE_LOCAL_SPOOL_DIR"),
    }
    prefix_mapping = {
        "raw_prefix": "OBJECT_RAW_PREFIX",
        "manifest_prefix": "OBJECT_MANIFEST_PREFIX",
        "lake_prefix": "OBJECT_LAKE_PREFIX",
        "geoparquet_prefix": "OBJECT_GEOPARQUET_PREFIX",
        "search_prefix": "OBJECT_SEARCH_PREFIX",
        "reports_prefix": "OBJECT_REPORTS_PREFIX",
        "release_evidence_prefix": "OBJECT_RELEASE_EVIDENCE_PREFIX",
    }
    for field_name, environment_name in prefix_mapping.items():
        value = _optional(environment, environment_name)
        if value is not None:
            fields[field_name] = value
    return StorageSettings.model_validate(fields)


def load_query_settings() -> QuerySettings:
    environment = _snapshot_environment()
    payload: dict[str, Any] = {
        "ducklake_catalog_path": _required(environment, "DUCKLAKE_CATALOG_PATH"),
        "temporary_directory": _required(environment, "QUERY_TEMPORARY_DIRECTORY"),
    }
    schemas = _list(environment, "QUERY_APPROVED_SCHEMAS")
    if schemas:
        payload["approved_schemas"] = tuple(schemas)
    _with_optional_integers(
        payload,
        environment,
        {
            "default_max_rows": "QUERY_DEFAULT_MAX_ROWS",
            "hard_max_rows": "QUERY_HARD_MAX_ROWS",
            "max_result_bytes": "QUERY_MAX_RESULT_BYTES",
            "timeout_seconds": "QUERY_TIMEOUT_SECONDS",
            "max_threads": "QUERY_MAX_THREADS",
            "memory_limit_mb": "QUERY_MEMORY_LIMIT_MB",
        },
    )
    return QuerySettings.model_validate(payload)


def load_agent_settings() -> AgentSettings:
    environment = _snapshot_environment()
    production = _production(environment)
    enabled = _optional_boolean(environment, "AGENT_ENABLED", False)
    api_key_path = _optional(environment, "OPENAI_API_KEY_FILE")
    if api_key_path is not None:
        api_key_path = str(_read_external_file(api_key_path, production=production, secret=True))
    payload: dict[str, Any] = {
        "enabled": enabled,
        "api_key_file": api_key_path,
        "model": _optional(environment, "OPENAI_MODEL"),
        "trace_include_sensitive_data": _optional_boolean(
            environment, "OPENAI_TRACE_INCLUDE_SENSITIVE_DATA", False
        ),
    }
    _with_optional_integers(
        payload,
        environment,
        {
            "max_turns": "AGENT_MAX_TURNS",
            "max_tool_calls": "AGENT_MAX_TOOL_CALLS",
            "max_query_rows": "AGENT_MAX_QUERY_ROWS",
            "request_timeout_seconds": "AGENT_REQUEST_TIMEOUT_SECONDS",
        },
    )
    cost = _optional(environment, "AGENT_MAX_RUN_COST_USD")
    if cost is not None:
        try:
            payload["max_run_cost_usd"] = Decimal(cost)
        except ValueError as exc:
            raise ValueError("CONFIG_DECIMAL_INVALID:AGENT_MAX_RUN_COST_USD") from exc
    return AgentSettings.model_validate(payload)
