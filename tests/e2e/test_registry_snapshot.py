"""Focused tests for the exact-count and source-metadata snapshot contract."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import httpx

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "releases" / "native_stack_r1" / "registry_snapshot.py"


def _module() -> ModuleType:
    sys.path.insert(0, str(MODULE_PATH.parent))
    try:
        spec = importlib.util.spec_from_file_location("registry_snapshot", MODULE_PATH)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


def test_successful_count_requires_scalar_and_successful_response_hash() -> None:
    module = _module()
    receipt = {"ok": True, "response_sha256": "a" * 64}

    assert module._successful_count(0, receipt) is True
    assert module._successful_count(3, receipt) is True
    assert module._successful_count(True, receipt) is False
    assert module._successful_count(3, {**receipt, "ok": False}) is False
    assert module._successful_count(3, {**receipt, "response_sha256": None}) is False


def test_count_before_catalog_data_revision_is_stale() -> None:
    module = _module()
    catalog = {
        "resource": {
            "id": "aaaa-0001",
            "data_updated_at": "2026-08-30T12:00:00Z",
        }
    }

    assert (
        module._count_matches_catalog({"count_observed_at": "2026-08-30T11:59:59Z"}, catalog)
        is False
    )
    assert (
        module._count_matches_catalog({"count_observed_at": "2026-08-30T12:00:00Z"}, catalog)
        is True
    )


def test_live_count_query_retains_only_count_and_receipt() -> None:
    module = _module()

    class Client:
        def get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
            assert url.endswith("/api/odata/v4/aaaa-0001")
            assert params == {"$count": "true", "$top": "1", "$select": "__id"}
            return httpx.Response(
                200,
                request=httpx.Request("GET", url),
                json={"@odata.count": 123, "value": [{"__id": "row-abcd-1234"}]},
            )

    result = module._query_count(Client(), "aaaa-0001", "2026-08-30T00:00:00Z")

    assert result["status"] == "exact"
    assert result["row_count"] == 123
    assert result["raw_response_retained"] is False
    assert result["count_evidence_source"] == "live_odata_inline_count_recovery"
    assert len(result["count_response_sha256"]) == 64
    assert "payload" not in result


def test_soda3_count_query_retains_only_exact_scalar_and_hash() -> None:
    module = _module()

    class Client:
        def get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
            assert url.endswith("/api/v3/views/aaaa-0001/query.json")
            assert params == {"query": "select count(*) as total"}
            return httpx.Response(
                200,
                request=httpx.Request("GET", url),
                json=[{"total": "41843556"}],
            )

    result = module._query_soda3_count(Client(), "aaaa-0001", "2026-08-30T00:00:00Z")

    assert result["status"] == "exact"
    assert result["row_count"] == 41_843_556
    assert result["count_evidence_hash_kind"] == "raw_response_sha256"
    assert result["raw_response_retained"] is False
    assert len(result["count_response_sha256"]) == 64


def test_partitioned_count_splits_timeout_and_requires_stable_revision() -> None:
    module = _module()

    class Client:
        revision_reads = 0

        def get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
            request = httpx.Request("GET", url)
            if url.endswith("/api/views/aaaa-0001"):
                self.revision_reads += 1
                return httpx.Response(200, request=request, json={"rowsUpdatedAt": 123})
            assert url.endswith("/api/v3/views/aaaa-0001/query.json")
            assert params is not None
            query = params["query"]
            if "order by happened_at asc" in query:
                payload = [{"boundary": "2026-01-01T00:00:00.000"}]
            elif "order by happened_at desc" in query:
                payload = [{"boundary": "2026-01-31T00:00:00.000"}]
            elif "happened_at is null" in query:
                payload = [{"total": "1"}]
            elif "2026-01-01T00:00:00.000" in query and "2026-02-01T00:00:00.000" in query:
                raise httpx.ReadTimeout("bounded aggregate timeout", request=request)
            elif "2026-01-01T00:00:00.000" in query:
                payload = [{"total": "2"}]
            else:
                payload = [{"total": "3"}]
            return httpx.Response(200, request=request, json=payload)

    client = Client()
    result = module._query_partitioned_count(
        client,
        "aaaa-0001",
        "2026-01-31T00:00:00Z",
        "happened_at",
        "floating_timestamp",
    )

    assert result["status"] == "exact"
    assert result["row_count"] == 6
    assert result["count_evidence_source"] == "stable_revision_partitioned_soda3_count"
    assert result["count_evidence_hash_kind"] == "canonical_partition_ledger_sha256"
    assert result["partition_receipt_count"] == 4
    assert client.revision_reads == 2
    assert len(result["count_response_sha256"]) == 64


def test_previous_exact_snapshot_is_reused_but_nonexact_rows_are_not(
    tmp_path: Path,
) -> None:
    module = _module()
    path = tmp_path / "socrata-exact-counts.jsonl.gz"
    module._write_jsonl_gz(
        path,
        [
            {
                "contract_version": module.COUNT_CONTRACT_VERSION,
                "dataset_id": "aaaa-0001",
                "status": "exact",
                "row_count": 123,
                "count_observed_at": "2026-08-31T00:00:00Z",
                "count_response_sha256": "a" * 64,
                "count_evidence_source": "prior_test",
                "count_source_artifact_sha256": None,
            },
            {
                "contract_version": module.COUNT_CONTRACT_VERSION,
                "dataset_id": "bbbb-0002",
                "status": "unavailable",
                "row_count": None,
                "count_response_sha256": None,
            },
        ],
    )
    evidence: dict[str, dict[str, object]] = {}

    module._merge_previous_snapshot_counts(evidence, path)

    assert set(evidence) == {"aaaa-0001"}
    assert evidence["aaaa-0001"]["row_count"] == 123


def test_asset_inventory_count_requires_matching_data_revision() -> None:
    module = _module()

    class Client:
        def get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
            assert url.endswith(f"/resource/{module.ASSET_INVENTORY_ID}.json")
            assert params is not None and "aaaa-0001" in params["$where"]
            return httpx.Response(
                200,
                request=httpx.Request("GET", url),
                json=[
                    {
                        "uid": "aaaa-0001",
                        "row_count": "123",
                        "last_data_updated_date": "2026-08-31T06:12:00.000",
                        "type": "dataset",
                        "domain": "www.datos.gov.co",
                    },
                    {
                        "uid": "bbbb-0002",
                        "row_count": "456",
                        "last_data_updated_date": "2026-08-30T00:00:00.000",
                        "type": "dataset",
                        "domain": "www.datos.gov.co",
                    },
                ],
            )

    live = {
        "aaaa-0001": {"resource": {"id": "aaaa-0001", "data_updated_at": "2026-08-31T06:12:00Z"}},
        "bbbb-0002": {"resource": {"id": "bbbb-0002", "data_updated_at": "2026-08-31T00:00:00Z"}},
    }

    result = module._query_asset_inventory_counts(Client(), ["aaaa-0001", "bbbb-0002"], live)

    assert set(result) == {"aaaa-0001"}
    assert result["aaaa-0001"]["row_count"] == 123
    assert result["aaaa-0001"]["count_evidence_source"] == ("public_asset_inventory_revision_match")
