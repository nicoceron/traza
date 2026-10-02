"""Actual P03 retention and source interpretation, without a live source call."""

import asyncio
import json
from dataclasses import replace
from uuid import uuid4

import pytest
from apps.api.tests.conftest import api_bundle as api_bundle
from ops.runtime.decision_reads import TTL, DecisionReads
from tests.e2e.asgi_client import ASGIClient as TestClient
from tests.e2e.test_decision_read_runtime import Fetcher

from cpdi_api import create_app
from cpdi_contracts import (
    IntegrityFailure,
    NotFound,
    ObjectKey,
    ObjectMetadata,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.territory_briefs import (
    DepartmentBriefPreview,
    DepartmentBriefRequest,
    DepartmentBriefSelection,
)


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
