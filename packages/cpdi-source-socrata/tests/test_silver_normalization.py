from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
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
    SOCRATA_OBSERVED_FIELD_POLICIES,
    SOCRATA_SILVER_NORMALIZER,
    SOCRATA_SILVER_REGISTRY,
    SOCRATA_SILVER_TABLE_CONTRACTS,
    SocrataNormalizationContext,
    SocrataNormalizationError,
    normalize_socrata_silver,
)

CANONICAL_PRIORITY_IDS = {
    "p6dx-8zbt",
    "jbjy-vk9h",
    "qmzu-gj57",
    "it5q-hg94",
    "4n4q-k399",
    "6hqw-m3dm",
    "pfdp-zks5",
    "prwj-nzxa",
    "ctcp-462n",
    "y3gh-x5g7",
}


def _asset(dataset_id: str) -> SourceAsset:
    return SourceAsset(
        asset_id=f"asset-{dataset_id}",
        source_system_id="socrata-www-datos-gov-co",
        external_id=f"www.datos.gov.co:{dataset_id}",
        canonical_url=f"https://www.datos.gov.co/d/{dataset_id}",
        resource_kind="native_dataset",
        title="Untrusted fixture title",
        access_class="PUBLIC",
        materialization_tier=1,
        source_metadata={"id": dataset_id, "columns": []},
    )


def _context(
    dataset_id: str,
    *,
    evidence: tuple[EvidenceRef, ...] | None = None,
    source_updated_at: datetime | None = None,
) -> SocrataNormalizationContext:
    asset = _asset(dataset_id)
    revision = SourceRevisionSummary(
        revision_id=f"revision-{dataset_id}",
        asset_id=asset.asset_id,
        body_hash=HashRef(hex_digest="1" * 64),
        retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
        source_updated_at=source_updated_at,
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
        source_updated_at=source_updated_at,
    )


def _parsed(dataset_id: str, values: dict[str, Any]) -> ParsedBatch:
    contract = next(
        item
        for item in SOCRATA_SILVER_TABLE_CONTRACTS
        if f"silver.{item.table_name}" == SOCRATA_OBSERVED_FIELD_POLICIES[dataset_id].table_name
    )
    asset = _asset(dataset_id)
    revision = _context(dataset_id).source_revision
    return ParsedBatch(
        contract=contract,
        batch=pa.RecordBatch.from_pylist([values]),
        lineage=BatchLineage(
            source_asset_id=asset.asset_id,
            source_revision_id=revision.revision_id,
            source_file_key=f"socrata/{dataset_id}/page-000001.json",
            source_row_start=0,
            source_row_end=0,
            parser_id="fixture-parser",
            parser_version="1.0.0",
            pipeline_run_id="pipeline-fixture",
        ),
    )


def _values(dataset_id: str) -> dict[str, Any]:
    policy = SOCRATA_OBSERVED_FIELD_POLICIES[dataset_id]
    values: dict[str, Any] = {":id": "row-1"}
    for semantic, field in policy.fields.items():
        if semantic == "row_id":
            continue
        name = field.aliases[0]
        if semantic in {"event_date", "statement_date"}:
            values[name] = "2026-01-02"
        elif semantic in {"measure", "value"}:
            values[name] = "123.45"
        elif semantic in {"organization_id", "entity_id", "counterparty_id"}:
            values[name] = "ORG-1"
        else:
            values[name] = f"fixture-{semantic}"
    return values


@pytest.mark.parametrize("dataset_id", sorted(CANONICAL_PRIORITY_IDS))
def test_registry_covers_all_ten_exact_ids(dataset_id: str) -> None:
    assert dataset_id in CANONICAL_PRIORITY_IDS
    assert f"socrata-www-datos-gov-co:www.datos.gov.co:{dataset_id}" in SOCRATA_SILVER_REGISTRY


