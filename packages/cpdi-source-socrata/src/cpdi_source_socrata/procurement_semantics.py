"""Exact SECOP II semantics and bounded, aggregate-only partition guards.

The public exporter is JSON serializable. This module neither fetches data nor
writes a registry. Historical probes are evidence, never runtime membership or
global uniqueness proof. Caller-owned grouped keys remain ephemeral: reports
contain only counts and fixed issue codes, never keys, rows, or value hashes.
"""

# Exact citation URLs and contract text are intentionally single JSON values.
# ruff: noqa: E501

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from cpdi_contracts import canonical_json_dumps, canonical_json_hash

CONTRACTS_SOURCE = "www.datos.gov.co:jbjy-vk9h"
PROCESSES_SOURCE = "www.datos.gov.co:p6dx-8zbt"
PROVIDER_REGISTRY_SOURCE = "www.datos.gov.co:qmzu-gj57"
VERSION = "secop2-procurement-semantics/1"
MAX_KEY_GROUPS = 1000
COMPANY_PROVIDER_BRIDGE_JOIN_ID = "secop2-company-provider-bridge/1"
# Exact metadata dataTypeName pins for every field the company join reads. They
# bind the used fields only; a whole-view pin would reject unrelated new columns.
COMPANY_PROCUREMENT_SCHEMA = {
    PROVIDER_REGISTRY_SOURCE: {
        "nit": "text",
        "codigo": "text",
        "fecha_creacion": "calendar_date",
    },
    CONTRACTS_SOURCE: {
        "id_contrato": "text",
        "codigo_proveedor": "text",
        "nit_entidad": "number",
        "nombre_entidad": "text",
        "fecha_de_firma": "calendar_date",
        "valor_del_contrato": "number",
        "estado_contrato": "text",
    },
}
CONTRACT_DOCUMENT = "https://www.colombiacompra.gov.co/wp-content/uploads/2026/01/Diccionario_de_Datos_RegistrosAdministrativos-1.pdf"
PROCESS_DOCUMENT = (
    "https://www.datos.gov.co/api/views/s2tk-xck7/files/b208b4ff-27c8-4a17-8caf-8ebf0865f0d7"
)

SCHEMA_PINS = {
    CONTRACTS_SOURCE: {
        "field_types_sha256": "e892a0ff9d9ba0e6490b721ca4aa9883b7d900adeb1cb2ec6a0661125701f0ac",
        "view_last_modified": 1783410951,
    },
    PROCESSES_SOURCE: {
        "field_types_sha256": "88734a0a0629fc228f4fe1d674e521418bf7e4f463fdff6b019fdbb6e139eb5c",
        "view_last_modified": 1779126852,
    },
}


def canonical_json_bytes(value: object) -> bytes:
    """Compatibility bytes via P01's public serializer; non-finite JSON rejects.

    Valid JSON retains exact historical sidecar byte/hash parity. P01 exclusively
    owns canonicalization; this wrapper only encodes its public text as UTF-8.
    """
    return canonical_json_dumps(value).encode("utf-8")


