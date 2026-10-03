"""Fail-closed Socrata source-to-silver normalization.

This module is deliberately pure: it receives an already parsed Arrow batch and
catalog/revision/evidence context, validates the observed source schema, and
returns a provenance-complete silver batch.  Network access and orchestration
remain outside P09.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import pyarrow as pa

from cpdi_contracts import (
    BatchLineage,
    ColumnContract,
    ContractViolation,
    EvidenceRef,
    ParsedBatch,
    SourceAsset,
    SourceRevisionSummary,
    TableContract,
    canonical_json_hash,
)
from cpdi_source_socrata.contracts import SOCRATA_SOURCE_SYSTEM_ID, SOCRATA_TABLE_CONTRACTS
from cpdi_source_socrata.discovery import split_external_identity
from cpdi_source_socrata.number_literals import integer_literal

SilverTableName = Literal[
    "silver.secop_procurement_demand",
    "silver.supersociedades_company_financial_ratios",
    "silver.supersociedades_company_profiles",
]


class SocrataNormalizationError(ContractViolation):
    """Typed, safe, fail-closed normalization failure."""


@dataclass(frozen=True, slots=True)
class SocrataObservedFieldPolicy:
    """Observed source aliases and accepted source type names for one field."""

    aliases: tuple[str, ...]
    observed_types: tuple[str, ...]
    logical_type: str


@dataclass(frozen=True, slots=True)
class SocrataSilverPolicy:
    """Declarative mapping for one source asset; no executable source branching."""

    dataset_id: str
    table_name: SilverTableName
    fields: Mapping[str, SocrataObservedFieldPolicy]
    required_fields: tuple[str, ...]
    geography_fields: tuple[str, ...]
    geography_state: Literal["required", "not_applicable"]
    measure_field: str | None
    measure_semantics: str
    measure_unit: str
    coverage_state: str
    coverage_note: str


@dataclass(frozen=True, slots=True)
class SocrataNormalizationContext:
    """Context that must accompany every source-to-silver conversion."""

    source_asset: SourceAsset
    source_revision: SourceRevisionSummary
    evidence: tuple[EvidenceRef, ...]
    source_updated_at: datetime | None = None

    def __post_init__(self) -> None:
        revision_updated_at = self.source_revision.source_updated_at
        if self.source_updated_at is not None and (
            not isinstance(self.source_updated_at, datetime)
            or self.source_updated_at.tzinfo is None
        ):
            raise SocrataNormalizationError(
                "Source freshness timestamp must be timezone-aware.",
                code="SOURCE_UPDATED_AT_INVALID",
            )
        if revision_updated_at is not None and (
            not isinstance(revision_updated_at, datetime) or revision_updated_at.tzinfo is None
        ):
            raise SocrataNormalizationError(
                "Source revision freshness timestamp must be timezone-aware.",
                code="SOURCE_UPDATED_AT_INVALID",
            )
        if (
            self.source_updated_at is not None
            and revision_updated_at is not None
            and self.source_updated_at != revision_updated_at
        ):
            raise SocrataNormalizationError(
                "Source freshness timestamps disagree.",
                code="SOURCE_UPDATED_AT_MISMATCH",
            )
        if self.source_updated_at is None and revision_updated_at is not None:
            object.__setattr__(self, "source_updated_at", revision_updated_at)


@dataclass(frozen=True, slots=True)
class NormalizedSilverBatch:
    """Typed silver output plus the states required by downstream gates."""

    table_contract: TableContract
    batch: pa.RecordBatch
    lineage: BatchLineage
    evidence: tuple[EvidenceRef, ...]
    dataset_id: str
    quality_state: str
    geography_resolution_state: str
    entity_resolution_state: str
    coverage_state: str
    warnings: tuple[str, ...]


def _column(
    name: str,
    logical_type: str,
    description: str,
    *,
    nullable: bool = False,
    privacy_class: str = "PUBLIC",
) -> ColumnContract:
    return ColumnContract(
        name=name,
        logical_type=logical_type,
        nullable=nullable,
        description=description,
        privacy_class=privacy_class,
    )


_PROVENANCE_COLUMNS = [
    _column("source_asset_id", "string", "P01 source asset identifier."),
    _column("source_revision_id", "string", "Pinned P01 source revision."),
    _column("evidence_id", "string", "Deterministic evidence reference identifier."),
    _column("geography_resolution_state", "string", "P14 resolution state."),
    _column("entity_resolution_state", "string", "P15 resolution state."),
    _column("quality_state", "string", "P13 quality gate state."),
    _column("coverage_state", "string", "Bounded source coverage state."),
]

SOCRATA_SILVER_TABLE_CONTRACTS = (
    TableContract(
        contract_id="cpdi.silver.secop_procurement_demand.v1",
        contract_version="1.0",
        zone="silver",
        table_name="secop_procurement_demand",
        owner_package_id="P09",
        columns=[
            _column("source_dataset_id", "string", "Exact Socrata 4x4 source identifier."),
            _column("source_row_id", "string", "Stable Socrata row identity."),
            _column("organization_id", "string", "Organization identifier, if published."),
            _column(
                "organization_name", "string", "Organization name, if published.", nullable=True
            ),
            _column(
                "counterparty_id", "string", "Counterparty organization identifier.", nullable=True
            ),
            _column(
                "counterparty_name", "string", "Counterparty organization name.", nullable=True
            ),
            _column(
                "geography_code", "string", "Unresolved source geography code/name.", nullable=True
            ),
            _column(
                "geography_name", "string", "Unresolved source geography label.", nullable=True
            ),
            _column("event_date", "date", "Source event or publication date."),
            _column(
                "measure_value", "float", "Source or explicitly derived measure.", nullable=True
            ),
            _column("measure_unit", "string", "Measure unit or derivation unit."),
            _column("measure_semantics", "string", "Meaning of the measure."),
            _column("status", "string", "Source status, if published.", nullable=True),
            *_PROVENANCE_COLUMNS,
        ],
        key_columns=["source_dataset_id", "source_row_id"],
        partition_columns=["source_dataset_id", "event_date"],
        write_mode="replace_partition",
        source_dependencies=["cpdi.socrata.row-envelope.v1"],
        quality_rule_ids=[
            "P09.source_schema_observed",
            "P09.personal_row_rejected",
            "P13.provenance_completeness",
            "P14.geography_resolution",
            "P15.entity_resolution",
        ],
    ),
    TableContract(
        contract_id="cpdi.silver.supersociedades_company_financial_ratios.v1",
        contract_version="1.0",
        zone="silver",
        table_name="supersociedades_company_financial_ratios",
        owner_package_id="P09",
        columns=[
            _column("source_dataset_id", "string", "Exact Socrata 4x4 source identifier."),
            _column("source_row_id", "string", "Stable Socrata row identity."),
            _column("entity_id", "string", "Company identifier from the source."),
            _column("statement_date", "date", "Financial statement cut-off date."),
            _column("period", "string", "Source reporting period."),
            _column("concept", "string", "Source financial concept."),
            _column("taxonomy", "string", "Source taxonomy label.", nullable=True),
            _column("entry_point", "string", "Source entry point label.", nullable=True),
            _column("value", "float", "Normalized numeric source value."),
            _column("value_unit", "string", "Unit is not inferred when source omits one."),
            *_PROVENANCE_COLUMNS,
        ],
        key_columns=["source_dataset_id", "source_row_id"],
        partition_columns=["source_dataset_id", "statement_date"],
        write_mode="replace_partition",
        source_dependencies=["cpdi.socrata.row-envelope.v1"],
        quality_rule_ids=[
            "P09.source_schema_observed",
            "P13.provenance_completeness",
            "P14.geography_not_applicable",
            "P15.entity_resolution",
        ],
    ),
    TableContract(
        contract_id="cpdi.silver.supersociedades_company_profiles.v1",
        contract_version="1.0",
        zone="silver",
        table_name="supersociedades_company_profiles",
        owner_package_id="P09",
        columns=[
            _column("source_dataset_id", "string", "Exact Socrata 4x4 source identifier."),
            _column("source_row_id", "string", "Stable Socrata row identity."),
            _column(
                "company_id", "string", "Source-published NIT; a zero decimal fraction is dropped."
            ),
            _column("company_id_source_literal", "string", "Unreformatted NIT source literal."),
            _column("company_name", "string", "Source-published company name."),
            _column("region", "string", "Source-published region label.", nullable=True),
            _column(
                "department", "string", "Source-published domicile department label.", nullable=True
            ),
            _column("city", "string", "Source-published domicile city label.", nullable=True),
            _column("ciiu", "string", "Source-published CIIU literal.", nullable=True),
            _column(
                "ciiu_source_literal", "string", "Unreformatted CIIU source literal.", nullable=True
            ),
            _column("macrosector", "string", "Source-published macrosector label.", nullable=True),
            _column("financial_year", "integer", "Parsed reporting year from a_o_de_corte."),
            _column(
                "financial_year_source_literal", "string", "Unreformatted source year literal."
            ),
            _column("operating_revenue", "float", "Source operating revenue.", nullable=True),
            _column(
                "operating_revenue_source_literal",
                "string",
                "Unreformatted operating revenue literal.",
                nullable=True,
            ),
            _column("profit_loss", "float", "Source profit/loss.", nullable=True),
            _column(
                "profit_loss_source_literal",
                "string",
                "Unreformatted profit/loss literal.",
                nullable=True,
            ),
            _column("total_assets", "float", "Source total assets.", nullable=True),
            _column(
                "total_assets_source_literal",
                "string",
                "Unreformatted total-assets literal.",
                nullable=True,
            ),
            _column("total_liabilities", "float", "Source total liabilities.", nullable=True),
            _column(
                "total_liabilities_source_literal",
                "string",
                "Unreformatted total-liabilities literal.",
                nullable=True,
            ),
            _column("total_equity", "float", "Source total equity.", nullable=True),
            _column(
                "total_equity_source_literal",
                "string",
                "Unreformatted total-equity literal.",
                nullable=True,
            ),
            *_PROVENANCE_COLUMNS,
        ],
        key_columns=["source_dataset_id", "source_row_id"],
        partition_columns=["source_dataset_id", "financial_year"],
        write_mode="replace_partition",
        source_dependencies=["cpdi.socrata.row-envelope.v1"],
        quality_rule_ids=[
            "P09.source_schema_observed",
            "P09.public_company_profile_only",
            "P13.provenance_completeness",
            "P14.geography_resolution",
            "P15.entity_resolution",
        ],
    ),
)

SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT = next(
    contract
    for contract in SOCRATA_SILVER_TABLE_CONTRACTS
    if contract.table_name == "supersociedades_company_profiles"
)


def _field(*aliases: str, types: tuple[str, ...], logical_type: str) -> SocrataObservedFieldPolicy:
    return SocrataObservedFieldPolicy(aliases, types, logical_type)


_ROW_ID = _field(":id", types=("string", "large_string"), logical_type="string")
_DATE = ("calendar_date", "date", "timestamp", "string", "large_string")
_TEXT = ("text", "string", "large_string")
_NUMBER = ("number", "float", "double", "integer", "int64", "string", "large_string")
_ISO_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_ISO_DATETIME = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ]"
    r"[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?"
    r"(?:Z|[+-][0-9]{2}:[0-9]{2})?$"
)


def _secop_policy(
    dataset_id: str,
    fields: Mapping[str, SocrataObservedFieldPolicy],
    required_fields: tuple[str, ...],
    geography_fields: tuple[str, ...],
    *,
    measure_field: str | None,
    measure_semantics: str,
    measure_unit: str,
    coverage_note: str = "Bounded recent activation windows; full history is not claimed.",
) -> SocrataSilverPolicy:
    return SocrataSilverPolicy(
        dataset_id,
        "silver.secop_procurement_demand",
        {"row_id": _ROW_ID, **fields},
        ("row_id", *required_fields),
        geography_fields,
        "required",
        measure_field,
        measure_semantics,
        measure_unit,
        "bounded_recent_activation",
        coverage_note,
    )


SOCRATA_OBSERVED_FIELD_POLICIES: dict[str, SocrataSilverPolicy] = {
    "p6dx-8zbt": _secop_policy(
        "p6dx-8zbt",
        {
            "organization_id": _field("nit_entidad", types=_TEXT, logical_type="string"),
            "organization_name": _field("entidad", types=_TEXT, logical_type="string"),
            "counterparty_id": _field(
                "nit_del_proveedor_adjudicado", types=_TEXT, logical_type="string"
            ),
            "counterparty_name": _field("nombre_del_proveedor", types=_TEXT, logical_type="string"),
            "geography_code": _field("departamento_entidad", types=_TEXT, logical_type="string"),
            "geography_name": _field("ciudad_entidad", types=_TEXT, logical_type="string"),
            "event_date": _field("fecha_de_publicacion_del", types=_DATE, logical_type="date"),
            # This process-demand projection intentionally uses the published
            # base price.  Award value is a different outcome semantic and may
            # coexist in the governed source projection without becoming an
            # alias for demand.
            "measure": _field("precio_base", types=_NUMBER, logical_type="float"),
            "status": _field("estado_del_procedimiento", types=_TEXT, logical_type="string"),
        },
        ("organization_id", "organization_name", "geography_code", "geography_name", "event_date"),
        ("geography_code", "geography_name"),
        measure_field="measure",
        measure_semantics="source_base_price",
        measure_unit="source_currency_unspecified",
    ),
    "jbjy-vk9h": _secop_policy(
        "jbjy-vk9h",
        {
            "organization_id": _field("nit_entidad", types=_NUMBER, logical_type="string"),
            "organization_name": _field("nombre_entidad", types=_TEXT, logical_type="string"),
            "counterparty_id": _field("codigo_proveedor", types=_TEXT, logical_type="string"),
            "counterparty_name": _field("proveedor_adjudicado", types=_TEXT, logical_type="string"),
            "geography_code": _field("departamento", types=_TEXT, logical_type="string"),
            "geography_name": _field("ciudad", types=_TEXT, logical_type="string"),
            "event_date": _field("fecha_de_firma", types=_DATE, logical_type="date"),
            "measure": _field("valor_del_contrato", types=_NUMBER, logical_type="float"),
            "status": _field("estado_contrato", types=_TEXT, logical_type="string"),
        },
        ("organization_id", "organization_name", "geography_code", "geography_name", "event_date"),
        ("geography_code", "geography_name"),
        measure_field="measure",
        measure_semantics="source_monetary_value",
        measure_unit="source_currency_unspecified",
    ),
    "qmzu-gj57": _secop_policy(
        "qmzu-gj57",
        {
            "organization_id": _field("nit", types=_TEXT, logical_type="string"),
            "organization_name": _field("nombre", types=_TEXT, logical_type="string"),
            # ``codigo`` is the supplier identifier used by the SECOP contract
            # dataset.  It is an alternate identifier for this registry row,
            # not proof of a procurement relationship by itself.
            "counterparty_id": _field("codigo", types=_TEXT, logical_type="string"),
            "counterparty_name": _field("nombre", types=_TEXT, logical_type="string"),
            "geography_code": _field("departamento", types=_TEXT, logical_type="string"),
            "geography_name": _field("municipio", types=_TEXT, logical_type="string"),
            "event_date": _field("fecha_creacion", types=_DATE, logical_type="date"),
            "status": _field("esta_activa", types=_TEXT, logical_type="string"),
        },
        (
            "organization_id",
            "organization_name",
            "counterparty_id",
            "geography_code",
            "geography_name",
            "event_date",
        ),
        ("geography_code", "geography_name"),
        measure_field=None,
        measure_semantics="source_row_presence",
        measure_unit="record",
    ),
    "it5q-hg94": _secop_policy(
        "it5q-hg94",
        {
            "organization_id": _field(
                "codigo_entidad_creadora", types=_NUMBER, logical_type="string"
            ),
            "organization_name": _field(
                "nombre_entidad_creadora", types=_TEXT, logical_type="string"
            ),
            "counterparty_id": _field(
                "as_codigo_proveedor_objeto", types=_NUMBER, logical_type="string"
            ),
            "counterparty_name": _field(
                "nombre_proveedor_objeto_de", types=_TEXT, logical_type="string"
            ),
            "event_date": _field("fecha_evento", types=_DATE, logical_type="date"),
            "measure": _field("valor", types=_NUMBER, logical_type="float"),
            "status": _field("estado", types=_TEXT, logical_type="string"),
        },
        ("organization_id", "organization_name", "event_date"),
        (),
        measure_field="measure",
        measure_semantics="source_monetary_value",
        measure_unit="source_currency_unspecified",
        coverage_note=(
            "53 observed null fecha_evento rows are excluded from automatic date windows; "
            "full coverage is not claimed pending review."
        ),
    ),
    "4n4q-k399": _secop_policy(
        "4n4q-k399",
        {
            "organization_id": _field("nit_entidad", types=_TEXT, logical_type="string"),
            "organization_name": _field("nombre_entidad", types=_TEXT, logical_type="string"),
            "counterparty_name": _field("nombre_contratista", types=_TEXT, logical_type="string"),
            "geography_name": _field("municipio", types=_TEXT, logical_type="string"),
            "event_date": _field("fecha_de_publicacion", types=_DATE, logical_type="date"),
            "measure": _field("valor_sancion", types=_NUMBER, logical_type="float"),
        },
        ("organization_id", "organization_name", "geography_name", "event_date"),
        ("geography_name",),
        measure_field="measure",
        measure_semantics="source_monetary_value",
        measure_unit="source_currency_unspecified",
    ),
}


def _supersoc_policy(dataset_id: str) -> SocrataSilverPolicy:
    return SocrataSilverPolicy(
        dataset_id,
        "silver.supersociedades_company_financial_ratios",
        {
            "row_id": _ROW_ID,
            "entity_id": _field("nit", types=_NUMBER, logical_type="string"),
            "statement_date": _field("fecha_corte", types=_DATE, logical_type="date"),
            "period": _field("periodo", types=_TEXT, logical_type="string"),
            "concept": _field("concepto", types=_TEXT, logical_type="string"),
            "taxonomy": _field("taxonomia", types=_TEXT, logical_type="string"),
            "entry_point": _field("punto_entrada", types=_TEXT, logical_type="string"),
            "value": _field("valor", types=_TEXT + _NUMBER, logical_type="float"),
        },
        ("row_id", "entity_id", "statement_date", "period", "concept", "value"),
        (),
        "not_applicable",
        "value",
        "source_financial_value",
        "source_unit_unspecified",
        "bounded_recent_activation",
        "Bounded recent activation windows; full history is not claimed.",
    )


def _company_profile_policy() -> SocrataSilverPolicy:
    return SocrataSilverPolicy(
        "6cat-2gcs",
        "silver.supersociedades_company_profiles",
        {
            "row_id": _ROW_ID,
            "company_id": _field("nit", types=_NUMBER, logical_type="string"),
            "company_name": _field("raz_n_social", types=_TEXT, logical_type="string"),
            "region": _field("regi_n", types=_TEXT, logical_type="string"),
            "department": _field("departamento_domicilio", types=_TEXT, logical_type="string"),
            "city": _field("ciudad_domicilio", types=_TEXT, logical_type="string"),
            "ciiu": _field("ciiu", types=_NUMBER, logical_type="string"),
            "macrosector": _field("macrosector", types=_TEXT, logical_type="string"),
            "financial_year": _field("a_o_de_corte", types=_NUMBER, logical_type="integer"),
            "operating_revenue": _field(
                "ingresos_operacionales", types=_TEXT + _NUMBER, logical_type="float"
            ),
            "profit_loss": _field("ganancia_p_rdida", types=_TEXT + _NUMBER, logical_type="float"),
            "total_assets": _field("total_activos", types=_TEXT + _NUMBER, logical_type="float"),
            "total_liabilities": _field(
                "total_pasivos", types=_TEXT + _NUMBER, logical_type="float"
            ),
            "total_equity": _field("total_patrimonio", types=_TEXT + _NUMBER, logical_type="float"),
        },
        (
            "row_id",
            "company_id",
            "company_name",
            "region",
            "department",
            "city",
            "ciiu",
            "macrosector",
            "financial_year",
            "operating_revenue",
            "profit_loss",
            "total_assets",
            "total_liabilities",
            "total_equity",
        ),
        ("department", "city"),
        "required",
        None,
        "company_profile_source_values",
        "source_unit_unspecified",
        "bounded_observed_year_partitions",
        (
            "40,000 observed rows are partitioned by source year 2021-2024; "
            "full historical coverage is not claimed."
        ),
    )


for _dataset_id in ("6hqw-m3dm", "pfdp-zks5", "prwj-nzxa", "ctcp-462n", "y3gh-x5g7"):
    SOCRATA_OBSERVED_FIELD_POLICIES[_dataset_id] = _supersoc_policy(_dataset_id)

SOCRATA_COMPANY_PROFILE_POLICY = _company_profile_policy()
SOCRATA_OBSERVED_FIELD_POLICIES["6cat-2gcs"] = SOCRATA_COMPANY_PROFILE_POLICY

SOCRATA_SILVER_REGISTRY: dict[str, SocrataSilverPolicy] = {
    f"{SOCRATA_SOURCE_SYSTEM_ID}:www.datos.gov.co:{dataset_id}": policy
    for dataset_id, policy in SOCRATA_OBSERVED_FIELD_POLICIES.items()
}


def _error(message: str, code: str, *, field: str | None = None) -> SocrataNormalizationError:
    return SocrataNormalizationError(message, code=code, field=field)


def _protected_field(name: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    if normalized in {"supervisor", "representante_legal", "ordenador_del_gasto"}:
        return True
    direct = {
        "address",
        "banco",
        "bank",
        "celular",
        "correo",
        "correo_electronico",
        "cuenta",
        "direccion",
        "email",
        "fax",
        "identificacion_representante_legal",
        "nombre_representante_legal",
        "n_mero_doc_representante_legal",
        "numero_de_cuenta",
        "telefono",
        "telefono_representante_legal",
    }
    if normalized in direct or any(
        token in normalized.split("_") for token in {"phone", "mobile", "iban", "ssn"}
    ):
        return True
    return bool(
        {"adjudicador", "representante", "supervisor", "ordenador"}.intersection(
            normalized.split("_")
        )
        and {"nombre", "documento", "identificacion", "genero"}.intersection(normalized.split("_"))
    )


def _parser_source_name(field: pa.Field) -> str | None:
    """Return the exact source name retained by P08 after safe column normalization."""
    raw = (field.metadata or {}).get(b"cpdi:source_name")
    if raw is None:
        return None
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return value if value else None


def _source_dataset_id(asset: SourceAsset) -> str:
    if asset.source_system_id != SOCRATA_SOURCE_SYSTEM_ID or not asset.external_id:
        raise _error("Asset is not a Socrata asset with a dataset identity.", "DATASET_ID_INVALID")
    try:
        domain, dataset_id = split_external_identity(asset.external_id)
    except (ContractViolation, ValueError) as exc:
        raise _error("Asset external identity is invalid.", "DATASET_ID_INVALID") from exc
    if domain != "www.datos.gov.co":
        raise _error("Asset domain is not the canonical Socrata tenant.", "DATASET_ID_INVALID")
    metadata_id = asset.source_metadata.get("id")
    if metadata_id is not None and metadata_id != dataset_id:
        raise _error("Asset metadata ID disagrees with external identity.", "DATASET_ID_MISMATCH")
    return dataset_id


def _present_field(
    schema: pa.Schema, field_policy: SocrataObservedFieldPolicy, semantic: str
) -> str:
    present: list[str] = []
    for field in schema:
        observed_names = {field.name}
        source_name = _parser_source_name(field)
        if source_name is not None:
            observed_names.add(source_name)
        if any(alias in observed_names for alias in field_policy.aliases):
            present.append(field.name)
    if len(present) != 1:
        code = "SCHEMA_MISSING_FIELD" if not present else "SCHEMA_AMBIGUOUS_ALIAS"
        raise _error("Required source field is missing or ambiguous.", code, field=semantic)
    source = schema.field(present[0])
    actual = str(source.type)
    accepted = set(field_policy.observed_types)
    if actual not in accepted:
        # Arrow infers an all-null observed column as ``null``.  Permit the
        # value layer to decide whether null is valid: required identity/date
        # readers still fail closed, while nullable source fields remain null.
        if pa.types.is_null(source.type):
            return present[0]
        if pa.types.is_string(source.type) and "string" in accepted:
            return present[0]
        if pa.types.is_floating(source.type) and "float" in accepted:
            return present[0]
        if pa.types.is_integer(source.type) and "integer" in accepted:
            return present[0]
        raise _error(
            "Observed source field type is unsupported.", "SCHEMA_TYPE_MISMATCH", field=semantic
        )
    return present[0]


def _scalar(value: Any, *, field: str) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list, tuple, set)):
        raise _error(
            "Nested source values are ambiguous for silver normalization.",
            "SCHEMA_VALUE_AMBIGUOUS",
            field=field,
        )
    return value


def _text(value: Any, *, field: str, required: bool = False) -> str | None:
    value = _scalar(value, field=field)
    if value is None:
        if required:
            raise _error("Required source value is missing.", "MISSING_REQUIRED_VALUE", field=field)
        return None
    if isinstance(value, bool):
        raise _error("Boolean source value is not valid text.", "SCHEMA_TYPE_MISMATCH", field=field)
    text = str(value)
    if not text and required:
        raise _error("Required source value is empty.", "MISSING_REQUIRED_VALUE", field=field)
    return text or None


def _number(value: Any, *, field: str, required: bool = False) -> float | None:
    value = _scalar(value, field=field)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise _error(
                "Required numeric source value is missing.", "MISSING_REQUIRED_VALUE", field=field
            )
        return None
    if isinstance(value, bool):
        raise _error("Source numeric value is invalid.", "SCHEMA_TYPE_MISMATCH", field=field)
    literal = str(value).strip()
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", literal):
        raise _error(
            "Source numeric value is invalid; locale was not inferred.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        )
    try:
        parsed = float(Decimal(literal))
    except (InvalidOperation, ValueError) as exc:
        raise _error(
            "Source numeric value is invalid.", "SCHEMA_TYPE_MISMATCH", field=field
        ) from exc
    if not math.isfinite(parsed):
        raise _error("Source numeric value is not finite.", "SCHEMA_TYPE_MISMATCH", field=field)
    return parsed


def _date(value: Any, *, field: str) -> date:
    value = _scalar(value, field=field)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise _error("Required source date is missing.", "MISSING_DATE", field=field)
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise _error("Source date is invalid.", "SCHEMA_TYPE_MISMATCH", field=field)
    literal = value
    try:
        if _ISO_DATE.fullmatch(literal):
            return date.fromisoformat(literal)
        if _ISO_DATETIME.fullmatch(literal):
            return datetime.fromisoformat(literal.replace("Z", "+00:00")).date()
        raise ValueError("invalid ISO date/time")
    except ValueError as exc:
        raise _error("Source date is invalid.", "SCHEMA_TYPE_MISMATCH", field=field) from exc


def _year(value: Any, *, field: str) -> tuple[int, str]:
    """Read a ``number`` year; ``"2025"`` and ``"2025.00"`` are the same year."""

    literal = _text(value, field=field, required=True)
    digits = integer_literal(literal.strip()) if literal is not None else None
    if digits is None or not re.fullmatch(r"[0-9]{4}", digits):
        raise _error("Source reporting year is invalid.", "SCHEMA_TYPE_MISMATCH", field=field)
    parsed = int(digits)
    if not 1900 <= parsed <= 2100:
        raise _error(
            "Source reporting year is outside the accepted range.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        )
    return parsed, literal


def _profile_identifier(value: Any, *, field: str, required: bool = False) -> str | None:
    """Keep a public identifier literal while rejecting unsafe/ambiguous values."""

    value = _scalar(value, field=field)
    if value is None:
        if required:
            raise _error(
                "Required source identifier is missing.",
                "MISSING_REQUIRED_VALUE",
                field=field,
            )
        return None
    if isinstance(value, bool) or isinstance(value, float):
        raise _error(
            "Company identifiers must retain a source text or integer representation.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        )
    literal = str(value)
    if not literal or not re.fullmatch(r"[0-9]+(?:[.-][0-9]+)*", literal):
        raise _error("Source company identifier is invalid.", "SCHEMA_TYPE_MISMATCH", field=field)
    return literal


def _profile_number_identifier(value: Any, *, field: str) -> tuple[str, str]:
    """Read a ``number`` identifier as its exact integer digits plus its source literal.

    ``"899999068"`` and ``"899999068.00"`` both give ``"899999068"``; a non-zero
    fraction such as ``"899999068.50"`` is not an identifier and fails closed.
    """

    literal = _profile_identifier(value, field=field, required=True)
    digits = integer_literal(literal)
    if literal is None or digits is None:
        raise _error(
            "Source company identifier is not an exact integer.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        )
    return digits, literal


def _profile_ciiu(value: Any, *, field: str) -> str | None:
    literal = _profile_identifier(value, field=field)
    if literal is None:
        return None
    if not re.fullmatch(r"[0-9]{1,6}", literal):
        raise _error("Source CIIU code is invalid.", "SCHEMA_TYPE_MISMATCH", field=field)
    return literal


def _profile_geography(value: Any, *, field: str) -> str | None:
    literal = _text(value, field=field)
    if literal is not None and any(ord(character) < 32 for character in literal):
        raise _error(
            "Source geography label contains control characters.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        )
    return literal


def _profile_number(value: Any, *, field: str) -> float | None:
    """Parse an observed plain decimal or dollar-prefixed decimal literal.

    The exact ``$123.45`` shape is emitted by the governed 6cat source.  No
    thousands separator, locale convention, currency identity, or unit scale
    is inferred here; the original literal is retained beside the numeric
    projection.
    """

    literal = _text(value, field=field)
    if literal is None or not literal.strip():
        return None
    candidate = literal.strip()
    if candidate.startswith("$"):
        candidate = candidate[1:]
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", candidate):
        raise _error(
            "Source financial value is invalid; locale was not inferred.",
            "SCHEMA_TYPE_MISMATCH",
            field=field,
        )
    try:
        parsed = float(Decimal(candidate))
    except (InvalidOperation, ValueError) as exc:
        raise _error(
            "Source financial value is invalid.", "SCHEMA_TYPE_MISMATCH", field=field
        ) from exc
    if not math.isfinite(parsed):
        raise _error("Source financial value is not finite.", "SCHEMA_TYPE_MISMATCH", field=field)
    return parsed


class SocrataSilverNormalizer:
    """Normalize any registered Socrata asset through one generic code path."""

    def __init__(self, policies: Mapping[str, SocrataSilverPolicy] | None = None) -> None:
        self._policies = dict(policies or SOCRATA_OBSERVED_FIELD_POLICIES)
        self._contracts = {
            f"silver.{contract.table_name}": contract for contract in SOCRATA_SILVER_TABLE_CONTRACTS
        }

    @property
    def policies(self) -> Mapping[str, SocrataSilverPolicy]:
        return self._policies

    def normalize(
        self,
        parsed_batch: ParsedBatch,
        context: SocrataNormalizationContext,
    ) -> NormalizedSilverBatch:
        dataset_id = _source_dataset_id(context.source_asset)
        policy = self._policies.get(dataset_id)
        if policy is None:
            raise _error(
                "Dataset is not in the bounded Socrata silver registry.", "DATASET_UNSUPPORTED"
            )
        if context.source_revision.asset_id != context.source_asset.asset_id:
            raise _error(
                "Source revision does not belong to the source asset.", "PROVENANCE_MISMATCH"
            )
        if parsed_batch.lineage.source_asset_id != context.source_asset.asset_id:
            raise _error(
                "Parsed batch asset lineage does not match context.", "PROVENANCE_MISMATCH"
            )
        if parsed_batch.lineage.source_revision_id != context.source_revision.revision_id:
            raise _error(
                "Parsed batch revision lineage does not match context.", "PROVENANCE_MISMATCH"
            )
        if context.source_revision.source_updated_at is not None and (
            not isinstance(context.source_revision.source_updated_at, datetime)
            or context.source_revision.source_updated_at.tzinfo is None
        ):
            raise _error("Source freshness timestamp is invalid.", "SOURCE_UPDATED_AT_INVALID")
        if context.source_updated_at is not None and (
            not isinstance(context.source_updated_at, datetime)
            or context.source_updated_at.tzinfo is None
        ):
            raise _error("Source freshness timestamp is invalid.", "SOURCE_UPDATED_AT_INVALID")
        if (
            context.source_updated_at is not None
            and context.source_revision.source_updated_at is not None
            and context.source_updated_at != context.source_revision.source_updated_at
        ):
            raise _error("Source freshness timestamps disagree.", "SOURCE_UPDATED_AT_MISMATCH")
        if not context.evidence:
            raise _error("Silver normalization requires source evidence.", "EVIDENCE_REQUIRED")
        if not any(
            item.source_revision_id == context.source_revision.revision_id
            and item.evidence_type in {"source_revision", "source_manifest"}
            for item in context.evidence
        ):
            raise _error("Evidence must bind to the source revision.", "EVIDENCE_MISMATCH")
        if not isinstance(parsed_batch.batch, pa.RecordBatch):
            raise _error("Parsed batch must contain an Arrow RecordBatch.", "ARROW_REQUIRED")
        protected = sorted(
            {
                source_name
                for field in parsed_batch.batch.schema
                for source_name in (_parser_source_name(field) or field.name,)
                if _protected_field(field.name) or _protected_field(source_name)
            }
        )
        if protected:
            raise _error("Input batch contains personal/contact fields.", "PERSONAL_ROW_RISK")

        source_fields = {
            semantic: _present_field(parsed_batch.batch.schema, field_policy, semantic)
            for semantic, field_policy in policy.fields.items()
            if semantic in policy.required_fields
            or semantic
            in {
                "organization_id",
                "organization_name",
                "counterparty_id",
                "counterparty_name",
                "geography_code",
                "geography_name",
                "status",
                "measure",
                "taxonomy",
                "entry_point",
                "period",
                "concept",
            }
        }
        if policy.geography_state == "required" and not policy.geography_fields:
            raise _error("Dataset has no source geography field.", "MISSING_GEOGRAPHY_FIELD")
        if policy.geography_state == "required":
            for semantic in policy.geography_fields:
                if semantic not in source_fields:
                    source_fields[semantic] = _present_field(
                        parsed_batch.batch.schema, policy.fields[semantic], semantic
                    )

        rows = parsed_batch.batch.to_pylist()
        contract = self._contracts[policy.table_name]
        evidence_id = f"socrata-silver-{
            canonical_json_hash(
                {
                    'dataset_id': dataset_id,
                    'asset_id': str(context.source_asset.asset_id),
                    'revision_id': str(context.source_revision.revision_id),
                    'source_row_start': parsed_batch.lineage.source_row_start,
                    'source_row_end': parsed_batch.lineage.source_row_end,
                    'table': contract.contract_id,
                }
            )[:32]
        }"
        synthetic_evidence = EvidenceRef(
            evidence_id=evidence_id,
            evidence_type="source_revision",
            object_id=str(context.source_asset.asset_id),
            source_revision_id=context.source_revision.revision_id,
            label="Deterministic Socrata silver normalization evidence",
            access_class=context.source_asset.access_class,
            as_of=(context.source_updated_at or context.source_revision.retrieved_at),
            uri=str(context.source_asset.canonical_url),
        )
        output: list[dict[str, Any]] = []
        for row in rows:
            source_row_id = _text(row.get(source_fields["row_id"]), field="row_id", required=True)
            if policy.table_name == "silver.secop_procurement_demand":
                item = {
                    "source_dataset_id": dataset_id,
                    "source_row_id": source_row_id,
                    "organization_id": _text(
                        row.get(source_fields["organization_id"]),
                        field="organization_id",
                        required=True,
                    ),
                    "organization_name": _text(
                        row.get(source_fields["organization_name"]),
                        field="organization_name",
                        required=True,
                    ),
                    "counterparty_id": _text(
                        row.get(source_fields["counterparty_id"]), field="counterparty_id"
                    )
                    if "counterparty_id" in source_fields
                    else None,
                    "counterparty_name": _text(
                        row.get(source_fields["counterparty_name"]), field="counterparty_name"
                    )
                    if "counterparty_name" in source_fields
                    else None,
                    "geography_code": _text(
                        row.get(source_fields["geography_code"]),
                        field="geography_code",
                        required="geography_code" in policy.geography_fields,
                    )
                    if "geography_code" in source_fields
                    else None,
                    "geography_name": _text(
                        row.get(source_fields["geography_name"]),
                        field="geography_name",
                        required="geography_name" in policy.geography_fields,
                    )
                    if "geography_name" in source_fields
                    else None,
                    "event_date": _date(row.get(source_fields["event_date"]), field="event_date"),
                    "measure_value": _number(
                        row.get(source_fields[policy.measure_field]), field="measure"
                    )
                    if policy.measure_field
                    else 1.0,
                    "measure_unit": policy.measure_unit,
                    "measure_semantics": policy.measure_semantics,
                    "status": _text(row.get(source_fields["status"]), field="status")
                    if "status" in source_fields
                    else None,
                }
            elif policy.table_name == "silver.supersociedades_company_profiles":
                company_id, company_id_literal = _profile_number_identifier(
                    row.get(source_fields["company_id"]), field="company_id"
                )
                company_name = _text(
                    row.get(source_fields["company_name"]), field="company_name", required=True
                )
                financial_year, financial_year_literal = _year(
                    row.get(source_fields["financial_year"]), field="financial_year"
                )
                item = {
                    "source_dataset_id": dataset_id,
                    "source_row_id": source_row_id,
                    "company_id": company_id,
                    "company_id_source_literal": company_id_literal,
                    "company_name": company_name,
                    "region": _profile_geography(row.get(source_fields["region"]), field="region"),
                    "department": _profile_geography(
                        row.get(source_fields["department"]), field="department"
                    ),
                    "city": _profile_geography(row.get(source_fields["city"]), field="city"),
                    "ciiu": _profile_ciiu(row.get(source_fields["ciiu"]), field="ciiu"),
                    "ciiu_source_literal": _profile_ciiu(
                        row.get(source_fields["ciiu"]), field="ciiu"
                    ),
                    "macrosector": _text(
                        row.get(source_fields["macrosector"]), field="macrosector"
                    ),
                    "financial_year": financial_year,
                    "financial_year_source_literal": financial_year_literal,
                }
                for semantic in (
                    "operating_revenue",
                    "profit_loss",
                    "total_assets",
                    "total_liabilities",
                    "total_equity",
                ):
                    literal = _text(row.get(source_fields[semantic]), field=semantic)
                    item[semantic] = _profile_number(literal, field=semantic)
                    item[f"{semantic}_source_literal"] = literal
            else:
                item = {
                    "source_dataset_id": dataset_id,
                    "source_row_id": source_row_id,
                    "entity_id": _text(
                        row.get(source_fields["entity_id"]), field="entity_id", required=True
                    ),
                    "statement_date": _date(
                        row.get(source_fields["statement_date"]), field="statement_date"
                    ),
                    "period": _text(
                        row.get(source_fields["period"]), field="period", required=True
                    ),
                    "concept": _text(
                        row.get(source_fields["concept"]), field="concept", required=True
                    ),
                    "taxonomy": _text(row.get(source_fields["taxonomy"]), field="taxonomy")
                    if "taxonomy" in source_fields
                    else None,
                    "entry_point": _text(row.get(source_fields["entry_point"]), field="entry_point")
                    if "entry_point" in source_fields
                    else None,
                    "value": _number(row.get(source_fields["value"]), field="value", required=True),
                    "value_unit": "source_unit_unspecified",
                }
            item.update(
                source_asset_id=str(context.source_asset.asset_id),
                source_revision_id=str(context.source_revision.revision_id),
                evidence_id=evidence_id,
                geography_resolution_state=(
                    "not_applicable"
                    if policy.geography_state == "not_applicable"
                    else "unresolved_pending_p14"
                ),
                entity_resolution_state=(
                    "source_exact_identifier_unresolved_external"
                    if policy.table_name == "silver.supersociedades_company_profiles"
                    else "unresolved_pending_p15"
                ),
                quality_state="review_required",
                coverage_state=policy.coverage_state,
            )
            output.append(item)

        arrays = []
        for column in contract.columns:
            values = [item[column.name] for item in output]
            if column.logical_type == "date":
                arrays.append(pa.array(values, type=pa.date32()))
            elif column.logical_type == "float":
                arrays.append(pa.array(values, type=pa.float64()))
            elif column.logical_type == "integer":
                arrays.append(pa.array(values, type=pa.int64()))
            else:
                arrays.append(pa.array(values, type=pa.string()))
        normalized = pa.RecordBatch.from_arrays(
            arrays,
            schema=pa.schema(
                [
                    pa.field(
                        column.name,
                        pa.date32()
                        if column.logical_type == "date"
                        else pa.float64()
                        if column.logical_type == "float"
                        else pa.int64()
                        if column.logical_type == "integer"
                        else pa.string(),
                        nullable=column.nullable,
                    )
                    for column in contract.columns
                ]
            ),
        )
        lineage = parsed_batch.lineage.model_copy(
            update={
                "parser_id": "cpdi-source-socrata.silver-normalizer",
                "parser_version": "1.0.0",
            }
        )
        warnings = (policy.coverage_note, "P13/P14/P15 promotion gates remain required.")
        return NormalizedSilverBatch(
            table_contract=contract,
            batch=normalized,
            lineage=lineage,
            evidence=(*context.evidence, synthetic_evidence),
            dataset_id=dataset_id,
            quality_state="review_required",
            geography_resolution_state=(
                "not_applicable"
                if policy.geography_state == "not_applicable"
                else "unresolved_pending_p14"
            ),
            entity_resolution_state=(
                "source_exact_identifier_unresolved_external"
                if policy.table_name == "silver.supersociedades_company_profiles"
                else "unresolved_pending_p15"
            ),
            coverage_state=policy.coverage_state,
            warnings=warnings,
        )

    def normalize_arrow(
        self,
        batch: pa.RecordBatch,
        context: SocrataNormalizationContext,
        *,
        lineage: BatchLineage,
        parsed_contract: TableContract | None = None,
    ) -> NormalizedSilverBatch:
        """Normalize a raw Arrow batch using the same ParsedBatch path.

        ``parsed_contract`` is injectable for parser composition, while the
        default is P09's canonical Socrata row-envelope contract.
        """

        if not isinstance(batch, pa.RecordBatch):
            raise _error("Silver normalization requires an Arrow RecordBatch.", "ARROW_REQUIRED")
        return self.normalize(
            ParsedBatch(
                contract=parsed_contract or SOCRATA_TABLE_CONTRACTS[1],
                batch=batch,
                lineage=lineage,
            ),
            context,
        )


SOCRATA_SILVER_NORMALIZER = SocrataSilverNormalizer()
SocrataSilverNormalizerRegistry = SocrataSilverNormalizer


def normalize_socrata_silver(
    parsed_batch: ParsedBatch,
    context: SocrataNormalizationContext,
) -> NormalizedSilverBatch:
    """Normalize one parsed batch through the exported generic registry."""

    return SOCRATA_SILVER_NORMALIZER.normalize(parsed_batch, context)


__all__ = [
    "SOCRATA_COMPANY_PROFILE_TABLE_CONTRACT",
    "SOCRATA_OBSERVED_FIELD_POLICIES",
    "SOCRATA_SILVER_NORMALIZER",
    "SOCRATA_SILVER_REGISTRY",
    "SOCRATA_SILVER_TABLE_CONTRACTS",
    "NormalizedSilverBatch",
    "SocrataNormalizationContext",
    "SocrataNormalizationError",
    "SocrataObservedFieldPolicy",
    "SocrataSilverNormalizer",
    "SocrataSilverNormalizerRegistry",
    "SocrataSilverPolicy",
    "normalize_socrata_silver",
]
