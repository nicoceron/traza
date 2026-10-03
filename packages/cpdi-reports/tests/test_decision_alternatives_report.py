"""Structured alternatives render labelled; retained free text keeps its original record."""

import json
from pathlib import Path
from types import SimpleNamespace

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.workflows import WorkRevision
from cpdi_reports.workflows import workflow_report_input, workflow_template

LEGACY = Path(__file__).resolve().parents[3] / "fixtures/contracts/workflow-task-legacy.json"


def decision_entry(alternatives):
    raw = json.loads(LEGACY.read_text())
    raw["content"]["decision"]["alternatives"] = alternatives
    raw.pop("sha256")
    work = WorkRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
    request = SimpleNamespace(
        report_id="report-isolated",
        parameters={"case_id": work.case_id, "revision": work.revision, "sha256": work.sha256},
    )
    result = workflow_report_input(request, work, workflow_template())
    entries = [entry for section in result.sections for entry in section["entries"]]
    return next(entry for entry in entries if entry["label"] == "Decisión, razón y condiciones")


def test_structured_alternatives_are_labelled_in_the_issued_record():
    entry = decision_entry(
        [
            {
                "option": "Isolated alternate supplier",
                "rationale": "Comparable delivery terms",
                "rejected_reason": "No customer quotation",
            }
        ]
    )
    assert entry["record"]["alternatives"][0]["option"] == "Isolated alternate supplier"
    assert "Opción considerada: Isolated alternate supplier" in entry["text"]
    assert "Razón para descartarla: No customer quotation" in entry["text"]


def test_retained_free_text_is_rendered_unchanged():
    entry = decision_entry("Isolated earlier free text")
    assert entry["record"]["alternatives"] == "Isolated earlier free text"
    assert "Alternativas: Isolated earlier free text" in entry["text"]