def export_procurement_contracts() -> dict[str, Any]:
    """Return standalone exact contracts; no whole-resource or company approval."""
    return {
        "schema_version": VERSION,
        "whole_resource_semantic_approval": False,
        "canonical_company_identity": False,
        "global_key_uniqueness": "not_proven",
        "source_schema_pins": copy.deepcopy(SCHEMA_PINS),
        "evidence_receipts": [
            {
                "id": "contract_dictionary",
                "url": CONTRACT_DOCUMENT,
                "sha256": "322342a2fdc5a77ac73e9e6735882695d33d6c0f5689503519a2447c64fb03b1",
                "pages": [14, 15, 17],
                "retrieved_at": "2026-09-08T14:12:55.929894+00:00",
            },
            {
                "id": "process_dictionary",
                "url": PROCESS_DOCUMENT,
                "sha256": "2732c404833963fc39ab8490bcda1e8a84936db5361c005f94a867874dfe1e0c",
                "pages": [1, 3],
                "retrieved_at": "2026-09-08T14:12:54.709166+00:00",
                "document_version": "01; effective 2021-06-24; explicitly names p6dx-8zbt",
            },
            {
                "id": "live_metadata_contracts",
                "source_identity": CONTRACTS_SOURCE,
                "url": "https://www.datos.gov.co/api/views/jbjy-vk9h",
                "body_sha256": "db6b57d1ee8f0392d4e0a5df6fe170f20d2f61c9a2b7121c091889685512d71a",
                "rows_updated_at": 1788867917,
            },
            {
                "id": "live_metadata_processes",
                "source_identity": PROCESSES_SOURCE,
                "url": "https://www.datos.gov.co/api/views/p6dx-8zbt",
                "body_sha256": "154289f52eb835ad00b46e4c4b3276d96f58fc5ae3e40a47ab02d20842e214d1",
                "rows_updated_at": 1788806008,
            },
            {
                "id": "process_id_probe",
                "receipt_file": "aggregate-receipts.json",
                "receipt_path": "process_probes[0]",
                "scope": "historical_selected_20_keys",
                "observed_at": "2026-09-08T14:12:29.983474+00:00",
                "selected_keys": 20,
                "matched_keys": 0,
                "left_records": 638,
            },
            {
                "id": "portfolio_probe",
                "receipt_file": "aggregate-receipts.json",
                "receipt_path": "process_probes[1]",
                "scope": "historical_selected_20_keys",
                "observed_at": "2026-09-08T14:13:58.205289+00:00",
                "selected_keys": 20,
                "matched_keys": 20,
                "left_records": 638,
                "right_duplicate_key_buckets": 0,
            },
            {
                "id": "supplier_probe",
                "receipt_file": "aggregate-receipts.json",
                "receipt_path": "supplier_runtime_probe",
                "scope": "historical_selected_20_keys",
                "observed_at": "2026-09-08T14:22:43.955458+00:00",
                "selected_keys": 20,
                "matched_keys": 16,
                "left_records": 54,
                "matched_left_records": 40,
                "unmatched_left_records": 14,
                "raw_inner_join_records": 14814,
                "right_duplicate_key_buckets": 16,
                "safe_partition_receipt_sha256": "412e8c55233dbaa46068b46435951d4f41116171ce8d2a182977b4afa1ed06ef",
            },
        ],
        "joins": [
            {
                "id": "secop2-contract-process-id/1",
                "left": {"source_identity": CONTRACTS_SOURCE, "field": "proceso_de_compra"},
                "right": {"source_identity": PROCESSES_SOURCE, "field": "id_del_proceso"},
                "cardinality": "many_to_one",
                "status": "rejected_namespace_unproven",
                "evidence": ["contract_dictionary", "process_dictionary", "process_id_probe"],
                "reason": "Different documented identifier roles; 0 of 20 selected keys match. Do not replace prefixes or join numeric suffixes.",
            },
            {
                "id": "secop2-contract-portfolio/1",
                "left": {"source_identity": CONTRACTS_SOURCE, "field": "proceso_de_compra"},
                "right": {"source_identity": PROCESSES_SOURCE, "field": "id_del_portafolio"},
                "cardinality": "many_to_one",
                "status": "review_only",
                "evidence": ["contract_dictionary", "process_dictionary", "portfolio_probe"],
                "reason": "20 of 20 keys match, covering 638 contracts; no explicit official cross-field namespace bridge located. Portfolio is separately documented from process. Runtime right-key uniqueness still required.",
            },
            {
                "id": "secop2-supplier-account-membership/1",
                "left": {"source_identity": CONTRACTS_SOURCE, "field": "codigo_proveedor"},
                "right": {"source_identity": PROCESSES_SOURCE, "field": "codigoproveedor"},
                "namespace": "SECOP_II_supplier_platform_code",
                "cardinality": "many_to_one_to_grouped_key_reference",
                "right_projection": "GROUP BY codigoproveedor; membership only",
                "query_contract": {
                    "left_select": "codigo_proveedor,count(*) as records",
                    "left_group": "codigo_proveedor",
                    "right_select": "codigoproveedor,count(*) as records",
                    "right_group": "codigoproveedor",
                    "right_filter": "codigoproveedor IN (all selected ephemeral left keys)",
                    "right_limit": "selected key count + 1; unexpected keys or groups reject",
                },
                "status": "executable_partition_guard",
                "evidence": ["contract_dictionary", "process_dictionary", "supplier_probe"],
                "allowed_inference": "contract-side record has same platform code present in selected process-source snapshot",
                "forbidden_inference": [
                    "this is that contract's process",
                    "same legal company",
                    "NIT equality",
                    "supplier revenue",
                    "historical status at signature",
                ],
                "normalization": "none; exact text equality, preserving leading zeros",
                "supported_key_subset": "positive ASCII decimal strings only; conservative observed subset, not universal namespace syntax",
                "unmatched_policy": "retain unmatched counts; absence is not an adverse conclusion",
                "raw_process_row_join": "reject; duplicate right supplier codes multiply contract records",
            },
        ],
        "fact_contract": {
            "id": "secop2-contract-signature-count/1",
            "source_identity": CONTRACTS_SOURCE,
            "fields": {
                "id_contrato": "platform contract identifier",
                "fecha_de_firma": "contract signature date",
            },
            "grain": "one explicitly bounded half-open signature-date cohort",
            "unit": "distinct_contract_count",
            "currency": None,
            "scale": 1,
            "status": "executable_partition_guard",
            "null_rule": "missing contract IDs reject; repeated contract IDs reject one-record-per-contract grain",
            "excluded": {
                "valor_del_contrato": "total amount documented; currency and scale not independently specified in these field documents",
                "documento_proveedor": "typed supplier document may identify a person; no values or joins retained",
                "referencia_del_contrato": "entity-entered reference, not platform contract ID",
            },
        },
        "temporal_policy": {
            "mode": "as_observed_source_snapshot",
            "left_date": "fecha_de_firma",
            "right_date": "fecha_de_publicacion_del",
            "same_date_filter_on_both_sources": "not_equivalent",
            "status": "current source report, not event-time history or lifecycle equivalence",
            "source_universe": "processes include unawarded and ongoing records; contracts are a distinct publication",
            "source_update_skew": "sources refresh separately; retain before/after revisions and retrieval times",
        },
        "runtime_requirements": {
            "max_key_groups": MAX_KEY_GROUPS,
            "right_lookup": "all selected left keys, no time/status filter",
            "metadata": "both source schema hashes and view revisions must match; rowsUpdatedAt must be stable before/after each partition read",
            "evidence": "caller supplies source-native grouped counts and a partition receipt; old sample matches do not authorize a new partition",
            "raw_values_retained": False,
            "value_hashes_retained": False,
        },
        "historical_probe_evidence": {
            "receipt_file": "aggregate-receipts.json",
            "date": "2026-09-08",
            "scope": "2026-09-01 signature/publication cohorts and selected 20-key lookups",
            "global_uniqueness": "not_proven",
            "global_match_coverage": "not_proven",
        },
    }


