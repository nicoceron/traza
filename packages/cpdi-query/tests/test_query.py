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
    production_approved_query_registry,
    production_curated_views,
    production_query_definitions,
    production_report_query_coverage,
    production_report_query_definitions,
    production_report_views,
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


def test_source_pending_candidate_query_fails_closed_before_execution() -> None:
    definition = next(
        item
        for item in production_query_definitions()
        if item.approved_query_id == "ofac-sanctions-match-candidates-v1"
    )
    executor = FixtureExecutor()
    approved = ApprovedQueryService(
        ApprovedQueryRegistry([definition]),
        service(executor, views=production_curated_views()),
    )
    with pytest.raises(PolicyRejected) as raised:
        approved.execute_by_id(
            definition.approved_query_id,
            {"source_revision_id": "revision-ofac-fixture"},
            context(),
        )
    assert code(raised.value) == "APPROVED_QUERY_SOURCE_PENDING"
    assert executor.calls == []


def test_result_hash_changes_with_schema_or_rows() -> None:
    hasher = QueryResultHasher()
    columns = [QueryColumn(name="x", logical_type="string")]
    assert hasher.hash(columns, [["a"]]) != hasher.hash(columns, [["b"]])
    assert hasher.hash(columns, [["a"]]) != hasher.hash(
        [QueryColumn(name="y", logical_type="string")], [["a"]]
    )


def test_production_registry_contains_curated_and_reviewed_report_gold_views() -> None:
    registry = production_approved_query_registry()
    definitions = registry.query_registry.list()
    views = (*production_curated_views(), *production_report_views())
    expected_roles = {
        "platform_admin",
        "data_steward",
        "analyst",
        "api_client",
        "internal_service",
    }

    assert len(definitions) == 18
    assert {item.allowed_view_names[0] for item in definitions} == {
        item.view_name for item in views
    }
    assert all(
        set(item.allowed_roles)
        == (
            expected_roles - {"api_client"}
            if item.view_name == "gold.ofac_sanctions_match_candidates"
            else expected_roles
        )
        for item in views
    )
    assert {item.approved_query_id for item in production_report_query_definitions()} == {
        "organization-profile-v1",
        "entity-relationships-v1",
        "quality-profile-v1",
        "company-counterparty-financials-v1",
        "company-counterparty-procurement-v1",
        "company-counterparty-profile-v1",
        "company-counterparty-relationships-v1",
        "company-counterparty-review-signals-v1",
    }
    assert all("raw" not in item.sql.casefold() for item in definitions)
    assert all("bronze" not in item.sql.casefold() for item in definitions)
    assert all("join" not in item.sql.casefold() for item in definitions)
    assert all(item.limits.max_rows == 1000 for item in definitions)
    assert all(
        {"source_revision_id", "source_revision_ids"}.intersection(item.release_columns)
        for item in definitions
    )
    assert all(
        {"evidence_id", "evidence"}.intersection(item.release_columns)
        for item in definitions
        if item.approved_query_id
        not in {"quality-profile-v1", "company-counterparty-review-signals-v1"}
    )


def test_production_definitions_are_accepted_by_the_closed_view_policy() -> None:
    views = (*production_curated_views(), *production_report_views())
    parameters = {
        "geography_version_id": "geo-v1",
        "geography_code": "11",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "unit": "COP",
        "source_revision_id": "revision-2025-01",
    }
    policy = SqlPolicy()
    for definition in production_query_definitions():
        definition_parameters = (
            {
                "entity_id": "entity-001",
                "materialization_id": "company-materialization-001",
            }
            if definition.approved_query_id
            in {
                "company-counterparty-financials-v1",
                "company-counterparty-procurement-v1",
                "company-counterparty-profile-v1",
                "company-counterparty-relationships-v1",
                "company-counterparty-review-signals-v1",
            }
            else {"entity_id": "entity-001", "source_revision_id": "revision-2025-01"}
            if definition.approved_query_id
            in {
                "organization-profile-v1",
                "entity-relationships-v1",
            }
            else {"source_revision_id": "revision-2025-01"}
            if definition.approved_query_id
            in {"quality-profile-v1", "ofac-sanctions-match-candidates-v1"}
            else parameters
        )
        decision = policy.evaluate(
            request(
                definition.sql,
                parameters=definition_parameters,
                limits=definition.limits,
            ),
            views,
        )
        assert decision.allowed, (definition.approved_query_id, decision.rejection_codes)
        assert decision.enforced_limit == 1000
        assert decision.referenced_objects == list(definition.allowed_view_names)