@pytest.mark.parametrize("dataset_id", sorted(CANONICAL_PRIORITY_IDS - {"it5q-hg94"}))
def test_registered_dataset_emits_review_gated_provenance_complete_silver(dataset_id: str) -> None:
    result = normalize_socrata_silver(
        _parsed(dataset_id, _values(dataset_id)), _context(dataset_id)
    )
    assert result.dataset_id == dataset_id
    assert result.batch.num_rows == 1
    assert result.table_contract.zone == "silver"
    assert result.quality_state == "review_required"
    assert result.entity_resolution_state == "unresolved_pending_p15"
    assert result.evidence[-1].evidence_id == result.batch.column("evidence_id")[0].as_py()
    assert result.lineage.source_revision_id == str(
        _context(dataset_id).source_revision.revision_id
    )
    assert {field.name for field in result.table_contract.columns} == set(result.batch.schema.names)


def test_it5q_is_fail_closed_for_missing_geography_and_retains_no_full_coverage_claim() -> None:
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_silver(_parsed("it5q-hg94", _values("it5q-hg94")), _context("it5q-hg94"))
    assert caught.value.to_error_detail().code == "MISSING_GEOGRAPHY_FIELD"
    assert (
        "full coverage is not claimed" in SOCRATA_OBSERVED_FIELD_POLICIES["it5q-hg94"].coverage_note
    )


def test_evidence_id_is_deterministic_for_same_batch_and_context() -> None:
    parsed = _parsed("p6dx-8zbt", _values("p6dx-8zbt"))
    first = normalize_socrata_silver(parsed, _context("p6dx-8zbt"))
    second = normalize_socrata_silver(parsed, _context("p6dx-8zbt"))
    assert first.evidence[-1].evidence_id == second.evidence[-1].evidence_id
    assert first.batch.equals(second.batch)


def test_identifier_and_text_literals_are_not_trimmed_or_reformatted() -> None:
    values = _values("p6dx-8zbt")
    values["nit_entidad"] = "0000123"
    values["entidad"] = "  Literal Organization  "
    result = normalize_socrata_silver(_parsed("p6dx-8zbt", values), _context("p6dx-8zbt"))
    assert result.batch.column("organization_id")[0].as_py() == "0000123"
    assert result.batch.column("organization_name")[0].as_py() == "  Literal Organization  "


def test_arrow_entrypoint_uses_the_same_generic_registry() -> None:
    parsed = _parsed("6hqw-m3dm", _values("6hqw-m3dm"))
    result = SOCRATA_SILVER_NORMALIZER.normalize_arrow(
        parsed.batch,
        _context("6hqw-m3dm"),
        lineage=parsed.lineage,
    )
    assert result.table_contract.table_name == "supersociedades_company_financial_ratios"
    assert result.batch.num_rows == 1


def test_schema_bearing_empty_source_produces_an_exact_empty_target_batch() -> None:
    populated = _parsed("pfdp-zks5", _values("pfdp-zks5"))
    empty = replace(
        populated,
        batch=pa.RecordBatch.from_arrays(
            [pa.array([], type=field.type) for field in populated.batch.schema],
            schema=populated.batch.schema,
        ),
    )

    result = normalize_socrata_silver(empty, _context("pfdp-zks5"))

    assert result.batch.num_rows == 0
    assert result.batch.schema.names == [column.name for column in result.table_contract.columns]


def test_parser_normalized_system_identity_uses_retained_source_name() -> None:
    parsed = _parsed("p6dx-8zbt", _values("p6dx-8zbt"))
    fields = [
        pa.field(
            "id" if field.name == ":id" else field.name,
            field.type,
            field.nullable,
            {b"cpdi:source_name": b":id"} if field.name == ":id" else field.metadata,
        )
        for field in parsed.batch.schema
    ]
    parser_batch = pa.RecordBatch.from_arrays(
        list(parsed.batch.columns),
        schema=pa.schema(fields, metadata=parsed.batch.schema.metadata),
    )

    result = normalize_socrata_silver(replace(parsed, batch=parser_batch), _context("p6dx-8zbt"))

    assert result.batch.column("source_row_id")[0].as_py() == "row-1"


