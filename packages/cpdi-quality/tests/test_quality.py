from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from cpdi_contracts import (
    AssetAssertionCandidate,
    CursorPageRequest,
    EvidenceRef,
    HashRef,
    LakeSnapshotRef,
    MutationContext,
    PromotionTarget,
    ProposedAssertion,
    QualityAnomalyFilters,
    QualityEvaluationContext,
    QualityRuleSpec,
    QualityRunRequest,
    ReadContext,
    ReviewAnomalyRequest,
    ReviewAssertionRequest,
    RunContext,
    SourceInterpretation,
)
from cpdi_quality import (
    CURATED_DOMAIN_IDS,
    PRIORITY_INGESTION_BOUNDARIES,
    AssertionService,
    PolarsQualityRule,
    PreferredAssertionSelector,
    PromotionGate,
    QualityReviewService,
    QualityRuleRegistry,
    QualityRunner,
    build_production_quality_registry,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "quality"


class FixtureClock:
    def __init__(self) -> None:
        self.value = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        current = self.value
        self.value += timedelta(seconds=1)
        return current


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def run_context(*, dry_run: bool = False, key: str = "quality-run-0001") -> RunContext:
    return RunContext(
        trace_id="trace-quality",
        pipeline_run_id="pipeline-quality",
        package_id="P13",
        idempotency_key=key,
        requested_by="tester",
        dry_run=dry_run,
    )


def mutation(key: str, *, principal: str = "reviewer") -> MutationContext:
    return MutationContext(
        trace_id="trace-quality",
        principal_id=principal,
        purpose_code="quality_review",
        idempotency_key=key,
    )


def evidence(label: str = "fixture") -> EvidenceRef:
    return EvidenceRef(
        evidence_id=f"evidence-{label}",
        evidence_type="source_revision",
        object_id="asset-quality",
        source_revision_id="revision-quality",
        label=label,
        access_class="PUBLIC",
    )


def interpretation(values: list[str]) -> SourceInterpretation:
    return SourceInterpretation(
        asset_id="asset-quality",
        revision_id="revision-quality",
        assertions=[
            AssetAssertionCandidate(
                field_path="/title",
                value=value,
                assertion_type="SOURCE",
                confidence=0.9,
                evidence=[evidence(str(index))],
            )
            for index, value in enumerate(values)
        ],
    )


def test_source_assertions_are_append_only_and_replay_idempotent() -> None:
    clock = FixtureClock()
    service = AssertionService(clock.now)
    source = interpretation(["First", "Second"])
    first = service.append_source_assertions(source, run_context())
    replay = service.append_source_assertions(source, run_context())
    assert first == replay
    assert len(service.list_assertions("asset-quality")) == 2
    assert [item.value for item in first] == ["First", "Second"]
    assert all(item.assertion_type == "SOURCE" for item in first)


def test_contradictory_sources_remain_side_by_side_with_deterministic_selection() -> None:
    case = fixture("contradictory-assertions.json")
    clock = FixtureClock()
    service = AssertionService(clock.now)
    service.append_source_assertions(interpretation(case["source_values"]), run_context())
    result = PreferredAssertionSelector(service).select(case["asset_id"], case["field_path"])
    assert len(result.candidates) == 2
    assert result.selected is not None
    assert result.selected.value == case["source_values"][1]
    assert "CONTRADICTORY_ACTIVE_ASSERTIONS" in result.warnings
    assert result.rule_version == "assertion-precedence-v1"


def test_proposal_is_not_preferred_until_reviewed() -> None:
    clock = FixtureClock()
    service = AssertionService(clock.now)
    proposal = ProposedAssertion(
        asset_id="asset-quality",
        field_path="/title",
        value="Corrected title",
        confidence=0.95,
        proposal_method="human_correction",
        evidence=[evidence()],
    )
    proposed = service.propose(proposal, mutation("proposal-0001"))
    before = PreferredAssertionSelector(service).select("asset-quality", "/title")
    assert before.selected is None
    assert "PROPOSAL_REQUIRES_REVIEW" in before.warnings
    decision = service.review(
        proposed.assertion_id,
        ReviewAssertionRequest(decision="approve", reason="Verified", evidence=[]),
        mutation("review-approve-0001"),
    )
    after = PreferredAssertionSelector(service).select("asset-quality", "/title")
    assert decision.decision == "approve"
    assert after.selected is not None
    assert after.selected.assertion_type == "REVIEWED"
    assert after.selected.value == "Corrected title"
    assert proposed.assertion_type == "PROPOSED"


def test_reject_then_superseding_approval_is_reversible_without_mutating_prior_decision() -> None:
    clock = FixtureClock()
    service = AssertionService(clock.now)
    proposed = service.propose(
        ProposedAssertion(
            asset_id="asset-quality",
            field_path="/publisher",
            value="DANE",
            confidence=1,
            proposal_method="operator",
            evidence=[],
        ),
        mutation("proposal-0002"),
    )
    rejected = service.review(
        proposed.assertion_id,
        ReviewAssertionRequest(decision="reject", reason="Need proof"),
        mutation("review-reject-0001"),
    )
    approved = service.review(
        proposed.assertion_id,
        ReviewAssertionRequest(decision="approve", reason="Proof supplied", evidence=[evidence()]),
        mutation("review-approve-0002"),
    )
    assert approved.supersedes_decision_id == rejected.review_decision_id
    assert service.list_reviews(proposed.assertion_id) == (rejected, approved)
    assert rejected.decision == "reject"
    selected = PreferredAssertionSelector(service).select("asset-quality", "/publisher")
    assert selected.selected is not None and selected.selected.assertion_type == "REVIEWED"


def test_proposal_and_review_idempotency_conflicts_are_detected() -> None:
    clock = FixtureClock()
    service = AssertionService(clock.now)
    first = ProposedAssertion(
        asset_id="asset-quality",
        field_path="/license",
        value="Open",
        confidence=0.8,
        proposal_method="fixture",
        evidence=[],
    )
    service.propose(first, mutation("same-key-0001"))
    with pytest.raises(Exception, match="different content"):
        service.propose(first.model_copy(update={"value": "Restricted"}), mutation("same-key-0001"))


def table() -> pl.DataFrame:
    return pl.DataFrame(fixture("quality-table.json")["rows"])


def snapshot() -> LakeSnapshotRef:
    return LakeSnapshotRef(
        table_name="bronze.fixture",
        snapshot_id="snapshot-quality",
        schema_hash=HashRef(hex_digest="6" * 64),
        row_count=3,
        committed_at=datetime(2026, 8, 27, tzinfo=UTC),
    )


def evaluation() -> QualityEvaluationContext:
    return QualityEvaluationContext(
        target_id="materialization-quality",
        table_contract_id="fixture.table.v1",
        source_revision_ids=["revision-quality"],
        lake_snapshot=snapshot(),
        pipeline_run_id="pipeline-quality",
    )


def specs() -> list[QualityRuleSpec]:
    records = fixture("rules.json")["rules"]
    return [
        QualityRuleSpec(
            rule_id=record["rule_id"],
            version=record["version"],
            owner_package_id="P13",
            target_contract_id="fixture.table.v1",
            mode=record["mode"],
            severity=record["severity"],
            description=record["rule_id"],
            parameters={"kind": record["kind"], **record["parameters"]},
        )
        for record in records
    ]


def registry() -> QualityRuleRegistry:
    def loader(_context):
        return table().lazy()

    return QualityRuleRegistry([PolarsQualityRule(spec, loader) for spec in specs()])


def test_rule_fixture_covers_required_count_unique_null_domain_geometry_provenance_date() -> None:
    results = {
        rule.spec.rule_id: rule.evaluate(evaluation())
        for rule in registry().for_table("fixture.table.v1")
    }
    assert results["required-columns"].status == "pass"
    assert results["row-count"].status == "pass"
    assert results["key-unique"].status == "fail"
    assert results["key-unique"].affected_rows == 1
    assert results["value-null"].status == "fail"
    assert results["department-domain"].status == "fail"
    assert results["geometry-valid"].status == "fail"
    assert results["provenance-complete"].status == "fail"
    assert results["period-plausible"].status == "fail"


def test_schema_drift_and_type_checks_report_exact_differences() -> None:
    spec = QualityRuleSpec(
        rule_id="schema-drift",
        version=1,
        owner_package_id="P13",
        target_contract_id="fixture.table.v1",
        mode="block",
        severity="critical",
        description="schema",
        parameters={
            "kind": "schema_drift",
            "expected_schema": {"id": "String", "missing": "Int64"},
        },
    )
    result = PolarsQualityRule(spec, lambda _context: table().lazy()).evaluate(evaluation())
    assert result.status == "fail"
    assert result.affected_rows == 2
    assert set(result.observed) == {"id", "missing"}


def test_metadata_contradiction_rule_needs_no_table_scan() -> None:
    spec = QualityRuleSpec(
        rule_id="metadata-title-contradiction",
        version=1,
        owner_package_id="P13",
        target_contract_id="fixture.table.v1",
        mode="warn",
        severity="high",
        description="title contradiction",
        parameters={"kind": "metadata_contradiction", "values": ["GDP", "PIB"]},
    )
    rule = PolarsQualityRule(spec, lambda _context: (_ for _ in ()).throw(AssertionError()))
    result = rule.evaluate(evaluation())
    assert result.status == "fail"
    assert result.observed == 2


def test_duplicate_rows_and_freshness_rules() -> None:
    duplicate_spec = QualityRuleSpec(
        rule_id="duplicate-rows",
        version=1,
        owner_package_id="P13",
        target_contract_id="fixture.table.v1",
        mode="warn",
        severity="medium",
        description="duplicates",
        parameters={"kind": "duplicate_rows"},
    )
    duplicate_frame = pl.DataFrame({"id": [1, 1], "value": [2, 2]}).lazy()
    assert (
        PolarsQualityRule(duplicate_spec, lambda _c: duplicate_frame)
        .evaluate(evaluation())
        .affected_rows
        == 1
    )
    freshness_spec = duplicate_spec.model_copy(
        update={
            "rule_id": "freshness",
            "parameters": {
                "kind": "freshness",
                "column": "period",
                "minimum_date": "2040-01-01",
            },
        }
    )
    assert (
        PolarsQualityRule(freshness_spec, lambda _c: table().lazy()).evaluate(evaluation()).status
        == "fail"
    )


def test_registry_selects_latest_version_per_table_and_hash_is_stable() -> None:
    base = specs()[0]
    newer = base.model_copy(update={"version": 2, "description": "new"})

    def loader(_context):
        return table().lazy()

    first = QualityRuleRegistry([PolarsQualityRule(base, loader), PolarsQualityRule(newer, loader)])
    second = QualityRuleRegistry(
        [PolarsQualityRule(newer, loader), PolarsQualityRule(base, loader)]
    )
    assert first.get(base.rule_id).spec.version == 2
    assert first.for_table("fixture.table.v1")[0].spec.version == 2
    assert first.registry_hash() == second.registry_hash()
    with pytest.raises(ValueError, match="duplicate"):
        first.register(PolarsQualityRule(newer, loader))


def test_quality_runner_replays_result_ids_and_records_anomalies() -> None:
    clock = FixtureClock()
    reviews = QualityReviewService(clock.now)
    stored: dict[str, Any] = {}

    def sink(result):
        return stored.setdefault(str(result.quality_result_id), result)

    runner = QualityRunner(
        registry(),
        lambda _request: snapshot(),
        clock.now,
        result_sink=sink,
        anomaly_sink=reviews.observe_results,
    )
    request = QualityRunRequest(
        target_id="materialization-quality",
        table_contract_id="fixture.table.v1",
        source_revision_ids=["revision-quality"],
    )
    first = runner.run(request, run_context())
    second = runner.run(request, run_context())
    assert [item.quality_result_id for item in first.results] == [
        item.quality_result_id for item in second.results
    ]
    assert len(stored) == len(first.results)
    anomalies = reviews.list_anomalies(
        QualityAnomalyFilters(),
        CursorPageRequest(limit=100),
        ReadContext(trace_id="read-quality"),
    )
    assert len(anomalies.items) == first.failed


def test_runner_converts_rule_exception_to_safe_error_without_message() -> None:
    bad = specs()[0].model_copy(
        update={"rule_id": "unsupported", "parameters": {"kind": "not-real"}}
    )
    rules = QualityRuleRegistry([PolarsQualityRule(bad, lambda _c: table().lazy())])
    runner = QualityRunner(rules, lambda _request: snapshot(), FixtureClock().now)
    result = runner.run(
        QualityRunRequest(
            target_id="target",
            table_contract_id="fixture.table.v1",
            source_revision_ids=["revision-quality"],
        ),
        run_context(),
    ).results[0]
    assert result.status == "error"
    assert result.observed == {"safe_error_code": "CONTRACTVIOLATION"}


def test_dry_run_does_not_write_result_or_anomaly_sinks() -> None:
    calls: list[str] = []
    runner = QualityRunner(
        registry(),
        lambda _request: snapshot(),
        FixtureClock().now,
        result_sink=lambda result: calls.append("result") or result,
        anomaly_sink=lambda results: calls.append(f"anomalies:{len(results)}"),
    )
    runner.run(
        QualityRunRequest(
            target_id="target",
            table_contract_id="fixture.table.v1",
            source_revision_ids=["revision-quality"],
        ),
        run_context(dry_run=True),
    )
    assert calls == []


def _failed_results():
    return [
        rule.evaluate(evaluation())
        for rule in registry().for_table("fixture.table.v1")
        if rule.evaluate(evaluation()).status == "fail"
    ]


def test_anomaly_review_is_append_only_superseding_and_reversible() -> None:
    clock = FixtureClock()
    service = QualityReviewService(clock.now)
    results = _failed_results()
    service.observe_results(results)
    anomaly_id = f"anomaly-{results[0].quality_result_id}"
    accepted = service.review_anomaly(
        anomaly_id,
        ReviewAnomalyRequest(decision="accept", reason="Known source limitation"),
        mutation("anomaly-accept-0001"),
    )
    reopened = service.review_anomaly(
        anomaly_id,
        ReviewAnomalyRequest(decision="needs_more_evidence", reason="New evidence arrived"),
        mutation("anomaly-reopen-0001"),
    )
    assert reopened.supersedes_decision_id == accepted.review_decision_id
    assert service.decisions(anomaly_id) == (accepted, reopened)
    page = service.list_anomalies(
        QualityAnomalyFilters(statuses=["under_review"]),
        CursorPageRequest(limit=10),
        ReadContext(trace_id="read-quality"),
    )
    assert [item.anomaly_id for item in page.items] == [anomaly_id]


def test_anomaly_pagination_cursor_is_scope_bound() -> None:
    service = QualityReviewService(FixtureClock().now)
    service.observe_results(_failed_results())
    filters = QualityAnomalyFilters()
    first = service.list_anomalies(
        filters, CursorPageRequest(limit=1), ReadContext(trace_id="read-quality")
    )
    assert first.next_cursor is not None
    second = service.list_anomalies(
        filters,
        CursorPageRequest(limit=1, cursor=first.next_cursor),
        ReadContext(trace_id="read-quality"),
    )
    assert first.items[0].anomaly_id != second.items[0].anomaly_id
    with pytest.raises(ValueError, match="invalid"):
        service.list_anomalies(
            QualityAnomalyFilters(severities=["critical"]),
            CursorPageRequest(limit=1, cursor=first.next_cursor),
            ReadContext(trace_id="read-quality"),
        )


def test_promotion_gate_blocks_and_preserves_previous_projection() -> None:
    rules = registry()
    results = _failed_results()
    current = {"materialization-quality": "gold-v1"}
    target = PromotionTarget(
        target_type="materialization",
        target_id="materialization-quality",
        current_version="gold-v1",
        candidate_version="gold-v2",
    )
    decision = PromotionGate(rules).apply(target, results, current)
    assert decision.decision == "block"
    assert current["materialization-quality"] == "gold-v1"
    assert decision.blocking_result_ids


def test_accepted_blocking_exception_allows_with_warning_and_promotes() -> None:
    rules = registry()
    blocking = next(
        result
        for result in _failed_results()
        if rules.get(result.rule_id, result.rule_version).spec.mode == "block"
    )
    reviews = QualityReviewService(FixtureClock().now)
    reviews.observe_results([blocking])
    reviews.review_anomaly(
        f"anomaly-{blocking.quality_result_id}",
        ReviewAnomalyRequest(decision="accept", reason="Documented exception"),
        mutation("exception-accept-0001"),
    )
    current = {"target": "v1"}
    target = PromotionTarget(
        target_type="materialization",
        target_id="target",
        current_version="v1",
        candidate_version="v2",
    )
    decision = PromotionGate(rules, reviews.is_exception).apply(target, [blocking], current)
    assert decision.decision == "allow_with_warnings"
    assert current["target"] == "v2"


def test_quality_projection_sql_is_read_only_and_exposes_required_views() -> None:
    sql = (ROOT / "sql" / "quality" / "001_current_quality_views.sql").read_text(encoding="utf-8")
    assert "quality.current_results" in sql
    assert "quality.open_anomalies" in sql
    assert "quality.preferred_assertions" in sql
    assert "DROP " not in sql.upper()
    assert "DELETE " not in sql.upper()


def curated_frame(domain: str, *, value: float | None = 12.5) -> pl.DataFrame:
    value_column = {
        "departmental_gdp_activity": "gdp_value",
        "labor_geih_aggregates": "indicator_value",
        "sipsa_price_availability_trends": "indicator_value",
        "cenu_business_density": "business_density",
        "secop_procurement_demand": "demand_value",
        "supersociedades_company_financial_ratios": "ratio_value",
        "banrep_macro_series": "indicator_value",
        "dian_trade": "trade_value",
    }[domain]
    return pl.DataFrame(
        {
            "domain": [domain],
            "metric_code": ["metric.synthetic"],
            "geography_code": ["11001"],
            "geography_version_id": ["divipola-2025"],
            "period_start": [date(2025, 1, 1)],
            "period_end": [date(2025, 1, 31)],
            "period_semantics": ["period"],
            "entity_id": ["entity-synthetic"],
            "entity_type": ["legal_entity"],
            value_column: pl.Series(value_column, [value], dtype=pl.Float64),
            "unit": [_unit_for(domain)],
            "estimate_status": ["final" if value is not None else "suppressed"],
            "quality_status": ["pass"],
            "source_asset_id": ["asset-synthetic"],
            "source_revision_id": ["revision-quality"],
            "evidence_id": ["evidence-quality"],
            "evidence_type": ["source_revision"],
            "geography_resolution_status": ["resolved"],
            "geography_resolution_method": ["DIVIPOLA_CODE"],
            "entity_resolution_status": [
                "resolved"
                if domain not in {"labor_geih_aggregates", "sipsa_price_availability_trends"}
                else "not_applicable"
            ],
        }
    )


def _unit_for(domain: str) -> str:
    return {
        "departmental_gdp_activity": "COP_millions",
        "labor_geih_aggregates": "percent",
        "sipsa_price_availability_trends": "COP_per_kg",
        "cenu_business_density": "businesses_per_1000",
        "secop_procurement_demand": "COP",
        "supersociedades_company_financial_ratios": "ratio",
        "banrep_macro_series": "percent",
        "dian_trade": "USD",
    }[domain]


def _curated_evaluation(domain: str) -> QualityEvaluationContext:
    return QualityEvaluationContext(
        target_id=f"curated-{domain}",
        table_contract_id=f"cpdi.curated.{domain}.v1",
        source_revision_ids=["revision-quality"],
        lake_snapshot=snapshot(),
        pipeline_run_id="pipeline-quality",
    )


def test_production_factory_covers_exactly_all_curated_domains() -> None:
    production_fixture = fixture("production-registry.json")
    fixture_domains = production_fixture["curated_domain_ids"]
    assert tuple(fixture_domains) == CURATED_DOMAIN_IDS
    quality = build_production_quality_registry(
        lambda _context: curated_frame("departmental_gdp_activity")
    )
    observed = {
        domain for domain in CURATED_DOMAIN_IDS if quality.for_table(f"cpdi.curated.{domain}.v1")
    }
    assert observed == set(CURATED_DOMAIN_IDS)
    fixture_sources = set(production_fixture["priority_boundary_source_system_ids"])
    assert {item.source_system_id for item in PRIORITY_INGESTION_BOUNDARIES} == fixture_sources
    assert len(PRIORITY_INGESTION_BOUNDARIES) == len(fixture_sources)


def test_production_factory_wires_socrata_company_profile_and_excludes_catalog_only_boundary() -> (
    None
):
    production_fixture = fixture("production-registry.json")
    socrata = next(
        item
        for item in PRIORITY_INGESTION_BOUNDARIES
        if item.source_system_id == "socrata-www-datos-gov-co"
    )

    assert set(socrata.identities) == set(production_fixture["materialized_socrata_dataset_ids"])
    assert "6cat-2gcs" in socrata.identities
    assert socrata.target_contract_id == "cpdi.socrata.row-envelope.v1"
    assert "supersociedades-open-data" in production_fixture["catalog_only_source_system_ids"]
    assert "supersociedades-open-data" not in {
        item.source_system_id for item in PRIORITY_INGESTION_BOUNDARIES
    }

    source_frame = pl.DataFrame(
        {
            "socrata_domain": ["www.datos.gov.co"],
            "socrata_id": ["6cat-2gcs"],
            ":id": ["row-6cat"],
            "_source_row_sha256": ["b" * 64],
        }
    )
    quality = build_production_quality_registry(
        lambda _context: source_frame,
        source_count_receipts={
            "6cat-2gcs": {
                "receipt_id": "receipt-6cat-2gcs",
                "evidence_id": "evidence-count-6cat-2gcs",
                "object_id": "count-6cat-2gcs",
                "expected_count": 1,
                "source_revision_id": "revision-quality",
                "target_ids": ["6cat-2gcs"],
            }
        },
    )
    count_rule = quality.get("ingestion.socrata-www-datos-gov-co.6cat-2gcs.count_reconciliation")
    assert count_rule.spec.target_contract_id == "cpdi.socrata.row-envelope.v1"
    result = count_rule.evaluate(
        evaluation().model_copy(
            update={
                "target_id": "6cat-2gcs",
                "table_contract_id": "cpdi.socrata.row-envelope.v1",
            }
        )
    )
    assert result.status == "pass"
    assert result.sample_evidence[0].evidence_id == "evidence-count-6cat-2gcs"
    assert result.sample_evidence[0].source_revision_id == "revision-quality"

    with pytest.raises(KeyError):
        quality.get("ingestion.supersociedades-open-data.required_schema")


def test_production_factory_emits_pass_warning_and_blocking_results() -> None:
    domain = "departmental_gdp_activity"
    quality = build_production_quality_registry(lambda _context: curated_frame(domain))
    results = {
        rule.spec.rule_id: rule.evaluate(_curated_evaluation(domain))
        for rule in quality.for_table(f"cpdi.curated.{domain}.v1")
    }
    assert results[f"curated.{domain}.required_schema"].status == "pass"
    assert results[f"curated.{domain}.source_evidence"].status == "pass"
    assert results[f"curated.{domain}.geography_resolution"].status == "pass"
    assert results[f"curated.{domain}.period_order"].status == "pass"

    warning_rule = quality.get(f"curated.{domain}.suppression_nulls")
    warning_result = warning_rule.evaluate(_curated_evaluation(domain))
    assert warning_rule.spec.mode == "warn"
    assert warning_result.status == "pass"
    warning_result = PolarsQualityRule(
        warning_rule.spec,
        lambda _context: curated_frame(domain, value=None).with_columns(
            pl.lit("final").alias("estimate_status")
        ),
    ).evaluate(_curated_evaluation(domain))
    assert warning_result.status == "fail"

    bad = curated_frame(domain).with_columns(
        pl.lit("name_only").alias("geography_resolution_method"),
        pl.lit("2030-01-01").str.to_date().alias("period_end"),
    )
    bad_result = PolarsQualityRule(
        quality.get(f"curated.{domain}.geography_resolution").spec,
        lambda _context: bad,
    ).evaluate(_curated_evaluation(domain))
    assert bad_result.status == "fail"
    assert quality.get(f"curated.{domain}.geography_resolution").spec.mode == "block"

    wrong_type = curated_frame(domain).with_columns(pl.col("gdp_value").cast(pl.Int64))
    type_result = PolarsQualityRule(
        quality.get(f"curated.{domain}.types").spec,
        lambda _context: wrong_type,
    ).evaluate(_curated_evaluation(domain))
    assert type_result.status == "fail"


def test_production_factory_preserves_missing_evidence_as_error_and_reconciles_count() -> None:
    quality = build_production_quality_registry(
        lambda _context: pl.DataFrame(
            {
                "socrata_domain": ["www.datos.gov.co"],
                "socrata_id": ["p6dx-8zbt"],
                ":id": ["row-1"],
                "_source_row_sha256": ["a" * 64],
            }
        ),
        source_count_receipts={
            "p6dx-8zbt": {
                "receipt_id": "receipt-p6dx",
                "evidence_id": "evidence-count-p6dx",
                "object_id": "count-p6dx",
                "expected_count": 1,
                "source_revision_id": "revision-quality",
                "target_ids": ["p6dx-8zbt"],
            }
        },
    )
    context = evaluation().model_copy(
        update={
            "target_id": "p6dx-8zbt",
            "table_contract_id": "cpdi.socrata.row-envelope.v1",
        }
    )
    count = quality.get("ingestion.socrata-www-datos-gov-co.p6dx-8zbt.count_reconciliation")
    result = count.evaluate(context)
    assert result.status == "pass"
    assert result.sample_evidence[0].evidence_id == "evidence-count-p6dx"

    missing_receipt_registry = build_production_quality_registry(
        lambda _context: pl.DataFrame(
            {
                "socrata_domain": ["www.datos.gov.co"],
                "socrata_id": ["p6dx-8zbt"],
                ":id": ["row-1"],
                "_source_row_sha256": ["a" * 64],
            }
        )
    )
    missing = missing_receipt_registry.get(
        "ingestion.socrata-www-datos-gov-co.p6dx-8zbt.count_reconciliation"
    ).evaluate(context)
    assert missing.status == "error"

    incomplete = curated_frame("departmental_gdp_activity").with_columns(
        pl.lit(None).alias("evidence_id")
    )
    evidence_rule = build_production_quality_registry(lambda _context: incomplete).get(
        "curated.departmental_gdp_activity.required_values"
    )
    assert evidence_rule.evaluate(_curated_evaluation("departmental_gdp_activity")).status == "fail"


def test_production_factory_rejects_sensitive_columns_and_requires_entity_review() -> None:
    domain = "secop_procurement_demand"
    quality = build_production_quality_registry(lambda _context: curated_frame(domain))
    frame = curated_frame(domain).with_columns(pl.lit(None).alias("correo"))
    privacy = PolarsQualityRule(
        quality.get(f"curated.{domain}.sensitive_columns").spec,
        lambda _context: frame,
    ).evaluate(_curated_evaluation(domain))
    assert privacy.status == "fail"

    ambiguous = curated_frame(domain).with_columns(
        pl.lit("ambiguous").alias("entity_resolution_status")
    )
    entity = PolarsQualityRule(
        quality.get(f"curated.{domain}.entity_ambiguity_review").spec,
        lambda _context: ambiguous,
    ).evaluate(_curated_evaluation(domain))
    assert entity.status == "fail"
    assert quality.get(f"curated.{domain}.entity_ambiguity_review").spec.mode == "warn"


def test_quality_fixtures_contain_no_personal_contact_or_bank_field_names() -> None:
    forbidden = {
        "correo",
        "email",
        "telefono",
        "direccion",
        "nombre_del_banco",
        "numero_de_cuenta",
        "cedula",
        "documento_personal",
    }
    for path in FIXTURES.glob("*.json"):
        payload = json.loads(path.read_text(encoding="utf-8"))
        stack: list[Any] = [payload]
        keys: list[str] = []
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                keys.extend(str(key).casefold() for key in item)
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
        assert not forbidden.intersection(keys), path.name


def test_production_registry_identity_is_deterministic_and_has_blocking_modes() -> None:
    def loader(_context: QualityEvaluationContext) -> pl.DataFrame:
        return curated_frame("banrep_macro_series")

    first = build_production_quality_registry(loader)
    second = build_production_quality_registry(loader)
    assert first.registry_hash() == second.registry_hash()
    modes = {
        rule.spec.mode
        for domain in CURATED_DOMAIN_IDS
        for rule in first.for_table(f"cpdi.curated.{domain}.v1")
    }
    assert modes == {"block", "warn"}
