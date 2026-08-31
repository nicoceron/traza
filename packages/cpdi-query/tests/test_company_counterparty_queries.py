from __future__ import annotations

from cpdi_contracts import AnalyticalQueryRequest
from cpdi_query import (
    SqlPolicy,
    production_approved_query_registry,
    production_curated_views,
    production_report_views,
)

COMPANY_QUERY_IDS = (
    "company-counterparty-financials-v1",
    "company-counterparty-procurement-v1",
    "company-counterparty-profile-v1",
    "company-counterparty-relationships-v1",
    "company-counterparty-review-signals-v1",
)


def test_company_counterparty_queries_are_entity_and_materialization_scoped() -> None:
    registry = production_approved_query_registry()
    journey = registry.get_journey("company-counterparty")

    assert journey.required_query_ids == COMPANY_QUERY_IDS
    for query_id in COMPANY_QUERY_IDS:
        definition = registry.get(query_id)
        assert definition.version == 1
        assert definition.approval_status == "approved"
        assert definition.source_readiness == "validated_source"
        assert {item.name for item in definition.parameters} == {
            "entity_id",
            "materialization_id",
        }
        assert "entity_id" in definition.sql
        assert "$entity_id" in definition.sql
        assert "$materialization_id" in definition.sql
        assert {"source_revision_id", "source_revision_ids"}.intersection(definition.result_columns)
        assert definition.release_columns
        assert set(definition.release_columns).intersection(
            {"source_revision_id", "source_revision_ids"}
        )


def test_company_counterparty_queries_pass_the_closed_sql_policy() -> None:
    registry = production_approved_query_registry()
    views = (*production_curated_views(), *production_report_views())
    parameters = {
        "entity_id": "entity-001",
        "materialization_id": "company-counterparty-run-001",
    }

    for query_id in COMPANY_QUERY_IDS:
        definition = registry.get(query_id)
        decision = SqlPolicy().evaluate(
            AnalyticalQueryRequest(
                sql=definition.sql,
                parameters=parameters,
                limits=definition.limits,
            ),
            views,
        )
        assert decision.allowed, (query_id, decision.rejection_codes)
        assert decision.referenced_objects == list(definition.allowed_view_names)


def test_company_specific_queries_do_not_change_aggregate_query_sql() -> None:
    registry = production_approved_query_registry()
    financial = registry.get("supersociedades_company_financial_ratios_v1")
    procurement = registry.get("secop_procurement_demand_v1")

    for definition in (financial, procurement):
        assert "$entity_id" not in definition.sql
        assert "entity_id = $entity_id" not in definition.sql
        assert "$source_revision_id" in definition.sql
