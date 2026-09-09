from __future__ import annotations

import asyncio
import gzip
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from releases.native_stack_r1 import source_foundation_geospatial as audit

from cpdi_contracts import (
    RateLimited,
    canonical_json_dumps,
    canonical_json_hash,
)


def _write_input(path: Path, records: list[dict]) -> None:
    with gzip.open(path, "wt", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(canonical_json_dumps(record) + "\n")


def _records() -> list[dict]:
    return [
        {
            "source_system_id": "icde-geonetwork",
            "external_id": "gn-1",
            "canonical_url": "https://metadatos.icde.gov.co/geonetwork/srv/api/records/gn-1",
            "resource_kind": "geonetwork_dataset",
            "title_untrusted": "A title is not a dataset assertion",
            "source_metadata": {
                "literal": {
                    "download": "https://mapas.igac.gov.co/arcgis/rest/services/Official/FeatureServer/0?api_key=SECRET",
                    "map": "https://mapas.igac.gov.co/arcgis/rest/services/Official/MapServer",
                    "unreviewed_download": "https://evil.example.invalid/data.csv?token=SECRET",
                },
                "normalized": {"resource_type": "dataset"},
            },
        },
        {
            "source_system_id": "icde-geoservices",
            "external_id": "geo-1",
            "canonical_url": "https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/City/FeatureServer/0",
            "resource_kind": "geoservice_wfs",
            "title_untrusted": "A service title",
            "source_metadata": {
                "literal": {
                    "url": "https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/City/FeatureServer/0"
                },
                "normalized": {"protocol": "WFS"},
            },
        },
        {
            "source_system_id": "priority-public-source-seeds",
            "external_id": "priority-seed:1",
            "canonical_url": "https://evil.example.invalid/seed",
            "resource_kind": "public_source_seed",
            "title_untrusted": "Seed descriptor only",
            "source_metadata": {
                "normalized": {"trust_status": "source_metadata_untrusted"},
                "raw_rows_retained": False,
                "raw_pii_retained": False,
            },
        },
    ]


def _read_jsonl_gz(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def test_classifies_service_and_layer_identities_without_dataset_merge():
    layer = audit.classify_service_layer_identity(
        "https://mapas.igac.gov.co/arcgis/rest/services/Official/FeatureServer/0"
    )
    service = audit.classify_service_layer_identity(
        "https://mapas.igac.gov.co/arcgis/rest/services/Official/MapServer"
    )

    assert layer["identity_kind"] == "layer"
    assert ":feature_layer:" in layer["resource_identity"]
    assert service["identity_kind"] == "service"
    assert ":arcgis:service:" in service["resource_identity"]
    assert (
        audit.classify_distribution(
            "https://mapas.igac.gov.co/arcgis/rest/services/Official/MapServer"
        )
        == "map_portrayal"
    )
    assert (
        audit.classify_distribution(
            "https://mapas.igac.gov.co/arcgis/rest/services/Official/MapServer/WFSServer"
        )
        == "service_query"
    )
    assert (
        audit.classify_distribution(
            "https://mapas.igac.gov.co/arcgis/rest/services/Official/FeatureServer/0"
        )
        == "service_query"
    )
    assert (
        audit.classify_distribution("https://example.invalid/download/data.zip") == "data_download"
    )
    assert audit.classify_distribution("https://standards.iso.org/iso/19115") == "documentation"


def test_capability_profiles_keep_fields_without_rows_or_values():
    arcgis = audit._summarize_payload(
        json.dumps(
            {
                "capabilities": "Query",
                "objectIdField": "OBJECTID",
                "fields": [
                    {"name": "OBJECTID", "type": "esriFieldTypeOID", "nullable": False},
                    {"name": "secret_label", "type": "esriFieldTypeString", "nullable": True},
                ],
                "advancedQueryCapabilities": {"supportsPagination": True},
                "spatialReference": {"wkid": 4326},
            }
        ).encode(),
        "application/json",
        "https://mapas.igac.gov.co/arcgis/rest/services/Official/FeatureServer/0",
    )
    ogc = audit._summarize_payload(
        b"<WFS_Capabilities><FeatureType><Name>roads</Name></FeatureType>"
        b'<Operation name="GetFeature"/></WFS_Capabilities>',
        "application/xml",
        "https://gis.siatac.co/geoserver/wfs",
    )

    assert arcgis["actual_capabilities_observed"] is True
    assert arcgis["field_metadata_status"] == "observed"
    assert {field["name"] for field in arcgis["fields"]} == {"OBJECTID", "secret_label"}
    assert ogc["actual_capabilities_observed"] is True
    assert ogc["feature_type_names"] == ["roads"]
    assert "ROW_VALUE" not in canonical_json_dumps(arcgis)
    assert arcgis["raw_rows_retained"] is False
    assert ogc["raw_rows_retained"] is False


def test_build_full_fixture_pins_original_catalog_hash_and_separates_seed_scope(tmp_path):
    records = _records()
    input_path = tmp_path / "external-metadata-registry.jsonl.gz"
    output = tmp_path / "geospatial"
    _write_input(input_path, records)

    manifest = audit.build(input_path, output)
    ledger = _read_jsonl_gz(output / audit.RESOURCE_LEDGER_FILENAME)

    assert manifest["counts"]["input_records"] == 3
    assert manifest["counts"]["icde_total_records"] == 2
    assert manifest["counts"]["icde_geonetwork_records"] == 1
    assert manifest["counts"]["icde_geoservice_records"] == 1
    assert manifest["counts"]["priority_public_source_seed_records"] == 1
    assert manifest["counts"]["by_scope"] == {
        "icde": 2,
        "priority_public_source_seed": 1,
        "out_of_scope": 0,
    }
    assert manifest["raw_rows_retained"] is False
    assert manifest["semantic_auto_promoted"] is False
    assert audit.validate_artifacts(output, manifest)["status"] == "pass"
    assert {row["source_identity"] for row in ledger} == {
        "icde-geonetwork:gn-1",
        "icde-geoservices:geo-1",
        "priority-public-source-seeds:priority-seed:1",
    }
    by_identity = {row["source_identity"]: row for row in ledger}
    assert by_identity["icde-geonetwork:gn-1"]["catalog_record_sha256"] == canonical_json_hash(
        records[0]
    )
    assert (
        by_identity["priority-public-source-seeds:priority-seed:1"]["distribution_discovery_status"]
        == "seed_descriptor_retained_unresolved"
    )
    assert by_identity["priority-public-source-seeds:priority-seed:1"]["source_scope"] == (
        "priority_public_source_seed"
    )
    assert by_identity["priority-public-source-seeds:priority-seed:1"]["canonical_url"] is None
    assert all(row["semantic_status"] == "unknown" for row in ledger)
    assert all(row["semantic_auto_promoted"] is False for row in ledger)
    assert all("source_metadata" not in row and "literal" not in row for row in ledger)
    ledger_bytes = (output / audit.RESOURCE_LEDGER_FILENAME).read_bytes()
    assert b"SECRET" not in ledger_bytes
    assert b"evil.example.invalid" not in ledger_bytes

    report = (output / audit.REPORT_FILENAME).read_text(encoding="utf-8")
    assert "ICDE source records (GeoNetwork + geoservices): 2" in report
    assert "Priority public-source seed records (outside ICDE total): 1" in report


def test_bounded_error_outcome_is_resumable_and_secret_free(tmp_path, monkeypatch):
    calls = 0

    class FakeClient:
        async def fetch(self, request, context):
            nonlocal calls
            calls += 1
            raise RateLimited(
                "retry deferred",
                code="HTTP_RETRY_DEFERRED",
                details={
                    "status_code": 429,
                    "attempt": 1,
                    "retry_after_seconds": 120.0,
                },
            )

        async def close(self):
            return None

    monkeypatch.setattr(audit, "ManagedHttpClient", lambda *args, **kwargs: FakeClient())
    output = tmp_path / "validation"
    output.mkdir()
    endpoint = {
        "endpoint_key": "e" * 64,
        "source_identity": "icde-geoservices:geo-1",
        "url": "https://mapas.igac.gov.co/arcgis/rest/services/Official/FeatureServer/0",
        "kind": "service_query",
        "host": "mapas.igac.gov.co",
        "protocol_hint_untrusted": "WFS",
        "selection_status": "selected",
    }
    receipts, errors, checkpoint = asyncio.run(
        audit._run_live_validation(
            [endpoint],
            output=output,
            input_sha256="a" * 64,
            existing_receipts=[],
            existing_errors=[],
            checkpoint={"completed_endpoints": []},
        )
    )

    assert receipts == []
    assert len(errors) == 1
    assert errors[0]["status"] == "blocked"
    assert errors[0]["error_code"] == "HTTP_RETRY_DEFERRED"
    assert errors[0]["error_details"] == {
        "status_code": 429,
        "attempt": 1,
        "retry_after_seconds": 120.0,
    }
    assert errors[0]["endpoint_key"] == "e" * 64
    assert errors[0]["retryable"] is True
    assert errors[0]["raw_rows_retained"] is False
    assert errors[0]["semantic_auto_promoted"] is False
    assert calls == 1
    assert checkpoint["completed_endpoints"] == ["e" * 64]
    assert checkpoint["pending_endpoint_keys"] == []
    assert checkpoint["status"] == "complete"
    safe_error = checkpoint["safe_error_details_by_endpoint"]["e" * 64]
    assert safe_error["error_code"] == "HTTP_RETRY_DEFERRED"
    assert safe_error["error_details"] == errors[0]["error_details"]
    assert safe_error["timed_validation"] is True
    assert safe_error["request_identity_sha256"] == errors[0]["request_identity_sha256"]
    assert safe_error["deferred_until"] > errors[0]["ended_at"]
    assert b"host blocked" not in (output / audit.ERRORS_FILENAME).read_bytes()


def test_timed_receipt_has_observation_timestamp_and_resume_does_not_repeat(tmp_path, monkeypatch):
    calls = 0
    retrieved_at = datetime(2026, 9, 5, 12, 0, tzinfo=UTC)

    class FakeClient:
        async def fetch(self, request, context):
            nonlocal calls
            calls += 1
            body = request_path / "capabilities.json"
            body.write_text(
                json.dumps({"capabilities": "Query", "fields": [{"name": "OBJECTID"}]}),
                encoding="utf-8",
            )
            return SimpleNamespace(
                local_spool_path=body,
                observation=SimpleNamespace(
                    final_url=str(request.url),
                    status_code=200,
                    selected_headers={"content-type": "application/json"},
                    redirect_chain=[],
                    retrieved_at=retrieved_at,
                ),
                sha256=SimpleNamespace(hex_digest="a" * 64),
                size_bytes=64,
                detected_content_type="application/json",
                classification="json",
                warning_codes=[],
            )

        async def close(self):
            return None

    request_path = tmp_path / "spool"
    request_path.mkdir()
    monkeypatch.setattr(audit, "ManagedHttpClient", lambda *args, **kwargs: FakeClient())
    output = tmp_path / "validation"
    output.mkdir()
    endpoint = {
        "endpoint_key": "f" * 64,
        "source_identity": "icde-geoservices:geo-1",
        "url": "https://mapas.igac.gov.co/arcgis/rest/services/Official/FeatureServer/0",
        "kind": "service_query",
        "host": "mapas.igac.gov.co",
        "protocol_hint_untrusted": "WFS",
        "selection_status": "selected",
    }
    receipts, errors, checkpoint = asyncio.run(
        audit._run_live_validation(
            [endpoint],
            output=output,
            input_sha256="b" * 64,
            existing_receipts=[],
            existing_errors=[],
            checkpoint={"completed_endpoints": []},
        )
    )

    assert errors == []
    assert calls == 1
    assert len(receipts) == 1
    receipt = receipts[0]
    assert receipt["status"] == "validated_metadata"
    assert receipt["timed_validation"] is True
    assert receipt["receipt_id"].startswith("source-foundation-geospatial:")
    assert len(receipt["request_identity_sha256"]) == 64
    assert receipt["attempt"] == "unknown"
    assert receipt["http_attempt_count"] == "unknown"
    assert receipt["managed_fetch_call_count"] == 1
    assert audit._is_iso_timestamp(receipt["started_at"])
    assert audit._is_iso_timestamp(receipt["ended_at"])
    assert receipt["retrieved_at"] == retrieved_at.isoformat()
    assert receipt["started_at"] <= receipt["ended_at"]
    assert checkpoint["status"] == "complete"

    resumed_receipts, resumed_errors, _ = asyncio.run(
        audit._run_live_validation(
            [endpoint],
            output=output,
            input_sha256="b" * 64,
            existing_receipts=receipts,
            existing_errors=errors,
            checkpoint=checkpoint,
        )
    )
    assert calls == 1
    assert resumed_receipts == receipts
    assert resumed_errors == errors


def test_untimed_archive_preserves_exact_records_without_invented_timestamps(tmp_path):
    old_receipt = {
        "endpoint_key": "1" * 64,
        "status": "validated_metadata",
        "attempt": 1,
        "url": "https://mapas.igac.gov.co/arcgis/rest/services/Official/MapServer",
    }
    old_error = {
        "endpoint_key": "2" * 64,
        "status": "blocked",
        "error_code": "FETCH_RETRIES_EXHAUSTED",
        "error_details": {},
    }
    counts = audit._archive_untimed_history(tmp_path, [old_receipt], [old_error])

    assert counts == {
        audit.UNTIMED_RECEIPTS_ARCHIVE_FILENAME: 1,
        audit.UNTIMED_ERRORS_ARCHIVE_FILENAME: 1,
    }
    assert _read_jsonl_gz(tmp_path / audit.UNTIMED_RECEIPTS_ARCHIVE_FILENAME) == [old_receipt]
    assert _read_jsonl_gz(tmp_path / audit.UNTIMED_ERRORS_ARCHIVE_FILENAME) == [old_error]
    assert "started_at" not in old_receipt
    assert "retrieved_at" not in old_receipt


def test_refresh_plan_does_not_repeat_a_timed_error():
    url = "https://mapas.igac.gov.co/arcgis/rest/services/Official/FeatureServer/0"
    kind = "service_query"
    endpoint_key = canonical_json_hash({"url": url, "kind": kind})
    endpoint = {
        "endpoint_key": endpoint_key,
        "source_identity": "icde-geoservices:geo-1",
        "url": url,
        "kind": kind,
        "host": "mapas.igac.gov.co",
        "protocol_hint_untrusted": "WFS",
    }
    request_identity = audit._request_identity_hash(
        audit._request_for_endpoint(endpoint, "source-foundation-refresh")
    )
    timed_error = {
        "receipt_id": "source-foundation-geospatial:" + "a" * 64,
        "endpoint_key": endpoint_key,
        "request_identity_sha256": request_identity,
        "started_at": "2026-09-05T12:00:00+00:00",
        "ended_at": "2026-09-05T12:00:01+00:00",
        "timed_validation": True,
        "error_code": "FETCH_RETRIES_EXHAUSTED",
    }
    historical = [{**endpoint, "status": "validated_metadata"}]
    ledger = [{"distributions": [{**endpoint, "live_endpoint_key": endpoint_key}]}]

    assert audit._refresh_endpoint_plan(ledger, historical, [timed_error], 20) == []
