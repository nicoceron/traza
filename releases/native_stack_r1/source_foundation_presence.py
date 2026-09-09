"""Bounded native Socrata field-presence aggregate planning and parsing.

This module is deliberately independent from the live runner and its queues.
It accepts the exact declared field-key sequence supplied by its caller,
builds bounded ``count(*)``/``count(field)`` SoQL requests, and reduces an
aggregate response to source-receipt counts only.

Socrata's query documentation recommends backtick-quoting column identifiers
and documents ``AS`` aliases.  Its ``count(...)`` documentation and query
function table state that ``count(field)`` does not count NULL values.  The
implementation therefore computes ``null_count = total_rows - count(field)``;
it does not inspect or infer any source value, unit, meaning, grain, or
identifier semantics.  Backticks and control characters in declared keys are
rejected because the official identifier documentation does not define an
escape form for them here; accepting such input would make an exact-key query
ambiguous.

Documentation:

* https://dev.socrata.com/docs/functions/count.html
* https://dev.socrata.com/docs/queries/query.html

The optional async execution helpers require an already configured P07 client.
They never create an HTTP client or queue and remove P07's local response
spool after parsing.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlencode

from cpdi_contracts import FetchRequest, RunContext, canonical_json_dumps, utc_now

SOURCE_SYSTEM_ID = "socrata-www-datos-gov-co"
HOST = "www.datos.gov.co"
HOST_POLICY_ID = "socrata-www-datos-gov-co-v1"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

# These are hard upper bounds for one generated request.  Callers may choose
# smaller values, but cannot silently turn this helper into an unbounded URL
# or field fan-out.
MAX_FIELDS_PER_QUERY = 64
MAX_QUERY_URL_BYTES = 8 * 1024
MAX_DECLARED_FIELDS = 4096
MAX_FIELD_KEY_BYTES = 512

PRESENCE_RECEIPT_SCHEMA = "value-presence-audit/1"
TOTAL_ALIAS = "total"
SEMANTIC_STATUS = "unknown_pending_semantic_review"
_DATASET_ID_RE = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}$")
_ALIAS_RE = re.compile(r"^f[0-9]+$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class PresenceValidationError(ValueError):
    """Fail-closed validation error that never stores source response values."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class ManagedP07(Protocol):
    """Minimal P07 surface required by the optional executor."""

    async def fetch(self, request: FetchRequest, context: RunContext) -> Any: ...


@dataclass(frozen=True, slots=True)
class PresenceQuery:
    """One bounded aggregate query and its exact declared field slice."""

    dataset_id: str
    field_keys: tuple[str, ...]
    aliases: tuple[str, ...]
    select: str
    query: tuple[tuple[str, str], ...]
    request_url: str
    query_url: str
    query_url_bytes: int
    batch_index: int

    def as_dict(self) -> dict[str, Any]:
        """Return safe planning metadata suitable for a receipt or test."""

        return {
            "dataset_id": self.dataset_id,
            "field_keys": list(self.field_keys),
            "aliases": list(self.aliases),
            "select": self.select,
            "query": [list(item) for item in self.query],
            "request_url": self.request_url,
            "query_url": self.query_url,
            "query_url_bytes": self.query_url_bytes,
            "batch_index": self.batch_index,
        }

    def fetch_request(
        self,
        *,
        source_system_id: str = SOURCE_SYSTEM_ID,
        host_policy_id: str = HOST_POLICY_ID,
        asset_id: str | None = None,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
    ) -> FetchRequest:
        """Build the P01 request that main may submit through P07."""

        _validate_response_byte_bound(max_response_bytes)
        request_asset_id = asset_id or f"source-foundation-{self.dataset_id}"
        return FetchRequest(
            source_system_id=source_system_id,
            asset_id=request_asset_id,
            url=self.request_url,
            method="GET",
            query=list(self.query),
            headers={"Accept": "application/json"},
            host_policy_id=host_policy_id,
            expected_content_types=["application/json"],
            max_response_bytes=max_response_bytes,
            idempotency_key=(f"source-foundation-presence-{self.dataset_id}-{self.batch_index}"),
        )


def _reject(code: str) -> None:
    raise PresenceValidationError(code)


