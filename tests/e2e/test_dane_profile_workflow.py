"""Real P14 captures through the private API, ordinary P05 receipts and P18 reports."""

import gzip
import io
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.api.tests.conftest import Clock, api_bundle as api_bundle
from ops.runtime.decision_reads import DecisionReads
from pypdf import PdfReader
from tests.e2e.asgi_client import ASGIClient as TestClient
from tests.e2e.dane_profile_stack import ARTIFACT, copied_artifact, everything, geometry, index
from tests.e2e.test_decision_read_runtime import Fetcher
from tests.e2e.test_retained_city_briefs import ctx

from cpdi_api import create_app
from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import CreateApiClientRequest, canonical_json_hash
from cpdi_contracts.profile_briefs import (
    PROFILE_SOURCE_IDENTITY,
    PROJECTIONS,
    CreateProfileBriefWorkRequest,
    ProfileBrief,
    profile_scope_label,
)
from cpdi_contracts.report_views import CreateReportDerivative, SelectReportFields
from cpdi_contracts.source_operations import CapabilityDecisionCommand
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    IssueWorkReport,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkScope,
)
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_reports import CaseReportExecution, CaseReportService, RetainedReportService


def group(projection_id, periods, fields=None, dimensions=()):
    return {
        "projection_id": projection_id,
        "fields": list(fields or PROJECTIONS[projection_id].fields),
        "periods": periods,
        "dimensions": list(dimensions),
    }


DEPARTMENTS = (
    ["geo-divipola-11", "geo-divipola-05"],
    [
        group("profile-dane-department-gdp-v2", ["2024", "2025"]),
        group(
            "profile-dane-department-gdp-activity-v1",
            ["2025"],
            ["current_price_cop_billions", "department_gdp_share_percent"],
            ["C", "G+H+I"],
        ),
        group("profile-dane-department-poverty-v1", ["2025"]),
        group("profile-dane-department-capital-ipc-v1", ["2026-07"]),
        group("profile-dane-national-ipc-snapshot-v1", ["2026-07"]),
        group(
            "profile-dane-national-sipsa-pulse-v2",
            ["2025-12"],
            dimensions=["Papa criolla limpia", "Tomate Riogrande"],
        ),
    ],
)
MUNICIPALITIES = (
    ["geo-divipola-05001", "geo-divipola-11001"],
    [
        group("profile-dane-municipality-value-added-v1", ["2024"]),
        group("profile-dane-municipality-ipc-v1", ["2026-07"]),
        group("profile-dane-national-geih-comparator-v2", ["2026-07"]),
    ],
)


class Counted:
    """The real geometry owner, counting artifact captures for replay assertions."""

    def __init__(self, delegate):
        self.delegate, self.captures = delegate, 0

    def build_profile(self, *args):
        return self.delegate.build_profile(*args)

    def profile_catalog(self, *args):
        return self.delegate.profile_catalog(*args)

    def profile_snapshot(self, *args):
        self.captures += 1
        return self.delegate.profile_snapshot(*args)


def setup(bundle, tmp_path, scope=DEPARTMENTS, **services):
    ids, groups = scope
    artifact = copied_artifact(tmp_path / "data")
    service = Counted(geometry(tmp_path, artifact))
    client = TestClient(
        create_app(
            bundle.settings.model_copy(update={"max_request_bytes": 60_000}),
            replace(
                bundle.services,
                geometry=service,
                source_operations=index(service.delegate),
                **services,
            ),
        )
    )
    actor = client.get("/v1/me", headers=bundle.auth).json()["principal_id"]
    catalogs = []
    for item in ids:
        response = client.get(
            "/v1/profile-briefs/catalog", params={"geography_id": item}, headers=bundle.auth
        )
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store, private"
        catalogs.append(response.json())
    request = {
        "title": "Perfil económico retenido",
        "question": "¿Qué contexto económico publicado comparten estos territorios?",
        "selections": [
            {
                "label": "Territorio B" if position else "Territorio A",
                "geography_id": catalog["geography"]["geography_id"],
                "as_of": None,
                "catalog_sha256": catalog["sha256"],
            }
            for position, catalog in enumerate(catalogs)
        ],
        "groups": groups,
    }
    response = client.post("/v1/profile-briefs/preview", json=request, headers=bundle.auth)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store, private"
    brief = ProfileBrief.model_validate(response.json())
    # The complete command as P05 digests it, like the browser's exact body.
    command = CreateProfileBriefWorkRequest(
        title=request["title"],
        profile_brief=request,
        preview_sha256=brief.sha256,
        content=WorkContent(
            owner=actor,
            scope=WorkScope(
                question=request["question"],
                geography=profile_scope_label(brief),
                as_of="2026-10-02",
            ),
        ),
    ).model_dump(mode="json")
    return SimpleNamespace(
        client=client,
        service=service,
        artifact=artifact,
        actor=actor,
        brief=brief,
        command=command,
        catalogs=catalogs,
    )


