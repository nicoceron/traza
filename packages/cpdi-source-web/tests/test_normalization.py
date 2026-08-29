from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest

from cpdi_contracts import (
    ContractViolation,
    GeographyCandidate,
    GeographyResolution,
    QualityResult,
)
from cpdi_source_web import (
    OFFICIAL_ENDPOINT_PROFILES,
    SILVER_NORMALIZATION_PROFILES,
    SILVER_NORMALIZER_REGISTRY,
    SILVER_TABLE_CONTRACTS,
    CompositeSilverNormalizerResolver,
    SilverNormalizationContext,
    build_silver_normalizer_for_identity,
    normalize_to_silver,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "sources" / "web"


def fixture(name: str) -> dict[str, object]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FixtureGeographyResolver:
    def __init__(self, version_id: str, *, status: str = "resolved") -> None:
        self.version_id = version_id
        self.status = status

    def resolve(self, request: object, _context: object) -> GeographyResolution:
        code = getattr(request, "code", None)
        value = getattr(request, "value", "")
        if self.status != "resolved":
            return GeographyResolution(
                input_value=value,
                reference_date=None,
                status=self.status,  # type: ignore[arg-type]
                selected=None,
                candidates=[],
                rule_version="fixture-p14-v1",
            )
        candidate = GeographyCandidate(
            geography_version_id=self.version_id,
            scheme="DIVIPOLA",
            code=code,
            name=value,
            score=1.0,
            evidence=[],
        )
        return GeographyResolution(
            input_value=value,
            reference_date=None,
            status="resolved",
            selected=candidate,
            candidates=[candidate],
            rule_version="fixture-p14-v1",
        )


def quality_result(source_revision_id: str) -> QualityResult | None:
    if not source_revision_id:
        return None
    return QualityResult(
        quality_result_id="quality-fixture",
        rule_id="fixture-quality",
        rule_version=1,
        target_id="fixture-target",
        source_revision_ids=[source_revision_id],
        status="pass",
        severity="low",
        affected_rows=0,
        observed=None,
        expected=None,
        sample_evidence=[],
        pipeline_run_id="pipeline-silver-fixture",
    )


def context(source_system_id: str, **overrides: object) -> SilverNormalizationContext:
    values: dict[str, object] = {
        "source_system_id": source_system_id,
        "source_asset_id": f"asset-{source_system_id}",
        "source_revision_id": f"revision-{source_system_id}",
        "evidence_id": f"evidence-{source_system_id}",
        "evidence_type": "source_revision",
        "source_file_key": f"raw/{source_system_id}/body",
        "pipeline_run_id": "pipeline-silver-fixture",
    }
    values.update(overrides)
    versions = {
        "banrep-sdmx": "country-2024-v1",
        "dian-trade-attachments": "iso-country-2024-v1",
    }
    values.setdefault("geography_version_id", versions.get(source_system_id, "divipola-2024-v1"))
    values.setdefault(
        "geography_resolver",
        FixtureGeographyResolver(values["geography_version_id"]),
    )
    values.setdefault("quality_result", quality_result(str(values["source_revision_id"])))
    return SilverNormalizationContext(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("source_system_id", "fixture_name", "value_column"),
    [
        ("dane-sipsa-rest", "silver-sipsa.json", "indicator_value"),
        ("dane-cenu-public-rest", "silver-cenu.json", "business_density"),
        ("dane-departmental-gdp", "silver-departmental-gdp.json", "gdp_value"),
        ("banrep-sdmx", "silver-banrep.json", "indicator_value"),
        ("dian-trade-attachments", "silver-dian.json", "trade_value"),
    ],
)
def test_each_p12_source_emits_typed_provenance_complete_silver_batch(
    source_system_id: str, fixture_name: str, value_column: str
) -> None:
    records = fixture(fixture_name)["records"]
    batches = normalize_to_silver(source_system_id, records, context(source_system_id))  # type: ignore[arg-type]

    assert len(batches) == 1
    batch = batches[0]
    assert batch.contract.table_name == next(
        contract.table_name
        for contract in SILVER_TABLE_CONTRACTS
        if value_column in {column.name for column in contract.columns}
        and source_system_id in contract.source_dependencies
    )
    assert batch.batch.schema.field(value_column).type == pa.float64()
    row = batch.batch.to_pylist()[0]
    assert row["source_system_id"] == source_system_id
    assert row["source_asset_id"] == f"asset-{source_system_id}"
    assert row["source_revision_id"] == f"revision-{source_system_id}"
    assert row["evidence_id"] == f"evidence-{source_system_id}"
    assert row["evidence_type"] == "source_revision"
    assert row["quality_status"] == "pass"
    assert row["geography_resolution_status"] in {"resolved", "unresolved"}
    assert "producto" not in batch.batch.schema.names
    assert "email" not in batch.batch.schema.names


def test_normalizer_is_profile_driven_and_chunks_with_lineage() -> None:
    records = fixture("silver-sipsa.json")["records"]
    batches = normalize_to_silver(
        "dane-sipsa-rest",
        records,
        context("dane-sipsa-rest"),
        batch_rows=1,  # type: ignore[arg-type]
    )

    assert [batch.lineage.source_row_start for batch in batches] == [1, 2]
    assert [batch.lineage.source_row_end for batch in batches] == [1, 2]
    assert all(batch.lineage.parser_version == "p12.silver.v1" for batch in batches)


def test_registry_uses_exact_descriptor_and_source_contract_identity() -> None:
    official = {profile.source_system_id: profile for profile in OFFICIAL_ENDPOINT_PROFILES}
    assert len(SILVER_NORMALIZER_REGISTRY.identities) == len(SILVER_NORMALIZATION_PROFILES)
    for profile in SILVER_NORMALIZATION_PROFILES:
        official_profile = official[profile.source_system_id]
        assert profile.descriptor_identity == official_profile.source_system_id
        assert profile.source_contract_identity == official_profile.table_contract_id
        assert (
            SILVER_NORMALIZER_REGISTRY.get_by_identity(
                official_profile.source_system_id, official_profile.table_contract_id
            )
            is profile
        )
        assert (
            build_silver_normalizer_for_identity(
                official_profile.source_system_id, official_profile.table_contract_id
            ).profile
            is profile
        )


@pytest.mark.parametrize(
    ("source_system_id", "fixture_name", "value_column"),
    [
        ("dane-siep-sdmx", "silver-siep.json", "indicator_value"),
        ("dane-population-projections", "silver-population.json", "population_value"),
        ("dnp-terridata", "silver-terridata.json", "indicator_value"),
        ("world-bank-colombia-indicators", "silver-world-bank.json", "indicator_value"),
    ],
)
def test_remaining_aggregate_profiles_normalize_raw_source_shapes(
    source_system_id: str, fixture_name: str, value_column: str
) -> None:
    records = fixture(fixture_name)["records"]
    batch = normalize_to_silver(source_system_id, records, context(source_system_id))[0]  # type: ignore[arg-type]
    row = batch.batch.to_pylist()[0]
    assert batch.contract.table_name.startswith("silver.")
    assert batch.batch.schema.field(value_column).type == pa.float64()
    assert row["geography_resolution_status"] == "resolved"
    assert row["geography_resolution_method"] == "p14:fixture-p14-v1"
    assert row["quality_status"] == "pass"


def test_siep_preserves_agency_flow_and_version_literals() -> None:
    row = normalize_to_silver(
        "dane-siep-sdmx",
        fixture("silver-siep.json")["records"],
        context("dane-siep-sdmx"),
    )[0].batch.to_pylist()[0]  # type: ignore[arg-type]
    assert row["source_agency_id"] == "DANE"
    assert row["source_flow_id"] == "M_DEUE_EA_TS_SEX"
    assert row["source_dataset_version"] == "1.0"


def test_ofac_emits_candidate_only_fields_without_entity_merge() -> None:
    batches = normalize_to_silver(
        "ofac-sanctions-list-service",
        fixture("silver-ofac.json")["records"],
        context("ofac-sanctions-list-service"),
    )  # type: ignore[arg-type]
    row = batches[0].batch.to_pylist()[0]
    assert batches[0].contract.table_name == "silver.ofac_match_candidates"
    assert row["candidate_id"] == "36"
    assert row["programs"] == ["PROGRAM_LITERAL"]
    assert row["match_status"] == "candidate_only"
    assert row["entity_resolution_status"] == "unresolved"


def test_composite_resolver_uses_exact_identity_and_rejects_unknown() -> None:
    resolver = CompositeSilverNormalizerResolver()
    normalizer = resolver.resolve("dane-siep-sdmx", "cpdi.web.official.dane-siep-sdmx.v1")
    assert normalizer.profile.source_system_id == "dane-siep-sdmx"
    with pytest.raises(ContractViolation) as error:
        resolver.resolve("dane-siep-sdmx", "cpdi.web.official.unknown.v1")
    assert error.value.to_error_detail().code == "SILVER_NORMALIZER_IDENTITY_UNKNOWN"


def test_raw_aggregate_rows_require_injected_p14_resolution() -> None:
    records = fixture("silver-siep.json")["records"]
    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            "dane-siep-sdmx",
            records,
            context("dane-siep-sdmx", geography_resolver=None),  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == "SILVER_GEOGRAPHY_RESOLVER_REQUIRED"


@pytest.mark.parametrize("status", ["ambiguous", "unresolved"])
def test_p14_ambiguous_or_unresolved_results_fail_closed(status: str) -> None:
    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            "dane-siep-sdmx",
            fixture("silver-siep.json")["records"],
            context(
                "dane-siep-sdmx",
                geography_resolver=FixtureGeographyResolver("divipola-2024-v1", status=status),
            ),  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == "SILVER_GEOGRAPHY_RESOLUTION_BLOCKED"


def test_p14_version_mismatch_fails_closed() -> None:
    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            "dane-siep-sdmx",
            fixture("silver-siep.json")["records"],
            context(
                "dane-siep-sdmx",
                geography_resolver=FixtureGeographyResolver("different-version-v1"),
            ),  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == "SILVER_GEOGRAPHY_VERSION_MISMATCH"


def test_pre_quality_emits_review_required_and_never_pass() -> None:
    records = [
        {**record, "quality_status": "pass"}
        for record in fixture("silver-siep.json")["records"]  # type: ignore[union-attr]
    ]
    batch = normalize_to_silver(
        "dane-siep-sdmx",
        records,
        context("dane-siep-sdmx", quality_result=None),  # type: ignore[arg-type]
    )[0]
    row = batch.batch.to_pylist()[0]
    assert row["quality_status"] == "pending_review"
    assert row["record_status"] == "review_required"
    assert row["quality_status"] != "pass"

    warning_batch = normalize_to_silver(
        "dane-siep-sdmx",
        records,
        context(
            "dane-siep-sdmx",
            quality_result={
                "status": "warning",
                "source_revision_ids": ["revision-dane-siep-sdmx"],
            },
        ),  # type: ignore[arg-type]
    )[0]
    assert warning_batch.batch.to_pylist()[0]["quality_status"] == "warning"

    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            "dane-siep-sdmx",
            fixture("silver-siep.json")["records"],
            context(
                "dane-siep-sdmx",
                quality_result=quality_result("different-revision"),
            ),  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == "SILVER_QUALITY_REVISION_MISMATCH"


@pytest.mark.parametrize(
    ("source_system_id", "fixture_name"),
    [
        ("dane-sipsa-rest", "silver-sipsa.json"),
        ("dane-cenu-public-rest", "silver-cenu.json"),
        ("dane-departmental-gdp", "silver-departmental-gdp.json"),
        ("banrep-sdmx", "silver-banrep.json"),
        ("dian-trade-attachments", "silver-dian.json"),
        ("dane-siep-sdmx", "silver-siep.json"),
        ("dane-population-projections", "silver-population.json"),
        ("dnp-terridata", "silver-terridata.json"),
        ("ofac-sanctions-list-service", "silver-ofac.json"),
        ("world-bank-colombia-indicators", "silver-world-bank.json"),
    ],
)
def test_absent_p13_quality_is_pending_for_every_profile(
    source_system_id: str, fixture_name: str
) -> None:
    batches = normalize_to_silver(
        source_system_id,
        fixture(fixture_name)["records"],
        context(source_system_id, quality_result=None),  # type: ignore[arg-type]
    )
    rows = [row for batch in batches for row in batch.batch.to_pylist()]
    assert rows
    assert {row["quality_status"] for row in rows} == {"pending_review"}
    assert {row["record_status"] for row in rows} == {"review_required"}


@pytest.mark.parametrize("status", ["fail", "error", "skipped"])
def test_blocking_or_skipped_p13_quality_result_blocks(status: str) -> None:
    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            "dane-siep-sdmx",
            fixture("silver-siep.json")["records"],
            context(
                "dane-siep-sdmx",
                quality_result={
                    "status": status,
                    "source_revision_ids": ["revision-dane-siep-sdmx"],
                },
            ),  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == "SILVER_QUALITY_RESULT_BLOCKED"


def test_lookup_only_and_degraded_profiles_have_no_bulk_silver_normalizer() -> None:
    profile_ids = {profile.source_system_id for profile in SILVER_NORMALIZATION_PROFILES}
    assert {
        "rues-public-lookup",
        "procuraduria-certificate-lookup",
        "rama-judicial-process-lookup",
        "contraloria-fiscal-bulletins",
    }.isdisjoint(profile_ids)

    contraloria = fixture("contraloria-fiscal-bulletins.json")
    endpoint = contraloria["endpoints"][0]  # type: ignore[index]
    assert endpoint["requestable"] is False  # type: ignore[index]
    assert endpoint["status"] == "degraded_source_error_preserved"  # type: ignore[index]


@pytest.mark.parametrize(
    ("case_name", "error_code"),
    [
        ("drift", "SILVER_AMBIGUOUS_COLUMN"),
        ("pii", "SILVER_PII_COLUMN_REJECTED"),
        ("ambiguous_geography", "SILVER_AMBIGUOUS_COLUMN"),
        ("ambiguous_unit", "SILVER_AMBIGUOUS_COLUMN"),
    ],
)
def test_adversarial_schema_drift_and_pii_fail_closed(case_name: str, error_code: str) -> None:
    records = fixture("silver-adversarial.json")[case_name]
    source_system_id = "banrep-sdmx" if case_name == "ambiguous_unit" else "dane-sipsa-rest"
    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            source_system_id,
            records,
            context(source_system_id),  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == error_code


def test_missing_evidence_and_ambiguous_geography_state_fail_closed() -> None:
    records = fixture("silver-cenu.json")["records"]
    bad_records = [{**records[0], "geography_resolution_status": "ambiguous"}]  # type: ignore[index]
    with pytest.raises(ContractViolation, match="Ambiguous geography"):
        normalize_to_silver("dane-cenu-public-rest", bad_records, context("dane-cenu-public-rest"))  # type: ignore[arg-type]

    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            "dane-cenu-public-rest",
            records,
            context("dane-cenu-public-rest", source_revision_id=""),  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == "SILVER_FIELD_INVALID"


@pytest.mark.parametrize(
    ("case_name", "error_code"),
    [
        ("unsupported", "SILVER_UNSUPPORTED_SCHEMA"),
        ("missing_period", "SILVER_PERIOD_MISSING"),
        ("unsupported_unit", "SILVER_UNIT_UNSUPPORTED"),
    ],
)
def test_unsupported_schema_period_and_unit_fail_closed(case_name: str, error_code: str) -> None:
    records = fixture("silver-adversarial.json")[case_name]
    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            "dane-sipsa-rest",
            records,
            context("dane-sipsa-rest"),  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == error_code


def test_lookup_only_input_never_emits_silver() -> None:
    with pytest.raises(ContractViolation) as error:
        context("rues-public-lookup", access_mode="lookup_receipt_only")
    assert error.value.to_error_detail().code == "SILVER_LOOKUP_ONLY_INPUT"


def test_dian_login_or_403_requires_validated_declared_fallback() -> None:
    denied = {"status_code": 403, "access_status": "redirects_to_login_for_anonymous_client"}
    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            "dian-trade-attachments",
            denied,
            context("dian-trade-attachments", response_status=403),  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == "SILVER_FALLBACK_REQUIRED"

    fallback = fixture("silver-dian.json")["records"]
    batches = normalize_to_silver(
        "dian-trade-attachments",
        denied,
        context(
            "dian-trade-attachments",
            response_status=403,
            fallback_source_system_id="socrata-www-datos-gov-co",
            fallback_validated=True,
            fallback_source_asset_id="asset-socrata-dian",
            fallback_source_revision_id="revision-socrata-dian",
            fallback_evidence_id="evidence-socrata-dian",
            fallback_evidence_type="source_revision",
            fallback_source_file_key="raw/socrata-www-datos-gov-co/dian-trade",
            fallback_pipeline_run_id="pipeline-silver-fallback",
            fallback_quality_result=quality_result("revision-socrata-dian"),
        ),  # type: ignore[arg-type]
        fallback_records=fallback,  # type: ignore[arg-type]
    )
    row = batches[0].batch.to_pylist()[0]
    assert row["source_system_id"] == "socrata-www-datos-gov-co"
    assert row["source_asset_id"] == "asset-socrata-dian"
    assert row["source_revision_id"] == "revision-socrata-dian"
    assert row["evidence_id"] == "evidence-socrata-dian"
    assert batches[0].lineage.source_asset_id == "asset-socrata-dian"
    assert batches[0].lineage.source_revision_id == "revision-socrata-dian"
    assert batches[0].lineage.source_file_key == "raw/socrata-www-datos-gov-co/dian-trade"


def test_dian_fallback_without_own_lineage_fails_closed() -> None:
    denied = {"status_code": 403, "access_status": "forbidden"}
    with pytest.raises(ContractViolation) as error:
        normalize_to_silver(
            "dian-trade-attachments",
            denied,
            context(
                "dian-trade-attachments",
                response_status=403,
                fallback_source_system_id="socrata-www-datos-gov-co",
                fallback_validated=True,
            ),
            fallback_records=fixture("silver-dian.json")["records"],  # type: ignore[arg-type]
        )
    assert error.value.to_error_detail().code == "SILVER_FALLBACK_PROVENANCE_REQUIRED"