def _validate_dataset_id(dataset_id: str) -> str:
    if not isinstance(dataset_id, str) or not _DATASET_ID_RE.fullmatch(dataset_id):
        _reject("PRESENCE_DATASET_ID_INVALID")
    return dataset_id


def _validate_field_key(field_key: str) -> str:
    if not isinstance(field_key, str) or not field_key:
        _reject("PRESENCE_FIELD_KEY_INVALID")
    try:
        field_key_bytes = len(field_key.encode("utf-8"))
    except UnicodeEncodeError:
        _reject("PRESENCE_FIELD_KEY_INVALID")
    if field_key_bytes > MAX_FIELD_KEY_BYTES:
        _reject("PRESENCE_FIELD_KEY_TOO_LARGE")
    if "`" in field_key:
        # The official query documentation recommends backticks but does not
        # specify an escaping rule for a backtick inside an identifier.
        _reject("PRESENCE_FIELD_KEY_BACKTICK_UNSUPPORTED")
    if any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in field_key):
        _reject("PRESENCE_FIELD_KEY_CONTROL_CHARACTER")
    return field_key


def quote_soql_identifier(field_key: str) -> str:
    """Quote one exact Socrata field key using the documented backtick form."""

    return f"`{_validate_field_key(field_key)}`"


# Short compatibility name for callers that already use this terminology.
quote_identifier = quote_soql_identifier


def _field_keys(value: Sequence[str]) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)):
        _reject("PRESENCE_FIELD_KEYS_SEQUENCE_REQUIRED")
    try:
        fields = tuple(value)
    except TypeError:
        _reject("PRESENCE_FIELD_KEYS_SEQUENCE_REQUIRED")
    if len(fields) > MAX_DECLARED_FIELDS:
        _reject("PRESENCE_FIELD_COUNT_EXCEEDED")
    for field_key in fields:
        _validate_field_key(field_key)
    if len(set(fields)) != len(fields):
        _reject("PRESENCE_DUPLICATE_FIELD_KEY")
    return fields


def _validate_bounds(max_fields_per_query: int, max_query_url_bytes: int) -> None:
    if (
        type(max_fields_per_query) is not int
        or not 1 <= max_fields_per_query <= MAX_FIELDS_PER_QUERY
    ):
        _reject("PRESENCE_FIELD_QUERY_BOUND_INVALID")
    if type(max_query_url_bytes) is not int or not 1 <= max_query_url_bytes <= MAX_QUERY_URL_BYTES:
        _reject("PRESENCE_QUERY_URL_BOUND_INVALID")


def _validate_response_byte_bound(max_response_bytes: int) -> int:
    if type(max_response_bytes) is not int or not 1 <= max_response_bytes <= MAX_RESPONSE_BYTES:
        _reject("PRESENCE_RESPONSE_BYTE_BOUND_INVALID")
    return max_response_bytes


def _resource_url(dataset_id: str) -> str:
    return f"https://{HOST}/resource/{dataset_id}.json"


def _query_url(request_url: str, query: Sequence[tuple[str, str]]) -> tuple[str, int]:
    encoded = urlencode(query, doseq=True, encoding="utf-8", errors="strict")
    full_url = f"{request_url}?{encoded}"
    return full_url, len(full_url.encode("utf-8"))


def _select_clause(field_keys: Sequence[str]) -> tuple[str, tuple[str, ...]]:
    aliases = tuple(f"f{index}" for index in range(len(field_keys)))
    expressions = [f"count(*) as {TOTAL_ALIAS}"]
    expressions.extend(
        f"count({quote_soql_identifier(field_key)}) as {alias}"
        for field_key, alias in zip(field_keys, aliases, strict=True)
    )
    return ",".join(expressions), aliases


def _make_plan(dataset_id: str, field_keys: tuple[str, ...], batch_index: int) -> PresenceQuery:
    request_url = _resource_url(dataset_id)
    select, aliases = _select_clause(field_keys)
    query = (("$select", select), ("$limit", "1"))
    query_url, query_url_bytes = _query_url(request_url, query)
    return PresenceQuery(
        dataset_id=dataset_id,
        field_keys=field_keys,
        aliases=aliases,
        select=select,
        query=query,
        request_url=request_url,
        query_url=query_url,
        query_url_bytes=query_url_bytes,
        batch_index=batch_index,
    )


