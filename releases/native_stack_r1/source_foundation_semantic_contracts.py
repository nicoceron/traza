"""Evidence-bound semantic contracts for the released source projections.

This module is deliberately offline.  It reads the checked-in source-foundation
profiles, the existing projection recipes, and retained release receipts.  It
does not fetch Socrata, SIEP, or any other source.  The generated component is
scoped to the four resources that already have executable product projections;
it is not a whole-dataset semantic approval.

The public validator accepts a small envelope around a normalized product fact.
The envelope carries the exact source field set, evidence bindings, grain,
period, geography, unit/currency/scale, and identifier meaning.  A consumer can
therefore validate a fact without importing a source connector or trusting a
dataset title.
"""

# Long citation and contract strings remain single values in the generated JSON.
# ruff: noqa: E501

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "source-foundation-semantic-contracts/1"
MANIFEST_VERSION = f"{SCHEMA_VERSION}-manifest"
EVIDENCE_DATE = "2026-09-07"
SHA256_LENGTH = 64

SELECTED_IDENTITIES = (
    "www.datos.gov.co:6cat-2gcs",
    "www.datos.gov.co:jbjy-vk9h",
    "www.datos.gov.co:thwd-ivmp",
    "www.datos.gov.co:uejq-wxrr",
)

SUPERSOC_FINANCE_FIELDS = (
    "ingresos_operacionales",
    "ganancia_p_rdida",
    "total_activos",
    "total_pasivos",
    "total_patrimonio",
)

_FORBIDDEN_CONTENT_KEYS = frozenset(
    {
        "raw_rows",
        "raw_values",
        "sample_values",
        "sample_records",
        "first_rows",
        "example_values",
        "source_row",
    }
)


@dataclass(frozen=True)
class ValidationResult:
    """The result of a fail-closed semantic validation operation."""

    accepted: bool
    issues: tuple[dict[str, str], ...] = ()
    warnings: tuple[dict[str, str], ...] = ()

    def require(self) -> None:
        """Raise a stable error when the result is not accepted."""

        if not self.accepted:
            codes = ",".join(issue["code"] for issue in self.issues)
            raise ValueError(f"SEMANTIC_CONTRACT_REJECTED:{codes}")


class ContractBundleError(ValueError):
    """Raised when a semantic-contract component is malformed or tampered."""