def export_procurement_mappings() -> list[dict[str, Any]]:
    """UI records with literal fields owned by exactly one source per record.

    Contract export remains separate. These are displayable mapping definitions,
    not facts, whole-resource approvals, or evidence that a new partition passed.
    The two sides of each join share a contract_id but have distinct mapping_ids.
    """
    bundle = export_procurement_contracts()
    receipts = {item["id"]: item for item in bundle["evidence_receipts"]}
    common = {
        "scope": "supplied_runtime_partition_only",
        "whole_resource_semantic_approval": False,
        "canonical_company_identity": False,
        "global_key_uniqueness": "not_proven",
    }
    count = bundle["fact_contract"]
    records = [
        {
            **common,
            "mapping_id": count["id"],
            "contract_id": count["id"],
            "source_identity": CONTRACTS_SOURCE,
            "kind": "contract_signature_count",
            "grain": count["grain"],
            "status": count["status"],
            "fields": [
                {
                    "source": "id_contrato",
                    "target": "IndicatorObservation.contracts",
                    "rule": "Count distinct platform contract IDs only after record, non-null and distinct counts agree in the supplied cohort.",
                    "unit": "distinct_contract_count",
                },
                {
                    "source": "fecha_de_firma",
                    "target": "ProcurementContract.signature_period",
                    "rule": "Filter the documented signature date with an explicit half-open floating-date interval; bind that interval to the partition receipt.",
                },
            ],
            "warnings": [
                "Counts do not authorize supplier membership or process-contract relationships.",
                "No currency, amount sum, payment, or supplier revenue inference.",
                "Runtime partition evidence and stable source revisions are required; historical probes are not runtime approval.",
            ],
            "evidence_receipts": [
                receipts["contract_dictionary"],
                receipts["live_metadata_contracts"],
            ],
        }
    ]
    for join in bundle["joins"]:
        membership = join["id"] == "secop2-supplier-account-membership/1"
        portfolio = join["id"] == "secop2-contract-portfolio/1"
        kind = (
            "supplier_account_membership"
            if membership
            else "portfolio_join_review"
            if portfolio
            else "process_join_rejected"
        )
        target = (
            "SupplierPlatformMembership"
            if membership
            else "CandidatePortfolioJoin"
            if portfolio
            else "RejectedProcessJoin"
        )
        for side, suffix in (("left", "contracts"), ("right", "processes")):
            binding = join[side]
            if membership:
                grain = (
                    "contract-source record counts grouped by exact supplier platform code in the supplied partition"
                    if side == "left"
                    else "one membership reference per exact supplier platform code from all selected-key process-source groups"
                )
                rule = (
                    "Use exact text supplier-code membership against the grouped process-source key reference; preserve left record counts and report matched and unmatched totals."
                    if side == "left"
                    else "Group exact supplier platform codes for existence only; retain multiplicity for the raw join guard, without selecting a process, award or status row."
                )
                warnings = [
                    "Platform-code membership is not a contract-to-process edge or canonical company identity.",
                    "Membership counts contract-source records, not distinct contracts, suppliers or companies; use the separate signature-count contract for contract counts.",
                    "Raw right-side repetition blocks many-to-one; leading zeros are preserved and unsupported code syntax rejects.",
                    "Current snapshot membership does not establish status at signature time; retain unmatched counts without adverse conclusions.",
                    "Runtime schema, revision and complete selected-key lookup checks remain required.",
                ]
            else:
                grain = "candidate contract-reference to process-source key association; no executable relationship projection"
                rule = (
                    "Review only: an explicit official cross-field namespace bridge is still required; sampled membership cannot approve this field pairing."
                    if portfolio
                    else "Rejected: the process identifier namespace equivalence is unproven; do not replace prefixes, compare numeric suffixes or create edges."
                )
                warnings = [
                    join["reason"],
                    "No runtime acceptance, global uniqueness or canonical company identity is granted.",
                ]
            records.append(
                {
                    **common,
                    "mapping_id": join["id"] + "/" + suffix,
                    "contract_id": join["id"],
                    "source_identity": binding["source_identity"],
                    "kind": kind,
                    "side": side,
                    "grain": grain,
                    "fields": [
                        {
                            "source": binding["field"],
                            "target": target + "." + side + "_key",
                            "rule": rule,
                        }
                    ],
                    "warnings": warnings,
                    "status": join["status"],
                    "cardinality": join["cardinality"],
                    "evidence_receipts": [receipts[key] for key in join["evidence"]],
                }
            )
    return copy.deepcopy(records)