def saved_items(bundle, client):
    return client.get("/v1/workflows", headers=bundle.auth).json()["items"]


@pytest.mark.parametrize("scope", [DEPARTMENTS, MUNICIPALITIES], ids=["departments", "cities"])
def test_saved_pack_replays_original_revision_after_the_artifact_is_removed(
    api_bundle, tmp_path, scope
):
    case = setup(api_bundle, tmp_path, scope)
    headers = api_bundle.auth | {"Idempotency-Key": str(uuid4())}
    accepted = case.client.post("/v1/profile-briefs", json=case.command, headers=headers)
    assert accepted.status_code == 201, accepted.text
    assert accepted.headers["cache-control"] == "no-store, private"
    work = accepted.json()
    evidence = work["evidence"][0]
    assert evidence["payload"] == case.brief.model_dump(mode="json")
    assert (evidence["kind"], evidence["source_identity"], evidence["complete"]) == (
        "market",
        PROFILE_SOURCE_IDENTITY,
        True,
    )
    assert evidence["evidence_id"] == f"profile-brief-{case.brief.sha256}"
    assert work["content"]["scope"]["geography"] == profile_scope_label(case.brief)
    impact = case.client.get(
        f"/v1/workflows/{work['case_id']}/source-impact?revision=1", headers=api_bundle.auth
    ).json()
    assert [(item["capability_id"], item["evidence_ids"]) for item in impact["capabilities"]] == [
        ("dane_profiles", [evidence["evidence_id"]])
    ]
    captures = case.service.captures
    case.artifact.unlink()
    digest = canonical_json_hash({"action": "create", "body": case.command})
    operation = f"/v1/workflow-operations/{headers['Idempotency-Key']}?request_sha256={digest}"
    assert case.client.get(operation, headers=api_bundle.auth).json() == work
    replay = case.client.post("/v1/profile-briefs", json=case.command, headers=headers)
    assert (replay.status_code, replay.json()) == (201, work)
    assert case.service.captures == captures == 4
    fresh = case.client.post(
        "/v1/profile-briefs",
        json=case.command,
        headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
    )
    assert fresh.status_code == 503
    assert fresh.json()["error"]["code"] == "PROFILE_BRIEF_SOURCE_UNAVAILABLE"
    assert len(saved_items(api_bundle, case.client)) == 1


