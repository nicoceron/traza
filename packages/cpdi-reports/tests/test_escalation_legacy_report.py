"""An absent task extension preserves retained workflow bytes and report task input."""

import json
from pathlib import Path
from types import SimpleNamespace

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.workflows import WorkRevision
from cpdi_reports.workflows import workflow_report_input, workflow_template


def test_legacy_work_hash_and_report_task_record_are_unchanged():
    path = Path(__file__).resolve().parents[3] / "fixtures/contracts/workflow-task-legacy.json"
    raw = json.loads(path.read_text())
    work = WorkRevision.model_validate(raw)
    assert work.model_dump(mode="json") == raw
    assert canonical_json_hash(work.model_dump(mode="json", exclude={"sha256"})) == raw["sha256"]
    request = SimpleNamespace(
        report_id="report-legacy",
        parameters={"case_id": work.case_id, "revision": work.revision, "sha256": work.sha256},
    )
    result = workflow_report_input(request, work, workflow_template())
    entries = [entry for section in result.sections for entry in section["entries"]]
    task = next(entry for entry in entries if entry["label"] == "Tareas y recibos")
    assert task["record"] == raw["content"]["tasks"]
    assert all("escalation" not in value for value in task["record"])