def _result(issues: list[str], facts: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "schema_version": VERSION,
        "accepted": not issues,
        "issue_codes": sorted(set(issues)),
        "facts": facts if not issues else None,
        "scope": "supplied_runtime_partition_only",
        "global_key_uniqueness": "not_proven",
        "canonical_company_identity": False,
        "raw_values_retained": False,
    }


def _evidence_issues(evidence: Mapping[str, Any], sources: Sequence[str]) -> list[str]:
    issues = []
    if not isinstance(evidence, Mapping) or not isinstance(evidence.get("sources"), Mapping):
        return ["PARTITION_EVIDENCE_REQUIRED"]
    if evidence.get("temporal_mode") != "as_observed_source_snapshot":
        issues.append("TEMPORAL_CONTEXT_UNSUPPORTED")
    if evidence.get("partition_complete") is not True:
        issues.append("PARTITION_COMPLETENESS_UNPROVEN")
    for source in sources:
        entry = evidence.get("sources", {}).get(source, {})
        if not isinstance(entry, Mapping):
            issues.append("SOURCE_EVIDENCE_REQUIRED")
            continue
        expected = SCHEMA_PINS[source]
        if entry.get("field_types_sha256") != expected["field_types_sha256"]:
            issues.append("SOURCE_SCHEMA_MISMATCH")
        if entry.get("view_last_modified") != expected["view_last_modified"]:
            issues.append("SOURCE_VIEW_REVISION_MISMATCH")
        before, after = entry.get("rows_updated_before"), entry.get("rows_updated_after")
        if type(before) is not int or before <= 0 or before != after:
            issues.append("SOURCE_DATA_REVISION_UNSTABLE_OR_MISSING")
        for key in ("retrieval_started_at", "retrieval_finished_at"):
            try:
                value = datetime.fromisoformat(entry.get(key, ""))
                if value.utcoffset() is None:
                    raise ValueError
            except (ValueError, TypeError):
                issues.append("RETRIEVAL_TIME_REQUIRED")
        if "RETRIEVAL_TIME_REQUIRED" not in issues:
            if datetime.fromisoformat(entry["retrieval_finished_at"]) < datetime.fromisoformat(
                entry["retrieval_started_at"]
            ):
                issues.append("RETRIEVAL_TIME_REVERSED")
    if not re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("partition_receipt_sha256", ""))):
        issues.append("PARTITION_RECEIPT_REQUIRED")
    return issues


