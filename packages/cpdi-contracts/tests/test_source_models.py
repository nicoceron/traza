"""Tests for source, host-policy, fetch, HTTP, and manifest models."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    AssetId,
    FetchRequest,
    HashRef,
    HostPolicy,
    HTTPObservation,
    PipelineRunId,
    RawArtifactManifest,
    RawObjectReference,
    RevisionId,
    ScanRunId,
    SourceRevision,
    SourceSystem,
    SourceSystemId,
    utc_now,
)

SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
NOW = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
PUBLIC_URL = "https://www.datos.gov.co/resource/abc.json"


def _hash() -> HashRef:
    return HashRef(hex_digest=SHA256_EMPTY)


def _object_ref(**overrides: object) -> RawObjectReference:
    payload = {
        "bucket": "raw",
        "key": "socrata/abc/body.bin",
        "sha256": _hash(),
        "size_bytes": 12,
        "content_type": "application/json",
        "etag": "etag-1",
    }
    payload.update(overrides)
    return RawObjectReference.model_validate(payload)


def _host_policy(**overrides: object) -> HostPolicy:
    payload = {
        "host_policy_id": "datos-gov-co",
        "allowed_schemes": {"https"},
        "allowed_hosts": {"www.datos.gov.co"},
        "allowed_redirect_hosts": {"www.datos.gov.co"},
        "allowed_ports": {443},
        "max_concurrency": 4,
        "requests_per_second": 2.0,
        "burst": 4,
        "connect_timeout_seconds": 5.0,
        "read_timeout_seconds": 30.0,
        "write_timeout_seconds": 30.0,
        "pool_timeout_seconds": 5.0,
        "max_raw_bytes": 10_000_000,
        "max_decoded_bytes": 20_000_000,
        "max_decompression_ratio": 10.0,
        "retryable_status_codes": {429, 503},
        "max_attempts": 3,
        "max_redirects": 3,
        "user_agent": "cpdi/1.0",
    }
    payload.update(overrides)
    return HostPolicy.model_validate(payload)


def _source_system(**overrides: object) -> SourceSystem:
    payload = {
        "source_system_id": "socrata-datos-gov-co",
        "code": "socrata",
        "display_name": "Datos.gov.co",
        "source_kind": "socrata",
        "base_urls": ["https://www.datos.gov.co"],
        "authoritative_scope": "national-open-data",
        "default_access_class": "public",
        "connector_version": "1.0.0",
        "supported_resource_kinds": ["dataset", "view"],
    }
    payload.update(overrides)
    return SourceSystem.model_validate(payload)


def _fetch_request(**overrides: object) -> FetchRequest:
    payload = {
        "source_system_id": "socrata-datos-gov-co",
        "asset_id": "asset-1",
        "url": PUBLIC_URL,
        "host_policy_id": "datos-gov-co",
        "idempotency_key": "fetch-asset-1-v1",
    }
    payload.update(overrides)
    return FetchRequest.model_validate(payload)


def _http_observation(**overrides: object) -> HTTPObservation:
    payload = {
        "request_url": PUBLIC_URL,
        "final_url": PUBLIC_URL,
        "status_code": 200,
        "retrieved_at": NOW,
        "duration_ms": 120,
        "selected_headers": {"content-type": "application/json"},
        "redirect_chain": [],
        "connection_targets": [
            {
                "original_url": PUBLIC_URL,
                "request_url": PUBLIC_URL,
                "original_host": "www.datos.gov.co",
                "port": 443,
                "resolved_addresses": ["190.144.1.10"],
                "selected_address": "190.144.1.10",
                "resolved_at": NOW,
            }
        ],
        "content_encoding": "identity",
        "raw_sha256": _hash(),
        "raw_size_bytes": 12,
        "parse_input": "raw",
        "content_signature": "json",
    }
    payload.update(overrides)
    return HTTPObservation.model_validate(payload)


def _manifest(**overrides: object) -> RawArtifactManifest:
    payload = {
        "source_system_id": "socrata-datos-gov-co",
        "asset_id": "asset-1",
        "revision_id": "rev-1",
        "external_id": "abc",
        "canonical_url": PUBLIC_URL,
        "access_class": "public",
        "retrieved_at": NOW,
        "source_updated_at": NOW,
        "http": _http_observation(),
        "body": _object_ref(),
        "decoded_body": None,
        "content_encoding": "identity",
        "parse_body": "body",
        "source_metadata": None,
        "software": {"connector": "cpdi-source-socrata/1.0.0"},
        "scan_run_id": "scan-1",
        "pipeline_run_id": "pipe-1",
    }
    payload.update(overrides)
    return RawArtifactManifest.model_validate(payload)


def _revision(**overrides: object) -> SourceRevision:
    payload = {
        "revision_id": "rev-1",
        "asset_id": "asset-1",
        "body_hash": _hash(),
        "retrieved_at": NOW,
        "source_updated_at": NOW,
        "status": "raw_preserved",
        "schema_hash": None,
        "source_row_count": 10,
        "parsed_row_count": None,
        "checkpoint": {"offset": 0},
    }
    payload.update(overrides)
    return SourceRevision.model_validate(payload)


@pytest.mark.parametrize(
    ("factory", "identity"),
    [
        (_source_system, "source"),
        (_host_policy, "policy"),
        (_fetch_request, "fetch"),
        (_http_observation, "http"),
        (_object_ref, "object"),
        (_manifest, "manifest"),
        (_revision, "revision"),
    ],
)
def test_source_models_instantiate(factory: object, identity: str) -> None:
    """Each source-domain model accepts valid data."""
    model = factory()  # type: ignore[operator]
    assert model is not None
    assert identity


def test_source_system_typed_ids() -> None:
    """SourceSystem stores a typed source-system identifier."""
    system = _source_system()
    assert system.source_system_id == SourceSystemId("socrata-datos-gov-co")
    assert system.contract_version == "1.0"


def test_fetch_request_defaults_and_ids() -> None:
    """FetchRequest defaults to GET and wraps typed IDs."""
    request = _fetch_request()
    assert request.method == "GET"
    assert request.asset_id == AssetId("asset-1")
    assert request.max_raw_bytes is None


def test_http_observation_and_manifest_link() -> None:
    """HTTPObservation and RawArtifactManifest compose together."""
    manifest = _manifest()
    assert manifest.http.status_code == 200
    assert manifest.body.size_bytes == 12
    assert manifest.revision_id == RevisionId("rev-1")
    assert manifest.scan_run_id == ScanRunId("scan-1")
    assert manifest.pipeline_run_id == PipelineRunId("pipe-1")
    assert manifest.contract_version == "1.0"


def test_source_revision_valid() -> None:
    """SourceRevision accepts a preserved raw revision summary."""
    revision = _revision()
    assert revision.asset_id == AssetId("asset-1")
    assert revision.body_hash.hex_digest == SHA256_EMPTY


@pytest.mark.parametrize(
    "factory",
    [
        _source_system,
        _host_policy,
        _fetch_request,
        _http_observation,
        _object_ref,
        _manifest,
        _revision,
    ],
)
def test_source_models_reject_unknown_fields(factory: object) -> None:
    """Every source model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize(
    "factory",
    [
        _source_system,
        _host_policy,
        _fetch_request,
        _http_observation,
        _object_ref,
        _manifest,
        _revision,
    ],
)
def test_source_models_are_frozen(factory: object) -> None:
    """Every source model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize(
    "factory",
    [
        _source_system,
        _host_policy,
        _fetch_request,
        _http_observation,
        _object_ref,
        _manifest,
        _revision,
    ],
)
def test_source_models_json_round_trip(factory: object) -> None:
    """Source models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_host_policy_rejects_proxies_and_auto_redirects() -> None:
    """HostPolicy hard-codes proxy and automatic-redirect denial."""
    policy = _host_policy()
    assert policy.allow_environment_proxies is False
    assert policy.allow_automatic_redirects is False
    with pytest.raises(ValidationError):
        _host_policy(allow_environment_proxies=True)


def test_resolved_target_rejects_private_ip() -> None:
    """HTTP observation targets must use globally reachable addresses."""
    with pytest.raises(ValidationError):
        _http_observation(
            connection_targets=[
                {
                    "original_url": PUBLIC_URL,
                    "request_url": PUBLIC_URL,
                    "original_host": "www.datos.gov.co",
                    "port": 443,
                    "resolved_addresses": ["127.0.0.1"],
                    "selected_address": "127.0.0.1",
                    "resolved_at": utc_now(),
                }
            ]
        )
