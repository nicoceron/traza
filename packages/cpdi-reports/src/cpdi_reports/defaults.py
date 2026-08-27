"""Frozen first-release report templates."""

from pathlib import Path

from cpdi_reports.models import (
    ReportParameterSpec,
    ReportQuerySpec,
    ReportTemplateDefinition,
)
from cpdi_reports.templates import ReportTemplateRegistry

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]

DECISION_BRIEF_V1 = ReportTemplateDefinition(
    template_code="decision-brief",
    template_version=1,
    input_schema_version="1.0",
    locale="es-CO",
    template_path=REPOSITORY_ROOT / "templates/reports/decision_brief_v1.html",
    template_sha256="03c1f467a99b2b573fe8db8726b9a4e304cee4c13ab63517f12a9ecf31550b53",
    stylesheet_path=REPOSITORY_ROOT / "templates/reports/decision_brief_v1.css",
    stylesheet_sha256="65db37df4c73d9f2d4e715b12c78a59cbdb448b4f30095126ebaf2dfd597b52d",
    parameters=(
        ReportParameterSpec(
            name="department_code",
            kind="string",
            min_length=2,
            max_length=5,
        ),
    ),
    queries=(
        ReportQuerySpec(
            approved_query_id="territorial-demand-by-department",
            section_key="territorial-demand",
            section_title="Indicadores territoriales de demanda",
            claim_id="territorial-demand-signal",
            claim_type="metric",
            claim_label="La consulta territorial aprobada produjo evidencia",
            parameter_bindings=(("department_code", "department_code"),),
        ),
    ),
)


def default_report_registry() -> ReportTemplateRegistry:
    return ReportTemplateRegistry([DECISION_BRIEF_V1])


__all__ = ["DECISION_BRIEF_V1", "default_report_registry"]