def test_catalog_and_commands_are_private_closed_and_capability_gated(api_bundle, tmp_path):
    decisions = DecisionReads(tmp_path / "decisions", fetcher=Fetcher())
    case = setup(api_bundle, tmp_path, decision_reads=decisions)
    path = "/v1/profile-briefs/catalog"
    assert case.client.get(path, params={"geography_id": "geo-divipola-05"}).status_code in (
        401,
        403,
    )
    for query in (
        "geography_id=geo-divipola-05&municipality=05001",
        "geography_id=geo-divipola-05&geography_id=geo-divipola-11",
    ):
        response = case.client.get(f"{path}?{query}", headers=api_bundle.auth)
        assert response.json()["error"]["code"] == "QUERY_PARAMETER_INVALID"
    for invalid in ("geo-divipola-05001001", "geo-divipola-5", "05"):
        response = case.client.get(path, params={"geography_id": invalid}, headers=api_bundle.auth)
        assert response.status_code == 422
    preview = case.client.post(
        "/v1/profile-briefs/preview?as_of=2024-01-01",
        json=case.command["profile_brief"],
        headers=api_bundle.auth,
    )
    assert preview.json()["error"]["code"] == "QUERY_PARAMETER_INVALID"
    recipe = "/v1/decisions/crop-supply?department=05&year=2024"
    context = case.client.get(recipe, headers=api_bundle.auth).json()["territory_context"]
    assert context["status"] == "aligned_context"
    admin = ctx("admin-a", "quarantine-dane-profiles")
    with api_bundle.state.write(admin) as session:
        session.source_operations.decide(
            "dane_profiles",
            CapabilityDecisionCommand(
                action="quarantine",
                reason="Isolated retained-profile review",
                customer_message="Perfiles en revisión",
            ),
            admin,
            gates=[],
            index_sha256="d" * 64,
        )
    for response in (
        case.client.get(path, params={"geography_id": "geo-divipola-05"}, headers=api_bundle.auth),
        case.client.post(
            "/v1/profile-briefs/preview",
            json=case.command["profile_brief"],
            headers=api_bundle.auth,
        ),
        case.client.get("/v1/geographies/geo-divipola-05/profile", headers=api_bundle.auth),
    ):
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "CAPABILITY_QUARANTINED"
    # The recipe stays usable; only its separately loaded DANE context is closed.
    decision = case.client.get(recipe, headers=api_bundle.auth)
    assert decision.status_code == 200
    assert decision.json()["territory_context"] == {
        "status": "unavailable",
        "safe_code": "CAPABILITY_QUARANTINED",
    }


def test_changed_source_forged_preview_descriptor_and_bounds_refuse_whole(api_bundle, tmp_path):
    case = setup(api_bundle, tmp_path)

    def save(command):
        return case.client.post(
            "/v1/profile-briefs",
            json=command,
            headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
        )

    # A self-consistent forged envelope cannot replace the server's own recapture.
    forged = case.brief.model_dump(mode="json")
    forged["rows"][0]["values"][0]["left"] = "1"
    forged["sha256"] = canonical_json_hash({k: v for k, v in forged.items() if k != "sha256"})
    response = save({**case.command, "preview_sha256": forged["sha256"]})
    assert (response.status_code, response.json()["error"]["code"]) == (
        409,
        "PROFILE_BRIEF_PREVIEW_CHANGED",
    )
    with pytest.raises(ValueError):
        ProfileBrief.model_validate(forged)
    changed = case.brief.model_dump(mode="json")
    group_json = changed["snapshots"][0]["groups"][0]
    group_json["definition_json"] = group_json["definition_json"].replace("2025pr", "2025")
    changed["sha256"] = canonical_json_hash({k: v for k, v in changed.items() if k != "sha256"})
    with pytest.raises(ValueError):
        ProfileBrief.model_validate(changed)
    # Only the descriptor that is current at save time can be captured; none is substituted.
    stale = dict(case.command["profile_brief"])
    stale["selections"] = [{**item, "catalog_sha256": "0" * 64} for item in stale["selections"]]
    response = save({**case.command, "profile_brief": stale})
    assert (response.status_code, response.json()["error"]["code"]) == (
        409,
        "PROFILE_BRIEF_DESCRIPTOR_CHANGED",
    )
    mislabeled = {
        **case.command,
        "content": {
            **case.command["content"],
            "scope": {**case.command["content"]["scope"], "geography": "Colombia"},
        },
    }
    response = save(mislabeled)
    assert response.json()["error"]["code"] == "PROFILE_BRIEF_WORK_SCOPE_INVALID"
    complete = {
        **case.command["profile_brief"],
        "groups": everything(case.brief.snapshots[0].catalog),
    }
    response = case.client.post(
        "/v1/profile-briefs/preview", json=complete, headers=api_bundle.auth
    )
    assert (response.status_code, response.json()["error"]["code"]) == (
        413,
        "PROFILE_BRIEF_BOUND_EXCEEDED",
    )
    # Equal JSON recompressed into different bytes is not the reviewed artifact.
    case.artifact.write_bytes(
        gzip.compress(gzip.decompress(ARTIFACT.read_bytes()), compresslevel=1)
    )
    response = save(case.command)
    assert (response.status_code, response.json()["error"]["code"]) == (
        503,
        "PROFILE_BRIEF_SOURCE_UNAVAILABLE",
    )
    assert saved_items(api_bundle, case.client) == []


