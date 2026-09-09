from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from releases.native_stack_r1.source_foundation_presence import (
    MAX_FIELDS_PER_QUERY,
    MAX_QUERY_URL_BYTES,
    PresenceValidationError,
    build_presence_queries,
    build_source_receipt,
    fetch_presence_aggregate,
    fetch_presence_receipt,
    parse_presence_aggregate,
)

from cpdi_contracts import RunContext


def _error_code(error: pytest.ExceptionInfo[PresenceValidationError]) -> str:
    return error.value.code


def test_queries_quote_exact_unusual_keys_and_use_ordinal_aliases():
    fields = ["select", "field with spaces", ":id", "café", "amount; DROP TABLE rows"]

    plans = build_presence_queries("aaaa-aaaa", fields)

    assert len(plans) == 1
    assert plans[0].field_keys == tuple(fields)
    assert plans[0].aliases == tuple(f"f{index}" for index in range(len(fields)))
    assert plans[0].select == (
        "count(*) as total,count(`select`) as f0,count(`field with spaces`) as f1,"
        "count(`:id`) as f2,count(`café`) as f3,count(`amount; DROP TABLE rows`) as f4"
    )
    assert plans[0].query_url_bytes <= MAX_QUERY_URL_BYTES
    assert " as amount" not in plans[0].select


@pytest.mark.parametrize(
    ("field_key", "expected_code"),
    [
        ("customer` AS hacked", "PRESENCE_FIELD_KEY_BACKTICK_UNSUPPORTED"),
        ("customer\ncount(*) as hacked", "PRESENCE_FIELD_KEY_CONTROL_CHARACTER"),
    ],
)
def test_identifier_injection_and_unsupported_escape_forms_fail_closed(field_key, expected_code):
    with pytest.raises(PresenceValidationError) as error:
        build_presence_queries("aaaa-aaaa", [field_key])

    assert _error_code(error) == expected_code
    assert "hacked" not in str(error.value)


def test_field_and_encoded_url_bounds_split_without_dropping_declared_keys():
    fields = [f"field_{index}" for index in range(258)]
    plans = build_presence_queries("aaaa-aaaa", fields, max_fields_per_query=MAX_FIELDS_PER_QUERY)

    assert len(plans) == 5
    assert all(len(plan.field_keys) <= MAX_FIELDS_PER_QUERY for plan in plans)
    assert all(plan.query_url_bytes <= MAX_QUERY_URL_BYTES for plan in plans)
    assert [field for plan in plans for field in plan.field_keys] == fields

    two_field_plan = build_presence_queries("aaaa-aaaa", ["a", "b"])[0]
    one_field_plan = build_presence_queries("aaaa-aaaa", ["a"])[0]
    assert two_field_plan.query_url_bytes > one_field_plan.query_url_bytes
    split_plans = build_presence_queries(
        "aaaa-aaaa", ["a", "b"], max_query_url_bytes=two_field_plan.query_url_bytes - 1
    )
    assert [plan.field_keys for plan in split_plans] == [("a",), ("b",)]

    with pytest.raises(PresenceValidationError) as error:
        build_presence_queries(
            "aaaa-aaaa", ["a"], max_query_url_bytes=one_field_plan.query_url_bytes - 1
        )
    assert _error_code(error) == "PRESENCE_QUERY_URL_TOO_LARGE"


def test_response_byte_cap_is_enforced_at_request_and_executor_entry(tmp_path):
    plan = build_presence_queries("aaaa-aaaa", ["a"])[0]
    over_cap = 2 * 1024 * 1024 + 1

    with pytest.raises(PresenceValidationError) as request_error:
        plan.fetch_request(max_response_bytes=over_cap)
    assert _error_code(request_error) == "PRESENCE_RESPONSE_BYTE_BOUND_INVALID"

    managed_p07 = _FakeManagedP07(tmp_path)
    context = RunContext(
        trace_id="presence-cap-test",
        pipeline_run_id="presence-cap-test",
        package_id="P25",
        idempotency_key="presence-cap-test",
        requested_by="test",
    )
    with pytest.raises(PresenceValidationError) as executor_error:
        asyncio.run(
            fetch_presence_aggregate(
                managed_p07,
                plan,
                context=context,
                max_response_bytes=over_cap,
            )
        )
    assert _error_code(executor_error) == "PRESENCE_RESPONSE_BYTE_BOUND_INVALID"
    assert managed_p07.requests == []


