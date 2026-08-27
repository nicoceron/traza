from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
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
    AssertionService,
    PolarsQualityRule,
    PreferredAssertionSelector,
    PromotionGate,
    QualityReviewService,
    QualityRuleRegistry,
    QualityRunner,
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