def _groups(rows: Sequence[Mapping[str, Any]], key: str) -> tuple[dict[str, int], list[str]]:
    issues: list[str] = []
    values: dict[str, int] = {}
    if len(rows) > MAX_KEY_GROUPS:
        return {}, ["KEY_GROUP_BOUND_EXCEEDED"]
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {key, "records"}:
            issues.append("EXACT_GROUP_FIELDS_REQUIRED")
            continue
        value, count = row[key], row["records"]
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,32}", value) or int(value) == 0:
            issues.append("UNSUPPORTED_OR_MISSING_PLATFORM_CODE")
            continue
        if type(count) is not int or not 1 <= count <= 1_000_000_000:
            issues.append("INVALID_GROUP_COUNT")
            continue
        if value in values:
            issues.append("DUPLICATE_GROUP_KEY")
        values[value] = count
    return values, issues


def validate_procurement_join(
    *,
    join_id: str,
    left_source: str,
    right_source: str,
    left_key: str,
    right_key: str,
    left_groups: Sequence[Mapping[str, Any]],
    right_groups: Sequence[Mapping[str, Any]],
    evidence: Mapping[str, Any],
    operation: str = "membership",
) -> dict[str, Any]:
    """Validate exact supplier-code membership or reject unsafe process joins.

    Inputs are source-native GROUP BY key, count(*) partitions, not deduplicated
    source rows. A supplier-code match is explicitly NOT a process-contract edge.
    For raw many-to-one validation every right count must equal one; left counts
    can repeat. Only membership emits facts; attribute enrichment is not supported.
    """
    if (left_source, right_source) != (CONTRACTS_SOURCE, PROCESSES_SOURCE):
        return _result(["EXACT_SOURCE_PAIR_REQUIRED"])
    if not isinstance(evidence, Mapping):
        return _result(["PARTITION_EVIDENCE_REQUIRED"])
    if join_id == "secop2-contract-process-id/1":
        return _result(["PROCESS_IDENTIFIER_NAMESPACE_UNPROVEN"])
    if join_id == "secop2-contract-portfolio/1":
        return _result(["PORTFOLIO_NAMESPACE_BRIDGE_REVIEW_REQUIRED"])
    if join_id != "secop2-supplier-account-membership/1" or (left_key, right_key) != (
        "codigo_proveedor",
        "codigoproveedor",
    ):
        return _result(["EXACT_DOCUMENTED_FIELD_PAIR_REQUIRED"])
    issues = _evidence_issues(evidence, (CONTRACTS_SOURCE, PROCESSES_SOURCE))
    if evidence.get("right_lookup_scope") != "all_selected_left_keys_without_time_or_status_filter":
        issues.append("RIGHT_LOOKUP_COVERAGE_UNPROVEN")
    left, left_issues = _groups(left_groups, left_key)
    right, right_issues = _groups(right_groups, right_key)
    issues += left_issues + right_issues
    if set(right) - set(left):
        issues.append("RIGHT_LOOKUP_CONTAINS_UNREQUESTED_KEYS")
    if operation == "raw_many_to_one":
        if any(count > 1 for count in right.values()):
            issues.append("RIGHT_KEY_NOT_UNIQUE")
        # A cardinality check cannot authorize attribute or contract-process edges.
        return _result(issues, {"cardinality_validated": True, "attribute_join_authorized": False})
    if operation != "membership":
        issues.append("JOIN_OPERATION_UNSUPPORTED")
    return _result(
        issues,
        {
            "kind": "supplier_platform_code_membership",
            "unit": "contract_source_record_count",
            "scale": 1,
            "currency": None,
            "selected_key_count": len(left),
            "matched_key_count": len(set(left) & set(right)),
            "unmatched_key_count": len(set(left) - set(right)),
            "contract_records": sum(left.values()),
            "matched_contract_records": sum(n for key, n in left.items() if key in right),
            "unmatched_contract_records": sum(n for key, n in left.items() if key not in right),
            "right_duplicate_key_buckets": sum(n > 1 for n in right.values()),
            "raw_inner_join_records_if_used": sum(
                left[key] * n for key, n in right.items() if key in left
            ),
            "process_contract_relationship": False,
            "as_of": "supplied_source_snapshot; not historical signature-time status",
        },
    )