def test_production_parameter_scope_rejects_invalid_identifier_and_date_range() -> None:
    definition = production_query_definitions()[0]
    with pytest.raises(ValueError, match="APPROVED_QUERY_PARAMETER_TYPE_MISMATCH"):
        from cpdi_query.models import validate_approved_parameters

        validate_approved_parameters(
            definition,
            {
                "geography_version_id": "11; DROP TABLE x",
                "geography_code": "11",
                "period_start": "2025-01-01",
                "period_end": "2025-12-31",
                "unit": "COP",
                "source_revision_id": "revision-2025-01",
            },
        )
    with pytest.raises(ValueError, match="APPROVED_QUERY_PERIOD_ORDER_INVALID"):
        from cpdi_query.models import validate_approved_parameters

        validate_approved_parameters(
            definition,
            {
                "geography_version_id": "geo-v1",
                "geography_code": "11",
                "period_start": "2026-01-01",
                "period_end": "2025-12-31",
                "unit": "COP",
                "source_revision_id": "revision-2025-01",
            },
        )


def test_decision_journeys_are_registered_with_explicit_pending_dependencies() -> None:
    registry = production_approved_query_registry()
    journeys = {item.journey_id: item for item in registry.list_journeys()}
    assert set(journeys) == {
        "territorial-investment",
        "company-counterparty",
        "market-monitoring",
    }
    assert journeys["territorial-investment"].status == "approved"
    assert journeys["territorial-investment"].missing_dependencies == ()
    assert journeys["company-counterparty"].status == "approved"
    assert journeys["company-counterparty"].source_readiness == "validated_source"
    assert journeys["company-counterparty"].missing_dependencies == ()
    assert journeys["market-monitoring"].status == "approved"
    assert journeys["market-monitoring"].source_readiness == "source_pending"


def test_production_fixture_is_a_non_pii_registry_manifest() -> None:
    fixture = json.loads((FIXTURES / "production_approved_queries.json").read_text())
    registry = production_approved_query_registry()
    fixture_queries = {item["approved_query_id"]: item for item in fixture["queries"]}
    assert fixture["raw_or_bronze_exposed"] is False
    assert {item["approved_query_id"] for item in fixture["queries"]} == {
        item.approved_query_id for item in registry.query_registry.list()
    }
    for definition in registry.query_registry.list():
        item = fixture_queries[definition.approved_query_id]
        assert item["view_name"] == definition.allowed_view_names[0]
        expected_status = (
            "source_pending"
            if definition.approved_query_id == "ofac-sanctions-match-candidates-v1"
            else "approved"
        )
        assert item["status"] == expected_status
        assert item["source_readiness"] == definition.source_readiness
    assert fixture["result_columns"] == list(registry.query_registry.list()[0].result_columns)
    assert fixture["release_columns"] == list(registry.query_registry.list()[0].release_columns)
    assert fixture["grain"] == list(registry.query_registry.list()[0].grain)
    assert fixture["limits"]["max_rows"] == registry.query_registry.list()[0].limits.max_rows
    assert fixture["sanctions_candidate_status"] == "source_pending"
    assert fixture["sanctions_candidate_promoted"] is False
    assert {item["journey_id"] for item in fixture["journeys"]} == {
        item.journey_id for item in registry.list_journeys()
    }
    fixture_coverage = {item["report_query_id"]: item for item in fixture["report_query_coverage"]}
    assert set(fixture_coverage) == {
        item.report_query_id for item in registry.list_report_query_coverage()
    }
    for item in registry.list_report_query_coverage():
        recorded = fixture_coverage[item.report_query_id]
        assert recorded["status"] == item.status
        assert recorded["template_owner_package_id"] == item.template_owner_package_id
        assert recorded["source_readiness"] == item.source_readiness
        if item.status == "registered":
            assert recorded["approved_query_id"] == item.approved_query_id
            assert recorded["view_name"] == item.backing_view
        else:
            assert recorded["blocker_code"] == item.blocker_code
            assert recorded["blocker"] == item.blocker


