"""Labeled discovery-quality benchmark over the accepted retained company directory.

The labels name literal registry entries of the accepted Supersociedades 6cat
publication; no company is invented and no NIT is tracked: identifier queries are
built from the NIT the retained directory holds for each subject. The test runs
the production discovery path (``CompanyDirectory.discover``: query parsing, the
20-candidate limit and source composition) and reports micro precision and
recall at that limit for every query class. It writes the full per-query report
beside the test's temporary files and fails on any class below its floor.
"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from ops.runtime.company_directory import CompanyDirectory

from cpdi_contracts import ContractViolation
from cpdi_source_socrata.company_directory import check_digit

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "releases/native_stack_r1/state/company-directory"
LABELS = json.loads(
    (Path(__file__).parent / "fixtures/company_discovery_benchmark.json").read_text()
)
# Floors, not targets: every class must find all labeled candidates; identifier
# queries return nothing else; names keep the intended entity first.
FLOORS = {
    "exact_nit": {"precision": 1.0, "recall": 1.0, "top1": 1.0},
    "accents": {"precision": 0.9, "recall": 1.0, "top1": 1.0},
    "legal_form": {"precision": 0.9, "recall": 1.0, "top1": 1.0},
    "ambiguity": {"precision": 0.9, "recall": 1.0},
    "typo": {"recall": 1.0, "top1": 1.0},
}

pytestmark = pytest.mark.retained_data("company-directory")


@pytest.fixture(scope="module")
def directory(tmp_path_factory):
    root = tmp_path_factory.mktemp("company-directory")
    source = (DATASET / "directory.sqlite").as_uri() + "?mode=ro"
    with (
        closing(sqlite3.connect(source, uri=True)) as original,
        closing(sqlite3.connect(root / "directory.sqlite")) as copied,
    ):
        original.backup(copied)
    return root


def queries(db):
    """Expand the labels into concrete queries with their expected candidate IDs."""

    def named(names):
        found = set()
        for name in names:
            rows = db.execute(
                "SELECT candidate_id FROM directory_candidate WHERE name=?", (name,)
            ).fetchall()
            assert rows, f"Label is not a literal name of this revision: {name}"
            found |= {row[0] for row in rows}
        return found

    for case in LABELS["cases"]:
        expected = named(case["expected"])
        if case["class"] != "exact_nit":
            yield case["class"], case["query"], case["query"], expected, None
            continue
        bases = {
            row[0]
            for row in db.execute(
                "SELECT nit_base FROM directory_candidate WHERE name=?", (case["subject"],)
            )
        }
        assert len(bases) == 1, case["subject"]
        (base,) = bases
        every = {
            row[0]
            for row in db.execute(
                "SELECT candidate_id FROM directory_candidate WHERE nit_base=?", (base,)
            )
        }
        # The label lists every literal name the source holds for the identifier.
        assert every == expected, case["subject"]
        dotted = f"{base[:3]}.{base[3:6]}.{base[6:]}"
        for form, template in LABELS["nit_formats"].items():
            query = template.format(base=base, dv=check_digit(base), dotted=dotted)
            yield "exact_nit", f"{case['subject']} [{form}]", query, expected, base


def measure(directory):
    with closing(sqlite3.connect(directory / "directory.sqlite")) as db:
        cases = list(queries(db))
    service = CompanyDirectory(directory)
    report, classes = [], {}
    for kind, label, query, expected, base in cases:
        try:
            result = service.discover(query, LABELS["limit"])
        except ContractViolation as error:
            result, code = None, error.to_error_detail().code
        else:
            code = None
            assert result["freshness"]["revision_id"] == LABELS["revision_id"], (
                "The labels belong to another directory revision; relabel before measuring."
            )
        candidates = [c["candidate_id"] for c in result["candidates"]] if result else []
        # Typo queries are measured on the separate did-you-mean list.
        returned = (
            [c["candidate_id"] for c in result["suggestions"]]
            if kind == "typo" and result
            else candidates
        )
        hits = len(set(returned) & expected)
        report.append(
            {
                "class": kind,
                "label": label,
                "returned": len(returned),
                "expected": len(expected),
                "hits": hits,
                "top1": bool(returned) and returned[0] in expected,
                "candidates": len(candidates),
                "ambiguous": result["ambiguous"] if result else None,
                "error": code,
                # A public response must never echo the identifier it was asked for.
                "identifier_echoed": bool(base and result and base in json.dumps(result)),
            }
        )
        total = classes.setdefault(
            kind, {"queries": 0, "returned": 0, "expected": 0, "hits": 0, "top1": 0}
        )
        total["queries"] += 1
        total["returned"] += len(returned)
        total["expected"] += len(expected)
        total["hits"] += hits
        total["top1"] += report[-1]["top1"]
    for total in classes.values():
        total["precision"] = total["hits"] / total["returned"] if total["returned"] else None
        total["recall"] = total["hits"] / total["expected"] if total["expected"] else None
        total["top1"] = total["top1"] / total["queries"] if total["expected"] else None
        total["false_positives"] = total["returned"] - total["hits"]
    return classes, report


def test_discovery_precision_and_recall_at_the_candidate_limit(directory, tmp_path_factory):
    classes, report = measure(directory)
    output = tmp_path_factory.getbasetemp() / "company-discovery-benchmark.json"
    output.write_text(
        json.dumps(
            {"revision_id": LABELS["revision_id"], "classes": classes, "queries": report},
            indent=2,
            sort_keys=True,
        )
    )
    summary = json.dumps(classes, sort_keys=True)
    for kind, floors in FLOORS.items():
        for metric, floor in floors.items():
            assert classes[kind][metric] >= floor, (kind, metric, summary)
    assert classes["out_of_scope"]["returned"] == 0, summary
    assert not [row["label"] for row in report if row["identifier_echoed"]], summary
    by_label = {row["label"]: row for row in report}
    for case in LABELS["cases"]:
        if case["class"] == "ambiguity":
            assert by_label[case["query"]]["ambiguous"] is True, case
        if case["class"] == "typo":
            # Suggestions never become candidates.
            assert by_label[case["query"]]["candidates"] == 0, case
    for row in report:
        if row["class"] == "exact_nit":
            assert row["error"] is None and row["ambiguous"] is (row["expected"] > 1), row
