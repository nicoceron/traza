"""Public P01 contracts for the Colombian Public Data Intelligence Platform.

The R1 symbols are generated from the hash-pinned native-stack specification.
Only dependency-neutral contracts, stable domain exceptions, and deterministic
serialization helpers are exported here.
"""

# ruff: noqa: F401

from __future__ import annotations

from cpdi_contracts import r1 as _r1
from cpdi_contracts.canonical import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.errors import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    Forbidden,
    IntegrityFailure,
    NotFound,
    PermanentOperationFailure,
    PolicyRejected,
    RateLimited,
    ResourceLimitExceeded,
    RetryableOperationFailure,
    Unauthorized,
    UnsupportedResource,
)
from cpdi_contracts.source import fetch_request_fingerprint
from cpdi_contracts.time import utc_now
from cpdi_contracts.version import CONTRACT_VERSION

for _symbol_name in _r1.PUBLIC_SYMBOLS:
    globals()[_symbol_name] = getattr(_r1, _symbol_name)

# Direct compatibility aliases for code reading immutable pre-R1 evidence.
# They are intentionally absent from __all__ and generated R1 schemas.
EvidenceReference = _r1.EvidenceRef
HTTPObservation = _r1.HttpObservation
SourceSystem = _r1.SourceDescriptor

_DOMAIN_EXCEPTIONS = (
    "Conflict",
    "ContractViolation",
    "DependencyUnavailable",
    "Forbidden",
    "IntegrityFailure",
    "NotFound",
    "PermanentOperationFailure",
    "PolicyRejected",
    "RateLimited",
    "ResourceLimitExceeded",
    "RetryableOperationFailure",
    "Unauthorized",
    "UnsupportedResource",
)
_HELPERS = (
    "CONTRACT_VERSION",
    "canonical_json_dumps",
    "canonical_json_hash",
    "fetch_request_fingerprint",
    "utc_now",
    "logical_type_to_arrow",
)


def logical_type_to_arrow(logical_type: str, *, strict: bool = False):
    """Lazily map a logical type; strict callers reject unsupported contract types."""
    from cpdi_contracts.schema_export import (
        LOGICAL_TYPE_TO_ARROW,
        logical_type_to_arrow as convert,
    )

    if strict and logical_type not in LOGICAL_TYPE_TO_ARROW:
        raise ValueError("UNSUPPORTED_LOGICAL_ARROW_TYPE")
    return convert(logical_type)


__all__ = [*_r1.PUBLIC_SYMBOLS, *_DOMAIN_EXCEPTIONS, *_HELPERS]

del _symbol_name
