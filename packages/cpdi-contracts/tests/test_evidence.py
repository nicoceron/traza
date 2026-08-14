"""Tests for evidence reference models."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts import EvidenceId, EvidenceRef, EvidenceReference, RevisionId


def test_evidence_reference_valid() -> None:
    """EvidenceReference accepts a complete evidence pointer."""
    ref = EvidenceReference(
        evidence_id="ev-1",
        evidence_type="source_revision",
        object_id="rev-1",
        source_revision_id="rev-1",
        label="Source body",
        access_class="public",
        as_of=datetime(2024, 1, 1, tzinfo=UTC),
        uri="https://datos.gov.co/resource/abc",
    )
    assert ref.evidence_id == EvidenceId("ev-1")
    assert ref.source_revision_id == RevisionId("rev-1")
    assert EvidenceRef is EvidenceReference or issubclass(EvidenceReference, EvidenceRef)


def test_evidence_reference_forbid_and_frozen() -> None:
    """EvidenceReference forbids extra fields and is immutable."""
    ref = EvidenceReference(
        evidence_id="ev-1",
        evidence_type="source_manifest",
        object_id="obj-1",
        label="Manifest",
        access_class="public",
    )
    with pytest.raises(ValidationError):
        EvidenceReference(
            evidence_id="ev-1",
            evidence_type="source_manifest",
            object_id="obj-1",
            label="Manifest",
            access_class="public",
            extra=1,  # type: ignore[call-arg]
        )
    with pytest.raises((ValidationError, TypeError)):
        ref.label = "changed"  # type: ignore[misc]


def test_evidence_reference_round_trip() -> None:
    """EvidenceReference JSON round-trips without loss."""
    ref = EvidenceReference(
        evidence_id="ev-2",
        evidence_type="report_artifact",
        object_id="rep-1",
        label="PDF",
        access_class="internal",
    )
    restored = EvidenceReference.model_validate_json(ref.model_dump_json())
    assert restored == ref


def test_evidence_reference_rejects_unknown_type() -> None:
    """Unknown evidence types are rejected."""
    with pytest.raises(ValidationError):
        EvidenceReference(
            evidence_id="ev-3",
            evidence_type="secret_dump",
            object_id="x",
            label="nope",
            access_class="public",
        )