def test_ofac_candidate_query_manifest_is_review_required_and_non_promoted() -> None:
    fixture = json.loads((FIXTURES / "production_approved_queries.json").read_text())
    item = next(
        query
        for query in fixture["queries"]
        if query["approved_query_id"] == "ofac-sanctions-match-candidates-v1"
    )
    definition = next(
        query
        for query in production_query_definitions()
        if query.approved_query_id == "ofac-sanctions-match-candidates-v1"
    )
    assert item["status"] == "source_pending"
    assert item["source_readiness"] == "source_pending"
    assert item["review_required"] is True
    assert item["auto_merge"] is False
    assert item["raw_identifiers_exposed"] is False
    assert item["match_status"] == "candidate_only"
    assert "candidate_id" not in definition.result_columns
    assert "candidate_name" not in definition.result_columns
    assert definition.source_dependencies == ("cpdi.silver.ofac_match_candidates.v1",)
    assert definition.source_readiness == "source_pending"
    assert definition.release_columns == (
        "match_reason_codes",
        "review_status",
        "promotion_status",
        "source_revision_id",
        "evidence_id",
        "evidence_type",
    )


def test_every_production_report_query_is_registered_or_explicitly_unavailable() -> None:
    import ast

    defaults_path = ROOT / "packages" / "cpdi-reports" / "src" / "cpdi_reports" / "defaults.py"
    tree = ast.parse(defaults_path.read_text(encoding="utf-8"))
    template_query_ids = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and (
            node.value.endswith(("-v1", "_v1")) or node.value == "territorial-demand-by-department"
        )
    }
    coverage = production_report_query_coverage()
    coverage_ids = {item.report_query_id for item in coverage}
    assert template_query_ids <= coverage_ids
    assert coverage_ids <= template_query_ids
    assert {item.status for item in coverage} == {"registered", "unavailable"}
    assert {item.report_query_id for item in coverage if item.status == "unavailable"} == {
        "territorial-demand-by-department",
    }


def test_report_queries_are_parameterized_evidence_bearing_and_privacy_safe() -> None:
    definitions = {item.approved_query_id: item for item in production_report_query_definitions()}
    views = {item.view_name: item for item in production_report_views()}
    for query_id, definition in definitions.items():
        view = views[definition.allowed_view_names[0]]
        names = {item.name for item in view.columns}
        assert {"source_revision_id", "source_revision_ids"}.intersection(names)
        assert set(definition.release_columns) <= names
        assert "$" in definition.sql
        assert "personal" not in definition.sql.casefold()
        assert "identifier_search_tokens" not in names
        assert definition.limits.max_rows == 1000
        assert definition.limits.max_result_bytes == 1_000_000
        assert definition.limits.timeout_seconds == 15
        assert definition.limits.memory_limit_mb == 1024
        assert query_id != "territorial-demand-by-department"


def test_unavailable_report_contracts_have_precise_blockers() -> None:
    registry = production_approved_query_registry()
    unavailable = {
        item.report_query_id: item
        for item in production_report_query_coverage()
        if item.status == "unavailable"
    }
    assert unavailable["territorial-demand-by-department"].blocker_code == (
        "P15_DEPARTMENT_DEMAND_CONTRACT_MISSING"
    )
    assert all(item.approved_query_id is None for item in unavailable.values())
    assert all(item.backing_view is None for item in unavailable.values())
    catalog = {item.approved_query_id: item for item in registry.list_entries()}
    for query_id, item in unavailable.items():
        assert catalog[query_id].status == "unavailable"
        assert catalog[query_id].definition is None
        assert catalog[query_id].reason_code == item.blocker_code
