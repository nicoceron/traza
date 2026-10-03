from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

from cpdi_contracts import (
    BatchLineage,
    EvidenceRef,
    HashRef,
    ParsedBatch,
    SourceAsset,
    SourceRevisionSummary,
)
from cpdi_source_socrata import (
    COMPANY_PROFILE_DATASET_ID,
    SOCRATA_COMPANY_PROFILE_NORMALIZER,
    SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT,
    SOCRATA_OBSERVED_FIELD_POLICIES,
    SOCRATA_PROFILE_REGISTRY,
    SOCRATA_SILVER_TABLE_CONTRACTS,
    SocrataNormalizationContext,
    SocrataNormalizationError,
    contract_for_company_profile_input,
    normalize_socrata_company_profile,
    normalize_socrata_silver,
)
from cpdi_source_socrata.models import SocrataExtractionPolicy

FIXTURE = (
    Path(__file__).parents[3] / "fixtures" / "sources" / "socrata" / "extraction-policies.json"
)


def _asset(dataset_id: str = COMPANY_PROFILE_DATASET_ID) -> SourceAsset:
    return SourceAsset(
        asset_id=f"asset-{dataset_id}",
        source_system_id="socrata-www-datos-gov-co",
        external_id=f"www.datos.gov.co:{dataset_id}",
        canonical_url=f"https://www.datos.gov.co/d/{dataset_id}",
        resource_kind="native_dataset",
        title="Untrusted fixture title",
        access_class="PUBLIC",
        materialization_tier=1,
        source_metadata={"id": dataset_id},
    )


def _context(
    dataset_id: str = COMPANY_PROFILE_DATASET_ID, *, evidence: tuple[EvidenceRef, ...] | None = None
) -> SocrataNormalizationContext:
    asset = _asset(dataset_id)
    revision = SourceRevisionSummary(
        revision_id=f"revision-{dataset_id}",
        asset_id=asset.asset_id,
        body_hash=HashRef(hex_digest="1" * 64),
        retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
        source_updated_at=None,
        status="created",
    )
    return SocrataNormalizationContext(
        source_asset=asset,
        source_revision=revision,
        evidence=evidence
        if evidence is not None
        else (
            EvidenceRef(
                evidence_id=f"source-{dataset_id}",
                evidence_type="source_revision",
                object_id=str(asset.asset_id),
                source_revision_id=revision.revision_id,
                label="Recorded source revision",
                access_class="PUBLIC",
            ),
        ),
    )


def _values(**overrides: Any) -> dict[str, Any]:
    values = {
        ":id": "row-profile-1",
        "nit": "0000123",
        "raz_n_social": "Example Sociedad Anonima",
        "regi_n": "Andina",
        "departamento_domicilio": "ANTIOQUIA",
        "ciudad_domicilio": "MEDELLIN",
        "ciiu": "0111",
        "macrosector": "Manufactura",
        "ingresos_operacionales": "1000000.50",
        "ganancia_p_rdida": "125000.25",
        "total_activos": "5000000",
        "total_pasivos": "2000000",
        "total_patrimonio": "3000000",
        "a_o_de_corte": "2024",
    }
    values.update(overrides)
    return values


def _parsed(values: dict[str, Any]) -> ParsedBatch:
    context = _context()
    return ParsedBatch(
        contract=contract_for_company_profile_input(),
        batch=pa.RecordBatch.from_pylist([values]),
        lineage=BatchLineage(
            source_asset_id=context.source_asset.asset_id,
            source_revision_id=context.source_revision.revision_id,
            source_file_key="socrata/6cat-2gcs/page-000001.json",
            source_row_start=0,
            source_row_end=0,
            parser_id="fixture-parser",
            parser_version="1.0.0",
            pipeline_run_id="pipeline-fixture",
        ),
    )


def test_live_policy_fixture_records_supplemental_profile_and_bounded_counts() -> None:
    fixture = json.loads(FIXTURE.read_text())
    policy_record = fixture["policies"]["supersoc_company_profiles"]
    policy = SocrataExtractionPolicy.from_mapping(policy_record["extraction_policy"])

    assert fixture["supplemental_company_profile_dataset_ids"] == ["6cat-2gcs"]
    assert policy_record["observed_row_count"] == 40_000
    assert sum(item["row_count"] for item in policy_record["observed_partition_counts"]) == 40_000
    assert policy.disable_full_export
    assert policy.effective_columns[-4:] == (":id", ":version", ":created_at", ":updated_at")
    assert "supervisor" not in policy.effective_columns
    assert "supervisor" in policy_record["blocked_observed_fields"]


