"""Evidence reference models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from cpdi_contracts.ids import EvidenceId, RevisionId


class EvidenceReference(BaseModel):
    """A pointer to an evidence record.

    Evidence references are the universal citation mechanism across packages.
    A URI is optional and never contains credentials.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_id: EvidenceId
    evidence_type: Literal[
        "source_revision",
        "source_manifest",
        "query_execution",
        "metric_observation",
        "document_chunk",
        "review_decision",
        "report_artifact",
    ]
    object_id: str
    source_revision_id: RevisionId | None = None
    label: str
    access_class: str
    as_of: datetime | None = None
    uri: str | None = None


EvidenceRef = EvidenceReference
"""Alias for :class:`EvidenceReference`."""
