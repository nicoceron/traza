"""Actual P03 retention and source interpretation, without a live source call."""

import asyncio
import hashlib
import io
import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from apps.api.tests.conftest import api_bundle as api_bundle
from ops.runtime.decision_reads import TTL, DecisionReads
from pypdf import PdfReader
from tests.e2e.asgi_client import ASGIClient as TestClient
from tests.e2e.test_decision_read_runtime import Fetcher
from tests.e2e.test_retained_city_briefs import ctx

from cpdi_api import create_app
from cpdi_contracts import (
    HashRef,
    IntegrityFailure,
    NotFound,
    ObjectKey,
    ObjectMetadata,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.source_operations import CapabilityDecisionCommand
from cpdi_contracts.territory_briefs import (
    DepartmentBriefPreview,
    DepartmentBriefRequest,
    DepartmentBriefSelection,
)
from cpdi_contracts.workflows import IssueWorkReport, UpdateWorkRequest, WorkDecision
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_reports import CaseReportExecution, CaseReportService


def select(value, label):
    return DepartmentBriefSelection(
        label=label,
        recipe_id=value["recipe"]["recipe_id"],
        department=value["department"]["code"],
        year=value["year"],
        run_id=value["run_id"],
        retained_result_sha256=value["retained_result_sha256"],
    )


def pair(tmp_path):
    fetcher, now = Fetcher(), [1_780_000_000.0]
    service = DecisionReads(tmp_path / "decisions", fetcher=fetcher, now=lambda: now[0])
    first = asyncio.run(service.read("crop-supply", "05", 2024))
    second = asyncio.run(service.read("crop-supply", "08", 2024))
    request = DepartmentBriefRequest(
        title="Dos departamentos aislados",
        question="¿Qué producción agregada se retuvo?",
        period=2024,
        selections=[select(first, "Territorio A"), select(second, "Territorio B")],
    )
    return service, fetcher, now, request


def test_exact_results_survive_new_cache_head_and_restart_without_fetch(tmp_path):
    service, fetcher, now, request = pair(tmp_path)
    snapshots = [service.retained_snapshot(selector) for selector in request.selections]
    brief = DepartmentBriefPreview.build(request, snapshots, "tenant-a", "actor-a")
    assert brief.rows[0].left == "30.0" and brief.rows[0].difference == "0.0"
    assert brief.rows[0].unit == "toneladas"
    assert "DANE" in brief.limitations[0] and "territory_context" not in snapshots[0].result_json
    now[0] += TTL + 1
    fresh = asyncio.run(service.read("crop-supply", "05", 2024))
    assert fresh["run_id"] != request.selections[0].run_id
    calls = fetcher.calls
    restarted = DecisionReads(service.root, fetcher=fetcher, now=lambda: now[0])
    assert restarted.retained_snapshot(request.selections[0]) == snapshots[0]
    assert fetcher.calls == calls
    target = (
        service.root
        / "objects"
        / "decisions"
        / f"results/{request.selections[0].retained_result_sha256}.json"
    )
    target.unlink()
    with pytest.raises(NotFound, match="unavailable"):
        restarted.retained_snapshot(request.selections[0])
    assert fetcher.calls == calls
    assert DepartmentBriefPreview.model_validate_json(brief.model_dump_json()) == brief


@pytest.mark.parametrize("change", ["query", "rows", "source_body"])
def test_retained_capture_rejects_changed_source_or_result(tmp_path, change):
    service, fetcher, _now, request = pair(tmp_path)
    selector = request.selections[0]
    root = service.root / "objects" / "decisions"
    result = json.loads((root / f"results/{selector.retained_result_sha256}.json").read_bytes())
    if change == "source_body":
        (root / result["evidence"][0]["body_ref"]["key"]).write_bytes(b"[]")
    else:
        if change == "query":
            result["evidence"][0]["query"][0][1] = "unreviewed projection"
        else:
            result["rows"][0]["production_tonnes"] = 9999.0
        digest = canonical_json_hash(result)
        source = tmp_path / "changed.json"
        source.write_text(canonical_json_dumps(result))
        service.store.put_file(
            source,
            ObjectKey(f"results/{digest}.json"),
            ObjectMetadata(content_type="application/json"),
        )
        selector = selector.model_copy(update={"retained_result_sha256": digest})
    with pytest.raises(IntegrityFailure):
        service.retained_snapshot(selector)
    assert fetcher.calls == 4


def test_actual_department_api_saves_owned_snapshot_and_replays_after_pruning(api_bundle, tmp_path):
    service, fetcher, _now, request = pair(tmp_path)
    client = TestClient(
        create_app(
            api_bundle.settings.model_copy(update={"max_request_bytes": 60_000}),
            replace(api_bundle.services, decision_reads=service),
        )
    )
    actor = client.get("/v1/me", headers=api_bundle.auth).json()["principal_id"]
    preview = client.post(
        "/v1/territory-briefs/preview",
        json=request.model_dump(mode="json"),
        headers=api_bundle.auth,
    )
    assert preview.status_code == 200, preview.text
    from cpdi_contracts.workflows import WorkContent, WorkScope

    body = {
        "kind": "market",
        "title": request.title,
        "department_brief": request.model_dump(mode="json"),
        "preview_sha256": preview.json()["sha256"],
        "content": WorkContent(
            owner=actor,
            scope=WorkScope(
                question=request.question, geography="Antioquia y Atlántico", as_of="2024-12-31"
            ),
        ).model_dump(mode="json"),
    }
    headers = {**api_bundle.auth, "Idempotency-Key": str(uuid4())}
    accepted = client.post("/v1/territory-briefs", json=body, headers=headers)
    assert accepted.status_code == 201, accepted.text
    work = accepted.json()
    assert work["evidence"][0]["payload"] == preview.json()
    import shutil

    shutil.rmtree(service.root)
    assert client.post("/v1/territory-briefs", json=body, headers=headers).json() == work
    assert (
        client.get(f"/v1/workflows/{work['case_id']}?revision=1", headers=api_bundle.auth).json()
        == work
    )
    assert fetcher.calls == 4


def test_department_preview_rechecks_current_principal_after_object_io(
    api_bundle, tmp_path, monkeypatch
):
    service, fetcher, _now, request = pair(tmp_path)
    client = TestClient(
        create_app(
            api_bundle.settings.model_copy(update={"max_request_bytes": 60_000}),
            replace(api_bundle.services, decision_reads=service),
        )
    )
    actor = client.get("/v1/me", headers=api_bundle.auth).json()["principal_id"]
    original, revoked = service.retained_snapshot, False

    def revoke_after_io(selector):
        nonlocal revoked
        result = original(selector)
        if not revoked:
            revoked = True
            context = ctx("admin-a", "revoke-during-department-preview")
            with api_bundle.state.write(context) as session:
                session.principals.revoke_api_client(actor, context)
        return result

    monkeypatch.setattr(service, "retained_snapshot", revoke_after_io)
    response = client.post(
        "/v1/territory-briefs/preview",
        json=request.model_dump(mode="json"),
        headers=api_bundle.auth,
    )
    assert response.status_code == 401, response.text
    assert fetcher.calls == 4


def test_department_commands_reject_unknown_and_repeated_query_parameters(api_bundle, tmp_path):
    from cpdi_contracts.workflows import WorkContent, WorkScope

    service, _fetcher, _now, request = pair(tmp_path)
    client = TestClient(
        create_app(
            api_bundle.settings.model_copy(update={"max_request_bytes": 60_000}),
            replace(api_bundle.services, decision_reads=service),
        )
    )
    actor = client.get("/v1/me", headers=api_bundle.auth).json()["principal_id"]
    command = {
        "kind": "market",
        "title": request.title,
        "department_brief": request.model_dump(mode="json"),
        "preview_sha256": "a" * 64,
        "content": WorkContent(
            owner=actor,
            scope=WorkScope(question=request.question, geography="Colombia", as_of="2024-12-31"),
        ).model_dump(mode="json"),
    }
    for suffix in ("?revision=1", "?revision=1&revision=1"):
        for path, body in (
            ("/v1/territory-briefs/preview", request.model_dump(mode="json")),
            ("/v1/territory-briefs", command),
        ):
            response = client.post(
                path + suffix,
                json=body,
                headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())},
            )
            assert response.status_code == 400, response.text
            assert response.json()["error"]["code"] == "QUERY_PARAMETER_INVALID"


