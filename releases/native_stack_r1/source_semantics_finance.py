"""Pinned Supersociedades rules, independent of runtime/ontology approval.

``export_contracts()`` and ``export_ui_mappings()`` are JSON serializable.
Evidence ships beside this module under data/source-semantics; ignored research
artifacts are never a runtime or test dependency. ``validate_unit_claim()`` validates
the documented reporting convention ONLY. ``validate_reporting_context()``
checks bounded source context, including explicit balance-sheet dates.
``validate_financial_fact()`` is the consumer gate: all currently unresolved
monetary fields remain excluded, even when their unit/context checks pass.

No network, database, registry writes, locale guessing, or caller-supplied
approval flags. Error codes never echo source values or identifiers.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

_EVIDENCE_PATH = Path(__file__).resolve().parent / "data/source-semantics/finance-evidence.json"
_EVIDENCE_SHA256 = "794fdbb758bb75096eec6ae98727034b916453dd9fa529f28d12e94a010a7aef"
_MAX_EVIDENCE_BYTES = 65_536
_SOURCE_KEYS = {"source_identity", "source_revision", "source_fields"}
_UNIT_KEYS = _SOURCE_KEYS | {"source_field", "currency", "unit", "scale"}
_CONTEXT_KEYS = _SOURCE_KEYS | {
    "source_context",
    "period",
    "consolidation",
    "accounting_framework",
    "universe",
}
_FACT_KEYS = _UNIT_KEYS | _CONTEXT_KEYS | {"value", "operation"}


class FinanceEvidenceError(ValueError):
    """Missing or changed evidence requires a new independently reviewed pin."""


@dataclass(frozen=True)
class FinanceValidation:
    accepted: bool
    scope: str
    issues: tuple[str, ...] = ()

    @property
    def financial_display_allowed(self) -> bool:
        # No fully supported numeric fact contract exists in this evidence set.
        return False

    @property
    def comparison_allowed(self) -> bool:
        return False

    def require(self) -> None:
        if not self.accepted:
            raise ValueError("FINANCE_SEMANTICS_REJECTED:" + ",".join(self.issues))


def _same(left: object, right: object) -> bool:
    """Canonical typed equality: True is not 1, 1000.0 is not 1000."""
    try:
        return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
            right, sort_keys=True, allow_nan=False
        )
    except (TypeError, ValueError):
        return False


def _evidence() -> dict[str, Any]:
    try:
        with _EVIDENCE_PATH.open("rb") as stream:
            body = stream.read(_MAX_EVIDENCE_BYTES + 1)
    except OSError:
        raise FinanceEvidenceError("FINANCE_EVIDENCE_MISSING") from None
    if len(body) > _MAX_EVIDENCE_BYTES:
        raise FinanceEvidenceError("FINANCE_EVIDENCE_TOO_LARGE")
    if hashlib.sha256(body).hexdigest() != _EVIDENCE_SHA256:
        raise FinanceEvidenceError("FINANCE_EVIDENCE_HASH_MISMATCH")
    evidence = json.loads(body)
    if evidence.get("schema_version") != "finance-evidence/1":
        raise FinanceEvidenceError("FINANCE_EVIDENCE_SCHEMA_MISMATCH")
    _validate_primary_documents(evidence)
    return evidence


def _validate_primary_documents(evidence: dict[str, Any]) -> None:
    """A generic reporting manual can never substitute for exact source metadata."""
    for contract in evidence["decision"]["contracts"]:
        identity = contract["source_identity"]
        dataset_id = identity.removeprefix("www.datos.gov.co:")
        url = f"https://www.datos.gov.co/api/views/{dataset_id}.json"
        matching = [r for r in evidence["source_metadata"] if r["url"] == url]
        if len(matching) != 1:
            raise FinanceEvidenceError("FINANCE_PRIMARY_SOURCE_DOCUMENT_MISMATCH")
        receipt = matching[0]
        binding = contract["primary_document_binding"]
        revision = contract["revision"]
        if (
            receipt["metadata"]["id"] != dataset_id
            or receipt["http_status"] != 200
            or binding["source_identity"] != identity
            or binding["url"] != url
            or binding["scope"] != "exact_source_metadata_claim_only"
            or binding["financial_display_authority"] is not False
            or not _same(binding["body_sha256"], receipt["body_sha256"])
            or not _same(revision["metadata_body_sha256"], receipt["body_sha256"])
            or not _same(revision["rows_updated_at"], receipt["metadata"]["rowsUpdatedAt"])
            or not _same(revision["view_last_modified"], receipt["metadata"]["viewLastModified"])
            or sorted(c["fieldName"] for c in receipt["metadata"]["columns"])
            != contract["source_fields"]
        ):
            raise FinanceEvidenceError("FINANCE_PRIMARY_SOURCE_DOCUMENT_MISMATCH")


def export_contracts() -> dict[str, Any]:
    """Fresh JSON-serializable decision, with safe evidence and checksum pins."""
    evidence = _evidence()
    return {
        **evidence["decision"],
        "evidence_files": {"data/source-semantics/finance-evidence.json": _EVIDENCE_SHA256},
        "source_metadata": evidence["source_metadata"],
        "documentation": evidence["documentation"],
        "observed_contexts": evidence["observed_contexts"],
        "ui_mappings": _ui_mappings(evidence["decision"]["contracts"]),
    }


def _ui_mappings(contracts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Explicit reviewed labels, not str(dict) or implicit coercion for the UI.
    unit_labels = {
        "www.datos.gov.co:6cat-2gcs": (
            "COP pesos \u00d7 1000000000000 (billones; source-declared report convention, "
            "not approved cell unit)"
        ),
        "www.datos.gov.co:prwj-nzxa": (
            "COP pesos \u00d7 1000 (miles; source-declared form convention, not approved cell unit)"
        ),
        "www.datos.gov.co:pfdp-zks5": None,
    }
    targets = {
        "a_o_de_corte": "ReportingContext.accounting_cutoff_year",
        "fecha_corte": "ReportingContext.accounting_cutoff",
        "periodo": "ReportingContext.source_period",
        "punto_entrada": "ReportingContext.statement_type",
        "id_punto_entrada": "ReportingContext.entry_point_id",
        "id_taxonomia": "ReportingContext.taxonomy_id",
        "taxonomia": "ReportingContext.taxonomy_label",
    }
    mappings = []
    for contract in contracts:
        fields = []
        for source in contract["source_fields"]:
            disposition = contract["field_dispositions"][source]
            financial = source in contract["financial_fields"]
            field = {
                "source": source,
                "target": (
                    "ReportedFinancialCell.unresolved_value"
                    if financial
                    else targets.get(source, "ExcludedSourceField")
                ),
                "rule": disposition["reason"],
                "status": disposition["status"],
            }
            if financial:
                field["unit"] = unit_labels[contract["source_identity"]]
                field["source_unit_claim"] = dict(contract["unit_rule"])
            fields.append(field)
        mappings.append(
            {
                "source_identity": contract["source_identity"],
                "source_revision": dict(contract["revision"]),
                "mapping_id": contract["contract_id"],
                "grain": contract["grain"],
                "fields": fields,
                "warnings": [
                    "Context and source-unit claims only; no monetary display, comparison or join.",
                    *contract["blockers"],
                ],
                "status": "blocked",
                "financial_display_allowed": False,
                "comparison_allowed": False,
                "whole_resource_approval": False,
                "primary_document_binding": dict(contract["primary_document_binding"]),
            }
        )
    return mappings


def export_ui_mappings() -> list[dict[str, Any]]:
    """Review-only UI descriptions; every finance mapping remains blocked."""
    return _ui_mappings(_evidence()["decision"]["contracts"])


def _source(envelope: Mapping[str, Any], evidence: dict) -> tuple[dict | None, list[str]]:
    contract = next(
        (
            c
            for c in evidence["decision"]["contracts"]
            if _same(c["source_identity"], envelope.get("source_identity"))
        ),
        None,
    )
    if contract is None:
        return None, ["SOURCE_IDENTITY_MISMATCH"]
    issues = []
    if not _same(contract["revision"], envelope.get("source_revision")):
        issues.append("SOURCE_REVISION_MISMATCH")
    fields = envelope.get("source_fields")
    if (
        not isinstance(fields, list)
        or not all(isinstance(f, str) for f in fields)
        or sorted(fields) != contract["source_fields"]
    ):
        issues.append("SOURCE_FIELD_SET_MISMATCH")
    return contract, issues


def _unit_issues(envelope: Mapping[str, Any], contract: dict) -> list[str]:
    issues = []
    if envelope.get("source_field") not in contract["financial_fields"]:
        issues.append("FINANCIAL_FIELD_NOT_BOUND")
    rule = contract["unit_rule"]
    if rule["scale"] is None:
        issues.append("EXACT_SOURCE_UNIT_UNRESOLVED")
    else:
        for key in ("currency", "unit", "scale"):
            if not _same(envelope.get(key), rule[key]):
                issues.append(key.upper() + "_MISMATCH")
    return issues


def validate_unit_claim(envelope: Mapping[str, Any]) -> FinanceValidation:
    """Validate a source-declared convention, never approve a monetary value."""
    if not isinstance(envelope, Mapping):
        return FinanceValidation(False, "unit_claim_only", ("ENVELOPE_REQUIRED",))
    evidence = _evidence()
    contract, issues = _source(envelope, evidence)
    if set(envelope) != _UNIT_KEYS:
        issues.append("UNIT_ENVELOPE_FIELDS_MISMATCH")
    if contract:
        issues.extend(_unit_issues(envelope, contract))
    return FinanceValidation(not issues, "unit_claim_only", tuple(issues))


def _context_rules(envelope: Mapping[str, Any], contract: dict, evidence: dict) -> list[str]:
    context = envelope.get("source_context")
    decision = evidence["decision"]
    issues = []
    if contract["source_identity"] == "www.datos.gov.co:6cat-2gcs":
        # Only a documented cutoff-year context; never synthesize Dec 31 or Jan 1.
        if (
            not isinstance(context, dict)
            or set(context) != {"a_o_de_corte"}
            or not isinstance(context["a_o_de_corte"], str)
            or not re.fullmatch(r"[1-9][0-9]{3}", context["a_o_de_corte"])
        ):
            return ["CUTOFF_YEAR_INVALID"]
        year = context["a_o_de_corte"]
        observed_years = evidence["profiles"][0]["profile"]["a_o_de_corte"][
            "observed_nonpersonal_literals"
        ]
        if year not in observed_years:
            issues.append("CUTOFF_OUTSIDE_OBSERVED_SCOPE")
        period = {"kind": "reporting_cutoff_year", "year": int(year)}
        consolidation = "unresolved"
        framework = "unresolved"
    else:
        if not isinstance(context, dict):
            return ["SOURCE_CONTEXT_REQUIRED"]
        dataset_id = contract["source_identity"].split(":")[1]
        observations = next(
            r["observed_contexts"]
            for r in evidence["observed_contexts"]
            if f"/resource/{dataset_id}.json?" in r["url"]
        )
        if not any(_same(context, row) for row in observations):
            return ["TAXONOMY_ENTRY_PERIOD_CONTEXT_NOT_OBSERVED"]
        entry = decision["resolved_rules"]["entry_point_literals"].get(context["punto_entrada"])
        if entry is None:
            return ["STATEMENT_TYPE_NOT_BOUND"]
        consolidation = entry["consolidation"]
        framework = entry["accounting_framework"]
        dates = decision["resolved_rules"]["explicit_balance_period_dates"]
        if dataset_id == "pfdp-zks5" and context["periodo"] in dates:
            period = {"kind": "instant", "date": dates[context["periodo"]]}
        else:
            period = {"kind": "unresolved_source_period", "literal": context["periodo"]}
    if not _same(envelope.get("period"), period):
        issues.append("PERIOD_SEMANTICS_MISMATCH")
    if not _same(envelope.get("consolidation"), consolidation):
        issues.append("CONSOLIDATION_MISMATCH")
    if not _same(envelope.get("accounting_framework"), framework):
        issues.append("ACCOUNTING_FRAMEWORK_MISMATCH")
    if not _same(envelope.get("universe"), contract["universe"]):
        issues.append("UNIVERSE_MISMATCH")
    return issues


def validate_reporting_context(envelope: Mapping[str, Any]) -> FinanceValidation:
    """Check only a bounded reporting-context interpretation, without amounts."""
    if not isinstance(envelope, Mapping):
        return FinanceValidation(False, "reporting_context_only", ("ENVELOPE_REQUIRED",))
    evidence = _evidence()
    contract, issues = _source(envelope, evidence)
    if set(envelope) != _CONTEXT_KEYS:
        issues.append("CONTEXT_ENVELOPE_FIELDS_MISMATCH")
    if contract:
        issues.extend(_context_rules(envelope, contract, evidence))
    return FinanceValidation(not issues, "reporting_context_only", tuple(issues))


def validate_financial_fact(envelope: Mapping[str, Any]) -> FinanceValidation:
    """Fail closed for display/comparison until every numeric field gate is met.

    Values must be finite canonical decimal strings; this is a syntax check,
    not a parser or transformation of the source's formatted monetary cells.
    Even valid syntax cannot bypass the explicit unresolved field disposition.
    """
    if not isinstance(envelope, Mapping):
        return FinanceValidation(False, "financial_fact", ("ENVELOPE_REQUIRED",))
    evidence = _evidence()
    contract, issues = _source(envelope, evidence)
    if set(envelope) != _FACT_KEYS:
        issues.append("FACT_ENVELOPE_FIELDS_MISMATCH")
    if envelope.get("operation") not in ("display", "compare"):
        issues.append("OPERATION_NOT_SUPPORTED")
    value = envelope.get("value")
    if not isinstance(value, str) or not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value):
        issues.append("FINITE_CANONICAL_DECIMAL_REQUIRED")
    else:
        try:
            if len(value) > 128 or not Decimal(value).is_finite():
                issues.append("FINITE_CANONICAL_DECIMAL_REQUIRED")
        except InvalidOperation:
            issues.append("FINITE_CANONICAL_DECIMAL_REQUIRED")
    if contract:
        issues.extend(_unit_issues(envelope, contract))
        issues.extend(_context_rules(envelope, contract, evidence))
        # Deliberately unconditional for these exact reviewed source revisions.
        # Successful unit/context validation cannot become numeric approval.
        issues.append("FINANCIAL_FIELD_EXCLUDED_UNRESOLVED_SEMANTICS")
        if envelope.get("operation") == "compare":
            issues.append("FINANCIAL_COMPARISON_NOT_APPROVED")
    return FinanceValidation(not issues, "financial_fact", tuple(dict.fromkeys(issues)))


if __name__ == "__main__":
    print(json.dumps(export_contracts(), ensure_ascii=False, sort_keys=True, indent=2))
