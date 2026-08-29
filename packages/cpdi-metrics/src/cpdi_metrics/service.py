"""Pinned, deterministic, bounded execution of approved metrics."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from cpdi_contracts import (
    ContractViolation,
    EvidenceRef,
    HashRef,
    MetricExecutionPlan,
    MetricRequest,
    MetricResult,
    PolicyRejected,
    ReadContext,
    ResourceLimitExceeded,
    canonical_json_hash,
)
from cpdi_geography import GeographyReferenceService

from .models import (
    MetricInputBinding,
    MetricInputResolver,
    MetricObservation,
    MetricObservationSink,
    MetricPolicy,
    MetricQueryExecutor,
)
from .registry import MetricRegistry


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return value


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


class MetricService:
    def __init__(
        self,
        registry: MetricRegistry,
        input_resolver: MetricInputResolver,
        executor: MetricQueryExecutor,
        *,
        geographies: GeographyReferenceService,
        observation_sink: MetricObservationSink | None = None,
    ) -> None:
        self._registry = registry
        self._input_resolver = input_resolver
        self._executor = executor
        self._geographies = geographies
        self._observation_sink = observation_sink

    def _validate_parameter(self, name: str, value: Any, schema: Mapping[str, Any]) -> Any:
        expected = schema.get("type")
        if expected == "date":
            if not isinstance(value, str):
                raise ContractViolation(
                    f"Metric parameter {name} must be an ISO date.",
                    code="METRIC_PARAMETER_TYPE_INVALID",
                    field=name,
                )
            try:
                date.fromisoformat(value)
            except ValueError:
                raise ContractViolation(
                    f"Metric parameter {name} must be an ISO date.",
                    code="METRIC_PARAMETER_FORMAT_INVALID",
                    field=name,
                ) from None
            normalized: Any = value
        elif expected == "datetime":
            if not isinstance(value, str):
                raise ContractViolation(
                    f"Metric parameter {name} must be an ISO datetime.",
                    code="METRIC_PARAMETER_TYPE_INVALID",
                    field=name,
                )
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                raise ContractViolation(
                    f"Metric parameter {name} must be an ISO datetime.",
                    code="METRIC_PARAMETER_FORMAT_INVALID",
                    field=name,
                ) from None
            normalized = value
        elif expected == "string":
            if not isinstance(value, str):
                raise ContractViolation(
                    f"Metric parameter {name} must be text.",
                    code="METRIC_PARAMETER_TYPE_INVALID",
                    field=name,
                )
            if "maxLength" in schema and len(value) > int(schema["maxLength"]):
                raise ContractViolation(
                    f"Metric parameter {name} is too long.",
                    code="METRIC_PARAMETER_LIMIT_EXCEEDED",
                    field=name,
                )
            if "pattern" in schema and re.fullmatch(str(schema["pattern"]), value) is None:
                raise ContractViolation(
                    f"Metric parameter {name} has an invalid shape.",
                    code="METRIC_PARAMETER_PATTERN_INVALID",
                    field=name,
                )
            normalized: Any = value
        elif expected == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ContractViolation(
                    f"Metric parameter {name} must be an integer.",
                    code="METRIC_PARAMETER_TYPE_INVALID",
                    field=name,
                )
            normalized = value
        elif expected == "number":
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise ContractViolation(
                    f"Metric parameter {name} must be numeric.",
                    code="METRIC_PARAMETER_TYPE_INVALID",
                    field=name,
                )
            normalized = value
        elif expected == "boolean":
            if not isinstance(value, bool):
                raise ContractViolation(
                    f"Metric parameter {name} must be boolean.",
                    code="METRIC_PARAMETER_TYPE_INVALID",
                    field=name,
                )
            normalized = value
        elif expected == "array":
            if not isinstance(value, list):
                raise ContractViolation(
                    f"Metric parameter {name} must be an array.",
                    code="METRIC_PARAMETER_TYPE_INVALID",
                    field=name,
                )
            max_items = int(schema.get("maxItems", 100))
            if len(value) > max_items:
                raise ContractViolation(
                    f"Metric parameter {name} has too many items.",
                    code="METRIC_PARAMETER_LIMIT_EXCEEDED",
                    field=name,
                )
            item_schema = schema.get("items", {})
            normalized = [
                self._validate_parameter(f"{name}[{index}]", item, item_schema)
                for index, item in enumerate(value)
            ]
        else:
            raise ContractViolation(
                f"Metric parameter {name} has an unsupported schema type.",
                code="METRIC_PARAMETER_SCHEMA_UNSUPPORTED",
                field=name,
            )
        if "enum" in schema and normalized not in schema["enum"]:
            raise ContractViolation(
                f"Metric parameter {name} is outside its accepted domain.",
                code="METRIC_PARAMETER_DOMAIN_INVALID",
                field=name,
            )
        if isinstance(normalized, int | float) and not isinstance(normalized, bool):
            if "minimum" in schema and normalized < schema["minimum"]:
                raise ContractViolation(
                    f"Metric parameter {name} is below its minimum.",
                    code="METRIC_PARAMETER_DOMAIN_INVALID",
                    field=name,
                )
            if "maximum" in schema and normalized > schema["maximum"]:
                raise ContractViolation(
                    f"Metric parameter {name} is above its maximum.",
                    code="METRIC_PARAMETER_DOMAIN_INVALID",
                    field=name,
                )
        return normalized

    def _parameters(self, request: MetricRequest) -> dict[str, Any]:
        version = self._registry.get_version(str(request.metric_version_id))
        schema = version.parameter_schema
        properties = schema.get("properties", {})
        if not isinstance(properties, dict):
            raise ContractViolation(
                "Metric parameter schema properties are invalid.",
                code="METRIC_PARAMETER_SCHEMA_INVALID",
            )
        unknown = set(request.parameters) - set(properties)
        if unknown:
            raise ContractViolation(
                "Metric request contains undeclared parameters.",
                code="METRIC_PARAMETER_UNKNOWN",
                details={"parameters": sorted(unknown)},
            )
        required = set(schema.get("required", []))
        missing = required - set(request.parameters)
        if missing:
            raise ContractViolation(
                "Metric request is missing required parameters.",
                code="METRIC_PARAMETER_REQUIRED",
                details={"parameters": sorted(missing)},
            )
        return {
            name: self._validate_parameter(name, value, properties[name])
            for name, value in request.parameters.items()
        }

    @staticmethod
    def _validate_period(parameters: Mapping[str, Any], policy: MetricPolicy) -> None:
        start = _as_date(parameters.get("period_start"))
        end = _as_date(parameters.get("period_end"))
        if start and end and start > end:
            raise ContractViolation(
                "Metric period start is after period end.", code="METRIC_PERIOD_INVALID"
            )
        if policy.period_semantics in {"period", "cumulative"} and (start is None) != (end is None):
            raise ContractViolation(
                "Period metrics require both period_start and period_end.",
                code="METRIC_PERIOD_INCOMPLETE",
            )

    @staticmethod
    def _validate_comparability(parameters: Mapping[str, Any]) -> None:
        versions = parameters.get("geography_version_ids")
        if isinstance(versions, list) and len(set(versions)) > 1:
            if not parameters.get("approved_crosswalk_id"):
                raise PolicyRejected(
                    "Cross-version territorial aggregation requires an approved crosswalk.",
                    code="METRIC_GEOGRAPHY_NOT_COMPARABLE",
                )

    def _inputs(
        self,
        request: MetricRequest,
        parameters: Mapping[str, Any],
        policy: MetricPolicy,
    ) -> MetricInputBinding:
        version = self._registry.get_version(str(request.metric_version_id))
        binding = self._input_resolver(version, parameters, request.as_of)
        if not binding.source_snapshots or not binding.source_revision_ids:
            raise ContractViolation(
                "Metric input binding must pin snapshots and source revisions.",
                code="METRIC_INPUTS_UNPINNED",
            )
        if len(set(binding.source_revision_ids)) != len(binding.source_revision_ids):
            raise ContractViolation(
                "Metric source revision IDs are duplicated.", code="METRIC_INPUTS_DUPLICATE"
            )
        if binding.source_contract_ids:
            if len(binding.source_contract_ids) != len(binding.source_snapshots) or len(
                set(binding.source_contract_ids)
            ) != len(binding.source_contract_ids):
                raise ContractViolation(
                    "Metric source contract bindings are invalid.",
                    code="METRIC_SOURCE_CONTRACT_BINDING_INVALID",
                )
            bound_dependencies = set(binding.source_contract_ids)
        else:
            # Compatibility for metrics whose declared dependency is already
            # the physical approved table name.
            bound_dependencies = {item.table_name for item in binding.source_snapshots}
        missing = set(version.source_dependencies) - bound_dependencies
        if missing:
            raise ContractViolation(
                "Metric input binding omits declared source dependencies.",
                code="METRIC_SOURCE_DEPENDENCY_MISSING",
                details={"dependencies": sorted(missing)},
            )
        if version.geography_scheme:
            if binding.geography_version_id is None:
                raise ContractViolation(
                    "Metric requires a pinned geography version.",
                    code="METRIC_GEOGRAPHY_VERSION_REQUIRED",
                )
            geography = self._geographies.get_version(binding.geography_version_id)
            if geography.scheme != version.geography_scheme:
                raise ContractViolation(
                    "Metric geography scheme contradicts the pinned reference version.",
                    code="METRIC_GEOGRAPHY_SCHEME_CONTRADICTION",
                )
        blocking = {"fail", "error", "blocked"}.intersection(binding.quality_statuses)
        if blocking:
            raise PolicyRejected(
                "Metric inputs failed a blocking quality policy.",
                code="METRIC_INPUT_QUALITY_BLOCKED",
            )
        if policy.quality_policy == "pass_only" and any(
            item != "pass" for item in binding.quality_statuses
        ):
            raise PolicyRejected(
                "Metric requires all input quality checks to pass.",
                code="METRIC_INPUT_QUALITY_NOT_PASSING",
            )
        return binding

    def _prepare(
        self,
        request: MetricRequest,
        context: ReadContext,
    ) -> tuple[MetricExecutionPlan, MetricPolicy, MetricInputBinding]:
        version = self._registry.get_version(str(request.metric_version_id))
        policy = self._registry.get_policy(str(request.metric_version_id))
        if policy.approval_status != "approved":
            raise PolicyRejected(
                "Metric version is not approved for execution.",
                code="METRIC_VERSION_NOT_APPROVED",
            )
        if policy.availability_status in {"source_pending", "unavailable"}:
            raise PolicyRejected(
                "Metric source-backed gold snapshot is not available for execution.",
                code="METRIC_SOURCE_NOT_AVAILABLE",
            )
        effective_at = request.as_of or context.as_of
        as_of = effective_at.date() if effective_at else None
        if as_of is not None and (
            as_of < version.valid_from or (version.valid_to and as_of > version.valid_to)
        ):
            raise PolicyRejected(
                "Metric version is outside its effective period.",
                code="METRIC_VERSION_NOT_EFFECTIVE",
            )
        parameters = self._parameters(request)
        self._validate_period(parameters, policy)
        self._validate_comparability(parameters)
        inputs = self._inputs(request, parameters, policy)
        plan = MetricExecutionPlan(
            request=request.model_copy(update={"parameters": parameters}),
            metric_version=version,
            approved_query_id=version.approved_query_id,
            query_hash=version.query_hash,
            parameters_hash=HashRef(hex_digest=canonical_json_hash(parameters)),
            source_snapshots=sorted(inputs.source_snapshots, key=lambda item: item.table_name),
            source_revision_ids=sorted(inputs.source_revision_ids),
            geography_version_id=inputs.geography_version_id,
            limits=policy.limits,
        )
        return plan, policy, inputs

    def plan(self, request: MetricRequest, context: ReadContext) -> MetricExecutionPlan:
        return self._prepare(request, context)[0]

    def run(self, request: MetricRequest, context: ReadContext) -> MetricResult:
        plan, policy, inputs = self._prepare(request, context)
        parameters = plan.request.parameters
        output = self._executor(policy, parameters, inputs)
        if output.table.num_rows > policy.limits.max_rows:
            raise ResourceLimitExceeded(
                "Metric result exceeds its approved row limit.",
                code="METRIC_RESULT_ROW_LIMIT_EXCEEDED",
            )
        if output.table.nbytes > policy.limits.max_result_bytes:
            raise ResourceLimitExceeded(
                "Metric result exceeds its approved byte limit.",
                code="METRIC_RESULT_BYTE_LIMIT_EXCEEDED",
            )
        expected_columns = [item.name for item in policy.result_columns]
        if output.table.column_names != expected_columns:
            raise ContractViolation(
                "Metric executor result columns contradict the approved contract.",
                code="METRIC_RESULT_SCHEMA_MISMATCH",
            )
        rows = [_json_value(row) for row in output.table.to_pylist()]
        if policy.personal_row_policy == "reject":
            personal_rows = [
                row
                for row in rows
                if str(row.get("entity_type", "")).casefold()
                in {"person", "natural_person", "individual"}
            ]
            if personal_rows:
                raise PolicyRejected(
                    "Metric output contains personal rows disallowed by its policy.",
                    code="METRIC_PERSONAL_ROW_REJECTED",
                )
        warnings = [*inputs.warnings]
        if not rows:
            warnings.append("NOT_AVAILABLE_FOR_REQUESTED_COVERAGE")
        suppressed = 0
        if policy.suppression_threshold is not None and policy.support_count_column:
            for row in rows:
                support = row.get(policy.support_count_column)
                if isinstance(support, int | float) and support < policy.suppression_threshold:
                    for name in policy.suppressed_value_columns:
                        row[name] = None
                    if "estimate_status" in row:
                        row["estimate_status"] = "suppressed"
                    suppressed += 1
            if suppressed:
                warnings.append(f"SUPPRESSED_ROWS:{suppressed}")
        for row in rows:
            if "unit" in row and row["unit"] != policy.unit:
                raise ContractViolation(
                    "Metric result unit contradicts its approved definition.",
                    code="METRIC_RESULT_UNIT_MISMATCH",
                )
        result_hash = canonical_json_hash(
            {
                "metric_version_id": str(plan.metric_version.metric_version_id),
                "query_hash": plan.query_hash.model_dump(mode="json"),
                "parameters_hash": plan.parameters_hash.model_dump(mode="json"),
                "source_snapshots": [
                    item.model_dump(mode="json") for item in plan.source_snapshots
                ],
                "source_revision_ids": plan.source_revision_ids,
                "geography_version_id": plan.geography_version_id,
                "rows": rows,
            }
        )
        evidence = list(output.evidence)
        evidence.append(
            EvidenceRef(
                evidence_id=f"metric-query-{canonical_json_hash(output.query_execution_id)[:32]}",
                evidence_type="query_execution",
                object_id=output.query_execution_id,
                source_revision_id=None,
                label=plan.approved_query_id,
                access_class="PUBLIC",
            )
        )
        for source_revision_id in plan.source_revision_ids:
            evidence.append(
                EvidenceRef(
                    evidence_id=f"metric-source-{canonical_json_hash(source_revision_id)[:32]}",
                    evidence_type="source_revision",
                    object_id=str(plan.metric_version.metric_version_id),
                    source_revision_id=source_revision_id,
                    label="PINNED_METRIC_INPUT",
                    access_class="PUBLIC",
                )
            )
        result = MetricResult(
            metric_version_id=plan.metric_version.metric_version_id,
            query_execution_id=output.query_execution_id,
            columns=list(policy.result_columns),
            rows=rows,
            result_hash=HashRef(hex_digest=result_hash),
            evidence=evidence,
            warnings=sorted(set(warnings)),
        )
        if self._observation_sink is not None:
            self._observation_sink(self._observations(result, plan, policy, inputs))
        return result

    @staticmethod
    def _observations(
        result: MetricResult,
        plan: MetricExecutionPlan,
        policy: MetricPolicy,
        inputs: MetricInputBinding,
    ) -> list[MetricObservation]:
        observations = []
        quality_status = "pass" if not inputs.quality_statuses else max(inputs.quality_statuses)
        for row in result.rows:
            value = next(
                (
                    row.get(name)
                    for name in ("value_decimal", "value_double", "value_text", "value")
                    if name in row
                ),
                None,
            )
            observations.append(
                MetricObservation(
                    metric_version_id=str(result.metric_version_id),
                    geography_version_id=(
                        str(row.get("geography_version_id"))
                        if row.get("geography_version_id") is not None
                        else plan.geography_version_id
                    ),
                    entity_id=(
                        str(row.get("entity_id")) if row.get("entity_id") is not None else None
                    ),
                    observation_start=_as_date(row.get("observation_start")),
                    observation_end=_as_date(row.get("observation_end")),
                    value=value,
                    unit=policy.unit,
                    estimate_status=str(row.get("estimate_status", "available")),
                    source_revision_ids=tuple(plan.source_revision_ids),
                    query_artifact_id=plan.approved_query_id,
                    query_result_hash=result.result_hash.hex_digest,
                    quality_status=quality_status,
                )
            )
        return observations


__all__ = ["MetricService"]