def build_presence_queries(
    dataset_id: str,
    declared_field_keys: Sequence[str],
    *,
    max_fields_per_query: int = MAX_FIELDS_PER_QUERY,
    max_query_url_bytes: int = MAX_QUERY_URL_BYTES,
) -> list[PresenceQuery]:
    """Build bounded aggregate queries for the exact declared field-key order.

    Each query contains one ``count(*)`` and at most
    ``max_fields_per_query`` field counts.  A query is split before either the
    field or encoded-URL bound is crossed.  No field is normalized, renamed,
    interpolated into an alias, or silently dropped.
    """

    dataset_id = _validate_dataset_id(dataset_id)
    fields = _field_keys(declared_field_keys)
    _validate_bounds(max_fields_per_query, max_query_url_bytes)

    plans: list[PresenceQuery] = []
    current: list[str] = []

    def flush() -> None:
        if not current:
            return
        plan = _make_plan(dataset_id, tuple(current), len(plans))
        if plan.query_url_bytes > max_query_url_bytes:
            _reject("PRESENCE_QUERY_URL_TOO_LARGE")
        plans.append(plan)
        current.clear()

    for field_key in fields:
        candidate = tuple([*current, field_key])
        if len(candidate) > max_fields_per_query:
            flush()
            candidate = (field_key,)
        candidate_plan = _make_plan(dataset_id, candidate, len(plans))
        if candidate_plan.query_url_bytes > max_query_url_bytes:
            if current:
                flush()
                candidate_plan = _make_plan(dataset_id, (field_key,), len(plans))
            if candidate_plan.query_url_bytes > max_query_url_bytes:
                _reject("PRESENCE_QUERY_URL_TOO_LARGE")
        current.append(field_key)
    flush()

    # An empty declared schema still gets a source-native total-row query.
    if not plans:
        plan = _make_plan(dataset_id, (), 0)
        if plan.query_url_bytes > max_query_url_bytes:
            _reject("PRESENCE_QUERY_URL_TOO_LARGE")
        plans.append(plan)
    return plans


def _count(value: Any, code: str) -> int:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    _reject(code)


def _plan_parts(
    plan_or_fields: PresenceQuery | Mapping[str, Any] | Sequence[str],
    aliases: Sequence[str] | None,
) -> tuple[tuple[str, ...], tuple[str, ...], str]:
    if isinstance(plan_or_fields, PresenceQuery):
        fields = plan_or_fields.field_keys
        expected_aliases = plan_or_fields.aliases
        total_alias = TOTAL_ALIAS
    elif isinstance(plan_or_fields, Mapping):
        raw_fields = plan_or_fields.get("field_keys")
        if raw_fields is None:
            raw_fields = plan_or_fields.get("fields")
        fields = _field_keys(raw_fields) if isinstance(raw_fields, Sequence) else ()
        raw_aliases = plan_or_fields.get("aliases")
        expected_aliases = (
            tuple(str(value) for value in raw_aliases)
            if isinstance(raw_aliases, Sequence) and not isinstance(raw_aliases, str)
            else tuple(f"f{index}" for index in range(len(fields)))
        )
        total_alias = plan_or_fields.get("total_alias", TOTAL_ALIAS)
    else:
        fields = _field_keys(plan_or_fields)
        expected_aliases = (
            tuple(aliases)
            if aliases is not None
            else tuple(f"f{index}" for index in range(len(fields)))
        )
        total_alias = TOTAL_ALIAS

    if len(expected_aliases) != len(fields) or total_alias != TOTAL_ALIAS:
        _reject("PRESENCE_ALIAS_PLAN_INVALID")
    if any(
        not isinstance(alias, str) or not _ALIAS_RE.fullmatch(alias) for alias in expected_aliases
    ):
        _reject("PRESENCE_ALIAS_PLAN_INVALID")
    if len(set(expected_aliases)) != len(expected_aliases):
        _reject("PRESENCE_ALIAS_PLAN_INVALID")
    return fields, expected_aliases, total_alias


