"""Exact source-impact binding for retained department recipe briefs."""

from cpdi_contracts.territory_briefs import DepartmentBriefPreview


def department_evidence_bound(evidence, tenant_id):
    if evidence.kind != "market" or evidence.payload.get("schema_version") != "department-brief/1":
        return False
    try:
        brief = DepartmentBriefPreview.model_validate(evidence.payload)
    except ValueError:
        return False  # Unknown private payload remains explicitly unassessed.
    return brief.tenant_id == tenant_id and evidence.source_revision == brief.sha256
