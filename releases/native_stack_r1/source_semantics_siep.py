"""Strict, read-only semantics for TWO recovered SIEP series, not whole flows.

See releases/native_stack_r1/data/source-semantics/siep/REPORT.md for documentation,
unresolved statistical requirements, retention and the integration boundary.
The source-observation projection preserves unresolved context. It cannot approve
a statistical universe, calculate a cohort year, or join canonical entities.
No network or filesystem writes occur on import, load, validation or projection.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as xml
from defusedxml.common import DefusedXmlException

from releases.native_stack_r1.source_foundation_siep_values import (
    load_official_codelist_cache,
    parse_observation_body,
)

VERSION = "source-semantics-siep/1"
ROOT = Path(__file__).resolve().parents[2]
FOUNDATION = ROOT / "releases/native_stack_r1/data/source-foundation"
EVIDENCE = ROOT / "releases/native_stack_r1/data/source-semantics/siep"
GEO = "DANE:M_DEUE_EA_GEO:1.0"
SURVIVAL = "DANE:M_DEUE_EA_TS_CIIU:1.0"
FLOW_IDS = (GEO, SURVIVAL)
PINNED_INPUTS = {
    "siep-mapping/dataflow-mapping-candidates.jsonl.gz": (
        "4c7c7cd9bfd9cd5320e0d4fde8321f09ccd3514c41d857d39d9045a54447b90e"
    ),
    "siep-mapping/dsd-mapping-candidates.jsonl.gz": (
        "d069becd302250e6592327cfcc38f11afd8a54284ab2c2283b2588a4e3bec436"
    ),
    "siep-mapping/official-codelist-metadata-cache.json": (
        "16ef0245e8591fc747dd0dbdd862c92b96031c0984e242fc43e1c2a1f0b7d534"
    ),
    "terminal-recovery/assignment.json": (
        "3f3ccc8bcb2b7f3a281c9736cd8b4ac2cd53fcbf25fa5a6571acdaa618b91a36"
    ),
    "terminal-recovery/recovery-evidence.json": (
        "bb208d423572f99fbe1cff2525f155611e80eb621437d07d34b7307f20f7e670"
    ),
    "supplemental/supplemental-fields.jsonl.gz": (
        "fad8b56e8bb46a3e9aff413944dae72c14c90479d2358f18d21982139854d2ee"
    ),
}
# All 461 complete SIEP supplemental records, in their original order. Derived
# from the independently hash-verified historical supplemental artifact above.
# ANDA appends may change that shared container, never these source records.
SIEP_SUPPLEMENTAL_SHA256 = "4137723b010b6bb33ab60b268590971f8d395ac2560b5507523b2cda48a394ce"
SUPPLEMENTAL_PATH = "supplemental/supplemental-fields.jsonl.gz"
DOCUMENTATION_SHA256 = "f93b92b186a01445c526e063ab9b5c774c25a14e08e91ace7873e62d2e9d24b0"
TEST_FLAG_RECEIPT_SHA256 = "b5c99dad077227f40db0b034bf8fa53aaa3b5a67489657844d5af21f0370d1d0"
CONTENT_VALIDATION_SHA256 = "a2a6954e52b80f17ba64ebf144af4229fb51ce6c05f193348743a2d7a3136eb9"
SERIES = {
    GEO: ("DANE:DSD_SIEP_REF_AREA:1.0", "_T.A.M_DEUE_UE_EA", "NUMBER"),
    SURVIVAL: (
        "DANE:DSD_SIEP_TASASUPERV:1.0",
        "_Z.A._Z._Z.B.M_DEUE_UE_TS_EA._Z.Y1",
        "PT",
    ),
}
MESSAGE = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message"
GENERIC = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/data/generic"
COMMON = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common"
MAX_BYTES = 100_000
MAX_ROWS = 3


def _canonical(value: object) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def _hash(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _require(condition: bool, code: str) -> None:
    if not condition:
        # Never echo a rejected value, body fragment, identifier or arbitrary key.
        raise ValueError(f"SIEP_SEMANTICS:{code}")


def _file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _rows(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def _one(rows: Sequence[dict[str, Any]], key: str, value: str) -> dict[str, Any]:
    matches = [row for row in rows if row.get(key) == value]
    _require(len(matches) == 1, "EXACT_EVIDENCE_RECORD_REQUIRED")
    return matches[0]


def _dictionary_member(cache: Mapping[str, Any], ref: str, code: str) -> dict[str, Any]:
    metadata = cache[ref]
    member = _one(metadata["codes"], "id", code)
    return {
        "codelist_ref": ref,
        "code": code,
        "names": member["names"],
        "parent_id": member["parent_id"],
        "source_receipt": metadata["source_receipt"],
        "member_sha256": _hash(member),
    }


@dataclass(frozen=True)
class SiepContracts:
    """Immutable serialized contracts; returned dictionaries are isolated copies."""

    _serialized: str

    def as_dict(self) -> dict[str, Any]:
        return json.loads(self._serialized)

    def contract(self, flow_id: str) -> dict[str, Any]:
        _require(flow_id in FLOW_IDS, "FLOW_OUTSIDE_SCOPE")
        return self.as_dict()["contracts"][flow_id]

    def export_mappings(self) -> list[dict[str, Any]]:
        """JSON-serializable UI mappings for independent main review; no registration."""
        targets = {
            "LOCAL_GEOGR": "SourceIndicatorObservation.source_geography",
            "FREQ": "SourceIndicatorObservation.frequency",
            "MEASURE": "SourceIndicatorObservation.source_measure",
            "TIME_PERIOD": "SourceIndicatorObservation.source_period",
            "OBS_VALUE": "SourceIndicatorObservation.value",
            "OBS_STATUS": "SourceIndicatorObservation.source_status",
            "UNIT_MEASURE": "SourceIndicatorObservation.unit",
            "SEXO": "SourceIndicatorObservation.source_categories.SEXO",
            "TAMANO": "SourceIndicatorObservation.source_categories.TAMANO",
            "ACTIVIDAD": "SourceIndicatorObservation.source_categories.ACTIVIDAD",
            "NIV_EP": "SourceIndicatorObservation.source_categories.NIV_EP",
            "TASA_SV": "SourceIndicatorObservation.source_categories.TASA_SV",
        }
        mappings = []
        for flow_id in FLOW_IDS:
            contract = self.contract(flow_id)
            fields = []
            for key in contract["field_keys"]:
                binding = contract["field_mappings"][key]
                rule = binding["use"]
                if key in contract["fixed_codes"]:
                    rule += f" Exact reviewed code: {contract['fixed_codes'][key]}."
                if key == "LOCAL_GEOGR":
                    rule += " " + contract["geography"]["interpretation"]
                if key == "TIME_PERIOD":
                    rule += " " + contract["period"]["meaning"]
                field = {
                    "source": key,
                    "target": targets[key],
                    "rule": rule,
                    "role": binding["role"],
                    "sdmx_position": binding["position"],
                }
                if "member" in binding:
                    field["dictionary_binding"] = binding["member"]
                if key in {"OBS_VALUE", "UNIT_MEASURE"}:
                    field["unit"] = contract["unit"]["canonical_unit"]
                if key in {"OBS_VALUE", "MEASURE"}:
                    field["measure_identity"] = flow_id + "/" + contract["fixed_codes"]["MEASURE"]
                fields.append(field)
            mappings.append(
                {
                    "mapping_id": "siep-recovered-series/1/" + _hash(contract),
                    "source_identity": f"dane_siep_sdmx:dataset_id:{flow_id}",
                    "state": "scoped_source_observation_contract_main_review_required",
                    "grain": "One source enterprise aggregate per series and annual source period: "
                    + ", ".join(contract["grain"]["key"]),
                    "fields": fields,
                    "warnings": [
                        gap["id"] + ": " + gap["requirement"] for gap in contract["unresolved"]
                    ]
                    + [
                        contract["null_policy"],
                        contract["geography"]["join_requirement"],
                        "Only this series and documented periods; no whole-flow approval.",
                    ],
                    "series_key": contract["series_key"],
                    "periods": contract["periods"],
                    "pins": contract["context"],
                    "contract": contract,
                }
            )
        return mappings

    def validate_fact(self, flow_id: str, fact: Mapping[str, Any]) -> None:
        """Validate normalized source facts, not authenticity of caller-supplied values.

        Use inspect_observation_xml at acquisition to validate real returned bytes.
        Receipt labels alone are never proof that a caller's number was published.
        """
        contract = self.contract(flow_id)
        _require(isinstance(fact, Mapping), "FACT_OBJECT_REQUIRED")
        _require(set(fact) == {"context", "fields"}, "FACT_ENVELOPE_FIELDS")
        _require(isinstance(fact["context"], Mapping), "CONTEXT_REQUIRED")
        try:
            context_matches = _canonical(fact["context"]) == _canonical(contract["context"])
        except (TypeError, ValueError):
            context_matches = False
        _require(context_matches, "PINNED_CONTEXT_MISMATCH")
        _validate_fields(contract, fact["fields"])
        _require(
            contract["content_validation"]["source_observation_projection_valid"] is True,
            "SOURCE_CONTENT_DOMAIN_CONFLICT",
        )

    def validate_field_values(self, flow_id: str, fields: Mapping[str, Any]) -> None:
        """Check declared field rules only; does not validate a sourced fact or approve it."""
        _validate_fields(self.contract(flow_id), fields)

    def project_fact(self, flow_id: str, fact: Mapping[str, Any]) -> dict[str, Any]:
        """Project source claims, including the test flag, never production statistics."""
        self.validate_fact(flow_id, fact)
        contract = self.contract(flow_id)
        fields = fact["fields"]
        return {
            "type": "SourceIndicatorObservation",
            "flow_id": flow_id,
            "series_key": contract["series_key"],
            "source_period": fields["TIME_PERIOD"],
            "value": int(fields["OBS_VALUE"]) if flow_id == GEO else float(fields["OBS_VALUE"]),
            "unit": contract["unit"],
            "source_measure": contract["measure"],
            "source_geography": contract["geography"],
            "source_categories": contract["categories"],
            "source_status": contract["status"],
            "context": contract["context"],
            "source_message_test": contract["context"]["source_message_test"],
            "production_statistic_eligible": False,
            "unresolved": contract["unresolved"],
            "statistical_projection_approved": False,
            "whole_resource_approved": False,
            "canonical_entity_join_allowed": False,
        }

    def validate_production_fact(self, flow_id: str, fact: Mapping[str, Any]) -> None:
        """Promotion gate; both current series fail due to the explicit test flag."""
        self.validate_fact(flow_id, fact)
        contract = self.contract(flow_id)
        _require(contract["context"]["source_message_test"] is False, "SOURCE_MESSAGE_MARKED_TEST")
        _require(not contract["unresolved"], "STATISTICAL_SEMANTICS_UNRESOLVED")

    def validate_join(self, left: Mapping[str, Any], right: Mapping[str, Any]) -> None:
        """Only an exact observation-key match within the same pinned series.

        This is a reconciliation match, never a business/geography join or a
        permission to merge/overwrite values. Period-only cross-flow joins fail.
        """
        for fact in (left, right):
            _require(isinstance(fact, Mapping), "FACT_OBJECT_REQUIRED")
            context = fact.get("context")
            _require(isinstance(context, Mapping), "CONTEXT_REQUIRED")
            self.validate_fact(context.get("flow_id"), fact)
        _require(left["context"] == right["context"], "CROSS_SERIES_JOIN_UNPROVEN")
        _require(
            left["fields"]["TIME_PERIOD"] == right["fields"]["TIME_PERIOD"],
            "DIFFERENT_OBSERVATION_PERIOD",
        )


def _validate_fields(contract: Mapping[str, Any], fields: object) -> None:
    _require(isinstance(fields, Mapping), "FIELDS_OBJECT_REQUIRED")
    _require(set(fields) == set(contract["field_keys"]), "EXACT_FIELD_SET_REQUIRED")
    for field, code in contract["fixed_codes"].items():
        _require(type(fields[field]) is str and fields[field] == code, "FIXED_CODE_MISMATCH")
    period = fields["TIME_PERIOD"]
    _require(type(period) is str and period in contract["periods"], "PERIOD_OUTSIDE_RECEIPT")
    value = fields["OBS_VALUE"]
    _require(type(value) in (int, float, Decimal), "FINITE_NUMBER_REQUIRED")
    number = Decimal(str(value))
    _require(number.is_finite(), "FINITE_NUMBER_REQUIRED")
    _require(number >= 0, "NEGATIVE_VALUE")
    if contract["unit"]["source_code"] == "NUMBER":
        _require(number == number.to_integral_value(), "FRACTIONAL_ENTERPRISE_COUNT")
    else:
        _require(number <= 100, "PERCENT_OUT_OF_RANGE")


def verify_supplemental_binding(foundation: Path = FOUNDATION) -> dict[str, Any]:
    """Verify the complete reviewed source scope inside a shared inventory.

    The original whole-file pin remains the provenance baseline. A changed
    container must also match its publisher manifest, while every SIEP record
    remains byte-equivalent after canonical JSON serialization. This is not a
    refresh or approval of any other family in the container.
    """
    path = foundation / SUPPLEMENTAL_PATH
    actual = _file_hash(path)
    source_rows = []
    count = 0
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            _require(isinstance(row, dict), "INPUT_REVISION_CHANGED")
            count += 1
            if (
                row.get("source_family") == "dane_siep_sdmx"
                or str(row.get("source_identity", "")).startswith("dane-siep-sdmx:")
                or row.get("input") == "audit_root/dane-siep-sdmx-dataflows.jsonl.gz"
            ):
                source_rows.append(row)
    scoped = _hash(source_rows)
    _require(scoped == SIEP_SUPPLEMENTAL_SHA256, "INPUT_REVISION_CHANGED")
    if actual != PINNED_INPUTS[SUPPLEMENTAL_PATH]:
        manifest = json.loads((path.parent / "manifest.json").read_text())
        declaration = manifest.get("artifacts", {}).get(path.name, {})
        _require(
            declaration.get("sha256") == actual and declaration.get("records") == count,
            "INPUT_REVISION_CHANGED",
        )
    _require(_file_hash(path) == actual, "INPUT_REVISION_CHANGED")
    return {
        "historical_artifact_sha256": PINNED_INPUTS[SUPPLEMENTAL_PATH],
        "current_artifact_sha256": actual,
        "current_records": count,
        "source_records": len(source_rows),
        "source_records_sha256": scoped,
        "source_records_unchanged": True,
    }


def load_contracts(foundation: Path = FOUNDATION, evidence: Path = EVIDENCE) -> SiepContracts:
    """Load the reviewed snapshot; any upstream/document drift requires rereview."""
    for path, expected in PINNED_INPUTS.items():
        if path == SUPPLEMENTAL_PATH:
            continue
        _require(_file_hash(foundation / path) == expected, "INPUT_REVISION_CHANGED")
    verify_supplemental_binding(foundation)
    _require(
        _file_hash(evidence / "documentation.json") == DOCUMENTATION_SHA256,
        "DOCUMENTATION_REVISION_CHANGED",
    )
    _require(
        _file_hash(evidence / "test-flag-discovery.json") == TEST_FLAG_RECEIPT_SHA256,
        "MESSAGE_FLAG_EVIDENCE_CHANGED",
    )
    _require(
        _file_hash(evidence / "live-validation.json") == CONTENT_VALIDATION_SHA256,
        "CONTENT_VALIDATION_EVIDENCE_CHANGED",
    )
    docs = json.loads((evidence / "documentation.json").read_text())
    validation = json.loads((evidence / "live-validation.json").read_text())["results"]
    cache_path = foundation / "siep-mapping/official-codelist-metadata-cache.json"
    load_official_codelist_cache(cache_path)  # Public loader validates all dictionary identities.
    cache = json.loads(cache_path.read_text())["codelists"]
    mappings = _rows(foundation / "siep-mapping/dataflow-mapping-candidates.jsonl.gz")
    dsds = _rows(foundation / "siep-mapping/dsd-mapping-candidates.jsonl.gz")
    assignment = json.loads((foundation / "terminal-recovery/assignment.json").read_text())
    recovery = json.loads((foundation / "terminal-recovery/recovery-evidence.json").read_text())
    run = _one(recovery["runs"], "run_id", "terminal-recovery-20260908-r3")
    contracts = {}
    for flow_id in FLOW_IDS:
        flow = _one(mappings, "source_dataset_id", flow_id)
        target = _one(assignment["siep_targets"], "source_dataset_id", flow_id)
        expected_dsd, series_key, unit_code = SERIES[flow_id]
        dsd = _one(dsds, "structure_ref", expected_dsd)
        dimensions = flow["dimension_field_keys"]
        _require(flow["structure_ref"] == target["dsd_ref"] == expected_dsd, "FLOW_DSD_MISMATCH")
        _require(dimensions == target["dimension_field_keys"], "DIMENSION_ORDER_CHANGED")
        codes = dict(zip(dimensions, series_key.split("."), strict=True))
        codes.update(UNIT_MEASURE=unit_code, OBS_STATUS="A")
        field_keys = [*dimensions, "TIME_PERIOD", "OBS_VALUE", "OBS_STATUS", "UNIT_MEASURE"]
        _require(
            {f["source_field_key"] for f in dsd["field_candidates"]} == set(field_keys),
            "DSD_FIELD_SET_CHANGED",
        )
        fields = {}
        for field in dsd["field_candidates"]:
            key = field["source_field_key"]
            record = {"role": field["source_role"], "position": field["sdmx_position"]}
            if key in codes:
                ref = field["source_codelist_ref"].split("=", 1)[-1]
                record["member"] = _dictionary_member(cache, ref, codes[key])
            record["use"] = {
                "TIME_PERIOD": "Source annual observation key; retain as published.",
                "OBS_VALUE": "Finite numerical source statistic; no imputation or scaling.",
                "OBS_STATUS": "Preserve exact source status; no generic SDMX status substitution.",
                "UNIT_MEASURE": "Explicit unit attribute; never default from metric name.",
            }.get(key, "Exact dimension in the recovered series key; no alias substitution.")
            fields[key] = record
        result = _one(run["siep"], "source_dataset_id", flow_id)
        receipts = [r for r in result["observations"] if r.get("requested_slice_verified") is True]
        _require(len(receipts) == 1, "RECOVERED_SLICE_RECEIPT_REQUIRED")
        receipt = receipts[0]
        _require(
            receipt["exact_identity_verified"] is True
            and receipt["parsed"]["access_success"] is True
            and receipt["request_url"].endswith("/" + series_key)
            and receipt["parsed"]["dsd_ref"] == expected_dsd
            and receipt["parsed"]["grain_observation"]["candidate_key_unique_in_bounded_rows"]
            is True,
            "RECOVERY_RECEIPT_MISMATCH",
        )
        inspection = docs["series_inspections"][flow_id]
        value_validation = _one(validation, "flow_id", flow_id)
        _require(
            inspection["series_key"] == series_key and inspection["unit_codes"] == [unit_code],
            "CONTENT_ATTRIBUTE_MISMATCH",
        )
        flow_doc = docs["documents"]["geo_flow" if flow_id == GEO else "survival_flow"]
        _require(
            flow_doc["flow_id"] == flow_id and flow_doc["dsd_ref"] == expected_dsd,
            "STATISTICAL_DOCUMENT_FLOW_MISMATCH",
        )
        unresolved = [
            {
                "id": "source_message_marked_test",
                "requirement": "DANE must clarify why the exact public data response declares "
                "Header/Test=true, or supply a non-test response with revision evidence. "
                "Do not silently discard or default the explicit test flag.",
                "evidence_checked": ["test-flag-discovery.json", "sdmx_message_schema"],
                "blocks": ["production_statistic_promotion"],
            },
            {
                "id": "universe_revision_bridge",
                "requirement": "Official applicability statement linking the REBE/RELAB flow's "
                "2021-2024 observations to the exact MDE inclusion/exclusion and economic-versus-"
                "employer population rules. The 2022 methodology documents 2018-2020 only.",
                "evidence_checked": ["dane_demography_2022:13-24", flow_doc["url"]],
                "blocks": ["fully_resolved_statistical_projection", "cross_source_universe_join"],
            },
        ]
        if flow_id == SURVIVAL:
            unresolved.extend(
                [
                    {
                        "id": "source_percentage_domain_conflict",
                        "requirement": "DANE correction or documentation reconciling the PT "
                        "unit with all three recovered observations exceeding 100. No rescaling, "
                        "clamping, alternative denominator or relabeling is evidence-backed.",
                        "evidence_checked": [
                            "live-validation.json",
                            "DANE:CL_UNIT_MEASURE(1.0):PT",
                        ],
                        "blocks": ["source_fact_projection", "production_statistic_promotion"],
                    },
                    {
                        "id": "survival_period_anchor",
                        "requirement": "Official statement that TIME_PERIOD is the birth "
                        "cohort year t or the survival follow-up year t+1 for this exact series. "
                        "Y1=t+1 alone does not identify the TIME_PERIOD anchor.",
                        "evidence_checked": [
                            "DANE:CL_TASA_SV(1.0):Y1",
                            "dane_demography_2022:24",
                            flow_doc["url"],
                        ],
                        "blocks": [
                            "cohort_year_derivation",
                            "follow_up_year_derivation",
                            "denominator_join",
                        ],
                    },
                    {
                        "id": "activity_cohort_reference",
                        "requirement": "Official rule stating whether CIIU section B is assigned "
                        "at cohort birth or follow-up, and the classification revision applied to "
                        "each recovered year. Codelist version 1.1 is not a CIIU revision date.",
                        "evidence_checked": ["DANE:CL_CIIU(1.1):B", flow_doc["url"]],
                        "blocks": [
                            "cross_version_activity_join",
                            "section_denominator_reconstruction",
                        ],
                    },
                ]
            )
        context = {
            "contract_version": VERSION,
            "flow_id": flow_id,
            "dsd_ref": expected_dsd,
            "measure_code": codes["MEASURE"],
            "series_key": series_key,
            "flow_mapping_sha256": _hash(flow),
            "dsd_mapping_sha256": _hash(dsd),
            "dictionary_cache_sha256": PINNED_INPUTS[
                "siep-mapping/official-codelist-metadata-cache.json"
            ],
            "documentation_sha256": DOCUMENTATION_SHA256,
            "content_body_sha256": inspection["body_sha256"],
            "recovery_body_sha256": receipt["response_body_sha256"],
            "source_message_test": inspection["source_message_test"],
            "dataset_action": inspection["dataset_action"],
            "test_flag_receipt_sha256": TEST_FLAG_RECEIPT_SHA256,
            "content_validation_sha256": CONTENT_VALIDATION_SHA256,
            "content_validation_body_sha256": value_validation["body_sha256"],
            "whole_resource_approved": False,
        }
        contract = {
            "context": context,
            "content_validation": value_validation,
            "series_key": series_key,
            "field_keys": field_keys,
            "field_mappings": fields,
            "fixed_codes": codes,
            "periods": inspection["periods"],
            "grain": {
                "key": [*dimensions, "TIME_PERIOD"],
                "uniqueness_scope": "three returned rows",
                "statistical_unit": "enterprise aggregate",
                "entity_identifier": False,
            },
            "measure": fields["MEASURE"]["member"],
            "unit": {
                "source_code": unit_code,
                "canonical_unit": "count" if flow_id == GEO else "percent",
                "multiplier": 1,
                "evidence": fields["UNIT_MEASURE"]["member"],
                "denominator": {
                    "status": "not_a_rate",
                    "reason": "Explicit NUMBER count unit and quantity measure.",
                }
                if flow_id == GEO
                else {
                    "status": "documented_methodology_requires_flow_revision_bridge",
                    "formula": "100 * surviving_birth_cohort_members_at_t_plus_1 / births_at_t",
                    "numerator": "Original cohort members remaining active with continuity.",
                    "denominator": "All births in base year t in the same statistical population.",
                    "evidence": "dane_demography_2022:23-24",
                    "computable_from_this_series": False,
                },
            },
            "period": {
                "encoding": "YYYY",
                "frequency": "annual",
                "source_field": "TIME_PERIOD",
                "meaning": "annual source reference period"
                if flow_id == GEO
                else "annual source label; cohort anchor unresolved",
                "source_query_window": ["2020", "2025"],
                "query_end_is_observed_year": False,
            },
            "geography": {
                "source_code": codes["LOCAL_GEOGR"],
                "source_member": fields["LOCAL_GEOGR"]["member"],
                "coverage": "national, declared by exact flow description",
                "interpretation": "source total within national flow coverage"
                if flow_id == GEO
                else "source dimension not applicable; national coverage is declared by the flow",
                "canonical_geography_id": None,
                "divipola_join_allowed": False,
                "join_requirement": "Reviewed geography crosswalk and vintage required; "
                "_T and _Z are not DIVIPOLA identifiers.",
            },
            "categories": {
                key: fields[key]["member"]
                for key in dimensions
                if key not in {"LOCAL_GEOGR", "FREQ", "MEASURE"}
            },
            "category_interpretation": "B is the documented CIIU section "
            "Explotación de minas y canteras; Y1 is t+1. _Z retains the exact dictionary label, "
            "including No aplica/Vacio for TAMANO. "
            "It is not Total, missing observation, wildcard, zero or an invented default."
            if flow_id == SURVIVAL
            else "This series has no activity, sex or size dimension; do not manufacture them.",
            "status": fields["OBS_STATUS"]["member"],
            "null_policy": "Reject null, missing, suppressed or unknown values/status; "
            "never coerce to zero. Only observed status A is in scope. "
            "The source label does not certify finality or accuracy.",
            "statistical_universe": {
                "source_declaration": flow_doc["finding"],
                "fully_resolved": False,
                "requirement": "universe_revision_bridge",
            },
            "unresolved": unresolved,
            "allowed_projection": "SourceIndicatorObservation with limitations; "
            "main review required before integration",
            "statistical_projection_approved": False,
            "whole_resource_approved": False,
            "raw_pii_retained": False,
            "evidence": {
                "flow_document": flow_doc,
                "content_inspection": inspection,
                "held_recovery_run": run["run_id"],
                "held_recovery_receipt": receipt,
                "flow_binding": flow["evidence"]["dataflow_binding"],
            },
        }
        contracts[flow_id] = contract
    return SiepContracts(
        _canonical(
            {
                "version": VERSION,
                "inputs": PINNED_INPUTS,
                "scope": "two recovered series only",
                "contracts": contracts,
            }
        )
    )


def _xml_values(element: Any) -> dict[str, str]:
    result = {}
    _require(not element.attrib, "UNEXPECTED_CONTAINER_ATTRIBUTES")
    for child in element:
        _require(
            child.tag == f"{{{GENERIC}}}Value"
            and set(child.attrib) == {"id", "value"}
            and len(child) == 0,
            "UNEXPECTED_VALUE_ELEMENT",
        )
        key = child.attrib["id"]
        _require(key not in result, "DUPLICATE_FIELD")
        result[key] = child.attrib["value"]
    return result


def inspect_observation_xml(bundle: SiepContracts, flow_id: str, payload: bytes) -> dict[str, Any]:
    """Validate bounded real bytes and return aggregate evidence without values.

    Strictly accepts the GenericData layout observed in the recovered slices.
    Unreviewed layouts/attribute attachment changes fail rather than being guessed.
    """
    contract = bundle.contract(flow_id)
    _require(type(payload) is bytes and 0 < len(payload) <= MAX_BYTES, "RESPONSE_BYTE_BOUND")
    try:
        root = xml.fromstring(payload)
    except (xml.ParseError, DefusedXmlException) as error:
        raise ValueError("SIEP_SEMANTICS:INVALID_XML") from error
    _require(root.tag == f"{{{MESSAGE}}}GenericData", "GENERIC_DATA_REQUIRED")
    agency, identifier, version = flow_id.split(":")
    refs = root.findall(
        f"{{{MESSAGE}}}Header/{{{MESSAGE}}}Structure/{{{COMMON}}}StructureUsage/Ref"
    )
    _require(
        len(refs) == 1
        and refs[0].attrib == {"agencyID": agency, "id": identifier, "version": version},
        "EXPLICIT_FLOW_IDENTITY_REQUIRED",
    )
    datasets = root.findall(f"{{{MESSAGE}}}DataSet")
    headers = root.findall(f"{{{MESSAGE}}}Header")
    _require(len(headers) == 1 and len(root) == 2, "EXACT_MESSAGE_CONTENT_REQUIRED")
    test_flags = headers[0].findall(f"{{{MESSAGE}}}Test")
    _require(
        len(test_flags) == 1 and (test_flags[0].text or "").strip() in {"false", "true", "0", "1"},
        "EXPLICIT_TEST_FLAG_REQUIRED",
    )
    message_test = test_flags[0].text.strip() in {"true", "1"}
    _require(message_test is contract["context"]["source_message_test"], "TEST_FLAG_CHANGED")
    _require(len(datasets) == 1, "EXACT_DATASET_REQUIRED")
    dataset = datasets[0]
    _require(set(dataset.attrib) <= {"action", "structureRef"}, "DATASET_ATTRIBUTES_CHANGED")
    _require(
        dataset.attrib.get("action") == contract["context"]["dataset_action"],
        "DATASET_ACTION_CHANGED",
    )
    if "structureRef" in dataset.attrib:
        structures = headers[0].findall(f"{{{MESSAGE}}}Structure")
        _require(
            len(structures) == 1
            and dataset.attrib["structureRef"] == structures[0].attrib.get("structureID"),
            "DATASET_STRUCTURE_BINDING_CHANGED",
        )
    series = dataset.findall(f"{{{GENERIC}}}Series")
    _require(len(series) == 1 and len(dataset) == 1, "EXACT_SERIES_REQUIRED")
    series = series[0]
    _require(not series.attrib, "UNEXPECTED_SERIES_ATTRIBUTES")
    keys = series.findall(f"{{{GENERIC}}}SeriesKey")
    observations = series.findall(f"{{{GENERIC}}}Obs")
    _require(len(keys) == 1 and len(series) == len(observations) + 1, "UNEXPECTED_SERIES_FIELDS")
    _require(0 < len(observations) <= MAX_ROWS, "OBSERVATION_ROW_BOUND")
    dimensions = _xml_values(keys[0])
    expected_dimensions = {
        k: v for k, v in contract["fixed_codes"].items() if k not in {"OBS_STATUS", "UNIT_MEASURE"}
    }
    _require(dimensions == expected_dimensions, "EXACT_SERIES_KEY_REQUIRED")
    periods = set()
    for obs in observations:
        _require(not obs.attrib, "UNEXPECTED_OBSERVATION_ATTRIBUTES")
        parts = {
            tag: obs.findall(f"{{{GENERIC}}}{tag}")
            for tag in ("ObsDimension", "ObsValue", "Attributes")
        }
        _require(
            len(obs) == 3 and all(len(v) == 1 for v in parts.values()), "EXACT_OBSERVATION_FIELDS"
        )
        for tag in ("ObsDimension", "ObsValue"):
            _require(
                set(parts[tag][0].attrib) == {"value"} and len(parts[tag][0]) == 0,
                "EXACT_OBSERVATION_VALUE_ATTRIBUTE",
            )
        attributes = _xml_values(parts["Attributes"][0])
        _require(set(attributes) == {"OBS_STATUS", "UNIT_MEASURE"}, "EXACT_ATTRIBUTE_SET_REQUIRED")
        period = parts["ObsDimension"][0].attrib["value"]
        _require(period not in periods, "DUPLICATE_OBSERVATION_KEY")
        periods.add(period)
        lexical = parts["ObsValue"][0].attrib["value"]
        _require(
            len(lexical) <= 64 and re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", lexical) is not None,
            "NUMERIC_LEXICAL_FORM",
        )
        try:
            number = Decimal(lexical)
        except InvalidOperation as error:
            raise ValueError("SIEP_SEMANTICS:INVALID_NUMBER") from error
        _validate_fields(
            contract, {**dimensions, **attributes, "TIME_PERIOD": period, "OBS_VALUE": number}
        )
    # Existing public parser independently checks SDMX namespace/envelope and dictionary membership.
    flow = {
        "dataflow_reference": {"agency_id": agency, "id": identifier, "version": version},
        "dsd_ref": contract["context"]["dsd_ref"],
        "dimension_field_keys": list(expected_dimensions),
        "attribute_field_keys": ["OBS_STATUS", "UNIT_MEASURE"],
        "time_field_key": "TIME_PERIOD",
        "primary_measure_field_key": "OBS_VALUE",
        "source_dataset_id": flow_id,
        "source_identity": f"dane_siep_sdmx:dataset_id:{flow_id}",
        "flow_id": flow_id,
        "field_candidates": [
            {
                "source_field_id": k,
                "source_role": v["role"],
                "source_codelist_ref": v.get("member", {}).get("codelist_ref"),
            }
            for k, v in contract["field_mappings"].items()
        ],
    }
    dictionary = {
        v["member"]["codelist_ref"]: {"code_ids": {v["member"]["code"]}}
        for v in contract["field_mappings"].values()
        if "member" in v
    }
    profile = parse_observation_body(payload, flow, dictionary)
    _require(profile["access_success"] is True, "PUBLIC_PARSER_REJECTED")
    _require(
        profile["rows_observed"] == len(observations)
        and all(f["dictionary_code_unmatched_count"] == 0 for f in profile["field_profiles"]),
        "PUBLIC_PARSER_PROFILE_MISMATCH",
    )
    return {
        "version": VERSION,
        "flow_id": flow_id,
        "dsd_ref": contract["context"]["dsd_ref"],
        "series_key": contract["series_key"],
        "body_sha256": hashlib.sha256(payload).hexdigest(),
        "response_bytes": len(payload),
        "rows_validated": len(observations),
        "periods": sorted(periods),
        "unit_codes": [contract["fixed_codes"]["UNIT_MEASURE"]],
        "status_codes": ["A"],
        "numeric_constraints_passed": True,
        "source_observation_projection_valid": True,
        "source_message_test": message_test,
        "dataset_action": dataset.attrib["action"],
        "production_statistic_eligible": False,
        "production_blockers": [gap["id"] for gap in contract["unresolved"]],
        "statistical_projection_approved": False,
        "whole_resource_approved": False,
        "raw_values_retained": False,
        "raw_pii_retained": False,
    }


def export_mappings(
    foundation: Path = FOUNDATION, evidence: Path = EVIDENCE
) -> list[dict[str, Any]]:
    """Self-contained UI export from retained release evidence, without registration."""
    return load_contracts(foundation, evidence).export_mappings()


if __name__ == "__main__":
    print(
        json.dumps(
            {"version": VERSION, "mappings": export_mappings()}, ensure_ascii=False, indent=2
        )
    )