def test_profile_registry_is_exact_and_declared_as_preferred_source() -> None:
    assert set(SOCRATA_PROFILE_REGISTRY) == {"socrata-www-datos-gov-co:www.datos.gov.co:6cat-2gcs"}
    assert SOCRATA_COMPANY_PROFILE_NORMALIZER.policies[
        COMPANY_PROFILE_DATASET_ID
    ].coverage_state == ("bounded_observed_year_partitions")


def test_profile_normalization_preserves_identifiers_year_and_provenance() -> None:
    result = normalize_socrata_company_profile(_parsed(_values()), _context())

    assert result.dataset_id == "6cat-2gcs"
    assert result.table_contract == SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT
    assert result.batch.column("company_id")[0].as_py() == "0000123"
    assert result.batch.column("company_id_source_literal")[0].as_py() == "0000123"
    assert result.batch.column("ciiu")[0].as_py() == "0111"
    assert result.batch.column("financial_year")[0].as_py() == 2024
    assert result.batch.column("financial_year_source_literal")[0].as_py() == "2024"
    assert result.batch.column("operating_revenue")[0].as_py() == 1_000_000.5
    assert result.batch.column("source_revision_id")[0].as_py() == "revision-6cat-2gcs"
    assert result.batch.column("evidence_id")[0].as_py() == result.evidence[-1].evidence_id
    assert result.geography_resolution_state == "unresolved_pending_p14"
    assert result.entity_resolution_state == "source_exact_identifier_unresolved_external"
    assert result.quality_state == "review_required"


def test_generic_silver_normalizer_consumes_raw_6cat_arrow_batch() -> None:
    result = normalize_socrata_silver(_parsed(_values()), _context())

    assert "6cat-2gcs" in SOCRATA_OBSERVED_FIELD_POLICIES
    assert result.table_contract.table_name == "supersociedades_company_profiles"
    assert result.batch.column("company_id")[0].as_py() == "0000123"
    assert result.batch.column("company_name")[0].as_py() == "Example Sociedad Anonima"
    assert result.batch.column("financial_year")[0].as_py() == 2024
    assert result.batch.column("total_assets")[0].as_py() == 5_000_000.0
    assert result.geography_resolution_state == "unresolved_pending_p14"
    assert result.entity_resolution_state == "source_exact_identifier_unresolved_external"
    assert result.quality_state == "review_required"


@pytest.mark.parametrize(
    "normalize",
    [normalize_socrata_company_profile, normalize_socrata_silver],
)
def test_profile_normalizers_accept_observed_dollar_decimal_without_locale_inference(
    normalize: Any,
) -> None:
    result = normalize(_parsed(_values(ingresos_operacionales="$123.45")), _context())

    assert result.batch.column("operating_revenue")[0].as_py() == 123.45
    assert result.batch.column("operating_revenue_source_literal")[0].as_py() == "$123.45"


# 6cat-2gcs returned "899999068"/"2024" until its 2026-09-16 update and
# "899999068.00"/"2025.00" since (checked 2026-10-03). Both are the same numbers.
@pytest.mark.parametrize(
    "normalize",
    [normalize_socrata_company_profile, normalize_socrata_silver],
)
@pytest.mark.parametrize(
    ("nit", "year"),
    [("899999068", "2025"), ("899999068.00", "2025.00"), ("899999068.0", "2025.0")],
)
def test_profile_normalizers_read_old_and_new_number_serialisation(
    normalize: Any, nit: str, year: str
) -> None:
    result = normalize(_parsed(_values(nit=nit, a_o_de_corte=year)), _context())

    assert result.batch.column("company_id")[0].as_py() == "899999068"
    assert result.batch.column("company_id_source_literal")[0].as_py() == nit
    assert result.batch.column("financial_year")[0].as_py() == 2025
    assert result.batch.column("financial_year_source_literal")[0].as_py() == year


@pytest.mark.parametrize(
    "normalize",
    [normalize_socrata_company_profile, normalize_socrata_silver],
)
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("nit", "899999068.50"),
        ("nit", "899999068.01"),
        ("nit", "899999068."),
        ("nit", "8.99999068E8"),
        ("nit", "899.999.068"),
        ("a_o_de_corte", "2025.50"),
        ("a_o_de_corte", "2025.01"),
        ("a_o_de_corte", "2025."),
        ("a_o_de_corte", "2.025E3"),
    ],
)
def test_profile_normalizers_still_reject_a_non_zero_fraction(
    normalize: Any, field: str, value: str
) -> None:
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize(_parsed(_values(**{field: value})), _context())
    assert caught.value.to_error_detail().code == "SCHEMA_TYPE_MISMATCH"


