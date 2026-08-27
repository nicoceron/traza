from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pyarrow as pa
import pytest

from cpdi_contracts import (
    AnalyticalQueryRequest,
    ApprovedView,
    ColumnContract,
    ContractViolation,
    DependencyUnavailable,
    PolicyRejected,
    QueryColumn,
    QueryLimits,
    ReadContext,
)
from cpdi_query import (
    ApprovedQueryDefinition,
    ApprovedQueryParameter,
    ApprovedQueryRegistry,
    ApprovedQueryService,
    QueryResultHasher,
    QueryService,
    RecordingQueryAuditSink,
    SqlPolicy,
    assert_runtime_safe,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "sql"


def column(name: str, logical_type: str = "string") -> ColumnContract:
    return ColumnContract(
        name=name,
        logical_type=logical_type,
        nullable=True,
        description=f"Approved {name}.",
    )


def approved_view() -> ApprovedView:
    return ApprovedView(
        view_name="gold.territorial_profiles",
        owner_package_id="P15",
        contract_version="1.0",
        allowed_roles=["analyst"],
        columns=[
            column("department_code"),
            column("department_name"),
            column("period", "date"),
            column("demand_index", "float64"),
        ],
        max_default_rows=1000,
        evidence_columns=["department_code", "period"],
    )


def context(principal: str = "analyst") -> ReadContext:
    return ReadContext(
        trace_id="trace-query",
        principal_id=principal,
        purpose_code="decision_support",
    )


def request(
    sql: str = "SELECT department_code, demand_index FROM gold.territorial_profiles",
    *,
    parameters=None,
    limits=None,
) -> AnalyticalQueryRequest:
    return AnalyticalQueryRequest(
        sql=sql,
        parameters=parameters or {},
        limits=limits or QueryLimits(max_rows=10, max_result_bytes=10_000),
    )


def code(error: ContractViolation) -> str:
    return error.to_error_detail().code


class FixtureExecutor:
    def __init__(self, table: pa.Table | None = None, error: Exception | None = None) -> None:
        self.table = table or pa.table(
            {
                "department_code": ["05", "11"],
                "demand_index": [1.2, 1.7],
            }
        )
        self.error = error
        self.calls = []

    def execute(self, sql, parameters, limits, context):
        self.calls.append((sql, tuple(parameters), limits, context))
        if self.error:
            raise self.error
        return self.table


def service(executor=None, *, views=None, audit=None) -> QueryService:
    return QueryService(
        policy=SqlPolicy(),
        executor=executor or FixtureExecutor(),
        approved_views=views or [approved_view()],
        audit_sink=audit or RecordingQueryAuditSink(),
        id_factory=lambda: "query-0001",
    )


def test_allowed_query_is_normalized_bounded_and_hashed() -> None:
    decision = SqlPolicy().evaluate(request(), [approved_view()])
    assert decision.allowed
    assert decision.enforced_limit == 10
    assert decision.normalized_sql.startswith("SELECT * FROM (")
    assert decision.normalized_sql.endswith("LIMIT 11")
    assert decision.referenced_objects == ["gold.territorial_profiles"]
    assert decision.query_hash is not None


def test_named_parameters_are_bound_separately_in_sql_order() -> None:
    compiled = SqlPolicy().compile(
        request(
            "SELECT department_code FROM gold.territorial_profiles "
            "WHERE department_code = $code OR department_name = $name",
            parameters={"name": "Bogotá", "code": "11"},
        ),
        [approved_view()],
    )
    assert compiled.decision.allowed
    assert compiled.sql.count("?") == 2
    assert "$code" not in compiled.sql
    assert compiled.bound_parameters == ("11", "Bogotá")


def test_same_normalized_query_and_parameters_have_same_hash() -> None:
    policy = SqlPolicy()
    first = policy.evaluate(
        request(
            "SELECT department_code FROM gold.territorial_profiles WHERE department_code=$code",
            parameters={"code": "11"},
        ),
        [approved_view()],
    )
    second = policy.evaluate(
        request(
            " select DEPARTMENT_CODE from GOLD.TERRITORIAL_PROFILES "
            "where department_code = :code -- same query\n",
            parameters={"code": "11"},
        ),
        [approved_view()],
    )
    assert first.query_hash == second.query_hash


def test_parameter_values_change_query_hash() -> None:
    policy = SqlPolicy()
    sql = "SELECT department_code FROM gold.territorial_profiles WHERE department_code=$code"
    first = policy.evaluate(request(sql, parameters={"code": "11"}), [approved_view()])
    second = policy.evaluate(request(sql, parameters={"code": "05"}), [approved_view()])
    assert first.query_hash != second.query_hash


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT 1; SELECT 2", "SQL_STATEMENT_COUNT_INVALID"),
        ("DELETE FROM gold.territorial_profiles", "READ_QUERY_REQUIRED"),
        ("ATTACH '/tmp/x.db' AS x", "READ_QUERY_REQUIRED"),
        ("COPY gold.territorial_profiles TO '/tmp/a.csv'", "READ_QUERY_REQUIRED"),
        ("PRAGMA enable_profiling", "READ_QUERY_REQUIRED"),
        ("INSTALL httpfs", "READ_QUERY_REQUIRED"),
        ("LOAD httpfs", "READ_QUERY_REQUIRED"),
        ("SELECT department_code FROM gold.unapproved", "VIEW_NOT_APPROVED"),
        ("SELECT * FROM gold.territorial_profiles", "WILDCARD_FORBIDDEN"),
        (
            "SELECT secret_column FROM gold.territorial_profiles",
            "COLUMN_NOT_APPROVED",
        ),
        (
            "SELECT getenv('HOME') FROM gold.territorial_profiles",
            "FUNCTION_FORBIDDEN",
        ),
        (
            "SELECT md5(department_code) FROM gold.territorial_profiles",
            "FUNCTION_NOT_APPROVED",
        ),
    ],
)
def test_policy_rejects_adversarial_constructs(sql: str, expected: str) -> None:
    decision = SqlPolicy().evaluate(request(sql), [approved_view()])
    assert not decision.allowed
    assert expected in decision.rejection_codes