def validate_contract_count(
    *,
    source_identity: str,
    source_fields: Sequence[str],
    records: int,
    nonnull_contract_ids: int,
    distinct_contract_ids: int,
    period_field: str,
    start: str,
    end: str,
    evidence: Mapping[str, Any],
) -> dict[str, Any]:
    """One-record-per-contract count with exact signature semantics; no money."""
    if not isinstance(evidence, Mapping):
        return _result(["PARTITION_EVIDENCE_REQUIRED"])
    issues = _evidence_issues(evidence, (CONTRACTS_SOURCE,))
    if source_identity != CONTRACTS_SOURCE or set(source_fields) != {
        "id_contrato",
        "fecha_de_firma",
    }:
        issues.append("EXACT_CONTRACT_FIELDS_REQUIRED")
    if period_field != "fecha_de_firma":
        issues.append("SIGNATURE_PERIOD_REQUIRED")
    if evidence.get("left_partition") != {"period_field": period_field, "start": start, "end": end}:
        issues.append("PARTITION_PERIOD_EVIDENCE_MISMATCH")
    try:
        first, last = datetime.fromisoformat(start), datetime.fromisoformat(end)
        if first.tzinfo is not None or last.tzinfo is not None or not first < last:
            raise ValueError
    except (TypeError, ValueError):
        issues.append("INVALID_FLOATING_SIGNATURE_INTERVAL")
    counts = (records, nonnull_contract_ids, distinct_contract_ids)
    if any(type(n) is not int or n < 0 for n in counts):
        issues.append("INVALID_COUNT")
    elif not records == nonnull_contract_ids == distinct_contract_ids:
        issues.append("DUPLICATE_OR_MISSING_CONTRACT_ID")
    return _result(
        issues,
        {
            "kind": "contract_signature_cohort",
            "contracts": distinct_contract_ids,
            "unit": "distinct_contract_count",
            "scale": 1,
            "currency": None,
            "period": {"field": period_field, "start_inclusive": start, "end_exclusive": end},
            "amount_aggregation_authorized": False,
        },
    )