def test_generic_profile_normalizer_preserves_all_null_optional_source_column() -> None:
    result = normalize_socrata_silver(_parsed(_values(ciiu=None)), _context())

    assert result.batch.column("ciiu")[0].as_py() is None
    assert result.batch.column("ciiu_source_literal")[0].as_py() is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("nit", "900ABC"),
        ("ciiu", "01.11"),
        ("departamento_domicilio", "ANTIOQUIA\n"),
        ("total_activos", "1.234,56"),
    ],
)
def test_generic_profile_normalizer_rejects_ambiguous_profile_semantics(
    field: str, value: str
) -> None:
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_silver(_parsed(_values(**{field: value})), _context())
    assert caught.value.to_error_detail().code == "SCHEMA_TYPE_MISMATCH"


def test_generic_profile_normalizer_blocks_supervisor_even_without_personal_name() -> None:
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_silver(_parsed(_values(supervisor="redacted")), _context())
    assert caught.value.to_error_detail().code == "PERSONAL_ROW_RISK"


def test_profile_contract_has_p15_alignment_fields_without_claiming_promotion() -> None:
    contract = next(
        item
        for item in SOCRATA_SILVER_TABLE_CONTRACTS
        if item.table_name == "supersociedades_company_profiles"
    )
    names = {column.name for column in contract.columns}
    p15_alignment_fields = {
        "source_asset_id",
        "source_revision_id",
        "evidence_id",
        "geography_resolution_state",
        "entity_resolution_state",
        "quality_state",
    }
    assert p15_alignment_fields <= names
    assert contract.zone == "silver"
    assert contract.owner_package_id == "P09"
    assert (
        next(
            item for item in contract.columns if item.name == "total_liabilities_source_literal"
        ).logical_type
        == "string"
    )
    assert not {"legal_status", "relationship", "tie", "supervisor"} & names


def test_profile_output_has_no_legal_status_or_tie_fields() -> None:
    names = set(SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT.model_dump()["columns"][0].keys())
    output_names = {column.name for column in SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT.columns}
    assert names == {
        "name",
        "logical_type",
        "nullable",
        "description",
        "source_field",
        "privacy_class",
        "accepted_values",
    }
    assert not output_names.intersection(
        {"supervisor", "legal_status", "relationship", "tie", "related_company"}
    )


def test_supervisor_and_other_role_fields_fail_closed_before_projection() -> None:
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_company_profile(_parsed(_values(supervisor="redacted")), _context())
    assert caught.value.to_error_detail().code == "PERSONAL_ROW_RISK"


def test_missing_name_invalid_year_and_ambiguous_numeric_format_fail_closed() -> None:
    for values, code in [
        (_values(raz_n_social=""), "MISSING_REQUIRED_VALUE"),
        (_values(a_o_de_corte="2024.5"), "SCHEMA_TYPE_MISMATCH"),
        (_values(total_activos="1.234,56"), "SCHEMA_TYPE_MISMATCH"),
    ]:
        with pytest.raises(SocrataNormalizationError) as caught:
            normalize_socrata_company_profile(_parsed(values), _context())
        assert caught.value.to_error_detail().code == code


def test_source_identity_evidence_and_schema_drift_fail_closed() -> None:
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_company_profile(_parsed(_values()), _context(evidence=()))
    assert caught.value.to_error_detail().code == "EVIDENCE_REQUIRED"

    bad_asset_context = _context()
    bad_asset = bad_asset_context.source_asset.model_copy(
        update={"source_metadata": {"id": "other-id"}}
    )
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_company_profile(
            _parsed(_values()), replace(bad_asset_context, source_asset=bad_asset)
        )
    assert caught.value.to_error_detail().code == "DATASET_ID_MISMATCH"

    missing_field = _values()
    missing_field.pop("raz_n_social")
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_company_profile(_parsed(missing_field), _context())
    assert caught.value.to_error_detail().code == "SCHEMA_MISSING_FIELD"

    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_company_profile(_parsed(_values(raz_n_social="")), _context())
    assert caught.value.to_error_detail().code == "MISSING_REQUIRED_VALUE"
