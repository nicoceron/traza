"""Pure canonical key constructors used by all business packages."""

from __future__ import annotations

import re
from urllib.parse import quote

from cpdi_contracts import HashRef, ObjectKey

SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TENANT_DOCUMENT_PREFIX = "tenant-documents/"


def _component(value: object) -> str:
    text = str(value)
    if not text:
        raise ValueError("OBJECT_KEY_COMPONENT_EMPTY")
    return quote(text, safe="-._~")


def _digest(value: HashRef | str) -> str:
    digest = value.hex_digest if isinstance(value, HashRef) else str(value)
    if not SHA256_PATTERN.fullmatch(digest):
        raise ValueError("SHA256_INVALID")
    return digest


def _identifier(value: str) -> str:
    if not IDENTIFIER_PATTERN.fullmatch(value):
        raise ValueError("LAKE_IDENTIFIER_INVALID")
    return value


def raw_body_key(source_system_id: object, asset_id: object, sha256: HashRef | str) -> ObjectKey:
    return ObjectKey(
        f"raw/{_component(source_system_id)}/{_component(asset_id)}/{_digest(sha256)}.body"
    )


def raw_http_key(source_system_id: object, asset_id: object, sha256: HashRef | str) -> ObjectKey:
    return ObjectKey(
        f"raw/{_component(source_system_id)}/{_component(asset_id)}/{_digest(sha256)}.http.json"
    )


def source_manifest_key(
    source_system_id: object, asset_id: object, revision_id: object
) -> ObjectKey:
    return ObjectKey(
        "manifests/source/"
        f"{_component(source_system_id)}/{_component(asset_id)}/{_component(revision_id)}.json"
    )


def scan_manifest_key(source_system_id: object, scan_run_id: object) -> ObjectKey:
    return ObjectKey(
        f"manifests/scans/{_component(source_system_id)}/{_component(scan_run_id)}.json"
    )


def lake_data_prefix(schema: str, table: str) -> str:
    return f"lake/{_identifier(schema)}/{_identifier(table)}/"


def geoparquet_key(dataset_id: object, revision_id: object, part_id: object) -> ObjectKey:
    return ObjectKey(
        "geoparquet/"
        f"{_component(dataset_id)}/{_component(revision_id)}/{_component(part_id)}.parquet"
    )


def search_snapshot_prefix(index_name: str, index_version: str) -> str:
    return f"search/{_component(index_name)}/{_component(index_version)}/"


def report_artifact_key(
    report_id: object, artifact_kind: object, sha256: HashRef | str
) -> ObjectKey:
    return ObjectKey(
        f"reports/{_component(report_id)}/{_component(artifact_kind)}/{_digest(sha256)}"
    )


def tenant_document_key(tenant_id: object, document_id: object, sha256: HashRef | str) -> ObjectKey:
    """Tenant-scoped quarantined customer document; never served from a public path."""
    return ObjectKey(
        f"{TENANT_DOCUMENT_PREFIX}{_component(tenant_id)}/{_component(document_id)}/"
        f"{_digest(sha256)}.bin"
    )


def release_evidence_key(release_id: object, filename: str) -> ObjectKey:
    return ObjectKey(f"release-evidence/{_component(release_id)}/{_component(filename)}")