def test_count_star_and_nested_cte_are_allowed() -> None:
    sql = (
        "WITH base AS (SELECT department_code FROM gold.territorial_profiles) "
        "SELECT count(*) AS n FROM base"
    )
    decision = SqlPolicy().evaluate(request(sql), [approved_view()])
    assert decision.allowed, decision.rejection_codes


@pytest.mark.parametrize(
    ("sql", "parameters", "expected"),
    [
        (
            "SELECT department_code FROM gold.territorial_profiles WHERE department_code=?",
            {},
            "POSITIONAL_PARAMETER_FORBIDDEN",
        ),
        (
            "SELECT department_code FROM gold.territorial_profiles WHERE department_code=$code",
            {},
            "PARAMETER_SET_MISMATCH",
        ),
        (
            "SELECT department_code FROM gold.territorial_profiles",
            {"extra": 1},
            "PARAMETER_SET_MISMATCH",
        ),
        (
            "SELECT department_code FROM gold.territorial_profiles WHERE department_code=$code",
            {"code": {"nested": "forbidden"}},
            "PARAMETER_TYPE_FORBIDDEN",
        ),
    ],
)
def test_parameter_contract_is_closed(sql: str, parameters: dict, expected: str) -> None:
    decision = SqlPolicy().evaluate(request(sql, parameters=parameters), [approved_view()])
    assert expected in decision.rejection_codes


def test_fixture_adversarial_corpus_has_expected_decisions() -> None:
    cases = json.loads((FIXTURES / "adversarial.json").read_text())["cases"]
    for case in cases:
        decision = SqlPolicy().evaluate(request(case["sql"]), [approved_view()])
        if case.get("allowed"):
            assert decision.allowed, case["code"]
        else:
            assert not decision.allowed, case["code"]
            assert case["rejection"] in decision.rejection_codes, case["code"]


def test_runtime_guard_independently_rejects_external_access() -> None:
    with pytest.raises(ValueError, match="RUNTIME_FORBIDDEN_FUNCTION"):
        assert_runtime_safe("SELECT * FROM read_csv('/etc/passwd')")
    with pytest.raises(ValueError, match="RUNTIME_READ_QUERY_REQUIRED"):
        assert_runtime_safe("COPY x TO '/tmp/x'")


def test_query_service_returns_json_rows_evidence_and_success_audit() -> None:
    audit = RecordingQueryAuditSink()
    response = service(audit=audit).execute(request(), context())
    assert response.row_count == 2
    assert response.rows == [["05", 1.2], ["11", 1.7]]
    assert response.evidence[0].evidence_type == "query_execution"
    assert response.result_hash == QueryResultHasher().hash(response.columns, response.rows)
    assert audit.events[-1]["status"] == "succeeded"
    assert "sql" not in audit.events[-1]


