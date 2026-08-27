"""Versioned Polars-lazy quality rules and deterministic registry."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from typing import Any

import polars as pl

from cpdi_contracts import (
    ContractViolation,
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
                        pl.any_horizontal([pl.col(column).is_null() for column in columns]).sum(),
                    )
                    or 0
                )
            return "fail" if invalid else "pass", invalid, invalid, 0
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
            sample_evidence=[],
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
