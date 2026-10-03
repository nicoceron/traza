"""Isolated batch-export and watch-coverage contracts; no customer cases or sources."""

import csv
import io
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts.repeated_work import (
    BATCH_EXPORT_HEADERS,
    MAX_BATCH_EXPORT_ITEMS,
    Batch,
    BatchExportFile,
    BatchItem,
    BatchResultsExport,
    PortfolioMemberWatches,
    PortfolioWatchCoverage,
    Watch,
    batch_export_filename,
    batch_results_csv,
    batch_results_document,
)
from cpdi_contracts.tabular_intake import neutralize_cell

NOW = datetime(2026, 10, 2, tzinfo=UTC)


def item(row_id, state, **updates):
    return BatchItem(row_id=row_id, case_id="case-isolated-" + row_id, state=state, **updates)


def batch(items, **updates):
    values = {
        "batch_id": "batch_Isolated:1",
        "tenant_id": "tenant-isolated",
        "title": "Isolated batch",
        "policy_version": "policy-v1",
        "version": 7,
        "state": "partial",
        "items": items,
        "created_at": NOW,
        "updated_at": NOW,
    }
    return Batch(**{**values, **updates})


def mixed():
    return batch(
        [
            item("1", "succeeded", case_revision=2, result_revision=3, attempts=1),
            item("2", "duplicate", duplicate_of="1", result_revision=3),
            item("3", "failed", case_revision=1, attempts=3, error_code="ATTEMPT_LIMIT"),
            item("4", "cancelled", case_revision=1),
            item("5", "pending", case_revision=1),
        ]
    )


def test_csv_keeps_every_row_order_and_unknown_values_empty():
    text, neutralized = batch_results_csv(mixed())
    rows = list(csv.reader(io.StringIO(text, newline="")))
    assert tuple(rows[0]) == BATCH_EXPORT_HEADERS and neutralized == 0
    body = [dict(zip(BATCH_EXPORT_HEADERS, row, strict=True)) for row in rows[1:]]
    assert [(r["fila"], r["estado"]) for r in body] == [
        ("1", "succeeded"),
        ("2", "duplicate"),
        ("3", "failed"),
        ("4", "cancelled"),
        ("5", "pending"),
    ]
    assert {r["lote_version"] for r in body} == {"7"} and {r["lote_estado"] for r in body} == {
        "partial"
    }
    # A missing result is unknown, never a zero revision.
    assert body[2]["revision_resultado"] == "" and body[2]["codigo_error"] == "ATTEMPT_LIMIT"
    assert body[1]["duplicado_de"] == "1" and body[4]["intentos"] == "0"
    assert body[0]["iniciada"] == "no" and body[3]["en_ejecucion_hasta"] == ""


@pytest.mark.parametrize("title", ["=HYPERLINK(1)", "+1", "-2", "@SUM(A1)"])
def test_csv_neutralizes_every_formula_cell(title):
    value = batch([item("1", "pending"), item("2", "cancelled")], title=title)
    text, neutralized = batch_results_csv(value)
    rows = list(csv.reader(io.StringIO(text, newline="")))
    assert neutralized == 2
    assert all(row[3] == neutralize_cell(title)[0] == "'" + title for row in rows[1:])


def test_document_counts_every_state_and_rejects_hidden_rows():
    document = batch_results_document(mixed(), NOW)
    assert document.item_count == 5 and document.version == 7
    assert document.state_counts == {
        "pending": 1,
        "running": 0,
        "succeeded": 1,
        "failed": 1,
        "cancelled": 1,
        "duplicate": 1,
    }
    round_trip = BatchResultsExport.model_validate_json(document.model_dump_json())
    assert round_trip == document
    payload = document.model_dump(mode="json")
    for changed in (
        {"items": payload["items"][:-1]},
        {"item_count": 4},
        {"state_counts": {**payload["state_counts"], "failed": 0, "succeeded": 2}},
    ):
        with pytest.raises(ValidationError, match="BATCH_EXPORT_COUNTS_INCONSISTENT"):
            BatchResultsExport.model_validate({**payload, **changed})


def test_export_above_the_bound_is_refused_not_truncated():
    oversized = batch([item(str(i), "pending") for i in range(MAX_BATCH_EXPORT_ITEMS + 1)])
    with pytest.raises(ValueError, match="BATCH_EXPORT_BOUND"):
        batch_results_csv(oversized)
    with pytest.raises(ValueError, match="BATCH_EXPORT_BOUND"):
        batch_results_document(oversized, NOW)


def test_export_filename_is_bound_to_identity_and_version():
    assert batch_export_filename("batch_Isolated:1", 7, "csv") == "lote-batch-isolated-1-v7.csv"
    with pytest.raises(ValidationError):
        BatchExportFile(
            batch_id="batch",
            version=1,
            format="csv",
            filename='lote-x".csv',
            content_type="text/csv; charset=utf-8",
            rows=0,
            neutralized_cells=0,
            sha256="0" * 64,
            body="",
        )


def watch(case_id, tenant="tenant-isolated"):
    return Watch(
        watch_id="watch-" + case_id,
        tenant_id=tenant,
        version=1,
        title="Isolated watch",
        case_id=case_id,
        owner="owner-isolated",
        policy_version="policy-v1",
        interval_hours=24,
        freshness_hours=48,
        next_due=NOW,
        activity="never_succeeded",
    )


def test_watch_coverage_binds_each_watch_to_its_member_and_tenant():
    members = [
        PortfolioMemberWatches(case_id="case-a", watches=[watch("case-a")]),
        PortfolioMemberWatches(case_id="case-b", watches=[]),
    ]
    coverage = PortfolioWatchCoverage(
        portfolio_id="portfolio-isolated",
        tenant_id="tenant-isolated",
        portfolio_version=3,
        members=members,
    )
    assert [len(m.watches) for m in coverage.members] == [1, 0]
    for bad in (
        [PortfolioMemberWatches(case_id="case-b", watches=[watch("case-a")])],
        [PortfolioMemberWatches(case_id="case-a", watches=[watch("case-a", "other")])],
        [members[1], members[1]],
    ):
        with pytest.raises(ValidationError, match="PORTFOLIO_WATCH_COVERAGE_SCOPE"):
            PortfolioWatchCoverage(
                portfolio_id="portfolio-isolated",
                tenant_id="tenant-isolated",
                portfolio_version=3,
                members=bad,
            )
    with pytest.raises(ValidationError, match="PORTFOLIO_WATCH_COVERAGE_BOUND"):
        PortfolioWatchCoverage(
            portfolio_id="portfolio-isolated",
            tenant_id="tenant-isolated",
            portfolio_version=3,
            members=[PortfolioMemberWatches(case_id="case-a", watches=[watch("case-a")] * 201)],
        )