def canonical_json_bytes(value: object) -> bytes:
    """Return the stable JSON bytes used for sidecar hashes."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_json_hash(value: object) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_sha(value: object) -> bool:
    if not isinstance(value, str) or len(value) != SHA256_LENGTH:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ContractBundleError(f"JSON_OBJECT_REQUIRED:{path.name}")
    return value


def _read_jsonl_gz(path: Path) -> Iterable[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for ordinal, line in enumerate(stream, start=1):
            if not line.endswith("\n") or not line.strip():
                raise ContractBundleError(f"JSONL_FRAMING_INVALID:{path.name}:{ordinal}")
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ContractBundleError(f"JSONL_OBJECT_REQUIRED:{path.name}:{ordinal}")
            yield value


def _write_json(path: Path, value: object) -> None:
    path.write_bytes(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
    )


def _write_jsonl_gz(path: Path, rows: Iterable[Mapping[str, Any]]) -> int:
    count = 0
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            for row in rows:
                compressed.write(canonical_json_bytes(dict(row)) + b"\n")
                count += 1
    return count


def _issue(code: str, path: str, message: str) -> dict[str, str]:
    return {"code": code, "path": path, "message": message}


def _result(issues: list[dict[str, str]], warnings: list[dict[str, str]] | None = None):
    return ValidationResult(not issues, tuple(issues), tuple(warnings or ()))


def _repo_root_from_data(data_root: Path) -> Path:
    resolved = data_root.resolve()
    if resolved.name != "data" or len(resolved.parents) < 3:
        raise ValueError("DATA_ROOT_MUST_BE_NATIVE_RELEASE_DATA_DIRECTORY")
    return resolved.parents[2]


def _input_paths(data_root: Path) -> dict[str, Path]:
    root = _repo_root_from_data(data_root)
    release = root / "releases" / "native_stack_r1"
    return {
        "ontology_mappings": data_root / "ontology-mappings.json",
        "ontology_coverage": data_root / "ontology-coverage.jsonl.gz",
        "source_field_ledger": data_root
        / "source-foundation"
        / "socrata"
        / "source-field-ledger.jsonl.gz",
        "source_resource_ledger": data_root
        / "source-foundation"
        / "socrata"
        / "source-resource-ledger.jsonl.gz",
        "normalized_schema_evidence": root
        / "fixtures"
        / "sources"
        / "socrata"
        / "priority-silver-normalization.json",
        "decision_service_receipt": release / "decision-gap-source-verification-2026-09-05.json",
        "decision_runtime_receipt": release / "decision-reads-k3s-verification-2026-09-05.json",
        "decision_recipe_source": root
        / "packages"
        / "cpdi-source-socrata"
        / "src"
        / "cpdi_source_socrata"
        / "decision_reads.py",
        "company_projection_source": root
        / "packages"
        / "cpdi-source-socrata"
        / "src"
        / "cpdi_source_socrata"
        / "company_lookup.py",
        "decision_recipe_tests": root
        / "packages"
        / "cpdi-source-socrata"
        / "tests"
        / "test_decision_reads.py",
        "company_projection_tests": root
        / "packages"
        / "cpdi-source-socrata"
        / "tests"
        / "test_company_lookup.py",
        "company_profile_source": root
        / "packages"
        / "cpdi-source-socrata"
        / "src"
        / "cpdi_source_socrata"
        / "profiles.py",
        "company_profile_tests": root
        / "packages"
        / "cpdi-source-socrata"
        / "tests"
        / "test_company_profiles.py",
        "decision_documentation": root / "docs" / "DECISION_READS.md",
        "entity_documentation": root / "docs" / "entity-resolution.md",
        "source_contract_documentation": root / "docs" / "SOURCE_FOUNDATION_CONTRACT.md",
    }


OFFICIAL_DOCUMENTATION: dict[str, dict[str, Any]] = {
    "eva_source_metadata": {
        "publisher": "Unidad de Planificación Rural Agropecuaria (UPRA)",
        "url": "https://www.datos.gov.co/api/views/uejq-wxrr",
        "locator": "dataset description: note on transient crops from 2022; column descriptions",
        "source_identity": "www.datos.gov.co:uejq-wxrr",
        "observed_at": "2026-09-08T15:41:15.159242+00:00",
        "body_sha256": "ef7a60e9ca32895f24bded105d49f1f0d8e32f811ecbd6ef5dbd02760f3767d3",
        "retained_evidence": "releases/native_stack_r1/data/source-semantics/agriculture/eva-metadata.json",
        "supports": [
            "a_o is reference year; production is tonnes and harvested area is hectares",
            "transient-crop harvested area, production and yield from 2022 refer to effective harvests",
            "before 2022 those transient-crop variables refer to plantings in the reference period",
            "the explicit 2022 note qualifies the generic planting-based column descriptions",
            "the two most recent years are subject to source revision",
        ],
        "does_not_prove": [
            "a planting-versus-harvest basis for permanent-crop measures",
            "a reviewed mapping from every literal cycle code to a documented crop class",
            "comparability across the 2021-2022 methodology boundary",
        ],
    },
    "eva_methodology": {
        "publisher": "Ministerio de Agricultura y Desarrollo Rural / AgroNET",
        "url": "https://agronet.gov.co/sites/default/files/estadistica/Documents/FichaMetodologica-Reporte%201-105.pdf",
        "locator": "Ficha metodológica, pp. 3-4, VARIABLES and DESCRIPCIÓN GENERAL DEL MÉTODO",
        "supports": [
            "area cosechada is distinct from area sembrada",
            "production is tonnes per hectare times harvested area",
            "evaluation-period crop observations are collected with local agricultural inputs",
        ],
        "does_not_prove": [
            "a current Socrata revision",
            "a complete population for every crop, municipality, or year",
            "a codelist for every literal crop-state or cycle value",
        ],
    },
    "divipola": {
        "publisher": "Departamento Administrativo Nacional de Estadística (DANE)",
        "url": "https://www.dane.gov.co/index.php/sistema-estadistico-nacional-sen/normas-y-estandares/nomenclaturas-y-clasificaciones/nomenclaturas/codificacion-de-la-division-politica-administrativa-de-colombia-divipola",
        "locator": "DIVIPOLA definition and code assignment",
        "supports": [
            "department and municipality codes are standardized territorial identifiers",
            "code-first geographic joins are distinct from label matching",
        ],
        "does_not_prove": [
            "that an unversioned source label or numeric field is a valid current code",
            "that a source geography uses the same effective boundary revision",
        ],
    },
    "rnt_registry": {
        "publisher": "Ministerio de Comercio, Industria y Turismo",
        "url": "https://portucolombia.mincit.gov.co/noticias/renueva-tu-registro-nacional-de-turismo-durant-1",
        "locator": "Annual renewal instructions, lines headed Renueva tu Registro Nacional de Turismo",
        "supports": [
            "RNT records have a current state and are renewed annually",
            "registration observations must not be presented as tourism demand or occupancy",
        ],
        "does_not_prove": [
            "that the dataset year field is a complete historical cohort",
            "that repeated rows across categories are one global distinct count",
        ],
    },
    "rnt_regulation": {
        "publisher": "Ministerio de Comercio, Industria y Turismo",
        "url": "https://www.mincit.gov.co/normatividad/proyectos-de-normatividad/proyectos-de-decreto-2021/15-12-21-oi-pd-rnt.aspx",
        "locator": "RNT registration, renewal, suspension, and update provisions",
        "supports": [
            "RNT state changes and renewal are separate from an establishment's legal identity",
            "category and location fields are source registry attributes",
        ],
        "does_not_prove": [
            "a stable cross-source legal-entity key from codigo_rnt or a name",
        ],
    },
    "secop_dataset": {
        "publisher": "Agencia Nacional de Contratación Pública - Colombia Compra Eficiente",
        "url": "https://www.colombiacompra.gov.co/archivos/conjunto-datos-abier/contratos-electronicos",
        "locator": "SECOP II - Contratos Electrónicos, dataset description and 87 columns",
        "supports": [
            "the selected resource is a contract publication dataset",
            "the dataset is updated daily and is not a timeless universal contract ledger",
        ],
        "does_not_prove": [
            "payment completion, supplier revenue, or a currency/scale field in every row",
        ],
    },
    "secop_public_search": {
        "publisher": "Agencia Nacional de Contratación Pública - Colombia Compra Eficiente",
        "url": "https://www.colombiacompra.gov.co/base-conocimiento/ciudadanos-secop-ii",
        "locator": "Contract sections: information general, cuantia, and execution",
        "supports": [
            "contract number/date/amount are contract facts distinct from execution and payments",
            "contract type is a contract attribute, not a supplier industry classification",
        ],
        "does_not_prove": [
            "that a department label is a DIVIPOLA key",
            "that a value aggregation is safe when contract IDs or values are incomplete",
        ],
    },
    "supersociedades_siis": {
        "publisher": "Superintendencia de Sociedades",
        "url": "https://supersociedades.gov.co/es/web/guest/tramites-opa-y-consulta-de-informacion/-/asset_publisher/ltml/content/siis-consulta-de-estados-financieros-historicos-1",
        "locator": "Historical financial reports, annual cutoffs, NIT/location, and units note",
        "supports": [
            "the reporting year is a financial cutoff/reporting concept",
            "NIT and location are source-reported attributes of reporting societies",
            "the official SIIS historical-financial publication states that its reported information is expressed in thousands of pesos",
        ],
        "does_not_prove": [
            "a canonical entity merge from NIT or name",
            "that the selected 6cat company-profile financial text fields use the SIIS publication unit, currency, or scale",
        ],
    },
    "supersociedades_annex": {
        "publisher": "Superintendencia de Sociedades",
        "url": "https://www.supersociedades.gov.co/web/asuntos-economicos-societarios/anexo-tecnico-capitulo-i",
        "locator": "Annual update of Informe 01 and separate handling of multiple financial closes",
        "supports": [
            "financial cutoff is revision- and reporting-context dependent",
        ],
        "does_not_prove": [
            "that a sampled row represents every supervised or inspected society",
        ],
    },
}


def _field(
    target: str,
    role: str,
    use: str,
    reason: str,
    *,
    citations: Sequence[str] = (),
    status: str = "bounded_implementation_use",
) -> dict[str, Any]:
    return {
        "target": target,
        "role": role,
        "use": use,
        "reason": reason,
        "citations": list(citations),
        "status": status,
    }


RESOURCE_SPECS: dict[str, dict[str, Any]] = {
    "www.datos.gov.co:6cat-2gcs": {
        "contract_id": "supersoc-organization-lookup/1",
        "mapping_id": "supersoc-organization-lookup/1",
        "implementation": "packages/cpdi-source-socrata/src/cpdi_source_socrata/company_lookup.py",
        "tests": "packages/cpdi-source-socrata/tests/test_company_lookup.py",
        "projection_kind": "bounded_lookup_projection",
        "source_fields": [
            "nit",
            "raz_n_social",
            "a_o_de_corte",
            "ciiu",
            "departamento_domicilio",
            "ciudad_domicilio",
        ],
        "field_roles": {
            "nit": _field(
                "Identifier.value",
                "source_identifier",
                "exact nine-digit base NIT",
                "source identifier only; no check-digit inference or canonical merge",
                citations=("supersociedades_siis",),
            ),
            "raz_n_social": _field(
                "Organization.source_name",
                "source_label",
                "literal source name and candidate search text",
                "name is a candidate selector, never an identity join key",
                citations=("supersociedades_siis",),
            ),
            "a_o_de_corte": _field(
                "Organization.observed_year",
                "period",
                "financial reporting cutoff year",
                "not incorporation date or current legal status",
                citations=("supersociedades_siis", "supersociedades_annex"),
            ),
            "ciiu": _field(
                "Organization.ciiu_literal",
                "classification_literal",
                "source CIIU literal retained without crosswalk",
                "revision and observed numeric/text representation remain unresolved",
                citations=("supersociedades_siis",),
                status="bounded_literal_only_unresolved_crosswalk",
            ),
            "departamento_domicilio": _field(
                "Organization.department_label",
                "geography_label",
                "source domicile department label",
                "not a versioned DIVIPOLA key",
                citations=("supersociedades_siis", "divipola"),
                status="label_only_not_joinable",
            ),
            "ciudad_domicilio": _field(
                "Organization.municipality_label",
                "geography_label",
                "optional literal source domicile city label used by the lookup and mapped to Organization.municipality_label",
                "not a versioned DIVIPOLA key and not safe for an automatic geography join",
                citations=("supersociedades_siis", "divipola"),
                status="bounded_literal_label_not_joinable",
            ),
            "ingresos_operacionales": _field(
                "CompanyFinancialObservation.operating_revenue",
                "excluded_financial_measure",
                "not read by the selected ontology mapping; retain only as a source-profile field until unit and scale are bound",
                "the source text has no bound currency, primitive unit, or scale; the official SIIS thousands-of-pesos note is not source-specific evidence for this 6cat column",
                citations=("supersociedades_siis",),
                status="excluded_unresolved_unit_scale",
            ),
            "ganancia_p_rdida": _field(
                "CompanyFinancialObservation.profit_loss",
                "excluded_financial_measure",
                "not read by the selected ontology mapping; retain only as a source-profile field until unit and scale are bound",
                "the source text has no bound currency, primitive unit, or scale; the official SIIS thousands-of-pesos note is not source-specific evidence for this 6cat column",
                citations=("supersociedades_siis",),
                status="excluded_unresolved_unit_scale",
            ),
            "total_activos": _field(
                "CompanyFinancialObservation.total_assets",
                "excluded_financial_measure",
                "not read by the selected ontology mapping; retain only as a source-profile field until unit and scale are bound",
                "the source text has no bound currency, primitive unit, or scale; the official SIIS thousands-of-pesos note is not source-specific evidence for this 6cat column",
                citations=("supersociedades_siis",),
                status="excluded_unresolved_unit_scale",
            ),
            "total_pasivos": _field(
                "CompanyFinancialObservation.total_liabilities",
                "excluded_financial_measure",
                "not read by the selected ontology mapping; retain only as a source-profile field until unit and scale are bound",
                "the source text has no bound currency, primitive unit, or scale; the official SIIS thousands-of-pesos note is not source-specific evidence for this 6cat column",
                citations=("supersociedades_siis",),
                status="excluded_unresolved_unit_scale",
            ),
            "total_patrimonio": _field(
                "CompanyFinancialObservation.total_equity",
                "excluded_financial_measure",
                "not read by the selected ontology mapping; retain only as a source-profile field until unit and scale are bound",
                "the source text has no bound currency, primitive unit, or scale; the official SIIS thousands-of-pesos note is not source-specific evidence for this 6cat column",
                citations=("supersociedades_siis",),
                status="excluded_unresolved_unit_scale",
            ),
        },
        "output_schema": {
            "default": [
                "nit",
                "name",
                "department_label",
                "municipality_label",
                "ciiu_literal",
                "source_year",
                "identifier_scheme",
                "identity_status",
            ]
        },
        "observation_grain": {
            "keys": ["source_observation", "source_reporting_year"],
            "output_keys": [
                "nit",
                "name",
                "department_label",
                "municipality_label",
                "ciiu_literal",
                "source_year",
                "identifier_scheme",
                "identity_status",
            ],
            "description": "one retained source observation; differing names or years remain separate",
            "uniqueness": "exact normalized observation tuple only; NIT/year is not a dedupe key",
        },
        "period": {
            "field": "a_o_de_corte",
            "kind": "calendar_year",
            "semantics_id": "financial_reporting_cutoff_year",
            "joinable": "same_semantics_and_effective_reporting_context_only",
        },
        "geography": {
            "fields": ["departamento_domicilio", "ciudad_domicilio"],
            "level": "source_domicile_labels",
            "key_kind": "source_label",
            "joinable": False,
            "reference_version_required": True,
        },
        "entity_identifier": {
            "kind": "source_identifier",
            "field": "nit",
            "scheme": "NIT_CO_BASE",
            "meaning": "nine-digit base NIT as reported by this publication",
            "canonical_entity": False,
            "safe_join": "exact reviewed NIT bridge with validity at event/reporting date and no conflict",
        },
        "measures": {},
        "null_policy": {
            "required": ["nit", "raz_n_social"],
            "optional": ["a_o_de_corte", "ciiu", "departamento_domicilio", "ciudad_domicilio"],
            "empty_required": "reject",
            "missing_optional": "retain_null_do_not_infer",
        },
        "documentation": ["supersociedades_siis", "supersociedades_annex", "divipola"],
        "unresolved": [
            "ciiu revision and crosswalk are not bound to this publication",
            "ingresos_operacionales, ganancia_p_rdida, total_activos, total_pasivos, and total_patrimonio are outside the selected ontology mapping and have unresolved source unit, currency, and scale",
            "the official SIIS thousands-of-pesos documentation does not bind the 6cat profile fields; no COP conversion is approved",
            "municipality_label is mapped as an optional literal but remains non-joinable without a reviewed geographic code and version",
            "sampled historical field profiles do not verify the current source revision",
        ],
        "materialization_evidence": [
            "normalized_schema_evidence",
            "decision_runtime_receipt",
        ],
    },
    "www.datos.gov.co:uejq-wxrr": {
        "contract_id": "eva-crop-supply/2",
        "mapping_id": "eva-crop-supply/2",
        "implementation": "packages/cpdi-source-socrata/src/cpdi_source_socrata/decision_reads.py",
        "tests": "packages/cpdi-source-socrata/tests/test_decision_reads.py",
        "projection_kind": "bounded_source_aggregate_recipe",
        "recipe_ids": ["crop-supply"],
        "source_fields": [
            "c_digo_dane_departamento",
            "a_o",
            "c_digo_del_cultivo",
            "cultivo",
            "estado_f_sico_del_cultivo",
            "ciclo_del_cultivo",
            "producci_n",
            "rea_cosechada",
        ],
        "field_roles": {
            "c_digo_dane_departamento": _field(
                "Geography.department_code",
                "geography_code",
                "department filter and output geography code",
                "normalize numeric/text observation to a two-digit DIVIPOLA code; retain version",
                citations=("divipola",),
                status="code_normalization_required",
            ),
            "a_o": _field(
                "IndicatorObservation.period",
                "period",
                "EVA reference year aggregated by the recipe, with cycle-dependent measure basis",
                "do not substitute periodo or a sale/payment date; transient-crop harvested area, "
                "production and yield use effective harvests from 2022 and plantings before 2022; "
                "permanent-crop basis remains unresolved; withhold the 2021-2022 percentage change",
                citations=("eva_methodology", "eva_source_metadata"),
                status="bounded_evaluation_period",
            ),
            "c_digo_del_cultivo": _field(
                "IndicatorObservation.crop_code",
                "dimension",
                "literal crop code in exact aggregate grain",
                "no product crosswalk is implied",
                citations=("eva_methodology",),
            ),
            "cultivo": _field(
                "IndicatorObservation.crop_label",
                "dimension",
                "literal crop label retained beside code",
                "label is not a cross-source product identity",
                citations=("eva_methodology",),
            ),
            "estado_f_sico_del_cultivo": _field(
                "IndicatorObservation.physical_state",
                "dimension",
                "literal physical-state dimension",
                "never sum across states without an explicit reviewed rule",
                citations=("eva_methodology",),
            ),
            "ciclo_del_cultivo": _field(
                "IndicatorObservation.cultivation_cycle",
                "dimension",
                "literal cultivation-cycle dimension",
                "never sum across cycles without an explicit reviewed rule",
                citations=("eva_methodology",),
            ),
            "producci_n": _field(
                "IndicatorObservation.production_tonnes",
                "measure",
                "source production summed only inside exact grain",
                "unit is tonnes with scale 1; missing values are withheld; retain the "
                "cycle/year-dependent basis and 2022 methodology break defined by period",
                citations=("eva_methodology", "eva_source_metadata"),
            ),
            "rea_cosechada": _field(
                "IndicatorObservation.harvested_hectares",
                "measure",
                "source harvested area summed only inside exact grain",
                "unit is hectares with scale 1; zero denominator yields null productivity; "
                "retain the cycle/year-dependent basis and 2022 methodology break defined by period",
                citations=("eva_methodology", "eva_source_metadata"),
            ),
        },
        "query_fields": {
            "records": "count(*)",
            "production_count": "count(producci_n)",
            "area_count": "count(rea_cosechada)",
            "yield_t_ha": "production_tonnes / harvested_hectares when denominator is positive",
        },
        "output_schema": {
            "crop-supply": [
                "kind",
                "year",
                "crop_code",
                "crop",
                "physical_state",
                "cycle",
                "records",
                "production_tonnes",
                "harvested_hectares",
                "production_count",
                "area_count",
                "yield_t_ha",
                "warnings",
            ]
        },
        "observation_grain": {
            "keys": [
                "department_code",
                "evaluation_year",
                "crop_code",
                "crop_label",
                "physical_state",
                "cultivation_cycle",
            ],
            "output_keys": ["year", "crop_code", "crop", "physical_state", "cycle"],
            "description": "department and EVA reference year, crop code/label, physical state, and "
            "cycle; transient-crop measures use plantings before 2022 and effective harvests from "
            "2022; permanent-crop measure basis is not inferred",
            "uniqueness": "source-native GROUP BY exact dimension list; duplicate normalized grain rejects",
        },
        "period": {
            "field": "a_o",
            "kind": "calendar_year",
            "semantics_id": "eva_evaluation_year",
            "joinable": "same_eva_period_semantics_only",
            "measure_basis": {
                "scope": ["production_tonnes", "harvested_hectares", "yield_t_ha"],
                "transient_crops_before_2022": "plantings_in_reference_period",
                "transient_crops_from_2022": "effective_harvests_in_reference_period",
                "permanent_crops": "unresolved",
                "cycle_code_crosswalk": "unresolved; retain literal cycle without classification",
            },
            "methodology_break": {
                "previous_year": 2021,
                "year": 2022,
                "change_percent": None,
                "comparison_status": "methodology_break",
                "warning": "EVA_2022_METHODOLOGY_BREAK",
                "scope": "all cycles conservatively withheld pending a reviewed cycle crosswalk",
                "retain_source_values": True,
            },
        },
        "geography": {
            "fields": ["c_digo_dane_departamento"],
            "level": "department",
            "key_kind": "divipola_code",
            "joinable": True,
            "reference_version_required": True,
        },
        "entity_identifier": {
            "kind": "none",
            "meaning": "no entity identifier is selected by the recipe",
            "canonical_entity": False,
        },
        "measures": {
            "records": {"unit": "record_count", "scale": 1, "currency": None, "nullable": False},
            "production_tonnes": {"unit": "tonne", "scale": 1, "currency": None, "nullable": True},
            "harvested_hectares": {
                "unit": "hectare",
                "scale": 1,
                "currency": None,
                "nullable": True,
            },
            "yield_t_ha": {
                "unit": "tonne_per_hectare",
                "scale": 1,
                "currency": None,
                "nullable": True,
                "derived": True,
            },
        },
        "null_policy": {
            "dimensions": "retain_null_in_exact_group; do not infer labels",
            "row_rules": [
                {
                    "when": ["production_count", "<", "records"],
                    "require_null": "production_tonnes",
                    "warning": "INCOMPLETE_PRODUCTION_TONNES_WITHHELD",
                },
                {
                    "when": ["area_count", "<", "records"],
                    "require_null": "harvested_hectares",
                    "warning": "INCOMPLETE_HARVESTED_HECTARES_WITHHELD",
                },
                {
                    "when": ["harvested_hectares", "<=", 0],
                    "require_null": "yield_t_ha",
                    "warning": None,
                },
            ],
            "empty_period": "retain_empty_period; never invent zero groups",
        },
        "documentation": ["eva_methodology", "eva_source_metadata", "divipola"],
        "unresolved": [
            "the separate periodo field is not selected; permanent-crop measure basis and exact "
            "cycle-code classification require evidence before exempting any 2021-2022 comparison",
            "crop-state, cycle, and product crosswalk codelists remain literal-only",
            "mixed numeric/text department-code evidence requires a code-preserving normalization",
            "current source revision and full-population semantic completeness are unverified",
        ],
        "materialization_evidence": ["decision_service_receipt", "decision_runtime_receipt"],
    },
    "www.datos.gov.co:thwd-ivmp": {
        "contract_id": "rnt-registration-cohort/1",
        "mapping_id": "rnt-registration-cohort/1",
        "implementation": "packages/cpdi-source-socrata/src/cpdi_source_socrata/decision_reads.py",
        "tests": "packages/cpdi-source-socrata/tests/test_decision_reads.py",
        "projection_kind": "bounded_source_aggregate_recipe",
        "recipe_ids": ["tourism-register"],
        "source_fields": ["cod_dpto", "ano", "categoria", "estado_rnt", "codigo_rnt"],
        "field_roles": {
            "cod_dpto": _field(
                "Geography.department_code",
                "geography_code",
                "department filter and output geography code",
                "numeric source value must be normalized to a versioned two-digit DIVIPOLA code",
                citations=("divipola",),
                status="code_normalization_required",
            ),
            "ano": _field(
                "IndicatorObservation.period",
                "period",
                "reported RNT registration-year field used by the recipe",
                "treat as a descriptive cohort field; do not present as annual active stock",
                citations=("rnt_registry", "rnt_regulation"),
                status="bounded_cohort_semantics",
            ),
            "categoria": _field(
                "IndicatorObservation.category",
                "dimension",
                "literal RNT category group",
                "category is a registry attribute, not a CIIU or demand category",
                citations=("rnt_regulation",),
            ),
            "estado_rnt": _field(
                "IndicatorObservation.registration_status",
                "dimension",
                "literal current/reporting registration status group",
                "state is retained; it is not a legal conclusion or historical stock measure",
                citations=("rnt_registry", "rnt_regulation"),
            ),
            "codigo_rnt": _field(
                "IndicatorObservation.registrations",
                "aggregation_identifier",
                "count distinct RNT numbers inside each exact group",
                "RNT is a registration identifier, not a canonical legal-entity identifier",
                citations=("rnt_registry",),
            ),
        },
        "query_fields": {"records": "count(*)", "registrations": "count(distinct codigo_rnt)"},
        "output_schema": {
            "tourism-register": [
                "kind",
                "year",
                "category",
                "registration_status",
                "records",
                "registrations",
                "warnings",
            ]
        },
        "observation_grain": {
            "keys": [
                "department_code",
                "reported_registration_year",
                "category",
                "registration_status",
            ],
            "output_keys": ["year", "category", "registration_status"],
            "description": "department, reported registration year, category, and observed status",
            "uniqueness": "source-native GROUP BY exact dimension list; registrations are distinct only within group",
        },
        "period": {
            "field": "ano",
            "kind": "calendar_year",
            "semantics_id": "rnt_reported_registration_year",
            "joinable": "same_rnt_period_semantics_only",
        },
        "geography": {
            "fields": ["cod_dpto"],
            "level": "department",
            "key_kind": "divipola_code",
            "joinable": True,
            "reference_version_required": True,
        },
        "entity_identifier": {
            "kind": "aggregation_key_only",
            "field": "codigo_rnt",
            "scheme": "RNT_REGISTRATION_NUMBER",
            "meaning": "source registration number used only for distinct counting within a group",
            "canonical_entity": False,
        },
        "measures": {
            "records": {"unit": "record_count", "scale": 1, "currency": None, "nullable": False},
            "registrations": {
                "unit": "distinct_rnt_registration_count",
                "scale": 1,
                "currency": None,
                "nullable": False,
            },
        },
        "null_policy": {
            "dimensions": "retain_null_group labels; do not fill from names or parent geography",
            "identifiers": "count(distinct) follows source null behavior; no legal entity inference",
            "empty_period": "retain_empty_period; never invent zero groups",
        },
        "documentation": ["rnt_registry", "rnt_regulation", "divipola"],
        "unresolved": [
            "ano is not independently proven to be a complete historical cohort across revisions",
            "the current snapshot and annual renewal state must not be turned into active-stock growth",
            "RNT numbers have no approved legal-entity bridge in this contract",
            "current source revision and full-population semantic completeness are unverified",
        ],
        "materialization_evidence": ["decision_service_receipt", "decision_runtime_receipt"],
    },
    "www.datos.gov.co:jbjy-vk9h": {
        "contract_id": "secop2-buyer-contract-aggregates/1",
        "mapping_id": "secop2-buyer-contract-aggregates/1",
        "implementation": "packages/cpdi-source-socrata/src/cpdi_source_socrata/decision_reads.py",
        "tests": "packages/cpdi-source-socrata/tests/test_decision_reads.py",
        "projection_kind": "bounded_source_aggregate_recipe",
        "recipe_ids": ["public-contracts", "procurement-methods", "procurement-sectors"],
        "source_fields": [
            "departamento",
            "fecha_de_firma",
            "tipo_de_contrato",
            "modalidad_de_contratacion",
            "sector",
            "id_contrato",
            "valor_del_contrato",
        ],
        "field_roles": {
            "departamento": _field(
                "Geography.buyer_department_label",
                "geography_label",
                "buyer department source label used for the bounded filter",
                "not a versioned DIVIPOLA key and not place of contract execution",
                citations=("secop_dataset", "secop_public_search", "divipola"),
                status="label_only_not_joinable",
            ),
            "fecha_de_firma": _field(
                "ProcurementContract.signature_period",
                "period",
                "half-open calendar-year filter on signature date",
                "not payment, execution, publication, or supplier-revenue time",
                citations=("secop_public_search",),
            ),
            "tipo_de_contrato": _field(
                "IndicatorObservation.contract_type",
                "dimension",
                "literal contract-type grouping for public-contracts",
                "not supplier industry or a compliance judgment",
                citations=("secop_public_search",),
            ),
            "modalidad_de_contratacion": _field(
                "IndicatorObservation.procurement_method",
                "dimension",
                "literal procurement-method grouping",
                "direct contracting is not itself an irregularity finding",
                citations=("secop_public_search",),
            ),
            "sector": _field(
                "IndicatorObservation.buyer_sector",
                "dimension",
                "literal buyer-sector grouping",
                "not supplier CIIU or product-sector crosswalk",
                citations=("secop_dataset", "secop_public_search"),
            ),
            "id_contrato": _field(
                "IndicatorObservation.contracts",
                "aggregation_identifier",
                "count distinct contract identifiers inside each group",
                "contract identifier is not a supplier or legal-entity identifier",
                citations=("secop_public_search",),
            ),
            "valor_del_contrato": _field(
                "IndicatorObservation.value_cop",
                "measure",
                "sum nominal registered contract amount only when IDs and values are complete",
                "COP and scale 1 are a bounded product contract; no payment or revenue inference",
                citations=("secop_dataset", "secop_public_search"),
                status="bounded_currency_contract_requires_explicit_token",
            ),
        },
        "query_fields": {
            "records": "count(*)",
            "contracts": "count(distinct id_contrato)",
            "value_cop": "sum(valor_del_contrato)",
            "value_count": "count(valor_del_contrato)",
        },
        "output_schema": {
            recipe_id: [
                "kind",
                "year",
                dimension,
                "records",
                "contracts",
                "value_cop",
                "value_count",
                "warnings",
            ]
            for recipe_id, dimension in (
                ("public-contracts", "category"),
                ("procurement-methods", "procurement_method"),
                ("procurement-sectors", "buyer_sector"),
            )
        },
        "observation_grain": {
            "keys": ["buyer_department_label", "signature_year", "recipe_dimension"],
            "output_keys_by_recipe": {
                "public-contracts": ["year", "category"],
                "procurement-methods": ["year", "procurement_method"],
                "procurement-sectors": ["year", "buyer_sector"],
            },
            "description": "buyer department label and signature year grouped by one released literal dimension",
            "uniqueness": "source-native GROUP BY selected dimension; duplicate normalized grain rejects",
        },
        "period": {
            "field": "fecha_de_firma",
            "kind": "half_open_calendar_year",
            "semantics_id": "secop_contract_signature_year",
            "joinable": "same_signature_period_semantics_only",
        },
        "geography": {
            "fields": ["departamento"],
            "level": "buyer_department",
            "key_kind": "source_label",
            "joinable": False,
            "reference_version_required": True,
        },
        "entity_identifier": {
            "kind": "aggregation_key_only",
            "field": "id_contrato",
            "scheme": "SECOP_CONTRACT_ID",
            "meaning": "contract identifier used only for within-group distinct counting",
            "canonical_entity": False,
            "excluded_provider_field": "codigo_proveedor",
        },
        "measures": {
            "records": {"unit": "record_count", "scale": 1, "currency": None, "nullable": False},
            "contracts": {
                "unit": "distinct_contract_count",
                "scale": 1,
                "currency": None,
                "nullable": False,
            },
            "value_cop": {
                "unit": "currency_amount",
                "scale": 1,
                "currency": "COP",
                "nullable": True,
                "currency_evidence_status": "bounded_recipe_contract_not_source_field",
            },
        },
        "null_policy": {
            "dimensions": "retain_null_group labels; do not infer buyer or supplier categories",
            "row_rules": [
                {
                    "when": ["records", "!=", "contracts"],
                    "require_null": "value_cop",
                    "warning": "DUPLICATE_OR_MISSING_CONTRACT_ID_VALUE_WITHHELD",
                },
                {
                    "when": ["value_count", "<", "records"],
                    "require_null": "value_cop",
                    "warning": "INCOMPLETE_VALUE_COP_WITHHELD",
                },
            ],
            "empty_period": "retain_empty_period; never invent zero groups",
        },
        "documentation": ["secop_dataset", "secop_public_search", "divipola"],
        "unresolved": [
            "departamento is a buyer label without a versioned DIVIPOLA code and is not joinable",
            "COP scale is a bounded recipe requirement, not a source currency field proof",
            "contract-ID and value completeness must be checked per aggregate before value use",
            "provider code is excluded; no supplier or legal-entity join is enabled",
            "current source revision and full-population semantic completeness are unverified",
        ],
        "materialization_evidence": ["decision_service_receipt", "decision_runtime_receipt"],
    },
}


def _input_relpath(path: Path, repo_root: Path) -> str:
    return path.resolve().relative_to(repo_root.resolve()).as_posix()


def _load_release_inputs(data_root: Path) -> dict[str, Any]:
    paths = _input_paths(data_root)
    missing = [key for key, path in paths.items() if not path.is_file()]
    if missing:
        raise FileNotFoundError("SEMANTIC_INPUT_MISSING:" + ",".join(sorted(missing)))

    ontology = _read_json(paths["ontology_mappings"])
    mappings = {
        row["source_identity"]: row
        for row in ontology.get("mappings", [])
        if isinstance(row, dict) and isinstance(row.get("source_identity"), str)
    }
    coverage = {
        row["source_identity"]: row
        for row in _read_jsonl_gz(paths["ontology_coverage"])
        if isinstance(row.get("source_identity"), str)
    }
    resource_rows = {
        row["source_identity"]: row
        for row in _read_jsonl_gz(paths["source_resource_ledger"])
        if isinstance(row.get("source_identity"), str)
        and row["source_identity"] in SELECTED_IDENTITIES
    }
    field_rows: dict[str, dict[str, dict[str, Any]]] = {}
    for row in _read_jsonl_gz(paths["source_field_ledger"]):
        identity = row.get("source_identity")
        name = row.get("api_field_name")
        if identity in SELECTED_IDENTITIES and isinstance(name, str):
            field_rows.setdefault(identity, {})[name] = row

    for identity in SELECTED_IDENTITIES:
        spec = RESOURCE_SPECS[identity]
        resource = resource_rows.get(identity)
        mapping = mappings.get(identity)
        mapped = coverage.get(identity)
        fields = field_rows.get(identity, {})
        if resource is None or mapping is None or mapped is None:
            raise ContractBundleError(f"SEMANTIC_RESOURCE_EVIDENCE_MISSING:{identity}")
        if resource.get("current_inventory_present") is not True:
            raise ContractBundleError(f"SEMANTIC_RESOURCE_NOT_CURRENT_IN_INVENTORY:{identity}")
        if resource.get("semantic_auto_promoted") is not False:
            raise ContractBundleError(f"SEMANTIC_INPUT_AUTO_PROMOTED:{identity}")
        if resource.get("review_required") is not True or mapped.get("review_required") is not True:
            raise ContractBundleError(f"SEMANTIC_INPUT_REVIEW_GATE_MISSING:{identity}")
        if mapped.get("workflow_status") != "executable_projection":
            raise ContractBundleError(f"SEMANTIC_INPUT_PROJECTION_STATUS_INVALID:{identity}")
        expected_count = resource.get("current_declared_field_count")
        if expected_count != len(fields):
            raise ContractBundleError(f"SEMANTIC_FIELD_COUNT_MISMATCH:{identity}")
        if set(resource.get("field_keys", ())) != {
            row.get("source_field_key_sha256") for row in fields.values()
        }:
            raise ContractBundleError(f"SEMANTIC_FIELD_KEY_SET_MISMATCH:{identity}")
        for name, row in fields.items():
            if row.get("source_field_key_sha256") != hashlib.sha256(name.encode()).hexdigest():
                raise ContractBundleError(f"SEMANTIC_FIELD_KEY_HASH_INVALID:{identity}:{name}")
            if row.get("catalog_record_sha256") != resource.get("catalog_record_sha256"):
                raise ContractBundleError(f"SEMANTIC_FIELD_CATALOG_HASH_MISMATCH:{identity}:{name}")
        if not set(spec["source_fields"]).issubset(fields):
            missing_fields = sorted(set(spec["source_fields"]) - set(fields))
            raise ContractBundleError(
                f"SEMANTIC_PROJECTION_FIELDS_MISSING:{identity}:{','.join(missing_fields)}"
            )

    repo_root = _repo_root_from_data(data_root)
    input_hashes = {_input_relpath(path, repo_root): sha256_file(path) for path in paths.values()}
    return {
        "paths": paths,
        "ontology": ontology,
        "mappings": mappings,
        "coverage": coverage,
        "resources": resource_rows,
        "fields": field_rows,
        "input_hashes": input_hashes,
        "repo_root": repo_root,
    }


def _citation_record(citation_id: str) -> dict[str, Any]:
    value = dict(OFFICIAL_DOCUMENTATION[citation_id])
    value["citation_id"] = citation_id
    value["citation_sha256"] = canonical_json_hash(value)
    return value


def _field_audit_rows(inputs: Mapping[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for identity in SELECTED_IDENTITIES:
        spec = RESOURCE_SPECS[identity]
        for name, evidence in sorted(inputs["fields"][identity].items()):
            role = spec["field_roles"].get(name)
            if role is None:
                role = {
                    "target": None,
                    "role": "excluded_source_field",
                    "use": "not read by the released projection",
                    "reason": "outside the exact source-to-product projection contract",
                    "citations": [],
                    "status": "excluded_from_projection_scope",
                }
            records.append(
                {
                    "schema_version": SCHEMA_VERSION,
                    "source_identity": identity,
                    "dataset_id": identity.rsplit(":", 1)[-1],
                    "api_field_name": name,
                    "source_field_key_sha256": evidence["source_field_key_sha256"],
                    "binding_evidence_sha256": evidence.get("binding_evidence_sha256"),
                    "field_record_sha256": canonical_json_hash(evidence),
                    "catalog_record_sha256": evidence.get("catalog_record_sha256"),
                    "declared_type": evidence.get("declared_type"),
                    "observed_type": evidence.get("observed_type"),
                    "observed_type_counts": evidence.get("observed_type_counts", {}),
                    "sample_rows_observed": evidence.get("row_sample_count"),
                    "null_fraction": evidence.get("field_null_fraction"),
                    "distinct_value_count": evidence.get("field_distinct_value_count"),
                    "field_decision": "used_in_bounded_projection"
                    if name in spec["source_fields"]
                    else "excluded",
                    "target": role["target"],
                    "role": role["role"],
                    "use": role["use"],
                    "reason": role["reason"],
                    "status": role["status"],
                    "documentation_citations": list(role["citations"]),
                    "historical_profile_only": True,
                    "current_revision_verified": False,
                    "raw_rows_retained": False,
                }
            )
    return records


def _evidence_ref(path_key: str, inputs: Mapping[str, Any]) -> dict[str, str]:
    path = inputs["paths"][path_key]
    repo_root = inputs["repo_root"]
    return {
        "path": _input_relpath(path, repo_root),
        "sha256": inputs["input_hashes"][_input_relpath(path, repo_root)],
    }


def _make_contract(identity: str, inputs: Mapping[str, Any]) -> dict[str, Any]:
    spec = RESOURCE_SPECS[identity]
    resource = inputs["resources"][identity]
    field_records = inputs["fields"][identity]
    selected = spec["source_fields"]
    selected_bindings = {
        name: {
            "source_field_key_sha256": field_records[name]["source_field_key_sha256"],
            "binding_evidence_sha256": field_records[name].get("binding_evidence_sha256"),
            "field_record_sha256": canonical_json_hash(field_records[name]),
        }
        for name in selected
    }
    mapping = inputs["mappings"][identity]
    contract: dict[str, Any] = {
        "contract_id": spec["contract_id"],
        "schema_version": SCHEMA_VERSION,
        "source_identity": identity,
        "dataset_id": identity.rsplit(":", 1)[-1],
        "mapping_id": spec["mapping_id"],
        "mapping_state": mapping.get("state"),
        "projection_kind": spec["projection_kind"],
        "implementation": spec["implementation"],
        "tests": spec["tests"],
        "recipe_ids": spec.get("recipe_ids", []),
        "scope": "bounded_source_to_product_projection_only",
        "whole_resource_semantic_approval": False,
        "semantic_auto_promoted": False,
        "evidence": {
            "source_resource_record_sha256": canonical_json_hash(resource),
            "catalog_record_sha256": resource["catalog_record_sha256"],
            "resource_binding_evidence_sha256": resource.get("binding_evidence_sha256"),
            "source_schema_field_set_sha256": canonical_json_hash(sorted(field_records)),
            "selected_field_set_sha256": canonical_json_hash(sorted(selected)),
            "selected_fields": selected_bindings,
            "historical_profile_only": True,
            "current_revision_verified": False,
            "schema_revision_status": resource.get("schema_revision_status"),
            "schema_revision_uncertain": resource.get("schema_revision_uncertain"),
            "sample_rows_observed": resource.get("row_sample_count"),
        },
        "projection": {
            "source_fields": selected,
            "field_roles": {name: spec["field_roles"][name] for name in selected},
            "query_fields": spec.get("query_fields", {}),
            "output_schema": spec["output_schema"],
            "observation_grain": spec["observation_grain"],
            "period": spec["period"],
            "geography": spec["geography"],
            "entity_identifier": spec["entity_identifier"],
            "measures": spec["measures"],
            "null_policy": spec["null_policy"],
            "join_policy": {
                "name_only": "reject",
                "currency_mismatch": "reject",
                "period_semantics_mismatch": "reject",
                "geography_level_or_key_mismatch": "reject",
                "many_to_one_requires_unique_right_key": True,
                "canonical_entity_merge": "not_created_by_this_contract",
            },
        },
        "documentation": [_citation_record(item) for item in spec["documentation"]],
        "unresolved": list(spec["unresolved"]),
        "materialization_evidence": [
            {
                "kind": key,
                **_evidence_ref(key, inputs),
                "raw_rows_or_evidence_bodies_retained_in_receipt": False,
            }
            for key in spec["materialization_evidence"]
        ],
    }
    if identity == "www.datos.gov.co:6cat-2gcs":
        mapping_fields = {
            source
            for mapping_field in mapping.get("fields", [])
            if isinstance(mapping_field, Mapping)
            for source in str(mapping_field.get("source", "")).split(",")
            if source
        }
        missing_implementation_fields = sorted(set(spec["source_fields"]) - mapping_fields)
        contract["reconciliation"] = {
            "implementation_fields": list(spec["source_fields"]),
            "current_mapping_fields": sorted(mapping_fields),
            "ontology_mapping_missing_implementation_field": missing_implementation_fields,
            "status": "reconciled"
            if not missing_implementation_fields
            else "mapping_reconciliation_required",
            "action": (
                "none"
                if not missing_implementation_fields
                else "main_must_reconcile_mapping_before_treating_the_field_as_globally_approved"
            ),
        }
        contract["finance_boundary"] = {
            "status": "excluded_from_selected_ontology_mapping",
            "source_fields": list(SUPERSOC_FINANCE_FIELDS),
            "present_in_ontology_mapping": {
                name: name in mapping_fields for name in SUPERSOC_FINANCE_FIELDS
            },
            "implementation_source": _evidence_ref("company_profile_source", inputs),
            "implementation_tests": _evidence_ref("company_profile_tests", inputs),
            "source_specific_unit_scale_evidence": {
                "status": "not_found_in_retained_source_description_or_field_metadata",
                "checked_inputs": [
                    _evidence_ref("source_resource_ledger", inputs),
                    _evidence_ref("source_field_ledger", inputs),
                    _evidence_ref("normalized_schema_evidence", inputs),
                ],
                "network_used": False,
            },
            "source_field_bindings": {
                name: {
                    "source_field_key_sha256": field_records[name]["source_field_key_sha256"],
                    "binding_evidence_sha256": field_records[name].get("binding_evidence_sha256"),
                    "field_record_sha256": canonical_json_hash(field_records[name]),
                }
                for name in SUPERSOC_FINANCE_FIELDS
            },
            "primitive_contract": {
                "value_type": "source_numeric_literal_projection",
                "numeric_parsing": "syntax_only_no_locale_or_unit_inference",
                "unit": "source_unit_unspecified",
                "currency": None,
                "scale": None,
                "scale_factor": None,
                "semantic_status": "unresolved_source_unit_scale",
                "source_literal_preserved": True,
                "safe_for_currency_display": False,
                "safe_for_aggregation": False,
            },
            "official_documentation_context": {
                "citation_id": "supersociedades_siis",
                "reported_unit": "peso",
                "reported_currency": "COP",
                "reported_scale": 1000,
                "status": "documentation_only_not_bound_to_6cat",
                "reason": "the official SIIS note describes its financial-report presentation, not this 6cat profile field set or revision",
            },
            "safe_use": "retain source observation and source literal; do not label as COP, multiply by 1000, aggregate, or compare across sources",
            "unresolved": [
                "6cat financial columns do not carry a source-specific currency or scale binding in retained evidence",
                "the official SIIS thousands-of-pesos note is not sufficient to bind this 6cat profile publication",
                "a reviewed field-level source revision and unit contract are required before financial display or aggregation",
            ],
        }
    return contract


def _reference_fact(contract: Mapping[str, Any]) -> dict[str, Any]:
    projection = contract["projection"]
    geography = projection["geography"]
    period = projection["period"]
    entity = projection["entity_identifier"]
    measures = {
        name: {
            "value": None if detail.get("nullable") else 1,
            "unit": detail["unit"],
            "scale": detail["scale"],
            "currency": detail.get("currency"),
        }
        for name, detail in projection.get("measures", {}).items()
    }
    if geography["key_kind"] == "divipola_code":
        geo = {
            "level": geography["level"],
            "key_kind": "divipola_code",
            "code": "05",
            "reference_version": "divipola-2025",
        }
    else:
        geo = {
            "level": geography["level"],
            "key_kind": "source_label",
            "label": "synthetic source label",
            "reference_version": None,
        }
    identifier = None
    if entity["kind"] == "source_identifier":
        identifier = {"kind": "source_identifier", "scheme": entity["scheme"], "value": "900123456"}
    return {
        "source_identity": contract["source_identity"],
        "source_fields": list(projection["source_fields"]),
        "evidence": {
            "catalog_record_sha256": contract["evidence"]["catalog_record_sha256"],
            "selected_field_binding_sha256": {
                name: value["binding_evidence_sha256"]
                for name, value in contract["evidence"]["selected_fields"].items()
            },
        },
        "grain": {"keys": list(projection["observation_grain"]["keys"])},
        "period": {"kind": period["kind"], "semantics_id": period["semantics_id"], "value": 2024},
        "geography": geo,
        "entity_identifier": identifier,
        "measures": measures,
        "currency": next(
            (
                detail.get("currency")
                for detail in projection.get("measures", {}).values()
                if detail.get("currency")
            ),
            None,
        ),
    }


def _contract_for(bundle_or_contract: Any, contract_id: str | None = None) -> Mapping[str, Any]:
    if isinstance(bundle_or_contract, SemanticContractBundle):
        if contract_id is None:
            raise ValueError("CONTRACT_ID_REQUIRED")
        return bundle_or_contract.contract(contract_id)
    if isinstance(bundle_or_contract, Mapping):
        return bundle_or_contract
    raise TypeError("CONTRACT_MAPPING_REQUIRED")


def validate_projection(
    bundle_or_contract: Any,
    contract_id: str | Mapping[str, Any],
    fact: Mapping[str, Any] | None = None,
) -> ValidationResult:
    """Validate one source-bound fact envelope against a projection contract."""

    if isinstance(contract_id, Mapping):
        contract = _contract_for(bundle_or_contract)
        fact_value = contract_id
    else:
        contract = _contract_for(bundle_or_contract, contract_id)
        if fact is None:
            raise ValueError("FACT_REQUIRED")
        fact_value = fact
    projection = contract["projection"]
    issues: list[dict[str, str]] = []

    for key in _FORBIDDEN_CONTENT_KEYS:
        if key in fact_value and fact_value[key] not in (None, [], {}):
            issues.append(
                _issue(
                    "RAW_CONTENT_NOT_ALLOWED",
                    key,
                    "raw source content is not part of a fact envelope",
                )
            )
    if fact_value.get("source_identity") != contract["source_identity"]:
        issues.append(
            _issue(
                "SOURCE_IDENTITY_MISMATCH",
                "source_identity",
                "source identity is not the contract identity",
            )
        )

    expected_fields = set(projection["source_fields"])
    actual_fields = fact_value.get("source_fields")
    if not isinstance(actual_fields, list) or set(actual_fields) != expected_fields:
        issues.append(
            _issue(
                "SOURCE_FIELD_SET_MISMATCH",
                "source_fields",
                "exact selected source fields are required",
            )
        )

    evidence = fact_value.get("evidence")
    if not isinstance(evidence, Mapping):
        issues.append(
            _issue(
                "EVIDENCE_BINDING_REQUIRED",
                "evidence",
                "field and catalog evidence bindings are required",
            )
        )
    else:
        if evidence.get("catalog_record_sha256") != contract["evidence"]["catalog_record_sha256"]:
            issues.append(
                _issue(
                    "CATALOG_EVIDENCE_MISMATCH",
                    "evidence.catalog_record_sha256",
                    "catalog evidence is not pinned",
                )
            )
        expected_bindings = {
            name: value["binding_evidence_sha256"]
            for name, value in contract["evidence"]["selected_fields"].items()
        }
        if evidence.get("selected_field_binding_sha256") != expected_bindings:
            issues.append(
                _issue(
                    "FIELD_EVIDENCE_MISMATCH",
                    "evidence.selected_field_binding_sha256",
                    "selected field evidence is not pinned",
                )
            )
    if fact_value.get("current_revision_verified") is True:
        issues.append(
            _issue(
                "CURRENT_REVISION_UNVERIFIED",
                "current_revision_verified",
                "the sidecar only binds historical profile evidence",
            )
        )

    grain = fact_value.get("grain")
    expected_grain = projection["observation_grain"]["keys"]
    if not isinstance(grain, Mapping) or grain.get("keys") != expected_grain:
        issues.append(
            _issue(
                "GRAIN_MISMATCH",
                "grain.keys",
                "observation grain must match the released projection",
            )
        )

    period = fact_value.get("period")
    expected_period = projection["period"]
    if not isinstance(period, Mapping):
        issues.append(_issue("PERIOD_REQUIRED", "period", "period semantics are required"))
    else:
        for key in ("kind", "semantics_id"):
            if period.get(key) != expected_period[key]:
                issues.append(
                    _issue(
                        "PERIOD_SEMANTICS_MISMATCH",
                        f"period.{key}",
                        "period semantics are not compatible",
                    )
                )

    geography = fact_value.get("geography")
    expected_geo = projection["geography"]
    if not isinstance(geography, Mapping):
        issues.append(
            _issue(
                "GEOGRAPHY_REQUIRED", "geography", "geography level and key meaning are required"
            )
        )
    else:
        if geography.get("level") != expected_geo["level"]:
            issues.append(
                _issue(
                    "GEOGRAPHY_LEVEL_MISMATCH",
                    "geography.level",
                    "geography level is not the contract level",
                )
            )
        if geography.get("key_kind") != expected_geo["key_kind"]:
            issues.append(
                _issue(
                    "GEOGRAPHY_KEY_KIND_MISMATCH",
                    "geography.key_kind",
                    "geography key meaning is not the contract key",
                )
            )
        if expected_geo["key_kind"] == "divipola_code":
            if not geography.get("code") or not geography.get("reference_version"):
                issues.append(
                    _issue(
                        "GEOGRAPHY_VERSION_REQUIRED",
                        "geography",
                        "code and reference version are required",
                    )
                )
        elif geography.get("reference_version"):
            issues.append(
                _issue(
                    "GEOGRAPHY_REFERENCE_UNPROVEN",
                    "geography.reference_version",
                    "source labels do not establish a reference join",
                )
            )

    expected_entity = projection["entity_identifier"]
    actual_entity = fact_value.get("entity_identifier")
    if expected_entity["kind"] == "none" and actual_entity is not None:
        issues.append(
            _issue(
                "UNDECLARED_ENTITY_IDENTIFIER",
                "entity_identifier",
                "this projection has no entity identifier",
            )
        )
    elif expected_entity["kind"] == "source_identifier":
        if not isinstance(actual_entity, Mapping):
            issues.append(
                _issue(
                    "ENTITY_IDENTIFIER_REQUIRED",
                    "entity_identifier",
                    "the exact source identifier is required",
                )
            )
        else:
            if actual_entity.get("kind") == "name_only" or actual_entity.get("scheme") == "NAME":
                issues.append(
                    _issue(
                        "NAME_ONLY_JOIN", "entity_identifier", "names cannot be an entity join key"
                    )
                )
            if actual_entity.get("scheme") != expected_entity.get("scheme"):
                issues.append(
                    _issue(
                        "ENTITY_SCHEME_MISMATCH",
                        "entity_identifier.scheme",
                        "identifier scheme is not the contract scheme",
                    )
                )
    elif actual_entity is not None and isinstance(actual_entity, Mapping):
        if actual_entity.get("kind") in {"name_only", "name", "canonical_entity"}:
            issues.append(
                _issue("NAME_ONLY_JOIN", "entity_identifier", "names cannot be an entity join key")
            )
        else:
            issues.append(
                _issue(
                    "ENTITY_IDENTIFIER_NOT_JOINABLE",
                    "entity_identifier",
                    "aggregation identifiers are not canonical entities",
                )
            )

    actual_measures = fact_value.get("measures", {})
    if not isinstance(actual_measures, Mapping):
        issues.append(_issue("MEASURES_REQUIRED", "measures", "measure metadata is required"))
    else:
        for name, expected in projection.get("measures", {}).items():
            actual = actual_measures.get(name)
            if not isinstance(actual, Mapping):
                issues.append(
                    _issue(
                        "MEASURE_METADATA_REQUIRED",
                        f"measures.{name}",
                        "unit, scale, and currency are required",
                    )
                )
                continue
            for key in ("unit", "scale", "currency"):
                if actual.get(key) != expected.get(key):
                    code = "CURRENCY_MISMATCH" if key == "currency" else "UNIT_OR_SCALE_MISMATCH"
                    issues.append(
                        _issue(
                            code,
                            f"measures.{name}.{key}",
                            "measure metadata is not contract-compatible",
                        )
                    )

    if fact_value.get("canonical_entity") is True:
        issues.append(
            _issue(
                "CANONICAL_ENTITY_UNPROVEN",
                "canonical_entity",
                "the projection cannot create a canonical entity",
            )
        )
    return _result(issues)


def validate_financial_primitive(
    bundle_or_contract: Any,
    field_name: str,
    primitive: Mapping[str, Any],
) -> ValidationResult:
    """Validate the fail-closed unit/scale envelope for 6cat finance fields.

    The selected ontology projection does not include these fields.  This API
    exists so a consumer can preserve the existing source observation without
    accidentally turning a parsed decimal into a claimed COP amount.
    """

    contract = _contract_for(bundle_or_contract)
    boundary = contract.get("finance_boundary")
    issues: list[dict[str, str]] = []
    if not isinstance(boundary, Mapping):
        return _result(
            [
                _issue(
                    "FINANCE_BOUNDARY_UNDECLARED",
                    "finance_boundary",
                    "the contract does not declare a finance boundary",
                )
            ]
        )
    expected_fields = set(boundary.get("source_fields", ()))
    if field_name not in expected_fields:
        issues.append(
            _issue(
                "FINANCE_FIELD_NOT_IN_BOUNDARY",
                "field_name",
                "the field is not an explicitly bounded finance field",
            )
        )
    if not isinstance(primitive, Mapping):
        return _result(
            [
                *issues,
                _issue(
                    "FINANCE_PRIMITIVE_REQUIRED",
                    "primitive",
                    "finance metadata must be an object",
                ),
            ]
        )
    forbidden = {"value", "source_value", "raw_value", "source_literal"}
    if any(key in primitive and primitive[key] not in (None, "") for key in forbidden):
        issues.append(
            _issue(
                "RAW_CONTENT_NOT_ALLOWED",
                "primitive",
                "the finance boundary carries metadata only, not a source value",
            )
        )
    expected = boundary["primitive_contract"]
    if primitive.get("source_field") != field_name:
        issues.append(
            _issue(
                "FINANCE_FIELD_MISMATCH",
                "primitive.source_field",
                "the primitive field does not match the requested source field",
            )
        )
    for key in (
        "value_type",
        "numeric_parsing",
        "unit",
        "currency",
        "scale",
        "scale_factor",
        "semantic_status",
        "source_literal_preserved",
        "safe_for_currency_display",
        "safe_for_aggregation",
    ):
        if primitive.get(key) != expected.get(key):
            code = (
                "FINANCE_UNIT_UNPROVEN"
                if key in {"unit", "currency", "scale", "scale_factor"}
                else "FINANCE_METADATA_MISMATCH"
            )
            issues.append(
                _issue(
                    code,
                    f"primitive.{key}",
                    "finance unit/scale metadata is not the fail-closed contract",
                )
            )
    expected_binding = boundary["source_field_bindings"].get(field_name)
    evidence = primitive.get("evidence")
    if not isinstance(expected_binding, Mapping) or not isinstance(evidence, Mapping):
        issues.append(
            _issue(
                "FINANCE_EVIDENCE_REQUIRED",
                "primitive.evidence",
                "finance field evidence binding is required",
            )
        )
    elif dict(evidence) != {
        "catalog_record_sha256": contract["evidence"]["catalog_record_sha256"],
        "field_binding_sha256": expected_binding["binding_evidence_sha256"],
        "field_record_sha256": expected_binding["field_record_sha256"],
    }:
        issues.append(
            _issue(
                "FINANCE_EVIDENCE_MISMATCH",
                "primitive.evidence",
                "finance field evidence is not pinned",
            )
        )
    if boundary.get("status") != "excluded_from_selected_ontology_mapping":
        issues.append(
            _issue(
                "FINANCE_BOUNDARY_STATUS_INVALID",
                "finance_boundary.status",
                "finance fields must remain outside the selected ontology mapping",
            )
        )
    return _result(issues)


def _row_output_fields(contract: Mapping[str, Any], recipe_id: str | None) -> list[str]:
    schemas = contract["projection"]["output_schema"]
    if recipe_id is None:
        if len(schemas) != 1:
            raise ValueError("RECIPE_ID_REQUIRED_FOR_MULTI_RECIPE_CONTRACT")
        return next(iter(schemas.values()))
    try:
        return schemas[recipe_id]
    except KeyError as error:
        raise ValueError(f"RECIPE_UNKNOWN:{recipe_id}") from error


def _compare(left: object, operator: str, right: object) -> bool:
    if operator == "<":
        return left < right
    if operator == "<=":
        return left <= right
    if operator == "!=":
        return left != right
    if operator == "==":
        return left == right
    raise ValueError(f"ROW_RULE_OPERATOR_UNKNOWN:{operator}")


def validate_projection_rows(
    bundle_or_contract: Any,
    contract_id: str | Sequence[Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]] | None = None,
    *,
    recipe_id: str | None = None,
) -> ValidationResult:
    """Validate normalized rows for exact output schema, grain, and null rules."""

    if isinstance(contract_id, str):
        contract = _contract_for(bundle_or_contract, contract_id)
        if rows is None:
            raise ValueError("ROWS_REQUIRED")
        values = rows
    else:
        contract = _contract_for(bundle_or_contract)
        values = contract_id
    fields = set(_row_output_fields(contract, recipe_id))
    grain = contract["projection"]["observation_grain"]
    grain_fields = grain.get("output_keys")
    if grain_fields is None:
        if recipe_id is None:
            grain_fields = grain.get("output_keys_by_recipe", {}).get(
                next(iter(contract.get("recipe_ids", [])))
            )
        else:
            grain_fields = grain.get("output_keys_by_recipe", {}).get(recipe_id)
    if not grain_fields:
        raise ValueError("OUTPUT_GRAIN_NOT_DECLARED")
    issues: list[dict[str, str]] = []
    seen: set[tuple[Any, ...]] = set()
    rules = contract["projection"].get("null_policy", {}).get("row_rules", [])
    for index, row in enumerate(values):
        path = f"rows[{index}]"
        if not isinstance(row, Mapping):
            issues.append(_issue("ROW_OBJECT_REQUIRED", path, "normalized rows must be objects"))
            continue
        for key in _FORBIDDEN_CONTENT_KEYS:
            if key in row and row[key] not in (None, [], {}):
                issues.append(
                    _issue("RAW_CONTENT_NOT_ALLOWED", f"{path}.{key}", "raw content is forbidden")
                )
        extra = set(row) - fields
        missing = fields - set(row)
        if extra:
            issues.append(
                _issue("OUTPUT_SCHEMA_CHANGED", path, "unexpected projection fields are present")
            )
        if missing:
            issues.append(
                _issue("OUTPUT_SCHEMA_INCOMPLETE", path, "required projection fields are missing")
            )
        key = tuple(row.get(item) for item in grain_fields)
        if key in seen:
            issues.append(
                _issue("DUPLICATE_PROJECTION_GRAIN", path, "duplicate normalized observation grain")
            )
        seen.add(key)
        warnings = row.get("warnings")
        if "warnings" in fields and (
            not isinstance(warnings, list) or not all(isinstance(item, str) for item in warnings)
        ):
            issues.append(
                _issue(
                    "ROW_WARNINGS_INVALID", f"{path}.warnings", "warnings must be a list of codes"
                )
            )
        for rule in rules:
            condition = rule.get("when")
            if not isinstance(condition, list) or len(condition) != 3:
                continue
            left, operator, right = condition
            left_value = row.get(left) if isinstance(left, str) else left
            right_value = row.get(right) if isinstance(right, str) else right
            try:
                applies = _compare(left_value, operator, right_value)
            except (TypeError, ValueError):
                applies = False
            if applies and row.get(rule.get("require_null")) is not None:
                issues.append(
                    _issue(
                        "NULL_WITHHOLDING_REQUIRED",
                        f"{path}.{rule.get('require_null')}",
                        "incomplete source measure must be null",
                    )
                )
            if applies and rule.get("warning") and rule["warning"] not in (warnings or []):
                issues.append(
                    _issue(
                        "NULL_WARNING_REQUIRED",
                        f"{path}.warnings",
                        "null withholding warning is missing",
                    )
                )
        if "yield_t_ha" in row:
            area = row.get("harvested_hectares")
            tonnes = row.get("production_tonnes")
            expected = None if area in (None, 0) or tonnes is None else tonnes / area
            actual = row.get("yield_t_ha")
            if expected is None and actual is not None:
                issues.append(
                    _issue(
                        "DERIVED_NULL_SEMANTICS_INVALID",
                        f"{path}.yield_t_ha",
                        "zero or missing denominator requires null",
                    )
                )
            elif expected is not None and (
                not isinstance(actual, (int, float))
                or not math.isclose(actual, expected, rel_tol=1e-12)
            ):
                issues.append(
                    _issue(
                        "DERIVED_MEASURE_INVALID",
                        f"{path}.yield_t_ha",
                        "derived yield does not match the contract",
                    )
                )
    return _result(issues)


def _context_currency(fact: Mapping[str, Any]) -> str | None:
    if isinstance(fact.get("currency"), str):
        return fact["currency"]
    measures = fact.get("measures")
    if isinstance(measures, Mapping):
        currencies = {
            value.get("currency")
            for value in measures.values()
            if isinstance(value, Mapping) and value.get("currency")
        }
        if len(currencies) == 1:
            return next(iter(currencies))
    return None


def _context_period(fact: Mapping[str, Any]) -> tuple[object, object, object] | None:
    period = fact.get("period")
    if not isinstance(period, Mapping):
        return None
    return period.get("kind"), period.get("semantics_id"), period.get("value")


def validate_join(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    join_kind: str,
    left_key: str,
    right_key: str,
    expected_cardinality: str = "many_to_one",
    left_rows: Sequence[Mapping[str, Any]] | None = None,
    right_rows: Sequence[Mapping[str, Any]] | None = None,
    require_same_currency: bool = True,
    require_same_period: bool = True,
    require_same_geography: bool = True,
) -> ValidationResult:
    """Validate join meaning, context compatibility, and bounded cardinality."""

    issues: list[dict[str, str]] = []
    if join_kind in {"name", "name_only", "source_label"}:
        issues.append(
            _issue("NAME_ONLY_JOIN", "join_kind", "labels and names cannot be the sole join key")
        )
    if join_kind not in {
        "exact_identifier",
        "divipola_code",
        "contract_identifier",
        "registration_identifier",
    }:
        issues.append(
            _issue("JOIN_KEY_KIND_UNSUPPORTED", "join_kind", "join key meaning is not approved")
        )

    if require_same_currency:
        left_currency = _context_currency(left)
        right_currency = _context_currency(right)
        if left_currency is None or right_currency is None:
            issues.append(
                _issue(
                    "CURRENCY_UNPROVEN", "currency", "both sides require explicit currency metadata"
                )
            )
        elif left_currency != right_currency:
            issues.append(_issue("CURRENCY_MISMATCH", "currency", "join currencies differ"))
    if require_same_period and _context_period(left) != _context_period(right):
        issues.append(
            _issue("PERIOD_SEMANTICS_MISMATCH", "period", "period kind, meaning, or value differs")
        )
    if require_same_geography:
        left_geo = left.get("geography")
        right_geo = right.get("geography")
        if not isinstance(left_geo, Mapping) or not isinstance(right_geo, Mapping):
            issues.append(
                _issue("GEOGRAPHY_REQUIRED", "geography", "both sides require geographic context")
            )
        else:
            if left_geo.get("level") != right_geo.get("level"):
                issues.append(
                    _issue(
                        "GEOGRAPHY_LEVEL_MISMATCH", "geography.level", "geographic levels differ"
                    )
                )
            if left_geo.get("key_kind") != right_geo.get("key_kind"):
                issues.append(
                    _issue(
                        "GEOGRAPHY_KEY_KIND_MISMATCH",
                        "geography.key_kind",
                        "geographic key meanings differ",
                    )
                )
            if join_kind == "divipola_code" and (
                left_geo.get("key_kind") != "divipola_code"
                or right_geo.get("key_kind") != "divipola_code"
                or not left_geo.get("reference_version")
                or not right_geo.get("reference_version")
            ):
                issues.append(
                    _issue(
                        "GEOGRAPHY_CODE_AND_VERSION_REQUIRED",
                        "geography",
                        "DIVIPOLA joins require exact codes and versions",
                    )
                )

    if left_rows is not None and right_rows is not None:
        if expected_cardinality not in {"many_to_one", "one_to_many", "one_to_one"}:
            issues.append(
                _issue(
                    "CARDINALITY_CONTRACT_INVALID",
                    "expected_cardinality",
                    "unsupported cardinality",
                )
            )
        else:
            left_counts = Counter(row.get(left_key) for row in left_rows)
            right_counts = Counter(row.get(right_key) for row in right_rows)
            if any(value is None for value in left_counts) or any(
                value is None for value in right_counts
            ):
                issues.append(_issue("NULL_JOIN_KEY", "join_key", "null join keys are not safe"))
            if expected_cardinality in {"many_to_one", "one_to_one"} and any(
                count > 1 for count in right_counts.values()
            ):
                issues.append(
                    _issue(
                        "RIGHT_KEY_NOT_UNIQUE",
                        "right_rows",
                        "right side violates declared uniqueness",
                    )
                )
            if expected_cardinality in {"one_to_many", "one_to_one"} and any(
                count > 1 for count in left_counts.values()
            ):
                issues.append(
                    _issue(
                        "LEFT_KEY_NOT_UNIQUE", "left_rows", "left side violates declared uniqueness"
                    )
                )
    return _result(issues)


class SemanticContractBundle:
    """Loaded, hash-verified semantic-contract component."""

    def __init__(self, root: Path, manifest: Mapping[str, Any], contracts: Mapping[str, Any]):
        self.root = root
        self.manifest = dict(manifest)
        self.contracts = dict(contracts)

    def contract(self, contract_id: str) -> Mapping[str, Any]:
        try:
            return self.contracts[contract_id]
        except KeyError as error:
            raise ContractBundleError(f"SEMANTIC_CONTRACT_UNKNOWN:{contract_id}") from error


def load_contract_bundle(root: Path) -> SemanticContractBundle:
    """Load and verify a generated sidecar without contacting any source."""

    root = Path(root)
    manifest = _read_json(root / "manifest.json")
    if manifest.get("version") != MANIFEST_VERSION:
        raise ContractBundleError("SEMANTIC_MANIFEST_VERSION_INVALID")
    for key in (
        "raw_rows_retained",
        "raw_values_retained",
        "semantic_auto_promoted",
        "auto_usable",
    ):
        if manifest.get(key) is not False:
            raise ContractBundleError(f"SEMANTIC_UNSAFE_MANIFEST_FLAG:{key}")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, Mapping) or not artifacts:
        raise ContractBundleError("SEMANTIC_MANIFEST_ARTIFACTS_MISSING")
    for name, declaration in artifacts.items():
        path = root / name
        if not path.is_file() or declaration.get("sha256") != sha256_file(path):
            raise ContractBundleError(f"SEMANTIC_ARTIFACT_HASH_MISMATCH:{name}")
    payload = _read_json(root / "projection-contracts.json")
    contracts = {
        row["contract_id"]: row
        for row in payload.get("contracts", [])
        if isinstance(row, dict) and isinstance(row.get("contract_id"), str)
    }
    if len(contracts) != len(payload.get("contracts", [])):
        raise ContractBundleError("SEMANTIC_CONTRACT_IDS_NOT_UNIQUE")
    for contract in contracts.values():
        if (
            contract.get("semantic_auto_promoted") is not False
            or contract.get("whole_resource_semantic_approval") is not False
        ):
            raise ContractBundleError("SEMANTIC_CONTRACT_APPROVAL_FLAG_INVALID")
    return SemanticContractBundle(root, manifest, contracts)


def _build_report(
    contracts: Sequence[Mapping[str, Any]],
    audits: Sequence[Mapping[str, Any]],
    inputs: Mapping[str, Any],
) -> str:
    used = sum(row["field_decision"] == "used_in_bounded_projection" for row in audits)
    excluded = len(audits) - used
    lines = [
        "# Source-foundation semantic contracts",
        "",
        "Offline bounded component for the four existing executable source projections.",
        "This is not whole-resource semantic approval and does not verify a current source revision.",
        "",
        "## Coverage",
        "",
        f"- selected resources: {len(contracts)}",
        f"- audited source fields: {len(audits)}",
        f"- fields used by bounded projections: {used}",
        f"- fields excluded from bounded projections: {excluded}",
        "- semantic auto-promotion: false",
        "- current-revision verification: false",
        "- network used: false",
        "",
        "## Evidence inputs",
        "",
    ]
    for path, digest in sorted(inputs["input_hashes"].items()):
        lines.append(f"- `{path}` SHA-256 `{digest}`")
    lines.extend(
        [
            "",
            "## Contract boundary",
            "",
            "The validators require exact source fields, pinned field evidence, observation grain, period semantics, geography key meaning, units/currency/scale, null policy, and non-name join keys. Currency, period, geography-level, and name-only joins fail closed.",
            "",
            "Genuine unresolved semantics are listed in `projection-contracts.json`; excluded fields remain in `field-use-audit.jsonl.gz` with a reason and are not treated as approved meanings.",
            "",
        ]
    )
    for contract in contracts:
        boundary = contract.get("finance_boundary")
        if isinstance(boundary, Mapping):
            lines.extend(
                [
                    "## Supersociedades finance boundary",
                    "",
                    "The five 6cat financial text fields are outside the selected ontology mapping. Their exact safe envelope is `source_unit_unspecified`, currency `null`, scale `null`, no COP conversion, and no aggregation/display approval until source-specific evidence binds the unit and scale.",
                    "",
                ]
            )
            break
    return "\n".join(lines)


def _build_readme(contracts: Sequence[Mapping[str, Any]]) -> str:
    """Explain the sidecar's bounded status to a human integrator."""

    finance_boundary = next(
        (
            contract["finance_boundary"]
            for contract in contracts
            if isinstance(contract.get("finance_boundary"), Mapping)
        ),
        None,
    )
    lines = [
        "# Source-foundation semantic contracts",
        "",
        "This directory is a checked, offline sidecar for four existing executable",
        "source projections. `manifest.json` passing means artifact integrity and",
        "validator packaging passed; it is not whole-resource semantic closure.",
        "",
        "## Genuine unresolved gap",
        "",
        "The Supersociedades 6cat company-profile financial fields are not in the",
        "selected `ontology-mappings.json` field set. Retained source field metadata",
        "does not bind their primitive unit, currency, or scale. The exact safe",
        "contract is therefore `source_unit_unspecified`, currency `null`, scale",
        "`null`, and no COP conversion, aggregation, or automatic growth signal.",
        "",
        "The official SIIS documentation says its historical financial reports are",
        "expressed in thousands of pesos. That is publication-level guidance and",
        "does not prove the unit or scale of these 6cat profile columns. No inference",
        "from that note is made here. A source-specific description/field-metadata",
        "binding is still required before semantic closure.",
        "This unit/scale gap is a real unresolved integration issue, not semantic closure.",
        "",
        "Main integration should consume this as a real unresolved gap. The sidecar",
        "does not edit UI behavior or authorize promotion of numeric financial facts.",
    ]
    if isinstance(finance_boundary, Mapping):
        lines.extend(
            [
                "",
                "Finance boundary status: " + str(finance_boundary["status"]),
                "Finance fields: " + ", ".join(finance_boundary["source_fields"]),
            ]
        )
    return "\n".join(lines) + "\n"


