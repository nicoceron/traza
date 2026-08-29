"""Declarative production quality rules for curated outputs and ingestion boundaries.

The factory intentionally contains policy data, not connector logic.  P21 supplies
one snapshot loader and optionally a mapping of source count receipts.  The
resulting registry is therefore usable for every source family without a source
branch in orchestration or quality execution.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cpdi_contracts import QualityRuleSpec

from .rules import PolarsQualityRule, QualityRuleRegistry, SnapshotTableLoader


@dataclass(frozen=True, slots=True)
class IngestionBoundarySpec:
    """A source-family contract and its stable dataset/profile identities."""

    source_system_id: str
    target_contract_id: str | None
    identities: tuple[str, ...] = ()
    required_columns: tuple[str, ...] = ()
    expected_schema: tuple[tuple[str, str], ...] = ()
    key_columns: tuple[str, ...] = ()
    count_reconciliation: bool = False


CURATED_DOMAIN_IDS = (
    "departmental_gdp_activity",
    "labor_geih_aggregates",
    "sipsa_price_availability_trends",
    "cenu_business_density",
    "population_projections",
    "secop_procurement_demand",
    "supersociedades_company_financial_ratios",
    "banrep_macro_series",
    "dian_trade",
)

_CURATED_VALUE_COLUMNS = {
    "departmental_gdp_activity": "gdp_value",
    "labor_geih_aggregates": "indicator_value",
    "sipsa_price_availability_trends": "indicator_value",
    "cenu_business_density": "business_density",
    "population_projections": "population_value",
    "secop_procurement_demand": "demand_value",
    "supersociedades_company_financial_ratios": "ratio_value",
    "banrep_macro_series": "indicator_value",
    "dian_trade": "trade_value",
}
_CURATED_UNITS = {
    "departmental_gdp_activity": ("COP_millions", "percent", "index_points"),
    "labor_geih_aggregates": ("percent", "persons", "COP", "index_points"),
    "sipsa_price_availability_trends": ("COP_per_kg", "tons", "index_points"),
    "cenu_business_density": ("businesses_per_1000", "business_count", "percent"),
    "population_projections": ("persons", "persons_thousands"),
    "secop_procurement_demand": ("COP", "contract_count", "COP_per_contract", "percent"),
    "supersociedades_company_financial_ratios": ("ratio", "percent", "COP"),
    "banrep_macro_series": ("percent", "COP_per_USD", "index_points", "basis_points"),
    "dian_trade": ("COP", "USD", "tons", "percent"),
}
_CURATED_PERIOD_SEMANTICS = {domain: "period" for domain in CURATED_DOMAIN_IDS}

_PROTECTED_OUTPUT_COLUMNS = (
    "telefono",
    "fax",
    "correo",
    "correo_electronico",
    "email",
    "direccion",
    "address",
    "celular",
    "mobile",
    "phone",
    "nombre_representante_legal",
    "representante_legal",
    "tipo_doc_representante_legal",
    "numero_de_documento_representante_legal",
    "identificacion_representante_legal",
    "nombre_del_banco",
    "banco",
    "tipo_de_cuenta",
    "numero_de_cuenta",
    "tarjeta",
    "cedula",
    "documento_personal",
    "numero_de_cedula",
    "numero_de_documento_persona",
    "numero_de_documento_supervisor",
    "numero_de_documento_ordenador_del_gasto",
    "numero_de_documento_ordenador_de_pago",
)

_CURATED_REQUIRED_COLUMNS = (
    "domain",
    "metric_code",
    "geography_code",
    "geography_version_id",
    "period_start",
    "period_end",
    "period_semantics",
    "entity_id",
    "entity_type",
    "unit",
    "estimate_status",
    "quality_status",
    "source_asset_id",
    "source_revision_id",
    "evidence_id",
    "evidence_type",
    "geography_resolution_status",
    "geography_resolution_method",
    "entity_resolution_status",
)
_CURATED_REQUIRED_VALUES = (
    "domain",
    "metric_code",
    "geography_code",
    "geography_version_id",
    "period_start",
    "period_end",
    "period_semantics",
    "unit",
    "estimate_status",
    "quality_status",
    "source_asset_id",
    "source_revision_id",
    "evidence_id",
    "evidence_type",
    "geography_resolution_status",
    "geography_resolution_method",
    "entity_resolution_status",
)
_CURATED_EXPECTED_TYPES = {
    **{name: "String" for name in _CURATED_REQUIRED_COLUMNS},
    "period_start": "Date",
    "period_end": "Date",
}

_SOCRATA_DATASET_IDS = (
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
    # Supplemental P09 company-profile input; the source identity remains
    # socrata-www-datos-gov-co and the row-envelope contract is unchanged.
    "6cat-2gcs",
)

_OFFICIAL_PROFILE_IDS = (
    "dane-departmental-gdp",
    "dane-cenu-public-rest",
    "dane-sipsa-rest",
    "banrep-sdmx",
    "dian-trade-attachments",
    "dane-siep-sdmx",
    "dane-population-projections",
    "dnp-terridata",
    "rues-public-lookup",
    "contraloria-fiscal-bulletins",
    "procuraduria-certificate-lookup",
    "rama-judicial-process-lookup",
    "ofac-sanctions-list-service",
    "world-bank-colombia-indicators",
)

_SOCRATA_REQUIRED_COLUMNS = ("socrata_domain", "socrata_id", ":id", "_source_row_sha256")
_SOCRATA_EXPECTED_SCHEMA = tuple((column, "String") for column in _SOCRATA_REQUIRED_COLUMNS)
_SOCRATA_KEY_COLUMNS = ("socrata_domain", "socrata_id", ":id")
_OFFICIAL_REQUIRED_COLUMNS = (
    "canonical_url",
    "profile_id",
    "format",
    "parser_hint",
    "endpoint_metadata_json",
)
_OFFICIAL_EXPECTED_SCHEMA = tuple(
    (column, "String")
    for column in _OFFICIAL_REQUIRED_COLUMNS
    if column != "endpoint_metadata_json"
)
_OFFICIAL_KEY_COLUMNS = ("canonical_url",)

# These are the released priority source boundaries.  Metadata-only sources have
# no table contract here; P10/P11 continue to expose their own package contracts.
PRIORITY_INGESTION_BOUNDARIES = (
    IngestionBoundarySpec(
        "socrata-www-datos-gov-co",
        "cpdi.socrata.row-envelope.v1",
        _SOCRATA_DATASET_IDS,
        _SOCRATA_REQUIRED_COLUMNS,
        _SOCRATA_EXPECTED_SCHEMA,
        _SOCRATA_KEY_COLUMNS,
        True,
    ),
    IngestionBoundarySpec("dane-anda-nada", None, ("DANE-DIMPE-GEIH-2026", "DANE-DIMPE-GEIH-2025")),
    IngestionBoundarySpec("dane-geoportal-arcgis", None, ("vcjz-niiq", "xaxy-8nri")),
    *tuple(
        IngestionBoundarySpec(
            profile_id,
            f"cpdi.web.official.{profile_id}.v1",
            (profile_id,),
            _OFFICIAL_REQUIRED_COLUMNS,
            _OFFICIAL_EXPECTED_SCHEMA,
            _OFFICIAL_KEY_COLUMNS,
        )
        for profile_id in _OFFICIAL_PROFILE_IDS
    ),
)


def _spec(
    rule_id: str,
    target_contract_id: str,
    *,
    mode: str,
    severity: str,
    description: str,
    parameters: Mapping[str, Any],
) -> QualityRuleSpec:
    return QualityRuleSpec(
        rule_id=rule_id,
        version=1,
        owner_package_id="P13",
        target_contract_id=target_contract_id,
        mode=mode,  # type: ignore[arg-type]
        severity=severity,  # type: ignore[arg-type]
        description=description,
        parameters=dict(parameters),
    )


def _curated_specs(domain: str) -> tuple[QualityRuleSpec, ...]:
    target = f"cpdi.curated.{domain}.v1"
    value_column = _CURATED_VALUE_COLUMNS[domain]
    prefix = f"curated.{domain}"
    expected_schema = {**_CURATED_EXPECTED_TYPES, value_column: "Float64"}
    specs = [
        _spec(
            f"{prefix}.non_empty",
            target,
            mode="block",
            severity="critical",
            description="A promoted curated snapshot must contain observations.",
            parameters={"kind": "non_empty"},
        ),
        _spec(
            f"{prefix}.required_schema",
            target,
            mode="block",
            severity="critical",
            description="Curated rows contain the complete evidence and semantic schema.",
            parameters={
                "kind": "required_columns",
                "columns": [*_CURATED_REQUIRED_COLUMNS, value_column],
            },
        ),
        _spec(
            f"{prefix}.types",
            target,
            mode="block",
            severity="critical",
            description="Curated values use the declared stable types.",
            parameters={"kind": "type_check", "expected_schema": expected_schema},
        ),
        _spec(
            f"{prefix}.required_values",
            target,
            mode="block",
            severity="critical",
            description="Required semantic and evidence fields are not silently absent.",
            parameters={"kind": "required_values", "columns": list(_CURATED_REQUIRED_VALUES)},
        ),
        _spec(
            f"{prefix}.source_evidence",
            target,
            mode="block",
            severity="critical",
            description="Every row is tied to the pinned source revision and evidence reference.",
            parameters={
                "kind": "provenance_completeness",
                "columns": [
                    "source_asset_id",
                    "source_revision_id",
                    "evidence_id",
                    "evidence_type",
                ],
            },
        ),
        _spec(
            f"{prefix}.geography_resolution",
            target,
            mode="block",
            severity="high",
            description="Geography must resolve by code/method; name-only joins never pass.",
            parameters={
                "kind": "geography_resolution",
                "allowed_methods": [
                    "DIVIPOLA_CODE",
                    "country_code",
                    "EXACT_CODE",
                    "CROSSWALK",
                    "SOURCE_CODE",
                ],
            },
        ),
        _spec(
            f"{prefix}.period_order",
            target,
            mode="block",
            severity="high",
            description="Observation periods must parse and have start less than or equal to end.",
            parameters={"kind": "period_order"},
        ),
        _spec(
            f"{prefix}.unit_domain",
            target,
            mode="block",
            severity="high",
            description="Domain and unit values are closed, versioned allowlists.",
            parameters={
                "kind": "unit_domain_allowlist",
                "allowed_domains": [domain],
                "allowed_units": list(_CURATED_UNITS[domain]),
            },
        ),
        _spec(
            f"{prefix}.suppression_nulls",
            target,
            mode="warn",
            severity="high",
            description="Suppression and null semantics are preserved without imputation.",
            parameters={"kind": "suppression_null_preservation", "value_column": value_column},
        ),
        _spec(
            f"{prefix}.duplicate_key",
            target,
            mode="block",
            severity="high",
            description="Curated analytical keys must be unique.",
            parameters={
                "kind": "duplicate_keys",
                "columns": [
                    "domain",
                    "metric_code",
                    "geography_code",
                    "period_start",
                    "entity_id",
                    "source_revision_id",
                ],
            },
        ),
        _spec(
            f"{prefix}.sensitive_columns",
            target,
            mode="block",
            severity="critical",
            description="Public and curated outputs exclude personal, contact, and bank fields.",
            parameters={
                "kind": "sensitive_columns_excluded",
                "forbidden_columns": list(_PROTECTED_OUTPUT_COLUMNS),
            },
        ),
        _spec(
            f"{prefix}.quality_status",
            target,
            mode="block",
            severity="critical",
            description="Only quality-certified or explicitly warning rows can be promoted.",
            parameters={
                "kind": "domain",
                "column": "quality_status",
                "allowed": ["pass", "warning"],
            },
        ),
    ]
    if domain in {"secop_procurement_demand", "supersociedades_company_financial_ratios"}:
        specs.append(
            _spec(
                f"{prefix}.entity_ambiguity_review",
                target,
                mode="warn",
                severity="high",
                description="Ambiguous organization identity remains a review candidate.",
                parameters={"kind": "entity_ambiguity_review"},
            )
        )
    return tuple(specs)


def _boundary_specs(boundary: IngestionBoundarySpec) -> tuple[QualityRuleSpec, ...]:
    target = boundary.target_contract_id
    if target is None:
        return ()
    prefix = f"ingestion.{boundary.source_system_id}"
    required = list(boundary.required_columns)
    expected = dict(boundary.expected_schema)
    key = list(boundary.key_columns)
    if not required or not expected or not key:
        raise ValueError(f"ingestion boundary is incomplete: {boundary.source_system_id}")
    specs = [
        _spec(
            f"{prefix}.required_schema",
            target,
            mode="block",
            severity="critical",
            description="The priority ingestion envelope contains its contract columns.",
            parameters={"kind": "required_columns", "columns": required},
        ),
        _spec(
            f"{prefix}.types",
            target,
            mode="block",
            severity="high",
            description="Priority ingestion envelope types match the declared boundary.",
            parameters={"kind": "type_check", "expected_schema": expected},
        ),
        _spec(
            f"{prefix}.required_values",
            target,
            mode="block",
            severity="critical",
            description="Required boundary identity fields are not silently absent.",
            parameters={"kind": "required_values", "columns": required},
        ),
        _spec(
            f"{prefix}.source_revision_context",
            target,
            mode="block",
            severity="critical",
            description="A boundary run requires an immutable source revision context.",
            parameters={"kind": "source_revision_context"},
        ),
        _spec(
            f"{prefix}.duplicate_key",
            target,
            mode="block",
            severity="high",
            description="Source identity keys are unique within the boundary snapshot.",
            parameters={"kind": "duplicate_keys", "columns": key},
        ),
        _spec(
            f"{prefix}.sensitive_columns",
            target,
            mode="block",
            severity="critical",
            description="Priority public outputs exclude personal, contact, and bank fields.",
            parameters={
                "kind": "sensitive_columns_excluded",
                "forbidden_columns": list(_PROTECTED_OUTPUT_COLUMNS),
            },
        ),
    ]
    if boundary.count_reconciliation:
        for dataset_id in boundary.identities:
            specs.append(
                _spec(
                    f"{prefix}.{dataset_id}.count_reconciliation",
                    target,
                    mode="block",
                    severity="high",
                    description=(
                        "The observed partition count reconciles to the source count receipt."
                    ),
                    parameters={
                        "kind": "source_count_reconciliation",
                        "count_receipt": None,
                    },
                )
            )
    return tuple(specs)


def _with_count_receipts(
    spec: QualityRuleSpec,
    receipts: Mapping[str, Mapping[str, Any]],
) -> QualityRuleSpec:
    dataset_id = spec.rule_id.split(".")[-2]
    raw = receipts.get(dataset_id)
    if raw is None:
        return spec
    allowed = {
        "receipt_id",
        "expected_count",
        "evidence_id",
        "evidence_type",
        "object_id",
        "source_revision_id",
        "label",
        "access_class",
        "target_ids",
    }
    target_ids = raw.get("target_ids")
    if not isinstance(target_ids, list) or not all(
        isinstance(item, str) and item for item in target_ids
    ):
        target_ids = [dataset_id, f"www.datos.gov.co:{dataset_id}"]
    return spec.model_copy(
        update={
            "parameters": {
                **spec.parameters,
                "target_ids": target_ids,
                "count_receipt": {key: value for key, value in raw.items() if key in allowed},
            }
        }
    )


def build_production_quality_registry(
    loader: SnapshotTableLoader,
    *,
    source_count_receipts: Mapping[str, Mapping[str, Any]] | None = None,
) -> QualityRuleRegistry:
    """Build the deterministic P13 registry consumed by the P21 runner.

    ``source_count_receipts`` is optional only because P21 can run before a
    source count is available.  In that case the generated count rule returns
    ``error`` (never ``pass``), preserving the promotion block.
    """

    receipts = source_count_receipts or {}
    specs = [spec for domain in CURATED_DOMAIN_IDS for spec in _curated_specs(domain)]
    specs.extend(
        _with_count_receipts(spec, receipts)
        for boundary in PRIORITY_INGESTION_BOUNDARIES
        for spec in _boundary_specs(boundary)
    )
    return QualityRuleRegistry([PolarsQualityRule(spec, loader) for spec in specs])


__all__ = [
    "CURATED_DOMAIN_IDS",
    "PRIORITY_INGESTION_BOUNDARIES",
    "IngestionBoundarySpec",
    "build_production_quality_registry",
]