def test_parser_source_metadata_cannot_hide_protected_field() -> None:
    parsed = _parsed("p6dx-8zbt", _values("p6dx-8zbt"))
    hidden = pa.array(["redacted-fixture-value"])
    fields = [
        *parsed.batch.schema,
        pa.field("column", pa.string(), metadata={b"cpdi:source_name": b"correo"}),
    ]
    parser_batch = pa.RecordBatch.from_arrays(
        [*parsed.batch.columns, hidden], schema=pa.schema(fields)
    )

    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_silver(replace(parsed, batch=parser_batch), _context("p6dx-8zbt"))

    assert caught.value.to_error_detail().code == "PERSONAL_ROW_RISK"


def test_unknown_dataset_fails_closed_even_when_title_looks_valuable() -> None:
    with pytest.raises(SocrataNormalizationError, match="not in the bounded") as caught:
        normalize_socrata_silver(_parsed("p6dx-8zbt", _values("p6dx-8zbt")), _context("aaaa-0001"))
    assert caught.value.to_error_detail().code == "DATASET_UNSUPPORTED"


def test_secop_process_uses_exact_base_price_when_award_value_coexists() -> None:
    values = _values("p6dx-8zbt")
    values["valor_total_adjudicacion"] = "999.0"
    result = normalize_socrata_silver(_parsed("p6dx-8zbt", values), _context("p6dx-8zbt"))

    assert result.batch.column("measure_value")[0].as_py() == 123.45
    assert result.batch.column("measure_semantics")[0].as_py() == "source_base_price"


@pytest.mark.parametrize("literal", ["1.234,56", "1,234.56", "COP 123.45", True])
def test_generic_numeric_normalization_does_not_infer_locale_or_currency(
    literal: object,
) -> None:
    values = _values("p6dx-8zbt")
    values["precio_base"] = literal

    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_silver(_parsed("p6dx-8zbt", values), _context("p6dx-8zbt"))

    assert caught.value.to_error_detail().code == "SCHEMA_TYPE_MISMATCH"


def test_personal_contact_field_fails_closed_before_projection() -> None:
    values = _values("qmzu-gj57")
    values["correo"] = "redacted-fixture-value"
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_silver(_parsed("qmzu-gj57", values), _context("qmzu-gj57"))
    assert caught.value.to_error_detail().code == "PERSONAL_ROW_RISK"


def test_no_evidence_fails_closed() -> None:
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_silver(
            _parsed("p6dx-8zbt", _values("p6dx-8zbt")),
            _context("p6dx-8zbt", evidence=()),
        )
    assert caught.value.to_error_detail().code == "EVIDENCE_REQUIRED"


def test_missing_date_fails_closed_without_emitting_a_partial_claim() -> None:
    values = _values("p6dx-8zbt")
    values["fecha_de_publicacion_del"] = None
    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_silver(_parsed("p6dx-8zbt", values), _context("p6dx-8zbt"))
    assert caught.value.to_error_detail().code in {"MISSING_DATE", "SCHEMA_TYPE_MISMATCH"}


@pytest.mark.parametrize("literal", ["2026-01-02garbage", "2026-01-02T00:00:00garbage"])
def test_malformed_date_suffix_is_rejected_without_truncation(literal: str) -> None:
    values = _values("p6dx-8zbt")
    values["fecha_de_publicacion_del"] = literal

    with pytest.raises(SocrataNormalizationError) as caught:
        normalize_socrata_silver(_parsed("p6dx-8zbt", values), _context("p6dx-8zbt"))

    assert caught.value.to_error_detail().code == "SCHEMA_TYPE_MISMATCH"


def test_source_updated_at_is_carried_into_silver_freshness_evidence() -> None:
    source_updated_at = datetime(2026, 8, 29, 12, 0, tzinfo=UTC)

    result = normalize_socrata_silver(
        _parsed("p6dx-8zbt", _values("p6dx-8zbt")),
        _context("p6dx-8zbt", source_updated_at=source_updated_at),
    )

    assert result.evidence[-1].as_of == source_updated_at


def test_silver_contracts_are_explicit_and_have_three_target_tables() -> None:
    assert {item.table_name for item in SOCRATA_SILVER_TABLE_CONTRACTS} == {
        "secop_procurement_demand",
        "supersociedades_company_financial_ratios",
        "supersociedades_company_profiles",
    }
    assert all(
        item.owner_package_id == "P09" and item.zone == "silver"
        for item in SOCRATA_SILVER_TABLE_CONTRACTS
    )