@pytest.mark.parametrize("mode", ["withdraw", "revoke"])
def test_current_authority_and_source_are_checked_inside_final_writer(
    api_bundle, tmp_path, monkeypatch, mode
):
    case = setup(api_bundle, tmp_path)
    key, original, changed = str(uuid4()), api_bundle.state.write, False

    @contextmanager
    def intervene(current):
        nonlocal changed
        if current.idempotency_key == key and not changed:
            changed = True
            admin = ctx("admin-a", "dane-profile-authority-fence")
            with original(admin) as session:
                if mode == "revoke":
                    session.principals.revoke_api_client(case.actor, admin)
                else:
                    session.source_operations.decide(
                        "dane_profiles",
                        CapabilityDecisionCommand(
                            action="withdraw",
                            reason="Isolated final-write test",
                            customer_message="Perfiles no disponibles",
                        ),
                        admin,
                        gates=[],
                        index_sha256="e" * 64,
                    )
        with original(current) as session:
            yield session

    monkeypatch.setattr(api_bundle.state, "write", intervene)
    response = case.client.post(
        "/v1/profile-briefs", json=case.command, headers=api_bundle.auth | {"Idempotency-Key": key}
    )
    assert response.status_code in (401, 403, 503), response.text
    inspect = ctx("admin-a", "inspect-dane-profile-fence")
    with api_bundle.state.read(inspect) as session:
        assert session.workflows.list(inspect).items == []


def test_preview_rechecks_current_principal_after_artifact_capture(
    api_bundle, tmp_path, monkeypatch
):
    case = setup(api_bundle, tmp_path)
    original, revoked = case.service.profile_snapshot, False

    def revoke_after_capture(*args):
        nonlocal revoked
        result = original(*args)
        if not revoked:
            revoked = True
            context = ctx("admin-a", "revoke-during-profile-preview")
            with api_bundle.state.write(context) as session:
                session.principals.revoke_api_client(case.actor, context)
        return result

    monkeypatch.setattr(case.service, "profile_snapshot", revoke_after_capture)
    response = case.client.post(
        "/v1/profile-briefs/preview", json=case.command["profile_brief"], headers=api_bundle.auth
    )
    assert response.status_code == 401, response.text


