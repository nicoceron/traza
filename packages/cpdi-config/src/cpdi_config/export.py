"""Deterministic machine-readable P02 settings contract export."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from cpdi_config.models import (
    AgentSettings,
    ApiSettings,
    CommonSettings,
    DagsterSettings,
    EdgeSettings,
    QuerySettings,
    StorageSettings,
)

MODEL_TYPES = (
    AgentSettings,
    ApiSettings,
    CommonSettings,
    DagsterSettings,
    EdgeSettings,
    QuerySettings,
    StorageSettings,
)

ENVIRONMENT_MAPPING: dict[str, dict[str, Any]] = {
    "CPDI_ENVIRONMENT": {"profiles": ["api", "dagster", "storage", "agent"], "secret": False},
    "CPDI_RELEASE_ID": {"profiles": ["api", "dagster"], "secret": False},
    "CPDI_STATE_DIR": {"profiles": ["api", "dagster"], "secret": False},
    "CPDI_WORK_DIR": {"profiles": ["api", "dagster"], "secret": False},
    "CPDI_CACHE_DIR": {"profiles": ["api", "dagster"], "secret": False},
    "LITESTREAM_ENABLED": {"profiles": ["api", "dagster"], "secret": False},
    "EDGE_MODE": {"profiles": ["api"], "secret": False},
    "PUBLIC_BASE_URL": {"profiles": ["api"], "secret": False},
    "TRUSTED_PROXY_CIDRS": {"profiles": ["api"], "secret": False},
    "TUNNEL_CONNECTOR_HOSTS": {"profiles": ["api"], "secret": False},
    "CLOUDFLARE_ORIGIN_CERT_FILE": {"profiles": ["api"], "secret": False},
    "CLOUDFLARE_ORIGIN_KEY_FILE": {"profiles": ["api"], "secret": True},
    "CORS_ALLOWED_ORIGINS": {"profiles": ["api"], "secret": False},
    "CATALOG_DB_PATH": {"profiles": ["api", "dagster"], "secret": False},
    "APP_DB_PATH": {"profiles": ["api"], "secret": False},
    "INTERNAL_CALLBACK_URL": {"profiles": ["dagster"], "secret": False},
    "INTERNAL_CALLBACK_SECRET_FILE": {"profiles": ["api", "dagster"], "secret": True},
    "APP_TOKEN_PEPPER_FILE": {"profiles": ["api"], "secret": True},
    "DAGSTER_HOME": {"profiles": ["dagster"], "secret": False},
    "DUCKLAKE_CATALOG_PATH": {"profiles": ["dagster", "query"], "secret": False},
    "HETZNER_S3_ENDPOINT": {"profiles": ["storage"], "secret": False},
    "HETZNER_S3_REGION": {"profiles": ["storage"], "secret": False},
    "HETZNER_S3_BUCKET": {"profiles": ["storage"], "secret": False},
    "HETZNER_S3_ACCESS_KEY_ID_FILE": {"profiles": ["storage"], "secret": True},
    "HETZNER_S3_SECRET_ACCESS_KEY_FILE": {"profiles": ["storage"], "secret": True},
    "OBJECT_STORE_LOCAL_SPOOL_DIR": {"profiles": ["storage"], "secret": False},
    "QUERY_TEMPORARY_DIRECTORY": {"profiles": ["query"], "secret": False},
    "OPENAI_API_KEY_FILE": {"profiles": ["agent"], "secret": True},
    "OPENAI_MODEL": {"profiles": ["agent"], "secret": False},
}


def contract_document() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "contract_version": "1.0",
        "models": {
            model.__name__: model.model_json_schema(mode="serialization")
            for model in sorted(MODEL_TYPES, key=lambda item: item.__name__)
        },
        "environment_mapping": ENVIRONMENT_MAPPING,
        "rules": {
            "environment_read_count_per_loader": 1,
            "extra_fields": "forbid",
            "frozen": True,
            "litestream_enabled": "boolean; production recovery claims require restore evidence",
            "secrets_from_external_files": True,
        },
    }


def canonical_contract_bytes() -> bytes:
    return (
        json.dumps(contract_document(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def contract_sha256() -> str:
    return hashlib.sha256(canonical_contract_bytes()).hexdigest()


def write_contract(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_contract_bytes())
    return path
