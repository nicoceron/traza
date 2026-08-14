"""Tests for typed ID wrappers and primitive reference models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    AgentRunId,
    AssetId,
    EvidenceId,
    HashRef,
    MetricVersionId,
    ObjectId,
    ObjectKey,
    ObjectRef,
    PipelineRunId,
    QualityResultId,
    QueryExecutionId,
    ReportId,
    RevisionId,
    ScanRunId,
    SourceSystemId,
    TableContractId,
    TraceId,
)

ID_TYPES = (
    AssetId,
    RevisionId,
    ScanRunId,
    SourceSystemId,
    PipelineRunId,
    TableContractId,
    ObjectId,
    QualityResultId,
    MetricVersionId,
    QueryExecutionId,
    ReportId,
    EvidenceId,
    AgentRunId,
    TraceId,
)

SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


@pytest.mark.parametrize("id_type", ID_TYPES)
def test_typed_id_accepts_valid_string(id_type: type) -> None:
    """Typed IDs wrap a non-empty string value."""
    value = id_type("abc-123")
    assert str(value) == "abc-123"
    assert value.root == "abc-123"


@pytest.mark.parametrize("id_type", ID_TYPES)
@pytest.mark.parametrize("invalid", ["", "   ", None])
def test_typed_id_rejects_empty_or_none(id_type: type, invalid: object) -> None:
    """Typed IDs reject empty, whitespace-only, and missing values."""
    with pytest.raises(ValidationError):
        id_type.model_validate(invalid)


@pytest.mark.parametrize("id_type", ID_TYPES)
def test_typed_id_is_hashable_and_usable_as_dict_key(id_type: type) -> None:
    """Equal ID instances hash equally and work as mapping keys."""
    left = id_type("same")
    right = id_type("same")
    other = id_type("other")
    assert hash(left) == hash(right)
    assert left == right
    assert left != other
    mapping = {left: "ok"}
    assert mapping[right] == "ok"
    assert left in {right}


def test_typed_ids_are_distinct_types() -> None:
    """The same string remains a different type across ID classes."""
    asset = AssetId("shared")
    revision = RevisionId("shared")
    assert type(asset) is not type(revision)
    assert asset != revision
    mapping: dict[object, str] = {asset: "asset", revision: "revision"}
    assert mapping[AssetId("shared")] == "asset"
    assert mapping[RevisionId("shared")] == "revision"


def test_typed_id_is_immutable() -> None:
    """Typed ID wrappers are frozen."""
    asset = AssetId("frozen")
    with pytest.raises((ValidationError, TypeError)):
        asset.root = "mutated"  # type: ignore[misc]


def test_hash_ref_validates_sha256() -> None:
    """HashRef accepts a lowercase SHA-256 digest and defaults the algorithm."""
    ref = HashRef(hex_digest=SHA256_EMPTY)
    assert ref.algorithm == "sha256"
    assert ref.hex_digest == SHA256_EMPTY


def test_hash_ref_rejects_invalid_digest() -> None:
    """HashRef rejects non-sha256 hex digests."""
    with pytest.raises(ValidationError):
        HashRef(hex_digest="not-a-hash")
    with pytest.raises(ValidationError):
        HashRef(hex_digest="A" * 64)
    with pytest.raises(ValidationError):
        HashRef(algorithm="md5", hex_digest=SHA256_EMPTY)  # type: ignore[arg-type]


def test_hash_ref_forbid_and_frozen() -> None:
    """HashRef forbids extra fields and is immutable."""
    ref = HashRef(hex_digest=SHA256_EMPTY)
    with pytest.raises(ValidationError):
        HashRef(hex_digest=SHA256_EMPTY, extra="nope")  # type: ignore[call-arg]
    with pytest.raises((ValidationError, TypeError)):
        ref.hex_digest = "b" * 64  # type: ignore[misc]


def test_object_key_rejects_unsafe_paths() -> None:
    """ObjectKey rejects empty, absolute, parent, and backslash paths."""
    assert ObjectKey("raw/body.bin").root == "raw/body.bin"
    for invalid in ("", "/abs", "../escape", "a/../b", "win\\path"):
        with pytest.raises(ValidationError):
            ObjectKey(invalid)


def test_object_ref_round_trip() -> None:
    """ObjectRef accepts valid data and round-trips through JSON."""
    ref = ObjectRef(
        bucket="raw",
        key="source/body.bin",
        sha256=HashRef(hex_digest=SHA256_EMPTY),
        size_bytes=0,
        content_type="application/octet-stream",
        etag="abc",
    )
    restored = ObjectRef.model_validate_json(ref.model_dump_json())
    assert restored == ref
