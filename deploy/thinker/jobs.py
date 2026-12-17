"""Single-host Dagster code location. Only opaque tickets cross the loopback boundary."""

from pathlib import Path
from types import SimpleNamespace

import dagster as dg
from cpdi_orchestration.callbacks import SignedReportStateCallbackClient
from cpdi_orchestration.decisions import build_decision_expiry_definitions
from cpdi_orchestration.documents import build_document_definitions
from cpdi_orchestration.drafts import build_draft_expiry_definitions
from cpdi_orchestration.investigations import build_investigation_definitions
from cpdi_orchestration.repeated_work import build_repeated_work_job
from cpdi_orchestration.sensors import build_repeated_work_sensor
from cpdi_orchestration.webhooks import build_webhook_definitions


def compose():
    resources = SimpleNamespace(
        report_callbacks=SignedReportStateCallbackClient(
            "http://127.0.0.1:8001", Path("/run/traza-jobs/callback")
        )
    )
    watch = build_repeated_work_job(resources)
    pairs = [
        (watch, build_repeated_work_sensor(watch)),
        build_webhook_definitions(resources),
        build_document_definitions(resources),
        build_draft_expiry_definitions(resources),
        build_decision_expiry_definitions(resources),
        build_investigation_definitions(resources),
    ]
    return dg.Definitions(
        jobs=[job for job, _ in pairs],
        sensors=[sensor for _, sensor in pairs],
        resources={"cpdi": resources},
    )


defs = compose()
