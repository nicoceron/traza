"""Pure revision-pinned EVA normalization; no HTTP or entity/crop crosswalk inference.

Units bind to exact UPRA column descriptions and MADR EVA methodology p.4.
The source's 2022 period note takes precedence over older column descriptions.
"""

import hashlib
import json
import re
from collections import Counter
from decimal import Decimal, localcontext

from cpdi_contracts import ContractViolation

AGRICULTURAL_SOURCE_IDENTITY = "www.datos.gov.co:uejq-wxrr"
AGRICULTURAL_MAPPING_ID = "upra-eva-municipal-crop-observation/1"
SEMANTIC_METADATA_SHA256 = "b91fa6248a4896fdfc539da5bdac67ef36b757bc3df1ca78f04aae10dbf3ef48"
MEASURES = {
    "rea_sembrada": ("planted_area_ha", "hectare"),
    "rea_cosechada": ("harvested_area_ha", "hectare"),
    "producci_n": ("production_t", "tonne"),
    "rendimiento": ("reported_yield_t_ha", "tonne_per_hectare"),
}
DIMENSIONS = {
    "c_digo_dane_departamento": "department_code",
    "departamento": "department_label",
    "c_digo_dane_municipio": "municipality_code",
    "municipio": "municipality_label",
    "grupo_cultivo": "crop_group",
    "subgrupo": "crop_subgroup",
    "cultivo": "crop_label",
    "desagregaci_n_cultivo": "crop_disaggregation",
    "a_o": "year",
    "periodo": "period",
    "ciclo_del_cultivo": "cycle",
    "estado_f_sico_del_cultivo": "physical_state",
    "c_digo_del_cultivo": "eva_crop_code",
    "nombre_cient_fico_del_cultivo": "scientific_name",
}
AGRICULTURAL_FIELDS = frozenset(MEASURES) | frozenset(DIMENSIONS)


def _reject(code):
    raise ContractViolation("EVA scope or evidence failed validation.", code=code)


