"""Typed identifiers, hash references, and object reference models.

All typed IDs are Pydantic ``RootModel[str]`` subclasses that reject empty or
whitespace-only values and are frozen (hashable, immutable).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, RootModel, field_validator


class _NonEmptyStrId(RootModel[str]):
    """Base class for non-empty string IDs.

    All subclasses are frozen and hashable.  The validator rejects empty,
    whitespace-only, and ``None`` values (Pydantic rejects ``None`` before the
    validator runs because the root type is ``str``).
    """

    model_config = ConfigDict(frozen=True)

    @field_validator("root")
    @classmethod
    def _validate_non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("ID must not be empty or whitespace")
        return v

    def __str__(self) -> str:
        """Return the underlying string value."""
        return self.root


class AssetId(_NonEmptyStrId):
    """Typed identifier for a source asset."""


class RevisionId(_NonEmptyStrId):
    """Typed identifier for a source revision."""


class ScanRunId(_NonEmptyStrId):
    """Typed identifier for a catalog scan run."""


class SourceSystemId(_NonEmptyStrId):
    """Typed identifier for a source system."""


class PipelineRunId(_NonEmptyStrId):
    """Typed identifier for a pipeline run."""


class TableContractId(_NonEmptyStrId):
    """Typed identifier for a table contract."""


class ObjectId(_NonEmptyStrId):
    """Typed identifier for a stored object."""


class QualityResultId(_NonEmptyStrId):
    """Typed identifier for a quality result."""


class MetricVersionId(_NonEmptyStrId):
    """Typed identifier for a metric version."""


class QueryExecutionId(_NonEmptyStrId):
    """Typed identifier for an analytical query execution."""


class ReportId(_NonEmptyStrId):
    """Typed identifier for a report."""


class EvidenceId(_NonEmptyStrId):
    """Typed identifier for an evidence record."""


class AgentRunId(_NonEmptyStrId):
    """Typed identifier for an agent run."""


class TraceId(_NonEmptyStrId):
    """Typed identifier for a request trace."""


class ObjectKey(RootModel[str]):
    """A normalized POSIX-style relative object key.

    Rejects empty, absolute (leading ``/``), parent traversal (``..``),
    and backslash-containing paths.
    """

    model_config = ConfigDict(frozen=True)

    @field_validator("root")
    @classmethod
    def _validate_safe_path(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("ObjectKey must not be empty or whitespace")
        if v.startswith("/"):
            raise ValueError("ObjectKey must not be absolute (leading '/')")
        if "\\" in v:
            raise ValueError("ObjectKey must not contain backslashes")
        if ".." in v:
            raise ValueError("ObjectKey must not contain parent traversal ('..')")
        return v


class HashRef(BaseModel):
    """A content hash reference (SHA-256)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    algorithm: str = Field(default="sha256", pattern="^sha256$")
    hex_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ObjectRef(BaseModel):
    """A reference to a stored object."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    bucket: str
    key: ObjectKey
    sha256: HashRef
    size_bytes: int = Field(ge=0)
    content_type: str | None = None
    etag: str | None = None
