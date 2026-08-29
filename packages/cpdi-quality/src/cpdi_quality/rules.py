"""Versioned Polars-lazy quality rules and deterministic registry."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from typing import Any

import polars as pl

from cpdi_contracts import (
    ContractViolation,
    EvidenceRef,
    QualityEvaluationContext,
    QualityResult,
    QualityRuleSpec,
    canonical_json_hash,
)

type SnapshotTableLoader = Callable[[QualityEvaluationContext], pl.LazyFrame | pl.DataFrame]


def _json_value(value: object) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return value


class PolarsQualityRule:
    """Evaluate one versioned rule with lazy expressions and streaming collection."""

    def __init__(self, spec: QualityRuleSpec, loader: SnapshotTableLoader) -> None:
        self.spec = spec
        self._loader = loader

    def _frame(self, context: QualityEvaluationContext) -> pl.LazyFrame:
        frame = self._loader(context)
        return frame.lazy() if isinstance(frame, pl.DataFrame) else frame

    @staticmethod
    def _scalar(frame: pl.LazyFrame, expression: pl.Expr, name: str = "value") -> Any:
        result = frame.select(expression.alias(name)).collect(engine="streaming")
        return result.item(0, name) if result.height else None

    def _evaluate(self, context: QualityEvaluationContext) -> tuple[str, int | None, Any, Any]:
        parameters = self.spec.parameters
        kind = str(parameters.get("kind") or self.spec.rule_id)
        target_ids = parameters.get("target_ids")
        if target_ids is not None:
            if not isinstance(target_ids, list) or not all(
                isinstance(item, str) and item for item in target_ids
            ):
                raise ContractViolation(
                    "Quality rule target_ids must be a non-empty list of strings.",
                    code="QUALITY_RULE_PARAMETERS",
                )
            if context.target_id not in target_ids:
                return "skipped", 0, {"applies_to_target": False}, {"target_ids": target_ids}
        if kind == "source_revision_context":
            if not context.source_revision_ids:
                return (
                    "error",
                    None,
                    {"source_revision_context_present": False},
                    {"source_revision_context_required": True},
                )
            return (
                "pass",
                0,
                {"source_revision_context_present": True},
                {"source_revision_context_required": True},
            )
        if kind == "metadata_contradiction":
            values = parameters.get("values") or []
            if not isinstance(values, list):
                raise ContractViolation(
                    "metadata contradiction values must be a list",
                    code="QUALITY_RULE_PARAMETERS",
                )
            distinct = sorted({canonical_json_hash(value) for value in values})
            failed = len(distinct) > 1
            return "fail" if failed else "pass", len(values) if failed else 0, len(distinct), 1

        frame = self._frame(context)
        schema = frame.collect_schema()
        names = schema.names()
        if kind == "non_empty":
            rows = int(self._scalar(frame, pl.len()) or 0)
            return (
                "pass" if rows else "fail",
                0 if rows else 1,
                {"row_count": rows},
                {"minimum_row_count": 1},
            )
        if kind == "required_values":
            columns = parameters.get("columns")
            if (
                not isinstance(columns, list)
                or not columns
                or not all(isinstance(column, str) for column in columns)
            ):
                raise ContractViolation(
                    "Required-value rule requires a non-empty list of columns.",
                    code="QUALITY_RULE_PARAMETERS",
                )
            missing_columns = sorted(set(columns) - set(names))
            if missing_columns:
                return (
                    "error",
                    None,
                    {"missing_columns": missing_columns},
                    {"required_non_null_columns": columns},
                )
            missing = int(
                self._scalar(
                    frame,
                    pl.any_horizontal(
                        [
                            pl.col(column).is_null()
                            | (pl.col(column).cast(pl.String, strict=False).str.strip_chars() == "")
                            for column in columns
                        ]
                    ).sum(),
                )
                or 0
            )
            return (
                "fail" if missing else "pass",
                missing,
                {"missing_required_value_rows": missing},
                {"required_non_null_columns": columns},
            )
        if kind == "required_columns":
            required = [str(item) for item in parameters.get("columns", [])]
            missing = sorted(set(required) - set(names))
            return (
                "fail" if missing else "pass",
                len(missing),
                {"missing": missing},
                {"required": required},
            )
        if kind in {"schema_drift", "type_check"}:
            expected_raw = parameters.get("expected_schema") or {}
            if not isinstance(expected_raw, Mapping):
                raise ContractViolation(
                    "expected_schema must be an object", code="QUALITY_RULE_PARAMETERS"
                )
            observed = {
                name: str(dtype) for name, dtype in zip(names, schema.dtypes(), strict=True)
            }
            expected = {str(key): str(value) for key, value in expected_raw.items()}
            differences = {
                key: {"expected": expected[key], "observed": observed.get(key)}
                for key in expected
                if observed.get(key) != expected[key]
            }
            return "fail" if differences else "pass", len(differences), differences, expected
        if kind == "row_count_reconciliation":
            expected_count = int(parameters.get("expected_count", context.lake_snapshot.row_count))
            observed_count = int(self._scalar(frame, pl.len()) or 0)
            return (
                "pass" if observed_count == expected_count else "fail",
                abs(observed_count - expected_count),
                observed_count,
                expected_count,
            )
        if kind == "source_count_reconciliation":
            receipt = parameters.get("count_receipt")
            if not isinstance(receipt, Mapping):
                return (
                    "error",
                    None,
                    {"count_receipt_present": False},
                    {"count_receipt_required": True},
                )
            receipt_id = receipt.get("receipt_id")
            expected_raw = receipt.get("expected_count")
            if not isinstance(receipt_id, str) or not receipt_id:
                return (
                    "error",
                    None,
                    {"count_receipt_present": True, "receipt_valid": False},
                    {"count_receipt_required": True},
                )
            if (
                not isinstance(expected_raw, int)
                or isinstance(expected_raw, bool)
                or expected_raw < 0
            ):
                return (
                    "error",
                    None,
                    {
                        "count_receipt_present": True,
                        "receipt_id": receipt_id,
                        "receipt_valid": False,
                    },
                    {"expected_count_required": True},
                )
            observed_count = int(self._scalar(frame, pl.len()) or 0)
            return (
                "pass" if observed_count == expected_raw else "fail",
                abs(observed_count - expected_raw),
                {
                    "observed_count": observed_count,
                    "receipt_id": receipt_id,
                },
                {"expected_count": expected_raw, "receipt_id": receipt_id},
            )
        if kind == "null_rate":
            column = str(parameters["column"])
            if column not in names:
                return "error", None, {"missing_column": column}, None
            max_rate = float(parameters.get("max_rate", 0))
            counts = frame.select(
                pl.len().alias("rows"), pl.col(column).null_count().alias("nulls")
            ).collect(engine="streaming")
            rows = int(counts.item(0, "rows"))
            nulls = int(counts.item(0, "nulls"))
            rate = nulls / rows if rows else 0.0
            return "fail" if rate > max_rate else "pass", nulls, rate, max_rate
        if kind == "domain":
            column = str(parameters["column"])
            allowed = parameters.get("allowed") or []
            if column not in names or not isinstance(allowed, list):
                return "error", None, {"missing_or_invalid_column": column}, allowed
            invalid = int(
                self._scalar(
                    frame,
                    ((~pl.col(column).is_in(allowed)) & pl.col(column).is_not_null()).sum(),
                )
                or 0
            )
            return "fail" if invalid else "pass", invalid, invalid, allowed
        if kind == "unit_domain_allowlist":
            unit_column = str(parameters.get("unit_column", "unit"))
            domain_column = str(parameters.get("domain_column", "domain"))
            units = parameters.get("allowed_units")
            domains = parameters.get("allowed_domains")
            if (
                unit_column not in names
                or domain_column not in names
                or not isinstance(units, list)
                or not isinstance(domains, list)
                or not units
                or not domains
            ):
                return (
                    "error",
                    None,
                    {"missing_or_invalid_columns": [unit_column, domain_column]},
                    {"allowed_units": units, "allowed_domains": domains},
                )
            invalid_units = int(
                self._scalar(
                    frame,
                    ((~pl.col(unit_column).is_in(units)) & pl.col(unit_column).is_not_null()).sum(),
                )
                or 0
            )
            invalid_domains = int(
                self._scalar(
                    frame,
                    (
                        (~pl.col(domain_column).is_in(domains))
                        & pl.col(domain_column).is_not_null()
                    ).sum(),
                )
                or 0
            )
            invalid = invalid_units + invalid_domains
            return (
                "fail" if invalid else "pass",
                invalid,
                {"invalid_units": invalid_units, "invalid_domains": invalid_domains},
                {"allowed_units": units, "allowed_domains": domains},
            )
        if kind in {"uniqueness", "duplicate_keys"}:
            columns = [str(item) for item in parameters.get("columns", [])]
            if not columns or any(column not in names for column in columns):
                return "error", None, {"missing_columns": columns}, 0
            counts = frame.select(pl.len().alias("rows")).collect(engine="streaming")
            rows = int(counts.item(0, "rows"))
            unique_rows = int(
                frame.select(columns)
                .unique(maintain_order=False)
                .select(pl.len().alias("rows"))
                .collect(engine="streaming")
                .item(0, "rows")
            )
            duplicates = rows - unique_rows
            return "fail" if duplicates else "pass", duplicates, duplicates, 0
        if kind == "duplicate_rows":
            rows = int(self._scalar(frame, pl.len()) or 0)
            unique_rows = int(
                frame.unique(maintain_order=False)
                .select(pl.len().alias("rows"))
                .collect(engine="streaming")
                .item(0, "rows")
            )
            duplicates = rows - unique_rows
            return "fail" if duplicates else "pass", duplicates, duplicates, 0
        if kind in {"geometry_validity", "provenance_completeness"}:
            columns = [str(item) for item in parameters.get("columns", [])]
            if kind == "geometry_validity" and not columns:
                columns = [str(parameters.get("column", "geometry_valid"))]
            if not columns or any(column not in names for column in columns):
                return "error", None, {"missing_columns": columns}, 0
            if kind == "geometry_validity":
                invalid = int(
                    self._scalar(
                        frame,
                        (~pl.col(columns[0]).fill_null(False)).sum(),
                    )
                    or 0
                )
            else:
                invalid = int(
                    self._scalar(
                        frame,
                        pl.any_horizontal(
                            [
                                pl.col(column).is_null()
                                | (
                                    pl.col(column).cast(pl.String, strict=False).str.strip_chars()
                                    == ""
                                )
                                for column in columns
                            ]
                        ).sum(),
                    )
                    or 0
                )
                if not context.source_revision_ids:
                    return (
                        "error",
                        None,
                        {"source_revision_context_present": False},
                        {"source_revision_context_required": True},
                    )
                foreign = (
                    int(
                        self._scalar(
                            frame,
                            (
                                ~pl.col("source_revision_id").is_in(
                                    list(context.source_revision_ids)
                                )
                            ).sum(),
                        )
                        or 0
                    )
                    if "source_revision_id" in names
                    else 0
                )
                invalid += foreign
                if foreign:
                    return (
                        "fail",
                        invalid,
                        {
                            "missing_or_foreign_evidence_rows": invalid,
                            "foreign_revision_rows": foreign,
                        },
                        {"source_revision_ids": list(context.source_revision_ids)},
                    )
            return "fail" if invalid else "pass", invalid, invalid, 0
        if kind == "geography_resolution":
            status_column = str(parameters.get("status_column", "geography_resolution_status"))
            method_column = str(parameters.get("method_column", "geography_resolution_method"))
            allowed_methods = parameters.get("allowed_methods")
            if (
                status_column not in names
                or method_column not in names
                or not isinstance(allowed_methods, list)
                or not allowed_methods
            ):
                return (
                    "error",
                    None,
                    {"missing_or_invalid_columns": [status_column, method_column]},
                    {"allowed_methods": allowed_methods},
                )
            status = (
                pl.col(status_column)
                .cast(pl.String, strict=False)
                .str.to_lowercase()
                .str.strip_chars()
            )
            method = (
                pl.col(method_column)
                .cast(pl.String, strict=False)
                .str.to_lowercase()
                .str.strip_chars()
            )
            unresolved = int(
                self._scalar(frame, ((status != "resolved") | status.is_null()).sum()) or 0
            )
            name_only = int(
                self._scalar(
                    frame,
                    method.is_in(["name", "name_only", "name-only"]).fill_null(False).sum(),
                )
                or 0
            )
            invalid_methods = int(
                self._scalar(
                    frame,
                    (
                        (~method.is_in([str(item).casefold() for item in allowed_methods]))
                        & method.is_not_null()
                    ).sum(),
                )
                or 0
            )
            failures = unresolved + name_only + invalid_methods
            return (
                "fail" if failures else "pass",
                failures,
                {
                    "unresolved_rows": unresolved,
                    "name_only_rows": name_only,
                    "invalid_method_rows": invalid_methods,
                },
                {"required_status": "resolved", "allowed_methods": allowed_methods},
            )
        if kind == "period_order":
            start_column = str(parameters.get("start_column", "period_start"))
            end_column = str(parameters.get("end_column", "period_end"))
            if start_column not in names or end_column not in names:
                return (
                    "error",
                    None,
                    {"missing_columns": [start_column, end_column]},
                    {"period_order_required": True},
                )
            start = pl.col(start_column).cast(pl.Date, strict=False)
            end = pl.col(end_column).cast(pl.Date, strict=False)
            invalid = int(
                self._scalar(
                    frame,
                    (start.is_null() | end.is_null() | (start > end)).sum(),
                )
                or 0
            )
            return (
                "fail" if invalid else "pass",
                invalid,
                {"invalid_period_rows": invalid},
                {"start_lte_end": True},
            )
        if kind == "suppression_null_preservation":
            value_column = str(parameters.get("value_column", "value"))
            status_column = str(parameters.get("status_column", "estimate_status"))
            if value_column not in names or status_column not in names:
                return (
                    "error",
                    None,
                    {"missing_columns": [value_column, status_column]},
                    {"suppressed_values_must_be_null": True},
                )
            status = (
                pl.col(status_column)
                .cast(pl.String, strict=False)
                .str.to_lowercase()
                .str.strip_chars()
            )
            value_null = pl.col(value_column).is_null()
            invalid = int(
                self._scalar(
                    frame,
                    (
                        (value_null & (status != "suppressed"))
                        | (~value_null & (status == "suppressed"))
                    ).sum(),
                )
                or 0
            )
            return (
                "fail" if invalid else "pass",
                invalid,
                {"suppression_null_mismatch_rows": invalid},
                {
                    "suppressed_values_must_be_null": True,
                    "non_suppressed_values_must_be_present": True,
                },
            )
        if kind == "sensitive_columns_excluded":
            forbidden = parameters.get("forbidden_columns")
            if not isinstance(forbidden, list) or not all(
                isinstance(item, str) for item in forbidden
            ):
                raise ContractViolation(
                    "Sensitive-column rule requires a list of strings.",
                    code="QUALITY_RULE_PARAMETERS",
                )
            normalized = {str(name).casefold() for name in names}
            present = sorted(item for item in forbidden if item.casefold() in normalized)
            return (
                "fail" if present else "pass",
                len(present),
                {"excluded_column_count": len(present)},
                {"forbidden_columns": forbidden},
            )
        if kind == "entity_ambiguity_review":
            column = str(parameters.get("column", "entity_resolution_status"))
            if column not in names:
                return "error", None, {"missing_column": column}, {"review_required": True}
            status = (
                pl.col(column).cast(pl.String, strict=False).str.to_lowercase().str.strip_chars()
            )
            ambiguous = int(
                self._scalar(
                    frame,
                    status.is_in(["ambiguous", "unresolved", "review_required", "multiple"])
                    .fill_null(False)
                    .sum(),
                )
                or 0
            )
            missing = int(self._scalar(frame, status.is_null().sum()) or 0)
            total = ambiguous + missing
            return (
                "fail" if total else "pass",
                total,
                {"ambiguous_or_missing_rows": total, "review_required": bool(total)},
                {"allowed_status": ["resolved", "not_applicable"], "review_required": True},
            )
        if kind in {"freshness", "date_plausibility"}:
            column = str(parameters["column"])
            if column not in names:
                return "error", None, {"missing_column": column}, None
            minimum = self._scalar(frame, pl.col(column).min(), "minimum")
            maximum = self._scalar(frame, pl.col(column).max(), "maximum")
            if kind == "freshness":
                expected = str(parameters["minimum_date"])
                failed = maximum is None or str(_json_value(maximum)) < expected
                return (
                    "fail" if failed else "pass",
                    1 if failed else 0,
                    _json_value(maximum),
                    expected,
                )
            expected_min = str(parameters["minimum_date"])
            expected_max = str(parameters["maximum_date"])
            failed = (
                minimum is None
                or maximum is None
                or str(_json_value(minimum)) < expected_min
                or str(_json_value(maximum)) > expected_max
            )
            return (
                "fail" if failed else "pass",
                1 if failed else 0,
                {"minimum": _json_value(minimum), "maximum": _json_value(maximum)},
                {"minimum": expected_min, "maximum": expected_max},
            )
        raise ContractViolation(
            f"Unsupported quality rule kind: {kind}", code="QUALITY_RULE_KIND_UNSUPPORTED"
        )

    def evaluate(self, context: QualityEvaluationContext) -> QualityResult:
        status, affected, observed, expected = self._evaluate(context)
        seed = {
            "pipeline": str(context.pipeline_run_id),
            "revisions": sorted(str(item) for item in context.source_revision_ids),
            "rule": self.spec.rule_id,
            "target": context.target_id,
            "version": self.spec.version,
        }
        sample_evidence: list[EvidenceRef] = []
        receipt = self.spec.parameters.get("count_receipt")
        if isinstance(receipt, Mapping):
            evidence_id = receipt.get("evidence_id") or receipt.get("receipt_id")
            evidence_type = receipt.get("evidence_type", "source_revision")
            object_id = receipt.get("object_id") or receipt.get("receipt_id")
            label = receipt.get("label", "Source count receipt")
            access_class = receipt.get("access_class", "PUBLIC")
            if all(
                isinstance(item, str) and item
                for item in (evidence_id, object_id, label, access_class)
            ):
                try:
                    sample_evidence.append(
                        EvidenceRef(
                            evidence_id=evidence_id,
                            evidence_type=evidence_type,
                            object_id=object_id,
                            source_revision_id=receipt.get("source_revision_id"),
                            label=label,
                            access_class=access_class,
                        )
                    )
                except Exception as error:
                    raise ContractViolation(
                        "Quality count evidence is invalid.", code="QUALITY_EVIDENCE_INVALID"
                    ) from error
        return QualityResult(
            quality_result_id=f"quality-{canonical_json_hash(seed)[:40]}",
            rule_id=self.spec.rule_id,
            rule_version=self.spec.version,
            target_id=context.target_id,
            source_revision_ids=context.source_revision_ids,
            status=status,
            severity=self.spec.severity,
            affected_rows=affected,
            observed=_json_value(observed),
            expected=_json_value(expected),
            sample_evidence=sample_evidence,
            pipeline_run_id=context.pipeline_run_id,
        )


class QualityRuleRegistry:
    def __init__(self, rules: Sequence[PolarsQualityRule] = ()) -> None:
        self._rules: dict[tuple[str, int], PolarsQualityRule] = {}
        for rule in rules:
            self.register(rule)

    def register(self, rule: PolarsQualityRule) -> None:
        key = (rule.spec.rule_id, rule.spec.version)
        if key in self._rules:
            raise ValueError(f"duplicate quality rule version: {key}")
        self._rules[key] = rule

    def get(self, rule_id: str, version: int | None = None) -> PolarsQualityRule:
        matches = [rule for (name, _version), rule in self._rules.items() if name == rule_id]
        if not matches:
            raise KeyError(rule_id)
        if version is None:
            return max(matches, key=lambda rule: rule.spec.version)
        try:
            return self._rules[(rule_id, version)]
        except KeyError as error:
            raise KeyError(f"{rule_id}@{version}") from error

    def for_table(self, table_contract_id: str) -> tuple[PolarsQualityRule, ...]:
        latest: dict[str, PolarsQualityRule] = {}
        for rule in self._rules.values():
            if str(rule.spec.target_contract_id) != table_contract_id:
                continue
            current = latest.get(rule.spec.rule_id)
            if current is None or current.spec.version < rule.spec.version:
                latest[rule.spec.rule_id] = rule
        return tuple(latest[key] for key in sorted(latest))

    def registry_hash(self) -> str:
        specs = [
            rule.spec.model_dump(mode="json")
            for rule in sorted(
                self._rules.values(), key=lambda item: (item.spec.rule_id, item.spec.version)
            )
        ]
        return canonical_json_hash(specs)


__all__ = [
    "PolarsQualityRule",
    "QualityRuleRegistry",
    "SnapshotTableLoader",
]