def test_cross_tenant_denial_generic_injection_and_exact_affected_work(api_bundle, tmp_path):
    case = setup(api_bundle, tmp_path)
    headers = api_bundle.auth | {"Idempotency-Key": str(uuid4())}
    work = case.client.post("/v1/profile-briefs", json=case.command, headers=headers).json()
    digest = canonical_json_hash({"action": "create", "body": case.command})
    operation = f"/v1/workflow-operations/{headers['Idempotency-Key']}?request_sha256={digest}"
    foreign_context = ctx("admin-b", "foreign-dane-profile").model_copy(
        update={"tenant_id": "tenant-b"}
    )
    with api_bundle.state.write(foreign_context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-b", display_name="Foreign profile fixture", roles=["analyst"]
            ),
            foreign_context,
        )
    foreign = {"Authorization": f"Bearer {issued.bearer_token.get_secret_value()}"}
    for path in (operation, f"/v1/workflows/{work['case_id']}?revision=1"):
        assert case.client.get(path, headers=foreign).status_code in (403, 404)
    generic = {
        key: value
        for key, value in case.command.items()
        if key not in ("profile_brief", "preview_sha256")
    }
    # Bounded attempts; the complete pack itself would already exceed the request bound.
    claimed = {"schema_version": "dane-profile-brief/1", "sha256": case.brief.sha256}
    for extra in (
        {"evidence": [{**work["evidence"][0], "payload": claimed}]},
        {"complete": True},
        {"source_identity": PROFILE_SOURCE_IDENTITY},
        {"payload": claimed},
    ):
        auth = api_bundle.auth | {"Idempotency-Key": str(uuid4())}
        assert case.client.post(
            "/v1/workflows", json=generic | extra, headers=auth
        ).status_code in (400, 422)
        assert case.client.post(
            f"/v1/workflows/{work['case_id']}",
            json={"expected_revision": 1, "content": work["content"]} | extra,
            headers=auth,
        ).status_code in (400, 422)
    unrelated = ctx(case.actor, "unrelated-market-case")
    with api_bundle.state.write(unrelated) as session:
        session.workflows.create(
            CreateWorkRequest(
                kind="market",
                title="Unrelated market case",
                content=WorkContent(
                    owner=case.actor,
                    scope=WorkScope(
                        question="Unrelated question", geography="Colombia", as_of="2026-10-02"
                    ),
                ),
            ),
            [],
            unrelated,
        )
    admin = ctx("admin-a", "quarantine-for-affected-work")
    with api_bundle.state.write(admin) as session:
        session.source_operations.decide(
            "dane_profiles",
            CapabilityDecisionCommand(
                action="quarantine",
                reason="Isolated affected-work review",
                customer_message="Perfiles en revisión",
            ),
            admin,
            gates=[],
            index_sha256="f" * 64,
        )
    # The affected-work index validates this exact pack, not every generic market case.
    with api_bundle.state.read(unrelated) as session:
        affected = session.source_operations.affected_work(unrelated, "dane_profiles", "case")
    assert [item.case_id for item in affected.items] == [work["case_id"]]
    impact = case.client.get(
        f"/v1/workflows/{work['case_id']}/source-impact?revision=1", headers=api_bundle.auth
    ).json()
    assert impact["capabilities"][0]["serving_state"] == "quarantined"
    assert (
        case.client.get(
            f"/v1/workflows/{work['case_id']}?revision=1", headers=api_bundle.auth
        ).json()
        == work
    )