@pytest.mark.parametrize("right_mode", ["comparable", "missing", "ambiguous", "absent"])
def test_comparison_reproduces_source_values_and_never_fills_missing_groups(tmp_path, right_mode):
    class Source(Fetcher):
        async def __call__(self, request, context, work):
            fetched = await super().__call__(request, context, work)
            data = json.loads(fetched.local_spool_path.read_bytes())
            if self.calls > 2:
                data[0]["production_tonnes"] = "80"
                if right_mode == "missing":
                    data[0]["production_count"] = "1"
                if right_mode == "ambiguous":
                    data[0]["physical_state"] = None
                if right_mode == "absent":
                    data = []
            raw = json.dumps(data).encode()
            fetched.local_spool_path.write_bytes(raw)
            return replace(
                fetched,
                sha256=HashRef(hex_digest=hashlib.sha256(raw).hexdigest()),
                size_bytes=len(raw),
            )

    source = Source()
    service = DecisionReads(tmp_path / "source", fetcher=source)
    first = asyncio.run(service.read("crop-supply", "05", 2024))
    second = asyncio.run(service.read("crop-supply", "08", 2024))
    request = DepartmentBriefRequest(
        title="Comparación aislada",
        question="¿Qué se observó?",
        period=2024,
        group_filter="synthetic",
        selections=[select(first, "A"), select(second, "B")],
    )
    snapshots = [service.retained_snapshot(s) for s in request.selections]
    brief = DepartmentBriefPreview.build(request, snapshots, "tenant", "actor")
    if right_mode == "comparable":
        assert brief.rows[0].difference == "50.0"
    else:
        assert all(
            row.difference is None and row.status == "missing_or_ambiguous_group"
            for row in brief.rows
        )
    filtered = request.model_copy(update={"group_filter": "No such source group"})
    assert DepartmentBriefPreview.build(filtered, snapshots, "tenant", "actor").rows == []
    assert source.calls == 4