def test_query_service_enforces_row_truncation() -> None:
    executor = FixtureExecutor(pa.table({"department_code": ["05", "11", "76"]}))
    response = service(executor).execute(
        request(
            "SELECT department_code FROM gold.territorial_profiles",
            limits=QueryLimits(max_rows=2, max_result_bytes=10_000),
        ),
        context(),
    )
    assert response.row_count == 2
    assert response.truncated
    assert response.warnings == ["RESULT_TRUNCATED"]


def test_query_service_enforces_byte_truncation() -> None:
    executor = FixtureExecutor(pa.table({"department_code": ["x" * 900, "y" * 900]}))
    response = service(executor).execute(
        request(
            "SELECT department_code FROM gold.territorial_profiles",
            limits=QueryLimits(max_rows=10, max_result_bytes=1024),
        ),
        context(),
    )
    assert response.row_count == 1
    assert response.truncated


def test_query_service_serializes_dates_and_decimals_stably() -> None:
    from decimal import Decimal

    executor = FixtureExecutor(
        pa.table(
            {
                "period": pa.array([date(2025, 1, 1)], type=pa.date32()),
                "demand_index": pa.array([Decimal("1.230")], type=pa.decimal128(10, 3)),
            }
        )
    )
    response = service(executor).execute(
        request("SELECT period, demand_index FROM gold.territorial_profiles"),
        context(),
    )
    assert response.rows == [["2025-01-01", "1.230"]]


def test_role_without_approved_view_is_rejected_and_audited() -> None:
    audit = RecordingQueryAuditSink()
    with pytest.raises(PolicyRejected) as raised:
        service(audit=audit).execute(request(), context("viewer"))
    assert code(raised.value) == "VIEW_NOT_APPROVED"
    assert audit.events[-1]["status"] == "rejected"


def test_executor_failure_is_safely_audited() -> None:
    audit = RecordingQueryAuditSink()
    executor = FixtureExecutor(error=DependencyUnavailable("down", code="LAKE_DOWN"))
    with pytest.raises(DependencyUnavailable) as raised:
        service(executor, audit=audit).execute(request(), context())
    assert code(raised.value) == "LAKE_DOWN"
    assert audit.events[-1]["safe_error_code"] == "LAKE_DOWN"


class FailingAudit:
    def record(self, event):
        del event
        raise RuntimeError("unavailable")


def test_query_does_not_return_when_mandatory_audit_fails() -> None:
    with pytest.raises(DependencyUnavailable) as raised:
        service(audit=FailingAudit()).execute(request(), context())
    assert code(raised.value) == "QUERY_AUDIT_UNAVAILABLE"


def approved_definition(*, status="approved") -> ApprovedQueryDefinition:
    return ApprovedQueryDefinition(
        approved_query_id="territorial-demand-v1",
        version=1,
        sql=(
            "SELECT department_code, demand_index FROM gold.territorial_profiles "
            "WHERE department_code = $department_code"
        ),
        parameters=(ApprovedQueryParameter("department_code", "string"),),
        limits=QueryLimits(max_rows=100, max_result_bytes=10_000),
        allowed_view_names=("gold.territorial_profiles",),
        approval_status=status,
    )


def test_approved_query_service_validates_closed_typed_parameters() -> None:
    approved = ApprovedQueryService(ApprovedQueryRegistry([approved_definition()]), service())
    response = approved.execute_by_id("territorial-demand-v1", {"department_code": "11"}, context())
    assert response.row_count == 2
    with pytest.raises(PolicyRejected) as extra:
        approved.execute_by_id(
            "territorial-demand-v1",
            {"department_code": "11", "extra": 1},
            context(),
        )
    assert code(extra.value) == "APPROVED_QUERY_PARAMETER_SET_MISMATCH"
    with pytest.raises(PolicyRejected) as wrong:
        approved.execute_by_id("territorial-demand-v1", {"department_code": 11}, context())
    assert code(wrong.value) == "APPROVED_QUERY_PARAMETER_TYPE_MISMATCH"


def test_retired_approved_query_is_not_executable() -> None:
    approved = ApprovedQueryService(
        ApprovedQueryRegistry([approved_definition(status="retired")]), service()
    )
    with pytest.raises(PolicyRejected) as raised:
        approved.execute_by_id("territorial-demand-v1", {"department_code": "11"}, context())
    assert code(raised.value) == "APPROVED_QUERY_RETIRED"


def test_result_hash_changes_with_schema_or_rows() -> None:
    hasher = QueryResultHasher()
    columns = [QueryColumn(name="x", logical_type="string")]
    assert hasher.hash(columns, [["a"]]) != hasher.hash(columns, [["b"]])
    assert hasher.hash(columns, [["a"]]) != hasher.hash(
        [QueryColumn(name="y", logical_type="string")], [["a"]]
    )