def test_multi_query_receipt_uses_receipt_hash_and_per_response_hashes():
    plans = build_presence_queries("aaaa-aaaa", ["a", "b"], max_fields_per_query=1)
    response_hashes = ["a" * 64, "b" * 64]
    receipt = build_source_receipt(
        dataset_id="aaaa-aaaa",
        declared_field_keys=["a", "b"],
        aggregates=[
            {
                "total_rows": 2,
                "fields": [{"name": "a", "non_null_count": 1, "null_count": 1}],
            },
            {
                "total_rows": 2,
                "fields": [{"name": "b", "non_null_count": 2, "null_count": 0}],
            },
        ],
        query_plans=plans,
        response_body_sha256=response_hashes,
        observed_at="2026-09-07T00:00:00+00:00",
    )

    assert "body_sha256" not in receipt
    assert len(receipt["receipt_sha256"]) == 64
    assert [item["body_sha256"] for item in receipt["query_batches"]] == response_hashes


def test_parser_proves_globally_empty_vs_sparse_and_handles_empty_dataset():
    plan = build_presence_queries("aaaa-aaaa", ["globally_empty", "sparse", "full"])[0]

    parsed = parse_presence_aggregate([{"total": "5", "f0": "0", "f1": 2, "f2": "5"}], plan)

    assert parsed == {
        "total_rows": 5,
        "fields": [
            {"name": "globally_empty", "non_null_count": 0, "null_count": 5},
            {"name": "sparse", "non_null_count": 2, "null_count": 3},
            {"name": "full", "non_null_count": 5, "null_count": 0},
        ],
    }

    empty_plan = build_presence_queries("bbbb-bbbb", ["a", "b"])[0]
    assert parse_presence_aggregate([{"total": 0, "f0": 0, "f1": 0}], empty_plan) == {
        "total_rows": 0,
        "fields": [
            {"name": "a", "non_null_count": 0, "null_count": 0},
            {"name": "b", "non_null_count": 0, "null_count": 0},
        ],
    }


def test_parser_rejects_missing_aliases_and_count_contradictions_without_raw_values():
    plan = build_presence_queries("aaaa-aaaa", ["secret", "sparse"])[0]

    with pytest.raises(PresenceValidationError) as missing:
        parse_presence_aggregate([{"total": 3, "f0": 1}], plan)
    assert _error_code(missing) == "PRESENCE_AGGREGATE_MISSING_ALIASES"

    with pytest.raises(PresenceValidationError) as contradiction:
        parse_presence_aggregate([{"total": 3, "f0": 4, "f1": 1, "raw_value": "PRIVATE"}], plan)
    assert _error_code(contradiction) == "PRESENCE_AGGREGATE_UNEXPECTED_ALIASES"
    assert "PRIVATE" not in str(contradiction.value)

    with pytest.raises(PresenceValidationError) as count_contradiction:
        parse_presence_aggregate([{"total": 3, "f0": 4, "f1": 1}], plan)
    assert _error_code(count_contradiction) == "PRESENCE_COUNT_CONTRADICTION"


class _FakeManagedP07:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.requests: list[Any] = []

    async def fetch(self, request, context):
        self.requests.append((request, context))
        select = request.query[0][1]
        aliases = re.findall(r" as (f\d+)", select)
        payload = [{"total": "7", **{alias: index for index, alias in enumerate(aliases)}}]
        spool = self.root / f"response-{len(self.requests)}.json"
        spool.write_text(json.dumps(payload), encoding="utf-8")
        return SimpleNamespace(
            local_spool_path=spool,
            sha256=SimpleNamespace(hex_digest=hashlib.sha256(spool.read_bytes()).hexdigest()),
            classification="expected_data",
            observation=SimpleNamespace(
                status_code=200,
                retrieved_at=datetime(2026, 9, 7, tzinfo=UTC),
            ),
        )


def test_receipt_api_uses_injected_managed_p07_and_removes_spool(tmp_path):
    managed_p07 = _FakeManagedP07(tmp_path)

    receipt = asyncio.run(
        fetch_presence_receipt(
            managedP07=managed_p07,
            dataset_id="aaaa-aaaa",
            declared_field_keys=["a", "b"],
        )
    )

    assert len(managed_p07.requests) == 1
    request, context = managed_p07.requests[0]
    assert request.method == "GET"
    assert request.query[0][0] == "$select"
    assert request.query[1] == ("$limit", "1")
    assert context.package_id == "P25"
    assert receipt["total_rows"] == 7
    assert receipt["fields"] == [
        {"name": "a", "non_null_count": 0, "null_count": 7},
        {"name": "b", "non_null_count": 1, "null_count": 6},
    ]
    assert receipt["semantic_status"] == "unknown_pending_semantic_review"
    assert receipt["review_required"] is True
    assert receipt["auto_usable"] is False
    assert len(receipt["body_sha256"]) == 64
    assert "receipt_sha256" not in receipt
    assert not list(tmp_path.glob("*.json"))