def validate_agricultural_metadata(metadata, *, source_identity):
    """Reject changed revision, field set, types, descriptions, terms or dataset note."""
    if source_identity != AGRICULTURAL_SOURCE_IDENTITY:
        _reject("AGRICULTURE_SOURCE_IDENTITY_MISMATCH")
    if not isinstance(metadata, dict) or metadata.get("id") != "uejq-wxrr":
        _reject("AGRICULTURE_METADATA_IDENTITY_INVALID")
    columns = metadata.get("columns")
    if not isinstance(columns, list) or not all(isinstance(c, dict) for c in columns):
        _reject("AGRICULTURE_METADATA_COLUMNS_INVALID")
    columns = [c for c in columns if not str(c.get("fieldName", "")).startswith(":")]
    if len(columns) != 18 or {c.get("fieldName") for c in columns} != AGRICULTURAL_FIELDS:
        _reject("AGRICULTURE_FIELD_SET_CHANGED")
    semantic = {
        k: metadata.get(k)
        for k in ("id", "rowsUpdatedAt", "viewLastModified", "description", "licenseId")
    }
    semantic["columns"] = sorted(
        [{k: c.get(k) for k in ("fieldName", "dataTypeName", "description")} for c in columns],
        key=lambda c: c["fieldName"],
    )
    digest = hashlib.sha256(
        json.dumps(semantic, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    if digest != SEMANTIC_METADATA_SHA256:
        _reject("AGRICULTURE_SEMANTIC_REVISION_CHANGED")


def _digits(value, width=None):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+", value) or len(value) > 16:
        _reject("AGRICULTURE_IDENTIFIER_INVALID")
    if width and len(value) > width:
        _reject("AGRICULTURE_GEOGRAPHY_CODE_WIDTH")
    return value.zfill(width) if width else value


def _measure(value):
    if value is not None and (
        not isinstance(value, str)
        or len(value) > 40
        or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value)
    ):
        _reject("AGRICULTURE_DECIMAL_INVALID")
    return value


def normalize_agricultural_rows(rows, *, metadata, source_identity):
    """Normalize <=200 actual JSON rows, preserving nulls, duplicates and reported yield.

    Caller owns receipt authenticity and bounded transport. Missing keys become null
    only within the independently verified metadata schema. No automatic aggregation.
    """
    validate_agricultural_metadata(metadata, source_identity=source_identity)
    if not isinstance(rows, list) or len(rows) > 200:
        _reject("AGRICULTURE_ROW_BOUND")
    normalized = []
    for row in rows:
        if not isinstance(row, dict) or set(row) - AGRICULTURAL_FIELDS:
            _reject("AGRICULTURE_ROW_FIELDS_INVALID")
        result, warnings = {}, []
        for field, target in DIMENSIONS.items():
            value = row.get(field)
            if value is not None and (not isinstance(value, str) or len(value) > 512):
                _reject("AGRICULTURE_DIMENSION_INVALID")
            result[target] = value
            if value is None or value == "":
                warnings.append("MISSING_DIMENSION:" + field)
        for field, (target, _) in MEASURES.items():
            result[target] = _measure(row.get(field))
            if row.get(field) is None:
                warnings.append("MISSING_MEASURE:" + field)
        for key, width in (("department_code", 2), ("municipality_code", 5)):
            if result[key] is not None:
                result[key] = _digits(result[key], width)
        dept, muni = result["department_code"], result["municipality_code"]
        if dept and muni and not muni.startswith(dept):
            _reject("AGRICULTURE_DEPARTMENT_MUNICIPALITY_CONFLICT")
        if result["eva_crop_code"] is not None:
            result["eva_crop_code"] = _digits(result["eva_crop_code"])
        year = result["year"]
        if year is not None and (
            not re.fullmatch(r"[0-9]{4}", year) or not 2019 <= int(year) <= 2025
        ):
            _reject("AGRICULTURE_YEAR_OUTSIDE_REVIEWED_REVISION")
        cycle = (result["cycle"] or "").strip().casefold()
        basis = "unknown"
        if cycle == "transitorio" and year:
            basis = "effective_harvest_period" if int(year) >= 2022 else "planting_cohort_period"
        elif cycle == "permanente" and year:
            basis = "annual_reference_period"
        else:
            warnings.append("PERIOD_BASIS_UNKNOWN")
        period = result["period"]
        if not period or (year and not period.startswith(year)):
            warnings.append("YEAR_PERIOD_MISSING_OR_CONFLICT")
            basis = "unknown"
        result["harvest_period_basis"] = basis
        result["planted_area_period_basis"] = "source_planting_period" if period else "unknown"
        result["derived_yield_t_ha"] = None
        production, area = result["production_t"], result["harvested_area_ha"]
        if production is not None and area is not None and Decimal(area) > 0:
            with localcontext() as context:
                context.prec = 60
                ratio = Decimal(production) / Decimal(area)
                result["derived_yield_t_ha"] = str(ratio)
                reported = result["reported_yield_t_ha"]
                if reported is not None and Decimal(reported) != ratio:
                    warnings.append("REPORTED_YIELD_DIFFERS_FROM_DERIVED_RATIO")
        elif area is not None and Decimal(area) == 0:
            warnings.append("ZERO_HARVESTED_AREA_YIELD_UNDEFINED")
        else:
            warnings.append("DERIVED_YIELD_MISSING_INPUT")
        if year and int(year) >= 2024:
            warnings.append("LATEST_TWO_SOURCE_YEARS_PROVISIONAL")
        if muni == "27493":
            warnings.append("NUEVO_BELEN_DE_BAJIRA_GEOGRAPHY_BREAK_2024")
        warnings.append("GEOGRAPHY_EFFECTIVE_REVISION_UNKNOWN")
        result.update(
            source_identity=source_identity,
            mapping_id=AGRICULTURAL_MAPPING_ID,
            semantic_metadata_sha256=SEMANTIC_METADATA_SHA256,
            warnings=warnings,
        )
        normalized.append(result)
    counts = Counter(tuple(r[k] for k in DIMENSIONS.values()) for r in normalized)
    for result in normalized:
        if counts[tuple(result[k] for k in DIMENSIONS.values())] > 1:
            result["warnings"].append("DUPLICATE_DIMENSION_TUPLE_NO_AGGREGATION")
    return normalized


def guard_agricultural_join(
    rows, *, metadata, source_identity, reference, reference_revision, purpose="code_membership"
):
    """Validate many-to-one code membership, without historical boundary equivalence.

    Reference uses retained DIVIPOLA {level, code} records. Duplicate municipality
    keys reject before matching. Return counts, no row expansion or entity merge.
    """
    normalized = normalize_agricultural_rows(
        rows, metadata=metadata, source_identity=source_identity
    )
    if purpose != "code_membership":
        _reject("AGRICULTURE_JOIN_NOT_ESTABLISHED")
    if not isinstance(reference_revision, str) or not reference_revision.strip():
        _reject("AGRICULTURE_REFERENCE_REVISION_REQUIRED")
    if not isinstance(reference, list) or not reference or len(reference) > 20_000:
        _reject("AGRICULTURE_REFERENCE_BOUND")
    codes = set()
    for row in reference:
        if not isinstance(row, dict):
            _reject("AGRICULTURE_REFERENCE_ROW_INVALID")
        if row.get("level") != "municipality":
            continue
        code = row.get("code")
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{5}", code):
            _reject("AGRICULTURE_REFERENCE_CODE_INVALID")
        if code in codes:
            _reject("AGRICULTURE_REFERENCE_DUPLICATE_KEY")
        codes.add(code)
    if not codes:
        _reject("AGRICULTURE_REFERENCE_MUNICIPALITIES_EMPTY")
    matched = sum(r["municipality_code"] in codes for r in normalized)
    return {
        "input_rows": len(normalized),
        "matched_rows": matched,
        "unmatched_rows": len(normalized) - matched,
        "output_rows": len(normalized),
        "reference_revision": reference_revision,
        "right_key_unique": True,
        "join_kind": "many_to_one_code_membership",
        "boundary_equivalence": False,
        "company_identity": False,
        "ciiu_bridge": False,
        "status": "partition_membership_only",
    }


def agricultural_mapping_contract():
    """All 18 exact source fields; scoped rules do not approve the whole resource."""
    rules = {
        "c_digo_dane_departamento": (
            "DIVIPOLA digit text padded to 2 places; require municipality prefix agreement."
        ),
        "c_digo_dane_municipio": (
            "DIVIPOLA digit text padded to 5 places; membership requires unique versioned "
            "reference. Boundary revision unknown."
        ),
        "a_o": "Reference year 2019-2025 in pinned revision; preserve separately from period.",
        "periodo": (
            "Preserve period. Transient harvest measures use planting cohorts before 2022 "
            "and effective harvest periods from 2022. Permanent observations are annual, "
            "without asserting planting-cohort equivalence. Unknown cycles stay unknown."
        ),
        "c_digo_del_cultivo": (
            "Literal digit code in EVA classification; not CIIU, CPC or company activity; "
            "crosswalk unknown."
        ),
        "estado_f_sico_del_cultivo": (
            "Preserve production physical state; never pool states or infer conversion parameters."
        ),
        "ciclo_del_cultivo": (
            "Preserve cycle; only transitorio/permanente resolve period basis; never pool cycles."
        ),
        "desagregaci_n_cultivo": (
            "Preserve municipal crop disaggregation in grain; never collapse varieties."
        ),
    }
    fields = [
        {
            "source": source,
            "target": "AgriculturalObservation." + target,
            "rule": rules.get(
                source,
                "Preserve literal source dimension; not a cross-source identifier. "
                "Missing stays null.",
            ),
        }
        for source, target in DIMENSIONS.items()
    ]
    for source, (target, unit) in MEASURES.items():
        fields.append(
            {
                "source": source,
                "target": "AgriculturalObservation." + target,
                "unit": unit,
                "rule": "Nonnegative exact decimal text, scale 1, null preserved. "
                + (
                    "Retain reported yield separately from production/harvested area; "
                    "no clamping, summing or averaging yields. "
                    "Zero denominator gives null derived yield."
                    if source == "rendimiento"
                    else "No aggregation across crop, disaggregation, physical state, "
                    "cycle, municipality or incompatible period bases."
                ),
            }
        )
    return {
        "mapping_id": AGRICULTURAL_MAPPING_ID,
        "source_identity": AGRICULTURAL_SOURCE_IDENTITY,
        "grain": (
            "One municipal crop source observation retaining all 14 source dimensions; "
            "global uniqueness unproven."
        ),
        "grain_fields": list(DIMENSIONS),
        "fields": fields,
        "status": "validated_bounded_partition_pending_independent_review",
        "semantic_metadata_sha256": SEMANTIC_METADATA_SHA256,
        "source_revision": {"rowsUpdatedAt": 1787936043, "viewLastModified": 1787935979},
        "whole_resource_usable": False,
        "normalizer_available": True,
        "join_scope": "unique-reference municipality code membership only",
        "units_evidence": (
            "Exact columns declare hectares and tonnes; rendimiento explicitly equals "
            "production/harvested area, consistent with MADR methodology page 4."
        ),
        "verification": {
            "verified_at": "2026-09-08T15:46:24.719513+00:00",
            "transport": "P07 ManagedHttpClient",
            "rows": 200,
            "normalized_rows": 200,
            "municipality_membership_matches": 200,
            "metadata_bracket_stable": True,
            "metadata_body_sha256": (
                "ef7a60e9ca32895f24bded105d49f1f0d8e32f811ecbd6ef5dbd02760f3767d3"
            ),
            "queries": [
                {
                    "where": "a_o=2021",
                    "order": ":id",
                    "limit": 100,
                    "rows": 100,
                    "bytes": 51961,
                    "body_sha256": (
                        "71903047a53f028eded2fda4d3519b2fe2b7a6abd2bb9dcf936f442aa29d1b3e"
                    ),
                },
                {
                    "where": "a_o=2024",
                    "order": ":id",
                    "limit": 100,
                    "rows": 100,
                    "bytes": 51823,
                    "body_sha256": (
                        "319aa4a76f2b494436693509badd351bb7c66d0e3bcaecfd60aaf90d7e9151b8"
                    ),
                },
            ],
            "reported_yield_ratio_differences": 8,
            "zero_harvested_area_rows": 1,
            "raw_bodies_removed": True,
            "independent_review": "pending",
        },
        "warnings": [
            "Bounded partitions do not prove full coverage, global uniqueness or atomic snapshot.",
            "2022 harvest time-basis change prevents naive pooling of transient series.",
            "Permanent observations are annual; planting-cohort equivalence is not established.",
            "Nuevo Belen de Bajira enters EVA in 2024; boundary equivalence is unverified.",
            "2024/2025 are provisional; some 2021-2023 crop conversion parameters were revised.",
            "Reported yield discrepancies remain visible; derived decimals use precision 60.",
            "No crop-to-CIIU, company identity, company production or revenue inference.",
        ],
        "unknowns": [
            "effective geography revision",
            "versioned EVA crop codelist and CIIU crosswalk",
            "null reasons",
            "global key uniqueness",
            "complete crop/municipality universe",
            "crop conversion coefficients",
            "source rounding policy",
        ],
        "source_terms": {
            "license_id": "CC_40_BY_SA",
            "attribution": "UPRA",
            "privacy": "municipal aggregates; sample is not whole-source privacy clearance",
        },
        "documentation": [
            "https://www.datos.gov.co/api/views/uejq-wxrr",
            "https://agronet.gov.co/sites/default/files/estadistica/Documents/FichaMetodologica-Reporte%201-105.pdf",
            "https://conceptos.dane.gov.co/conceptos/conceptos/4034/ficha/",
        ],
    }
