from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from cpdi_source_arcgis import ARCGIS_SOURCE_DESCRIPTOR
from cpdi_source_nada import NADA_SOURCE_DESCRIPTOR
from cpdi_source_socrata import SOCRATA_SOURCE_DESCRIPTOR
from cpdi_source_web import OFFICIAL_SOURCE_DESCRIPTORS

ROOT = Path(__file__).resolve().parents[2]
MATRIX = ROOT / "tests/e2e/fixtures/priority_data_portfolio.json"
MATERIALIZED_REGISTRY = ROOT / "releases/native_stack_r1/data/materialized-socrata-registry.json"
GEIH_FIXTURE = ROOT / "fixtures/sources/nada/geih-2026-study.json"
LIVE_VERIFICATION = ROOT / "releases/native_stack_r1/source-live-verification-2026-09-04.json"

FORBIDDEN_FIXTURE_MARKERS = (
    "BEGIN PRIVATE KEY",
    "Authorization: Bearer",
    "api_key",
    "access_token",
    "password",
)
TYPED_ACCESS_STATUS_MARKERS = ("human", "lookup", "degraded", "fallback")


def _expectations() -> dict[str, object]:
    payload = json.loads(MATRIX.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "1.0"
    return payload


def _portfolio() -> dict[str, object]:
    expectations = _expectations()
    path = ROOT / str(expectations["canonical_portfolio_path"])
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["contract_version"] == "1.0"
    assert payload["catalog_policy"]["source_names_and_metadata_are_untrusted"] is True
    return payload


def _policy_registry() -> dict[str, object]:
    expectations = _expectations()
    path = ROOT / str(expectations["canonical_policy_registry_path"])
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["contract_version"] == "1.0"
    return payload


def _runtime_source_descriptors() -> dict[str, dict[str, object]]:
    descriptors = (
        SOCRATA_SOURCE_DESCRIPTOR,
        NADA_SOURCE_DESCRIPTOR,
        ARCGIS_SOURCE_DESCRIPTOR,
        *OFFICIAL_SOURCE_DESCRIPTORS,
    )
    return {
        str(descriptor.source_system_id): descriptor.model_dump(mode="json")
        for descriptor in descriptors
    }


def _portfolio_urls(entry: dict[str, object]) -> list[str]:
    values: list[str] = []
    for key in ("discovery_url", "archive_url"):
        value = entry.get(key)
        if isinstance(value, str):
            values.append(value)
    for key in ("endpoints", "fallback_pages"):
        value = entry.get(key)
        if isinstance(value, list):
            values.extend(item for item in value if isinstance(item, str))
    value = entry.get("data_url_template")
    if isinstance(value, str):
        values.append(value)
    return values


def test_priority_matrix_matches_canonical_portfolio_ids_sources_and_statuses() -> None:
    expectations = _expectations()
    entries = _portfolio()["source_portfolio"]
    expected_entries = expectations["expected_entries"]

    assert len(entries) == expectations["expected_entry_count"] == len(expected_entries)
    assert {item["portfolio_id"] for item in entries} == set(expected_entries)

    for entry in entries:
        expected = expected_entries[entry["portfolio_id"]]
        assert entry["source_system_id"] == expected["source_system_id"]
        assert entry["status"] == expected["status"]
        assert entry["priority"] in {"P0", "P1"}
        assert entry["access_mode"]
        assert entry.get("materialization") or entry.get("partition_strategy")
        assert entry["exposure"]
        for endpoint in _portfolio_urls(entry):
            assert urlsplit(endpoint).scheme == "https", entry["portfolio_id"]
            assert urlsplit(endpoint).netloc, entry["portfolio_id"]


def test_priority_fixture_is_only_a_canonical_reference_and_contains_no_secrets() -> None:
    fixture = MATRIX.read_bytes().lower()
    for marker in FORBIDDEN_FIXTURE_MARKERS:
        assert marker.lower().encode() not in fixture, marker
    assert b"raw_rows" not in fixture
    assert b"bronze" not in fixture


def test_every_priority_source_has_a_bounded_hybrid_execution_policy() -> None:
    entries = _portfolio()["source_portfolio"]
    strategies = {
        str(entry["portfolio_id"]): str(entry["execution_policy"]["strategy"]) for entry in entries
    }
    assert set(strategies.values()) == {
        "catalog_only",
        "cache_on_demand",
        "scheduled_materialization",
    }
    assert {
        portfolio_id for portfolio_id, strategy in strategies.items() if strategy == "catalog_only"
    } == {
        "rues-public-lookup",
        "procuraduria-disciplinary-certificate",
        "rama-judicial-process-lookup",
    }

    for entry in entries:
        policy = entry["execution_policy"]
        assert isinstance(policy["freshness_ttl_seconds"], int)
        assert isinstance(policy["stale_if_error_seconds"], int)
        assert policy["freshness_ttl_seconds"] >= 0
        assert policy["stale_if_error_seconds"] >= policy["freshness_ttl_seconds"]
        assert policy["scratch_retention_seconds"] == 0
        assert policy["retain_raw_evidence"] is True
        threshold = policy["promotion_review_after_requests"]
        if policy["strategy"] == "cache_on_demand":
            assert isinstance(threshold, int) and 2 <= threshold <= 100
        else:
            assert threshold is None


def test_every_portfolio_entry_has_exact_runtime_descriptor_or_typed_access_state() -> None:
    expectations = _expectations()
    descriptors = _runtime_source_descriptors()
    typed_statuses = set(expectations["typed_access_statuses"])
    missing: list[str] = []

    for entry in _portfolio()["source_portfolio"]:
        portfolio_id = str(entry["portfolio_id"])
        source_system_id = str(entry["source_system_id"])
        status = str(entry["status"])
        descriptor = descriptors.get(source_system_id)
        if descriptor is None:
            missing.append(f"{portfolio_id}: source descriptor {source_system_id} is absent")
            continue

        declared_hosts = {urlsplit(str(url)).netloc for url in descriptor["base_urls"]}
        entry_hosts = {urlsplit(url).netloc for url in _portfolio_urls(entry)}
        if entry_hosts and not entry_hosts.intersection(declared_hosts):
            missing.append(
                f"{portfolio_id}: endpoint hosts {sorted(entry_hosts)} do not match "
                f"descriptor hosts {sorted(declared_hosts)}"
            )
        if status in typed_statuses:
            assert any(marker in status for marker in TYPED_ACCESS_STATUS_MARKERS)
            assert entry["access_mode"]
            assert entry["exposure"]
        elif status not in {"active_existing", "activate"}:
            missing.append(f"{portfolio_id}: untyped status {status}")

    assert not missing, "Portfolio runtime/access coverage is incomplete:\n- " + "\n- ".join(
        missing
    )


def test_socrata_policies_cover_eleven_datasets_with_bounded_counts_and_safe_exposure() -> None:
    expectations = _expectations()
    portfolio = _portfolio()["source_portfolio"]
    registry = _policy_registry()
    policies = registry["datasets"]
    expected_ids = set(expectations["socrata_policy_dataset_ids"])

    assert len(policies) == 11
    assert set(policies) == expected_ids
    assert registry["raw_or_bronze_public_api"] is False
    assert registry["coverage_contract"]["full_coverage_claimed"] is False
    for portfolio_id in ("secop-core", "supersoc-financial-statements"):
        entry = next(item for item in portfolio if item["portfolio_id"] == portfolio_id)
        assert entry["extraction_policy_registry"] == str(
            expectations["canonical_policy_registry_path"]
        )

    for dataset_id, expected_count in expectations["expected_partition_row_counts"].items():
        record = policies[dataset_id]
        policy = record["policy"]
        windows = policy["partition_windows"]
        assert policy["disable_full_export"] is True
        if windows:
            assert policy["partition_column"]
            assert sum(window["row_count"] for window in windows) == expected_count
            assert all(
                isinstance(window["row_count"], int)
                and window["row_count"] > 0
                and window["start"] < window["end"]
                for window in windows
            )
        else:
            observed = record["observed_partition_counts"]
            assert sum(item["row_count"] for item in observed) == expected_count
            assert policy["filters"] == [
                {
                    "column": "a_o_de_corte",
                    "operator": "in",
                    "value": ["2021", "2022", "2023", "2024"],
                }
            ]
            assert record["blocked_observed_fields"] == ["supervisor"]
        assert all(
            not any(marker in column.lower() for marker in ("correo", "telefono", "direccion"))
            for column in policy["columns"]
        )


def test_geih_is_metadata_aggregate_ready_but_human_captcha_blocks_package_bytes() -> None:
    entry = next(
        item
        for item in _portfolio()["source_portfolio"]
        if item["portfolio_id"] == "dane-geih-current"
    )
    assert entry["status"] == "activate_metadata_and_aggregates_human_package_import"
    assert "reCAPTCHA" in entry["source_error"]

    study = json.loads(GEIH_FIXTURE.read_text(encoding="utf-8"))
    packages = study["monthly_packages"]
    assert len(packages) == 6
    assert all(item["automated_retrieval_status"] == "blocked" for item in packages)
    assert all(item["blocking_reason"] == "human_recaptcha_required" for item in packages)
    retrieval_note = study["evidence"]["retrieval_note"].lower()
    assert "no package bytes" in retrieval_note
    assert "observation rows" in retrieval_note


def test_source_error_ledger_is_complete_bounded_and_redacted() -> None:
    ledger = json.loads(LIVE_VERIFICATION.read_text(encoding="utf-8"))
    assert len(ledger["results"]) == 21
    assert "no raw rows" in ledger["method"]
    assert "personal data" in ledger["method"]

    error_entries = [item for item in ledger["results"] if item.get("error_code")]
    assert {item["error_code"] for item in error_entries} == {
        "NADA_PUBLIC_PACKAGE_CAPTCHA_REQUIRED",
        "DIAN_ANONYMOUS_LOGIN_REDIRECT",
        "TERRIDATA_BARE_REST_ROOT_NOT_FOUND",
        "SOURCE_TIMEOUT",
    }
    assert all(item["source"] and item["status"] for item in error_entries)
    assert all(
        item["status"] in {"human_download_required", "blocked_source_side", "degraded"}
        for item in error_entries
    )
    serialized = LIVE_VERIFICATION.read_bytes().lower()
    for marker in FORBIDDEN_FIXTURE_MARKERS:
        assert marker.lower().encode() not in serialized, marker


def test_source_live_ledger_maps_exactly_one_to_one_to_canonical_portfolio() -> None:
    ledger = json.loads(LIVE_VERIFICATION.read_text(encoding="utf-8"))
    portfolio_entries = _portfolio()["source_portfolio"]
    expected = {
        str(entry["portfolio_id"]): str(entry["source_system_id"]) for entry in portfolio_entries
    }
    results = ledger["results"]
    observed = {str(result["portfolio_id"]): str(result["source_system_id"]) for result in results}

    assert len(expected) == 21
    assert len(results) == len(observed) == len(expected)
    assert len({result["portfolio_id"] for result in results}) == len(results)
    assert observed == expected
    assert {
        (str(result["portfolio_id"]), str(result["source_system_id"])) for result in results
    } == set(expected.items())

    assert not any(
        result["source"] in {"DANE NADA catalog", "Supersociedades open-data landing"}
        for result in results
    )

    datos_catalog = next(
        result for result in results if result["portfolio_id"] == "datos-gov-co-catalog"
    )
    assert datos_catalog["url"] == (
        "https://api.us.socrata.com/api/catalog/v1?search_context=www.datos.gov.co"
    )
    assert datos_catalog["http_status"] == 200
    assert datos_catalog["content_type"] == "application/json"
    assert datos_catalog["observed_at"] == "2026-08-28T03:06:23Z"

    population = next(
        result for result in results if result["portfolio_id"] == "dane-population-projections"
    )
    assert population["url"] == (
        "https://www.dane.gov.co/files/censo2018/proyecciones-de-poblacion/"
        "Nacional/PPED-AreaNac-2018-2070.xlsx"
    )
    assert population["http_status"] == 206
    assert population["content_type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert population["range"] == "bytes=0-0"
    assert population["advertised_size_bytes"] == 6_631_115
    assert population["last_modified"] == "2025-08-08T21:59:47Z"
    assert population["observed_at"] == "2026-08-28T03:06:23Z"


def test_activated_public_data_requires_revision_quality_geography_and_evidence_gates() -> None:
    registry = json.loads(MATERIALIZED_REGISTRY.read_text(encoding="utf-8"))
    assert registry["source_validation_status"] == "pass"
    assert registry["selection_policy"]["metadata_trusted_for_eligibility"] is False
    assert registry["selection_policy"]["automatic_gold_promotion"] is False

    for dataset in registry["datasets"]:
        assert dataset["public_api_exposed"] is False
        assert dataset["auto_queryable"] is False
        assert dataset["review_required"] is True
        is_publicly_activated = (
            dataset.get("auto_queryable") is True
            or dataset.get("public_api_exposed") is True
            or dataset.get("promotion_state") not in {"external_bronze_only", "blocked"}
        )
        if is_publicly_activated:
            assert dataset.get("source_revision_id"), dataset["dataset_id"]
            assert dataset.get("quality_gate"), dataset["dataset_id"]
            assert dataset.get("geography_gate"), dataset["dataset_id"]
            assert dataset.get("evidence_gate"), dataset["dataset_id"]
            assert dataset["review_required"] is False, dataset["dataset_id"]
            assert dataset["auto_queryable"] is True, dataset["dataset_id"]
            assert dataset["public_api_exposed"] is True, dataset["dataset_id"]