def test_operator_restore_requires_fresh_positive_verification(api_bundle, tmp_path):
    case = setup(api_bundle, tmp_path)
    context = ctx("admin-a", "dane-steward")
    with api_bundle.state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Steward", roles=["data_steward"]
            ),
            context,
        )
    steward = {"Authorization": f"Bearer {issued.bearer_token.get_secret_value()}"}
    path = "/v1/source-operations/capabilities/dane_profiles"
    detail = case.client.get(path, headers=steward)
    assert detail.status_code == 200, detail.text
    runtime = detail.json()["runtime"]
    assert runtime["configured"] is True
    assert [gate["code"] for gate in runtime["gates"]][:2] == [
        "DANE_RETAINED_PROFILE_VERIFIED",
        "DANE_HISTORICAL_PROJECTION",
    ]
    assert len(runtime["sources"]) == 10 and len(runtime["contracts"]) == 13
    command = {
        "action": "quarantine",
        "reason": "Revisión aislada del perfil retenido.",
        "customer_message": "Perfiles económicos en revisión.",
    }
    quarantined = case.client.post(
        f"{path}/decisions", json=command, headers=steward | {"Idempotency-Key": str(uuid4())}
    )
    assert quarantined.status_code == 200, quarantined.text
    restore = {
        **command,
        "action": "restore",
        "expected_revision": 1,
        "customer_message": "Perfiles económicos disponibles de nuevo.",
    }
    original = case.artifact.read_bytes()
    case.artifact.write_bytes(gzip.compress(gzip.decompress(original), compresslevel=1))
    refused = case.client.post(
        f"{path}/decisions", json=restore, headers=steward | {"Idempotency-Key": str(uuid4())}
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
    case.artifact.write_bytes(original)
    restored = case.client.post(
        f"{path}/decisions", json=restore, headers=steward | {"Idempotency-Key": str(uuid4())}
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["gate_snapshot"][0]["code"] == "DANE_RETAINED_PROFILE_VERIFIED"
    catalog = case.client.get(
        "/v1/profile-briefs/catalog",
        params={"geography_id": "geo-divipola-05"},
        headers=api_bundle.auth,
    )
    assert catalog.status_code == 200


def test_restart_report_and_complete_derivative_without_source(api_bundle, tmp_path):
    case = setup(api_bundle, tmp_path)
    response = case.client.post(
        "/v1/profile-briefs",
        json=case.command,
        headers=api_bundle.auth | {"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 201, response.text
    work = response.json()
    case.artifact.unlink()
    clock = Clock()
    clock.value += timedelta(minutes=1)

    class Ids:
        def new_uuid(self):
            return str(uuid4())

    state = SQLiteApplicationState(
        tmp_path / "app.sqlite", clock=clock, id_factory=Ids(), pepper_file=tmp_path / "pepper"
    )
    state.initialize()
    read = TestClient(
        create_app(
            api_bundle.settings,
            replace(api_bundle.services, application_state=state, geometry=None),
        )
    )
    assert (
        read.get(f"/v1/workflows/{work['case_id']}?revision=1", headers=api_bundle.auth).json()
        == work
    )
    mutation = ctx(case.actor, "dane-profile-decision")
    with state.write(mutation) as session:
        retained = session.workflows.get(work["case_id"], mutation, 1)
        content = retained.content.model_copy(deep=True)
        content.decision = WorkDecision(
            disposition="needs_information",
            rationale="Contexto descriptivo; la demanda no está establecida.",
        )
        session.workflows.update(
            work["case_id"], UpdateWorkRequest(expected_revision=1, content=content), mutation
        )
    mutation = ctx(case.actor, "dane-profile-report")
    with state.write(mutation) as session:
        requested = session.workflows.request_report(
            work["case_id"], IssueWorkReport(expected_revision=2), mutation
        )
    state.register_internal_service("report-callback")
    store = LocalFilesystemObjectStore(tmp_path / "report-objects")

    class ReportClock:
        def now_utc(self):
            return datetime(2026, 10, 2, 12, tzinfo=UTC)

    executor = CaseReportService(
        state, CaseReportExecution(state, store, tmp_path / "render", ReportClock())
    )
    result = executor.run(str(requested.report_id), mutation)
    assert result.status == "ready_for_review", result.safe_error_code
    payloads = {}
    for artifact in result.result.artifacts:
        with store.open_reader(artifact.object) as stream:
            payloads[artifact.kind] = stream.read()
    html = payloads["html"].decode()
    pdf = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(payloads["pdf"])).pages)
    for output in (html, pdf):
        text = " ".join(output.split())
        assert "Perfil económico retenido" in text
        assert "A menos B=194126.737" in text
        assert "puntos porcentuales" in text
        assert "Contexto separado; sin diferencia territorial" in text
        assert "no los archivos originales del DANE" in text
        assert "None" not in text
    assert case.brief.sha256 in html and b"dane-profile-brief/1" in payloads["input_json"]
    views = RetainedReportService(state, store)
    selection = SelectReportFields(
        parent_version=result.version,
        parent_input_sha256=result.result.input_hash.hex_digest,
        field_ids=[f"evidence:{work['evidence'][0]['evidence_id']}"],
    )
    excerpt = views.preview(work["case_id"], str(result.report_id), selection, mutation)
    assert excerpt.fields[0].value["payload"] == case.brief.model_dump(mode="json")
    derivative_context = ctx(case.actor, "dane-profile-derivative")
    receipt = views.create(
        work["case_id"],
        str(result.report_id),
        CreateReportDerivative(**selection.model_dump(), preview_sha256=excerpt.sha256),
        derivative_context,
    )
    derived = executor.run(receipt.report_id, derivative_context)
    assert derived.status == "ready_for_review", derived.safe_error_code
    reopened = RetainedReportService(state, store).view(
        work["case_id"], receipt.report_id, derived.version, mutation
    )
    assert reopened.fields[0].value["payload"] == case.brief.model_dump(mode="json")