def export_company_procurement_join_contract() -> dict[str, Any]:
    """The exact directory-NIT -> provider code -> contract join; no fuzzy path.

    This is a runtime partition contract, not whole-resource approval. The
    supplied partition must pass ``validate_company_procurement_partition``.
    """
    return copy.deepcopy(
        {
            "id": COMPANY_PROVIDER_BRIDGE_JOIN_ID,
            "schema_version": VERSION,
            "status": "executable_partition_guard",
            "left": {
                "source_identity": "accepted_company_directory_candidate",
                "field": "nit_base",
                "scheme": "NIT_CO_BASE",
            },
            "bridge": {
                "source_identity": PROVIDER_REGISTRY_SOURCE,
                "key_field": "nit",
                "value_field": "codigo",
                "valid_from_field": "fecha_creacion",
            },
            "right": {
                "source_identity": CONTRACTS_SOURCE,
                "key_field": "codigo_proveedor",
                "date_field": "fecha_de_firma",
                "record_id_field": "id_contrato",
                "measure_field": "valor_del_contrato",
            },
            "namespace": "SECOP_II_supplier_platform_code",
            "source_schema": copy.deepcopy(COMPANY_PROCUREMENT_SCHEMA),
            "cardinality": {
                "directory_nit_to_provider_codes": "one_to_many",
                "provider_code_to_nit": "exactly_one_in_reverse_registry_lookup",
                "contract_record_to_provider_code": "many_to_one",
                "contract_record_to_contract_id": "one_to_one_required_for_value_totals",
            },
            "normalization": {
                "nit": "remove '.', '-' and spaces, then exact equality with the directory "
                "nine-digit base; no check digit is stripped, appended or guessed",
                "codigo": "exact text equality preserving leading zeros; positive ASCII "
                "decimal strings only",
            },
            "temporal_policy": {
                "mode": "as_observed_source_snapshot",
                "cohort": "half-open calendar-year interval on fecha_de_firma",
                "bridge_validity": "contract signature date on or after the earliest exact "
                "registry creation date for that provider code",
                "source_update_skew": "rowsUpdatedAt and used-field schema must be identical "
                "before and after the partition reads for both sources",
            },
            "unmatched_policy": "retain counts by reason: registry rows without a supported "
            "code, contracts signed before the provider registration, undated contracts "
            "outside every signature cohort; absence is never an adverse conclusion",
            "ambiguity_policy": "a provider code also registered to any other or unparseable "
            "identifier, or without a registration date, stays unresolved with a reason and "
            "never contributes a matched contract or value",
            "measure": {
                "label": "registered_contract_value",
                "currency": "COP",
                "scale": 1,
                "basis": "nominal registered value at signature as published",
                "aggregation": "sum only for a complete, revision-stable partition where every "
                "matched record has a value and a distinct contract ID, cross-checked against "
                "source-native grouped counts and sums",
                "forbidden_inference": [
                    "payment",
                    "revenue or sales",
                    "executed or invoiced value",
                    "market share",
                ],
            },
            "forbidden_inference": [
                "name-only identity",
                "company identity from provider or buyer names",
                "contract-to-process edge",
                "NIT check-digit equivalence",
                "registry status at signature time",
            ],
            "raw_values_retained": False,
            "whole_resource_semantic_approval": False,
            "canonical_company_identity": False,
        }
    )


def validate_company_procurement_partition(evidence: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the revision-stable, schema-bound partition of both join sources.

    Evidence carries only counts, hashes, revisions and retrieval times; it is
    rejected unless both sources were read against unchanged pinned fields.
    """
    if not isinstance(evidence, Mapping) or not isinstance(evidence.get("sources"), Mapping):
        return _result(["PARTITION_EVIDENCE_REQUIRED"])
    issues: list[str] = []
    if evidence.get("temporal_mode") != "as_observed_source_snapshot":
        issues.append("TEMPORAL_CONTEXT_UNSUPPORTED")
    if set(evidence["sources"]) != set(COMPANY_PROCUREMENT_SCHEMA):
        issues.append("EXACT_SOURCE_PAIR_REQUIRED")
    revisions: dict[str, int] = {}
    for source, fields in COMPANY_PROCUREMENT_SCHEMA.items():
        entry = evidence["sources"].get(source)
        if not isinstance(entry, Mapping):
            issues.append("SOURCE_EVIDENCE_REQUIRED")
            continue
        if entry.get("schema_sha256") != canonical_json_hash(fields):
            issues.append("SOURCE_SCHEMA_MISMATCH")
        before, after = entry.get("rows_updated_before"), entry.get("rows_updated_after")
        if type(before) is not int or before <= 0 or before != after:
            issues.append("SOURCE_DATA_REVISION_UNSTABLE_OR_MISSING")
        else:
            revisions[source] = before
        stamps = []
        for key in ("retrieval_started_at", "retrieval_finished_at"):
            try:
                value = datetime.fromisoformat(entry.get(key, ""))
                if value.utcoffset() is None:
                    raise ValueError
                stamps.append(value)
            except (ValueError, TypeError):
                issues.append("RETRIEVAL_TIME_REQUIRED")
        if len(stamps) == 2 and stamps[1] < stamps[0]:
            issues.append("RETRIEVAL_TIME_REVERSED")
    if not re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("partition_receipt_sha256", ""))):
        issues.append("PARTITION_RECEIPT_REQUIRED")
    return _result(
        issues,
        {
            "kind": "company_provider_bridge_partition",
            "join_id": COMPANY_PROVIDER_BRIDGE_JOIN_ID,
            "temporal_mode": "as_observed_source_snapshot",
            "rows_updated_at": revisions,
            "partition_receipt_sha256": evidence.get("partition_receipt_sha256"),
        },
    )


def schema_fingerprint(field_types: Mapping[str, str]) -> str:
    """Fingerprint the full exact API field/type set for current metadata binding."""
    return canonical_json_hash(dict(field_types))