def test_department_final_write_gate_and_exact_historical_source_impact(
    api_bundle, tmp_path, monkeypatch
):
    service, _fetcher, _now, request = pair(tmp_path)
    client = TestClient(
        create_app(
            api_bundle.settings.model_copy(update={"max_request_bytes": 60_000}),
            replace(api_bundle.services, decision_reads=service),
        )
    )
    actor = client.get("/v1/me", headers=api_bundle.auth).json()["principal_id"]
    preview = client.post(
        "/v1/territory-briefs/preview",
        json=request.model_dump(mode="json"),
        headers=api_bundle.auth,
    ).json()
    from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkScope

    body = {
        "kind": "market",
        "title": request.title,
        "department_brief": request.model_dump(mode="json"),
        "preview_sha256": preview["sha256"],
        "content": WorkContent(
            owner=actor,
            scope=WorkScope(
                question=request.question, geography="Dos departamentos", as_of="2024-12-31"
            ),
        ).model_dump(mode="json"),
    }
    saved = client.post(
        "/v1/territory-briefs",
        json=body,
        headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())},
    )
    assert saved.status_code == 201, saved.text
    case_id = saved.json()["case_id"]
    context = ctx(actor, "department-head-update")
    with api_bundle.state.write(context) as session:
        work = session.workflows.get(case_id, context)
        content = work.content.model_copy(deep=True)
        content.decision = WorkDecision(
            disposition="needs_information",
            rationale="Solo producción; falta validar la decisión comercial.",
        )
        session.workflows.update(
            case_id, UpdateWorkRequest(expected_revision=1, content=content), context
        )
    context = ctx(actor, "department-report")
    with api_bundle.state.write(context) as session:
        requested = session.workflows.request_report(
            case_id, IssueWorkReport(expected_revision=2), context
        )
    key, original_write, closed = str(uuid4()), api_bundle.state.write, False

    @contextmanager
    def withdraw_before_write(command):
        nonlocal closed
        if command.idempotency_key == key and not closed:
            closed = True
            admin = ctx("admin-a", "withdraw-final-department")
            with original_write(admin) as session:
                session.source_operations.decide(
                    "decision_reads",
                    CapabilityDecisionCommand(
                        action="withdraw",
                        reason="Isolated current withdrawal",
                        customer_message="Receta retirada",
                    ),
                    admin,
                    gates=[],
                    index_sha256="c" * 64,
                )
        with original_write(command) as session:
            yield session

    monkeypatch.setattr(api_bundle.state, "write", withdraw_before_write)
    denied = client.post(
        "/v1/territory-briefs", json=body, headers={**api_bundle.auth, "Idempotency-Key": key}
    )
    assert denied.status_code == 503 and denied.json()["error"]["code"] == "CAPABILITY_WITHDRAWN"
    assert len(client.get("/v1/workflows", headers=api_bundle.auth).json()["items"]) == 1
    impact = client.get(
        f"/v1/workflows/{case_id}/source-impact?revision=1", headers=api_bundle.auth
    )
    assert impact.status_code == 200, impact.text
    assert impact.json()["revision"] == 1 and impact.json()["work_sha256"] == saved.json()["sha256"]
    assert impact.json()["capabilities"][0]["capability_id"] == "decision_reads"
    assert impact.json()["capabilities"][0]["serving_state"] == "withdrawn"
    # The affected-work index validates this payload, not every generic market case.
    generic = ctx(actor, "generic-market")
    with original_write(generic) as session:
        session.workflows.create(
            CreateWorkRequest(
                kind="market",
                title="Unrelated market case",
                content=WorkContent(
                    owner=actor,
                    scope=WorkScope(
                        question="Unrelated question", geography="Colombia", as_of="2024-12-31"
                    ),
                ),
            ),
            [],
            generic,
        )
        affected = session.source_operations.affected_work(generic, "decision_reads", "case")
        assert [item.case_id for item in affected.items] == [case_id]
    import shutil

    shutil.rmtree(service.root)
    api_bundle.state.register_internal_service("report-callback")
    store = LocalFilesystemObjectStore(tmp_path / "report-objects")

    class Clock:
        def now_utc(self):
            return datetime(2026, 10, 2, 12, tzinfo=UTC)

    result = CaseReportService(
        api_bundle.state, CaseReportExecution(api_bundle.state, store, tmp_path / "render", Clock())
    ).run(str(requested.report_id), context)
    assert result.status == "ready_for_review", result.safe_error_code
    artifacts = {}
    for item in result.result.artifacts:
        with store.open_reader(item.object) as reader:
            artifacts[item.kind] = reader.read()
    assert b"department-brief/1" in artifacts["input_json"]
    html = artifacts["html"].decode()
    assert "toneladas" in html and "DANE" in html and preview["sha256"] in html
    pdf = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(artifacts["pdf"])).pages)
    assert "toneladas" in pdf and "30.0" in pdf