def build_semantic_contracts(data_root: Path, output_dir: Path) -> dict[str, Any]:
    """Build the deterministic offline semantic-contract component."""

    data_root = Path(data_root).resolve()
    output_dir = Path(output_dir).resolve()
    inputs = _load_release_inputs(data_root)
    contracts = [_make_contract(identity, inputs) for identity in SELECTED_IDENTITIES]
    audits = _field_audit_rows(inputs)
    unresolved = [
        {
            "source_identity": contract["source_identity"],
            "contract_id": contract["contract_id"],
            "items": contract["unresolved"],
        }
        for contract in contracts
    ]
    contract_payload = {
        "schema_version": SCHEMA_VERSION,
        "scope": "selected_existing_executable_projections_only",
        "semantic_auto_promoted": False,
        "whole_resource_semantic_approval": False,
        "contracts": contracts,
        "unresolved": unresolved,
        "not_covered": [
            "all other catalog resources",
            "current revision revalidation",
            "unreviewed CIIU/product/codelist crosswalks",
            "canonical entity creation or compliance conclusions",
        ],
    }

    reference_results = []
    for contract in contracts:
        result = validate_projection(contract, _reference_fact(contract))
        if not result.accepted:
            raise ContractBundleError(
                f"SEMANTIC_REFERENCE_FACT_INVALID:{contract['contract_id']}:{','.join(item['code'] for item in result.issues)}"
            )
        reference_results.append(
            {"contract_id": contract["contract_id"], "accepted": True, "issue_codes": []}
        )
    validation_summary = {
        "schema_version": SCHEMA_VERSION,
        "network_used": False,
        "reference_facts": reference_results,
        "field_audit_records": len(audits),
        "used_field_records": sum(
            row["field_decision"] == "used_in_bounded_projection" for row in audits
        ),
        "excluded_field_records": sum(row["field_decision"] == "excluded" for row in audits),
        "reject_codes_covered_by_validator": [
            "CURRENCY_MISMATCH",
            "PERIOD_SEMANTICS_MISMATCH",
            "GEOGRAPHY_LEVEL_MISMATCH",
            "GEOGRAPHY_CODE_AND_VERSION_REQUIRED",
            "NAME_ONLY_JOIN",
            "RIGHT_KEY_NOT_UNIQUE",
            "FINANCE_UNIT_UNPROVEN",
            "FINANCE_EVIDENCE_MISMATCH",
        ],
        "unresolved_count": sum(len(item["items"]) for item in unresolved),
    }

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".semantic-contracts-", dir=output_dir.parent
    ) as temp_name:
        stage = Path(temp_name)
        _write_json(stage / "projection-contracts.json", contract_payload)
        _write_jsonl_gz(stage / "field-use-audit.jsonl.gz", audits)
        _write_json(stage / "validation-summary.json", validation_summary)
        (stage / "README.md").write_text(_build_readme(contracts), encoding="utf-8")
        (stage / "REPORT.md").write_text(_build_report(contracts, audits, inputs), encoding="utf-8")
        artifacts = {
            path.name: {"sha256": sha256_file(path), "records": None}
            for path in stage.iterdir()
            if path.name != "manifest.json"
        }
        artifacts["field-use-audit.jsonl.gz"]["records"] = len(audits)
        manifest = {
            "version": MANIFEST_VERSION,
            "schema_version": SCHEMA_VERSION,
            "component": "source-foundation/semantic-contracts",
            "status": "PASS",
            "semantic_closure": False,
            "semantic_status": "bounded_with_explicit_unresolved_gaps",
            "source_identity_key": "source_identity",
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "value_hashes_retained": False,
            "pii_retained": False,
            "semantic_auto_promoted": False,
            "auto_usable": False,
            "network_used": False,
            "coverage": {
                "selected_resources": len(contracts),
                "contracts": len(contracts),
                "audited_fields": len(audits),
                "used_fields": validation_summary["used_field_records"],
                "excluded_fields": validation_summary["excluded_field_records"],
                "unresolved_items": validation_summary["unresolved_count"],
                "whole_resource_semantic_approval": False,
                "current_revision_verified": False,
            },
            "inputs": inputs["input_hashes"],
            "artifacts": artifacts,
            "policies": {
                "no_socrata_or_siep_network": True,
                "exact_source_field_binding": True,
                "historical_profile_only": True,
                "name_only_join": "reject",
                "currency_period_geo_mismatch": "reject",
                "canonical_entity_creation": False,
            },
        }
        _write_json(stage / "manifest.json", manifest)
        output_dir.mkdir(parents=True, exist_ok=True)
        for path in sorted(stage.iterdir(), key=lambda item: item.name):
            destination = output_dir / path.name
            if destination.exists() and destination.is_dir():
                raise IsADirectoryError(destination)
            os.replace(path, destination)
    return manifest


def _parser() -> argparse.ArgumentParser:
    default_data = Path(__file__).resolve().parent / "data"
    parser = argparse.ArgumentParser(
        description="Build offline semantic source projection contracts"
    )
    parser.add_argument("--data-root", type=Path, default=default_data)
    parser.add_argument(
        "--output",
        type=Path,
        default=default_data / "source-foundation" / "semantic-contracts",
    )
    parser.add_argument("--check", action="store_true", help="verify an existing component")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.check:
        bundle = load_contract_bundle(args.output)
        print(json.dumps(bundle.manifest, ensure_ascii=False, sort_keys=True))
        return 0
    manifest = build_semantic_contracts(args.data_root, args.output)
    print(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
