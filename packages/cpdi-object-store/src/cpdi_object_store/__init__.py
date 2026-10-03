"""Immutable object storage for local tests and private Hetzner S3."""

from cpdi_object_store import durable
from cpdi_object_store.documents import TenantDocumentStore
from cpdi_object_store.durable import DurableCodes
from cpdi_object_store.keys import (
    TENANT_DOCUMENT_PREFIX,
    geoparquet_key,
    lake_data_prefix,
    raw_body_key,
    raw_http_key,
    release_evidence_key,
    report_artifact_key,
    scan_manifest_key,
    search_snapshot_prefix,
    source_manifest_key,
    tenant_document_key,
)
from cpdi_object_store.local import LocalFilesystemObjectStore
from cpdi_object_store.protocol import ObjectStore
from cpdi_object_store.report_artifacts import ReportArtifactPurgeStore, ReportPublicationFence
from cpdi_object_store.s3 import PyArrowS3ObjectStore

__all__ = [
    "TENANT_DOCUMENT_PREFIX",
    "DurableCodes",
    "LocalFilesystemObjectStore",
    "ObjectStore",
    "PyArrowS3ObjectStore",
    "ReportArtifactPurgeStore",
    "ReportPublicationFence",
    "TenantDocumentStore",
    "durable",
    "geoparquet_key",
    "lake_data_prefix",
    "raw_body_key",
    "raw_http_key",
    "release_evidence_key",
    "report_artifact_key",
    "scan_manifest_key",
    "search_snapshot_prefix",
    "source_manifest_key",
    "tenant_document_key",
]
