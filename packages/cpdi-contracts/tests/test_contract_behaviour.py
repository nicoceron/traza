"""Security and behavior checks for representative R1 contracts."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError

from cpdi_contracts import (
    CONTRACT_VERSION,
    AgentRunId,
    AnalyticalQueryRequest,
    Conflict,
    ErrorDetail,
    ErrorEnvelope,
    EvidenceRef,
    HashRef,
    QueryLimits,
    TraceId,
    canonical_json_dumps,
    canonical_json_hash,
    utc_now,
)


def test_contract_version_and_utc_helper() -> None:
    assert CONTRACT_VERSION == "1.0.0"
    assert utc_now().utcoffset() == UTC.utcoffset(datetime.now(UTC))


@pytest.mark.parametrize("identifier", [AgentRunId, TraceId])
def test_typed_ids_reject_empty_strings(identifier: object) -> None:
    adapter = TypeAdapter(identifier)
    assert adapter.validate_python("id-1") == "id-1"
    with pytest.raises(ValidationError):
        adapter.validate_python("")


def test_hash_contract_requires_lowercase_sha256() -> None:
    valid = HashRef(hex_digest="0" * 64)
    assert valid.algorithm == "sha256"
    with pytest.raises(ValidationError):
        HashRef(hex_digest="G" * 64)


def test_error_envelope_is_safe_strict_and_frozen() -> None:
    detail = ErrorDetail(code="NOT_FOUND", safe_message="not found")
    envelope = ErrorEnvelope(trace_id="trace-1", error=detail)
    assert envelope.contract_version == "1.0"
    with pytest.raises(ValidationError):
        ErrorDetail(code="X", safe_message="safe", stack_trace="secret")
    with pytest.raises(ValidationError):
        envelope.trace_id = "changed"


def test_domain_exception_converts_to_safe_detail() -> None:
    detail = Conflict("same idempotency key, different input").to_error_detail()
    assert detail.code == "CONFLICT"
    assert detail.safe_message == "same idempotency key, different input"
    overridden = Conflict("different bytes", code="IMMUTABLE_OBJECT_CONFLICT")
    assert overridden.to_error_detail().code == "IMMUTABLE_OBJECT_CONFLICT"


def test_query_contract_accepts_sql_and_rejects_removed_wrapper_fields() -> None:
    request = AnalyticalQueryRequest(
        sql="SELECT department_code FROM gold.department_profile",
        limits=QueryLimits(),
    )
    assert request.parameters == {}
    with pytest.raises(ValidationError):
        AnalyticalQueryRequest(
            approved_query_id="old-wrapper",
            limits=QueryLimits(),
        )


def test_evidence_uri_never_requires_credentials() -> None:
    evidence = EvidenceRef(
        evidence_id="ev-1",
        evidence_type="source_revision",
        object_id="revision-1",
        label="source",
        access_class="PUBLIC",
    )
    assert evidence.uri is None


def test_canonical_json_and_hash_are_stable() -> None:
    payload = {"z": [3, 1], "a": {"b": True, "a": None}}
    assert canonical_json_dumps(payload) == '{"a":{"a":null,"b":true},"z":[3,1]}'
    assert canonical_json_hash(payload) == canonical_json_hash(payload)
