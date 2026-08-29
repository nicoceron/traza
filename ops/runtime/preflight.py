"""Strict production configuration checks for the P22 Compose overlay.

This module only inspects process environment and read-only configuration files.
It deliberately does not open a network client or an object-store connection;
the owning P03/P07/P21 processes perform those checks after startup.
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

import yaml


class PreflightError(RuntimeError):
    """A production prerequisite is absent or violates the frozen contract."""


_PLACEHOLDER_MARKERS = ("change-me", "changeme", "example", "replace-with", "your-")
_FROZEN_REQUEST_METHODS = frozenset({"GET", "HEAD", "POST"})
_MAX_RECOVERY_SYNC_WAIT_SECONDS = 300
_REQUIRED_STORAGE = (
    "HETZNER_S3_ENDPOINT",
    "HETZNER_S3_REGION",
    "HETZNER_S3_BUCKET",
    "HETZNER_S3_ACCESS_KEY_ID_FILE",
    "HETZNER_S3_SECRET_ACCESS_KEY_FILE",
)

_LITESTREAM_FIXED_DATABASES = {
    "/srv/cpdi/state/catalog.sqlite": "/srv/cpdi/state/.litestream-meta/catalog",
    "/srv/cpdi/state/app.sqlite": "/srv/cpdi/state/.litestream-meta/app",
    "/srv/cpdi/state/ducklake_catalog.sqlite": (
        "/srv/cpdi/state/.litestream-meta/ducklake_catalog"
    ),
}


def _validate_litestream_config(config: Path) -> None:
    """Validate the frozen v0.5.16 configuration without expanding secrets."""

    try:
        document = yaml.safe_load(config.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise PreflightError("PRODUCTION_LITESTREAM_CONFIG_INVALID") from None
    if not isinstance(document, Mapping):
        raise PreflightError("PRODUCTION_LITESTREAM_CONFIG_INVALID")
    if document.get("sync-interval") != "1s":
        raise PreflightError("PRODUCTION_LITESTREAM_SYNC_INTERVAL_INVALID")
    if "checkpoint-interval" in document or "busy-timeout" in document:
        raise PreflightError("PRODUCTION_LITESTREAM_DATABASE_SETTING_MISPLACED")
    databases = document.get("dbs")
    if not isinstance(databases, list) or len(databases) != 4:
        raise PreflightError("PRODUCTION_LITESTREAM_DATABASES_INVALID")

    fixed_seen: set[str] = set()
    directory_seen = False
    for database in databases:
        if not isinstance(database, Mapping):
            raise PreflightError("PRODUCTION_LITESTREAM_DATABASE_INVALID")
        if database.get("checkpoint-interval") != "1m" or database.get("busy-timeout") != "10s":
            raise PreflightError("PRODUCTION_LITESTREAM_DATABASE_SETTINGS_INVALID")
        replica = database.get("replica")
        if not isinstance(replica, Mapping):
            raise PreflightError("PRODUCTION_LITESTREAM_REPLICA_INVALID")
        if any(key in replica for key in ("access-key-id", "secret-access-key")):
            raise PreflightError("PRODUCTION_LITESTREAM_INLINE_CREDENTIAL_FORBIDDEN")
        required_replica = {
            "type": "s3",
            "bucket": "${HETZNER_S3_BUCKET}",
            "endpoint": "${HETZNER_S3_ENDPOINT}",
            "region": "${HETZNER_S3_REGION}",
            "sign-payload": True,
        }
        if any(replica.get(key) != value for key, value in required_replica.items()):
            raise PreflightError("PRODUCTION_LITESTREAM_REPLICA_INVALID")
        replica_path = replica.get("path")
        if not isinstance(replica_path, str) or not replica_path.startswith(
            "${CPDI_LITESTREAM_PREFIX}/"
        ):
            raise PreflightError("PRODUCTION_LITESTREAM_REPLICA_PATH_INVALID")

        path = database.get("path")
        directory = database.get("dir")
        if isinstance(path, str) and directory is None:
            expected_meta = _LITESTREAM_FIXED_DATABASES.get(path)
            if expected_meta is None or database.get("meta-path") != expected_meta:
                raise PreflightError("PRODUCTION_LITESTREAM_DATABASE_PATH_INVALID")
            fixed_seen.add(path)
            continue
        if path is None and directory == "/srv/cpdi/state/dagster":
            if directory_seen or any(
                database.get(key) != expected
                for key, expected in {
                    "pattern": "*.db",
                    "recursive": True,
                    "watch": True,
                    "meta-dir": "/srv/cpdi/state/.litestream-meta/dagster",
                }.items()
            ):
                raise PreflightError("PRODUCTION_LITESTREAM_DIRECTORY_INVALID")
            directory_seen = True
            continue
        raise PreflightError("PRODUCTION_LITESTREAM_DATABASE_PATH_INVALID")
    if fixed_seen != set(_LITESTREAM_FIXED_DATABASES) or not directory_seen:
        raise PreflightError("PRODUCTION_LITESTREAM_DATABASES_INVALID")


def _validate_litestream_inputs(environment: Mapping[str, str]) -> None:
    """Validate only secret-free restore inputs; never opens a remote client."""

    config = Path(_required(environment, "CPDI_LITESTREAM_CONFIG_PATH"))
    if not config.is_absolute() or config.is_symlink() or not config.is_file():
        raise PreflightError("PRODUCTION_LITESTREAM_CONFIG_INVALID")
    _validate_litestream_config(config)
    replica = _required(environment, "CPDI_RECOVERY_REPLICA_URI")
    if (
        not replica.startswith("s3://")
        or "://" not in replica
        or any(marker in replica.casefold() for marker in _PLACEHOLDER_MARKERS)
    ):
        raise PreflightError("PRODUCTION_RECOVERY_REPLICA_INVALID")
    parsed = urlsplit(replica)
    if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise PreflightError("PRODUCTION_RECOVERY_REPLICA_INVALID")
    for name in ("CPDI_RECOVERY_RPO_SECONDS", "CPDI_RECOVERY_RTO_SECONDS"):
        try:
            if int(_required(environment, name)) <= 0:
                raise ValueError
        except ValueError:
            raise PreflightError(f"PRODUCTION_RECOVERY_LIMIT_INVALID:{name}") from None
    sync_wait_name = "CPDI_RECOVERY_SYNC_WAIT_SECONDS"
    try:
        sync_wait_seconds = int(_required(environment, sync_wait_name))
        if not 0 <= sync_wait_seconds <= _MAX_RECOVERY_SYNC_WAIT_SECONDS:
            raise ValueError
    except ValueError:
        raise PreflightError(f"PRODUCTION_RECOVERY_SYNC_WAIT_INVALID:{sync_wait_name}") from None


def _required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name, "").strip()
    if not value:
        raise PreflightError(f"PRODUCTION_CONFIG_REQUIRED:{name}")
    return value


def _read_json_file(environment: Mapping[str, str], name: str) -> Mapping[str, object]:
    raw_path = _required(environment, name)
    path = Path(raw_path)
    if not path.is_absolute():
        raise PreflightError(f"PRODUCTION_CONFIG_PATH_MUST_BE_ABSOLUTE:{name}")
    try:
        file_stat = path.stat()
        if not stat.S_ISREG(file_stat.st_mode) or path.is_symlink():
            raise PreflightError(f"PRODUCTION_CONFIG_FILE_INVALID:{name}")
        document = json.loads(path.read_text(encoding="utf-8"))
    except PreflightError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise PreflightError(f"PRODUCTION_CONFIG_FILE_INVALID:{name}") from None
    if not isinstance(document, Mapping):
        raise PreflightError(f"PRODUCTION_CONFIG_DOCUMENT_INVALID:{name}")
    return document


def _validate_secret_file(environment: Mapping[str, str], name: str) -> None:
    raw_path = _required(environment, name)
    path = Path(raw_path)
    if not path.is_absolute():
        raise PreflightError(f"PRODUCTION_SECRET_PATH_MUST_BE_ABSOLUTE:{name}")
    try:
        file_stat = path.stat()
        content = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        raise PreflightError(f"PRODUCTION_SECRET_FILE_INVALID:{name}") from None
    if path.is_symlink() or not stat.S_ISREG(file_stat.st_mode) or not content:
        raise PreflightError(f"PRODUCTION_SECRET_FILE_INVALID:{name}")
    if file_stat.st_mode & 0o077 or len(content) < 16:
        raise PreflightError(f"PRODUCTION_SECRET_FILE_PERMISSIONS_INVALID:{name}")
    if any(marker in content.casefold() for marker in _PLACEHOLDER_MARKERS):
        raise PreflightError(f"PRODUCTION_SECRET_PLACEHOLDER:{name}")


def _validate_https_url(value: str, code: str, *, reject_query: bool = False) -> str:
    try:
        parsed = urlsplit(value)
    except ValueError:
        raise PreflightError(code) from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (reject_query and parsed.query)
        or parsed.fragment
    ):
        raise PreflightError(code)
    return parsed.hostname.casefold()


def _iter_urls(value: object):
    if isinstance(value, str) and value.startswith(("https://", "http://")):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _iter_urls(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_urls(item)


def _reject_secret_keys(value: object) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if any(marker in str(key).casefold() for marker in ("secret", "password", "token")):
                raise PreflightError("PRODUCTION_CONFIG_SECRET_FIELD_FORBIDDEN")
            _reject_secret_keys(child)
    elif isinstance(value, list):
        for child in value:
            _reject_secret_keys(child)


def _validate_host_policies(
    portfolio: Mapping[str, object], policies_document: Mapping[str, object]
) -> int:
    policies = policies_document.get("policies")
    if not isinstance(policies, list) or not policies:
        raise PreflightError("HOST_POLICY_CONFIG_REQUIRED")
    allowed_hosts: set[str] = set()
    policy_ids: set[str] = set()
    policy_by_source_system: dict[str, Mapping[str, object]] = {}
    policy_by_profile: dict[str, Mapping[str, object]] = {}
    policy_by_portfolio: dict[str, Mapping[str, object]] = {}
    for policy in policies:
        if not isinstance(policy, Mapping):
            raise PreflightError("HOST_POLICY_RECORD_INVALID")
        policy_id = str(policy.get("host_policy_id", "")).strip()
        hosts = policy.get("allowed_hosts")
        if not policy_id or policy_id in policy_ids or not isinstance(hosts, list) or not hosts:
            raise PreflightError("HOST_POLICY_RECORD_INVALID")
        methods = policy.get("allowed_methods")
        if (
            not isinstance(methods, list)
            or not methods
            or any(str(method).strip().upper() not in _FROZEN_REQUEST_METHODS for method in methods)
            or len({str(method).strip().upper() for method in methods}) != len(methods)
        ):
            raise PreflightError("HOST_POLICY_METHODS_INVALID")
        bindings: dict[str, dict[str, Mapping[str, object]]] = {}
        for binding_name in ("source_system_ids", "profile_ids", "portfolio_ids"):
            values = policy.get(binding_name)
            if not isinstance(values, list) or any(not str(value).strip() for value in values):
                raise PreflightError("HOST_POLICY_BINDINGS_INVALID")
            bindings[binding_name] = {str(value).strip(): policy for value in values}
        policy_ids.add(policy_id)
        for host in hosts:
            normalized = str(host).strip().casefold()
            if not normalized or "/" in normalized or " " in normalized:
                raise PreflightError("HOST_POLICY_HOST_INVALID")
            allowed_hosts.add(normalized)
        for binding_name, target in bindings.items():
            registry = {
                "source_system_ids": policy_by_source_system,
                "profile_ids": policy_by_profile,
                "portfolio_ids": policy_by_portfolio,
            }[binding_name]
            for binding_id, binding_policy in target.items():
                if binding_id in registry:
                    raise PreflightError("HOST_POLICY_BINDING_DUPLICATE")
                registry[binding_id] = binding_policy
    urls = tuple(_iter_urls(portfolio))
    if not urls:
        raise PreflightError("PORTFOLIO_URL_REQUIRED")
    entries = portfolio.get("source_portfolio")
    if not isinstance(entries, list) or not entries:
        raise PreflightError("PORTFOLIO_ENTRIES_REQUIRED")
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise PreflightError("PORTFOLIO_ENTRY_INVALID")
        portfolio_id = str(entry.get("portfolio_id", "")).strip()
        source_system_id = str(entry.get("source_system_id", "")).strip()
        if not portfolio_id or not source_system_id:
            raise PreflightError("PORTFOLIO_POLICY_ID_REQUIRED")
        # Portfolio IDs are the canonical binding. This prevents a newly added
        # entry from inheriting access merely because its host resembles an
        # existing source. source_system_id remains required as provenance,
        # while P12 profile IDs get an additional exact identity check below.
        selected = policy_by_portfolio.get(portfolio_id)
        if selected is None:
            raise PreflightError(f"PORTFOLIO_POLICY_ID_MISSING:{portfolio_id}")
        profile_id = str(entry.get("profile_id", "")).strip()
        if profile_id:
            profile_policy = policy_by_profile.get(profile_id)
            if profile_policy is None:
                raise PreflightError(f"PORTFOLIO_PROFILE_POLICY_MISSING:{profile_id}")
            if selected is not profile_policy:
                raise PreflightError(f"PORTFOLIO_PROFILE_POLICY_MISMATCH:{profile_id}")
            selected = profile_policy
        explicit_policy_id = str(entry.get("host_policy_id", "")).strip()
        if explicit_policy_id and explicit_policy_id != str(selected.get("host_policy_id", "")):
            raise PreflightError(f"PORTFOLIO_HOST_POLICY_MISMATCH:{portfolio_id}")
        selected_hosts = {
            str(host).strip().casefold() for host in selected.get("allowed_hosts", [])
        }
        for url in _iter_urls(entry):
            host = _validate_https_url(url, "PORTFOLIO_URL_INVALID")
            # A portfolio can document related endpoints owned by another
            # exact policy (for example DIAN's portfolio links to DANE pages),
            # but every such host must still be present in the global allowlist.
            if host not in selected_hosts and host not in allowed_hosts:
                raise PreflightError(f"PORTFOLIO_HOST_POLICY_MISSING:{host}")
    for url in urls:
        host = _validate_https_url(url, "PORTFOLIO_URL_INVALID")
        if host not in allowed_hosts:
            raise PreflightError(f"PORTFOLIO_HOST_POLICY_MISSING:{host}")
    return len(urls)


def run_preflight(environment: Mapping[str, str] | None = None) -> dict[str, object]:
    """Validate production inputs and return a secret-free deterministic summary."""

    env = dict(os.environ if environment is None else environment)
    if _required(env, "CPDI_ENVIRONMENT") != "production":
        raise PreflightError("PRODUCTION_PREFLIGHT_REQUIRES_PRODUCTION")
    litestream_enabled = env.get("LITESTREAM_ENABLED", "").casefold() == "true"
    litestream_required = env.get("CPDI_LITESTREAM_REQUIRED", "").casefold() == "true"
    if not litestream_enabled or not litestream_required:
        raise PreflightError("PRODUCTION_LITESTREAM_REQUIRED")
    for name in _REQUIRED_STORAGE:
        _required(env, name)
    endpoint = _required(env, "HETZNER_S3_ENDPOINT")
    if any(marker in endpoint.casefold() for marker in _PLACEHOLDER_MARKERS):
        raise PreflightError("PRODUCTION_STORAGE_ENDPOINT_PLACEHOLDER")
    endpoint_host = _validate_https_url(
        endpoint, "PRODUCTION_STORAGE_ENDPOINT_INVALID", reject_query=True
    )
    for name in ("HETZNER_S3_REGION", "HETZNER_S3_BUCKET"):
        value = _required(env, name)
        if any(marker in value.casefold() for marker in _PLACEHOLDER_MARKERS):
            raise PreflightError(f"PRODUCTION_STORAGE_VALUE_PLACEHOLDER:{name}")
    _validate_secret_file(env, "HETZNER_S3_ACCESS_KEY_ID_FILE")
    _validate_secret_file(env, "HETZNER_S3_SECRET_ACCESS_KEY_FILE")
    portfolio = _read_json_file(env, "CPDI_PRIORITY_PORTFOLIO_PATH")
    policies = _read_json_file(env, "CPDI_HOST_POLICY_CONFIG_PATH")
    _reject_secret_keys(portfolio)
    _reject_secret_keys(policies)
    url_count = _validate_host_policies(portfolio, policies)
    _validate_litestream_inputs(env)
    entries = portfolio["source_portfolio"]
    return {
        "status": "pass",
        "environment": "production",
        "portfolio_entries": len(entries),  # type: ignore[arg-type]
        "portfolio_urls": url_count,
        "host_policy_count": len(policies["policies"]),  # type: ignore[arg-type]
        "storage_endpoint_host": endpoint_host,
        "litestream_enabled": litestream_enabled,
        "litestream_required": litestream_required,
        "secrets_validated": len(_REQUIRED_STORAGE) - 3,
    }


__all__ = ["PreflightError", "run_preflight"]
