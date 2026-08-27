"""Immutable object storage for local tests and private Hetzner S3."""

from cpdi_object_store.keys import (
    geoparquet_key,
    lake_data_prefix,
    raw_body_key,
    raw_http_key,
    release_evidence_key,
    report_artifact_key,
    scan_manifest_key,
    search_snapshot_prefix,
    source_manifest_key,
)
from cpdi_object_store.local import LocalFilesystemObjectStore
from cpdi_object_store.protocol import ObjectStore
from cpdi_object_store.s3 import PyArrowS3ObjectStore

__all__ = [
    "LocalFilesystemObjectStore",
    "ObjectStore",
    "PyArrowS3ObjectStore",
    "geoparquet_key",
    "lake_data_prefix",
    "raw_body_key",
    "raw_http_key",
    "release_evidence_key",
    "report_artifact_key",
    "scan_manifest_key",
    "search_snapshot_prefix",
    "source_manifest_key",
]