def parse_presence_aggregate(
    payload: Any,
    plan_or_fields: PresenceQuery | Mapping[str, Any] | Sequence[str],
    *,
    aliases: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Reduce one aggregate JSON response to counts only.

    The expected aliases are validated strictly.  Counts may arrive as JSON
    integers or decimal strings, but booleans, negatives, fractions, missing
    aliases, extra response keys, and ``count(field) > count(*)`` all fail
    closed without including any response value in the exception.
    """

    fields, expected_aliases, total_alias = _plan_parts(plan_or_fields, aliases)
    if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], Mapping):
        _reject("PRESENCE_AGGREGATE_RESPONSE_SHAPE_INVALID")
    row = payload[0]
    expected_keys = {total_alias, *expected_aliases}
    actual_keys = set(row)
    if expected_keys - actual_keys:
        _reject("PRESENCE_AGGREGATE_MISSING_ALIASES")
    if actual_keys - expected_keys:
        _reject("PRESENCE_AGGREGATE_UNEXPECTED_ALIASES")

    total_rows = _count(row[total_alias], "PRESENCE_TOTAL_COUNT_INVALID")
    parsed_fields: list[dict[str, Any]] = []
    for field_key, alias in zip(fields, expected_aliases, strict=True):
        non_null_count = _count(row[alias], "PRESENCE_FIELD_COUNT_INVALID")
        if non_null_count > total_rows:
            _reject("PRESENCE_COUNT_CONTRADICTION")
        parsed_fields.append(
            {
                "name": field_key,
                "non_null_count": non_null_count,
                "null_count": total_rows - non_null_count,
            }
        )
    return {"total_rows": total_rows, "fields": parsed_fields}


# Alternate name used by callers that describe the response rather than the
# SoQL operation.
parse_presence_response = parse_presence_aggregate


def merge_presence_aggregates(
    aggregates: Sequence[Mapping[str, Any]],
    declared_field_keys: Sequence[str],
) -> dict[str, Any]:
    """Merge query-part results, proving one consistent row total."""

    fields = _field_keys(declared_field_keys)
    if isinstance(aggregates, (str, bytes, bytearray)) or not aggregates:
        _reject("PRESENCE_AGGREGATES_REQUIRED")
    total_rows: int | None = None
    by_name: dict[str, dict[str, int | str]] = {}
    order: list[str] = []
    for aggregate in aggregates:
        if not isinstance(aggregate, Mapping):
            _reject("PRESENCE_AGGREGATE_SHAPE_INVALID")
        current_total = _count(aggregate.get("total_rows"), "PRESENCE_TOTAL_COUNT_INVALID")
        if total_rows is None:
            total_rows = current_total
        elif current_total != total_rows:
            _reject("PRESENCE_COUNT_CONTRADICTION")
        raw_fields = aggregate.get("fields")
        if not isinstance(raw_fields, list):
            _reject("PRESENCE_FIELDS_SHAPE_INVALID")
        for raw_field in raw_fields:
            if not isinstance(raw_field, Mapping):
                _reject("PRESENCE_FIELD_SHAPE_INVALID")
            name = raw_field.get("name")
            if not isinstance(name, str):
                _reject("PRESENCE_FIELD_KEY_INVALID")
            _validate_field_key(name)
            if name in by_name:
                _reject("PRESENCE_DUPLICATE_FIELD_RESULT")
            non_null_count = _count(raw_field.get("non_null_count"), "PRESENCE_FIELD_COUNT_INVALID")
            null_count = _count(raw_field.get("null_count"), "PRESENCE_FIELD_COUNT_INVALID")
            if non_null_count + null_count != current_total:
                _reject("PRESENCE_COUNT_CONTRADICTION")
            by_name[name] = {
                "name": name,
                "non_null_count": non_null_count,
                "null_count": null_count,
            }
            order.append(name)
    if total_rows is None:
        _reject("PRESENCE_AGGREGATES_REQUIRED")
    if set(order) != set(fields) or len(order) != len(fields):
        _reject("PRESENCE_DECLARED_FIELDS_NOT_COVERED")
    return {
        "total_rows": total_rows,
        "fields": [by_name[field_key] for field_key in fields],
    }


def _hashes(response_body_sha256: Sequence[str]) -> tuple[str, ...]:
    if isinstance(response_body_sha256, (str, bytes, bytearray)):
        _reject("PRESENCE_RESPONSE_HASHES_SEQUENCE_REQUIRED")
    values = tuple(response_body_sha256)
    if not values or any(
        not isinstance(value, str) or not _SHA256_RE.fullmatch(value) for value in values
    ):
        _reject("PRESENCE_RESPONSE_HASH_INVALID")
    return values


def build_source_receipt(
    *,
    dataset_id: str,
    declared_field_keys: Sequence[str],
    aggregates: Sequence[Mapping[str, Any]],
    query_plans: Sequence[PresenceQuery],
    response_body_sha256: Sequence[str],
    observed_at: str,
) -> dict[str, Any]:
    """Build the review-required source-receipt record without raw values."""

    dataset_id = _validate_dataset_id(dataset_id)
    merged = merge_presence_aggregates(aggregates, declared_field_keys)
    plans = tuple(query_plans)
    hashes = _hashes(response_body_sha256)
    if len(plans) != len(hashes) or len(plans) != len(aggregates):
        _reject("PRESENCE_RECEIPT_PART_COUNT_MISMATCH")
    if not isinstance(observed_at, str) or not observed_at:
        _reject("PRESENCE_OBSERVED_AT_INVALID")

    receipt: dict[str, Any] = {
        "schema_version": PRESENCE_RECEIPT_SCHEMA,
        "dataset_id": dataset_id,
        "status": "presence_profile_complete",
        "total_rows": merged["total_rows"],
        "fields": merged["fields"],
        "observed_at": observed_at,
        "request_url": _resource_url(dataset_id),
        "review_required": True,
        "semantic_status": SEMANTIC_STATUS,
        "auto_usable": False,
    }
    if len(plans) == 1:
        # Compatibility: with one request this is the actual P07 response
        # body hash, as in the existing source-receipt contract.
        receipt["body_sha256"] = hashes[0]
        receipt["query"] = [list(item) for item in plans[0].query]
    else:
        # A single body_sha256 cannot faithfully describe multiple responses.
        # Keep each response hash and hash the complete safe receipt separately.
        receipt["query_batches"] = [
            {
                "batch_index": plan.batch_index,
                "query": [list(item) for item in plan.query],
                "body_sha256": body_hash,
                "query_url_bytes": plan.query_url_bytes,
            }
            for plan, body_hash in zip(plans, hashes, strict=True)
        ]
        receipt["receipt_sha256"] = hashlib.sha256(
            canonical_json_dumps(receipt).encode("utf-8")
        ).hexdigest()
    return receipt


def _response_hash(response: Any) -> str:
    hash_ref = getattr(response, "sha256", None)
    value = getattr(hash_ref, "hex_digest", hash_ref)
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        _reject("PRESENCE_RESPONSE_HASH_INVALID")
    return value


def _response_observed_at(response: Any) -> str:
    observation = getattr(response, "observation", None)
    value = getattr(observation, "retrieved_at", None)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value:
        return value
    return utc_now().isoformat()


def _response_is_usable(response: Any) -> bool:
    observation = getattr(response, "observation", None)
    status_code = getattr(observation, "status_code", None)
    classification = getattr(response, "classification", None)
    return (
        type(status_code) is int
        and 200 <= status_code < 300
        and classification in {None, "expected_data"}
    )


async def fetch_presence_aggregate(
    managedP07: ManagedP07 | None,
    plan: PresenceQuery,
    *,
    context: RunContext,
    source_system_id: str = SOURCE_SYSTEM_ID,
    host_policy_id: str = HOST_POLICY_ID,
    asset_id: str | None = None,
    max_response_bytes: int = MAX_RESPONSE_BYTES,
) -> dict[str, Any]:
    """Fetch and reduce one plan through an injected P07 client.

    The returned mapping contains counts plus safe response metadata.  The
    caller owns queueing, retries/checkpointing, and final receipt persistence.
    """

    _validate_response_byte_bound(max_response_bytes)
    if managedP07 is None:
        _reject("PRESENCE_MANAGED_P07_REQUIRED")
    request = plan.fetch_request(
        source_system_id=source_system_id,
        host_policy_id=host_policy_id,
        asset_id=asset_id,
        max_response_bytes=max_response_bytes,
    )
    response = await managedP07.fetch(request, context)
    spool = getattr(response, "local_spool_path", None)
    try:
        if not _response_is_usable(response):
            _reject("PRESENCE_HTTP_RESPONSE_INVALID")
        if not isinstance(spool, Path):
            _reject("PRESENCE_RESPONSE_SPOOL_INVALID")
        try:
            payload = json.loads(spool.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            _reject("PRESENCE_JSON_RESPONSE_INVALID")
        parsed = parse_presence_aggregate(payload, plan)
        return {
            **parsed,
            "body_sha256": _response_hash(response),
            "observed_at": _response_observed_at(response),
            "request_url": plan.request_url,
            "query": [list(item) for item in plan.query],
        }
    finally:
        if isinstance(spool, Path):
            spool.unlink(missing_ok=True)


async def fetch_presence_receipt(
    managedP07: ManagedP07 | None = None,
    dataset_id: str | None = None,
    declared_field_keys: Sequence[str] | None = None,
    *,
    managed_p07: ManagedP07 | None = None,
    context: RunContext | None = None,
    source_system_id: str = SOURCE_SYSTEM_ID,
    host_policy_id: str = HOST_POLICY_ID,
    asset_id: str | None = None,
    max_fields_per_query: int = MAX_FIELDS_PER_QUERY,
    max_query_url_bytes: int = MAX_QUERY_URL_BYTES,
    max_response_bytes: int = MAX_RESPONSE_BYTES,
) -> dict[str, Any]:
    """Fetch all bounded presence parts through P07 and return one receipt.

    ``managedP07`` is the spelling used by the existing main integration;
    ``managed_p07`` is accepted as a Python-style keyword alias.  Supplying
    both is rejected unless they refer to the same object.
    """

    _validate_response_byte_bound(max_response_bytes)
    if managedP07 is not None and managed_p07 is not None and managedP07 is not managed_p07:
        _reject("PRESENCE_MULTIPLE_MANAGED_P07_CLIENTS")
    client = managedP07 if managedP07 is not None else managed_p07
    if client is None:
        _reject("PRESENCE_MANAGED_P07_REQUIRED")
    if dataset_id is None or declared_field_keys is None:
        _reject("PRESENCE_INPUT_REQUIRED")
    plans = build_presence_queries(
        dataset_id,
        declared_field_keys,
        max_fields_per_query=max_fields_per_query,
        max_query_url_bytes=max_query_url_bytes,
    )
    if context is None:
        run_id = f"source-foundation-presence-{dataset_id}"
        context = RunContext(
            trace_id=run_id,
            pipeline_run_id=run_id,
            package_id="P25",
            idempotency_key=run_id,
            requested_by="source-foundation-presence",
            dry_run=False,
        )
    aggregates: list[dict[str, Any]] = []
    observed_at = ""
    response_hashes: list[str] = []
    for plan in plans:
        aggregate = await fetch_presence_aggregate(
            client,
            plan,
            context=context,
            source_system_id=source_system_id,
            host_policy_id=host_policy_id,
            asset_id=asset_id,
            max_response_bytes=max_response_bytes,
        )
        aggregates.append({"total_rows": aggregate["total_rows"], "fields": aggregate["fields"]})
        response_hashes.append(aggregate["body_sha256"])
        observed_at = aggregate["observed_at"]
    return build_source_receipt(
        dataset_id=dataset_id,
        declared_field_keys=declared_field_keys,
        aggregates=aggregates,
        query_plans=plans,
        response_body_sha256=response_hashes,
        observed_at=observed_at,
    )


# A descriptive alias for main integrations that call the operation a
# collection rather than a fetch.
collect_presence_receipt = fetch_presence_receipt


__all__ = [
    "HOST",
    "HOST_POLICY_ID",
    "MAX_DECLARED_FIELDS",
    "MAX_FIELDS_PER_QUERY",
    "MAX_FIELD_KEY_BYTES",
    "MAX_QUERY_URL_BYTES",
    "MAX_RESPONSE_BYTES",
    "PRESENCE_RECEIPT_SCHEMA",
    "SOURCE_SYSTEM_ID",
    "ManagedP07",
    "PresenceQuery",
    "PresenceValidationError",
    "build_presence_queries",
    "build_source_receipt",
    "collect_presence_receipt",
    "fetch_presence_aggregate",
    "fetch_presence_receipt",
    "merge_presence_aggregates",
    "parse_presence_aggregate",
    "parse_presence_response",
    "quote_identifier",
    "quote_soql_identifier",
]
