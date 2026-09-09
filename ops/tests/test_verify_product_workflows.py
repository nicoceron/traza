import ast
import json
from types import SimpleNamespace

import pytest
from ops.kubernetes import verify_product_workflows as verifier

RELEASE = "sha-" + "a" * 40
IMAGE = "sha256:" + "b" * 64
RUNTIME = {"pod_name": "cpdi-api-new", "pod_uid": "new", "container_id": "new", "image_id": IMAGE}
# Isolated transport receipt only: no case is created, selected in a real system,
# or asserted to be genuine by these tests.
CASE_ID = "case_11111111-1111-1111-1111-111111111111"
SAVED = {
    "status": "partial",
    "acceptance_mode": "existing_case_read_only/1",
    "persistence_status": "pass",
    "case_id": CASE_ID,
    "version": 2,
    "tenant_id": "test-tenant",
    "tenant_verified": True,
    "recent_note_count": 1,
    "evidence_reference_count": 1,
    "evidence_status": "typed_persisted_references_not_independently_resolved",
    "reopened_without_writes": True,
}


def prior_receipt():
    return {
        "release_id": RELEASE,
        "private_case": {**SAVED, "runtime": {**RUNTIME, "pod_uid": "old", "container_id": "old"}},
    }


def test_rejects_external_origin_before_sending_requests(monkeypatch):
    monkeypatch.setattr(verifier, "read", lambda *a, **k: pytest.fail("unexpected request"))
    with pytest.raises(RuntimeError, match="UNAPPROVED_TEST_ORIGIN"):
        verifier.verify("https://example.com", "sha-" + "a" * 40)


@pytest.mark.parametrize("reopen_only", [False, True])
def test_missing_genuine_case_fails_before_runtime_or_private_requests(monkeypatch, reopen_only):
    monkeypatch.setattr(
        verifier, "api_runtime_identity", lambda *a: pytest.fail("unexpected runtime inspection")
    )
    monkeypatch.setattr(
        verifier.subprocess, "run", lambda *a, **k: pytest.fail("unexpected subprocess")
    )
    with pytest.raises(RuntimeError, match=r"^EXISTING_GENUINE_CASE_ID_REQUIRED$"):
        verifier.verify_private_case(RELEASE, reopen_only=reopen_only, image_sha256=IMAGE)


@pytest.mark.parametrize("case_id", ["", "synthetic-case", "case_invalid", False])
def test_invalid_genuine_case_id_has_no_discovery_or_creation_fallback(monkeypatch, case_id):
    monkeypatch.setattr(
        verifier, "api_runtime_identity", lambda *a: pytest.fail("unexpected runtime inspection")
    )
    monkeypatch.setattr(
        verifier.subprocess, "run", lambda *a, **k: pytest.fail("unexpected subprocess")
    )
    with pytest.raises(RuntimeError, match=r"^EXISTING_GENUINE_CASE_ID_REQUIRED$"):
        verifier.verify_private_case(
            RELEASE, reopen_only=False, image_sha256=IMAGE, existing_case_id=case_id
        )


def test_private_acceptance_keeps_credentials_inside_existing_pod(monkeypatch):
    monkeypatch.setattr(verifier, "api_runtime_identity", lambda *a: RUNTIME)

    def run(command, **kwargs):
        assert command[:5] == ["kubectl", "exec", "-i", "-n", "cpdi"]
        assert "pod/cpdi-api-new" in command
        assert "bootstrap-api-token" in kwargs["input"]
        assert "http://127.0.0.1:8000" in kwargs["input"]
        assert f"case_id = {CASE_ID!r}" in kwargs["input"]
        assert "urllib.request.ProxyHandler({}), NoRedirect()" in kwargs["input"]
        assert "PRIVATE_REDIRECT_REFUSED" in kwargs["input"]
        assert "if path not in {'/health/ready', '/v1/me', case_path}:" in kwargs["input"]
        assert "method='GET'" in kwargs["input"]
        assert "health['release_id'] != release" in kwargs["input"]
        assert kwargs["capture_output"] and not kwargs.get("shell")
        return SimpleNamespace(returncode=0, stdout=json.dumps(SAVED))

    monkeypatch.setattr(verifier.subprocess, "run", run)
    result = verifier.verify_private_case(
        RELEASE,
        reopen_only=True,
        image_sha256=IMAGE,
        existing_case_id=CASE_ID,
        previous_receipt=prior_receipt(),
    )
    assert result["restart_verified"] and result["runtime"] == RUNTIME
    assert result["status"] == "partial" and result["persistence_status"] == "pass"
    assert result["reopened_without_writes"] is True
    assert result["evidence_status"] == "typed_persisted_references_not_independently_resolved"


@pytest.mark.parametrize("reopen_only", [False, True])
def test_rendered_case_program_compiles_and_preserves_release_guard(monkeypatch, reopen_only):
    monkeypatch.setattr(verifier, "api_runtime_identity", lambda *a: RUNTIME)

    def run(command, **kwargs):
        del command
        program = kwargs["input"]
        compile(program, "<rendered-acceptance>", "exec")
        assert program.startswith(f"release = {RELEASE!r}\ncase_id = {CASE_ID!r}\n")
        assert "raise RuntimeError('PRIVATE_RUNTIME_RELEASE_MISMATCH')" in program
        tree = ast.parse(program)
        requests = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "Request"
        ]
        assert len(requests) == 1
        assert {
            kw.arg: ast.literal_eval(kw.value) for kw in requests[0].keywords if kw.arg == "method"
        } == {"method": "GET"}
        assert not any(kw.arg == "data" for kw in requests[0].keywords)
        assert "timeout=15" in program and "response.read(5_000_001)" in program
        assert "SYNTHETIC_ACCEPTANCE_CASE_REFUSED" in program
        assert "NOTE_TENANT_OR_CASE_MISMATCH" in program
        assert "CASE_EVIDENCE_REVISION_REQUIRED" in program
        assert "CASE_CHANGED_DURING_READ" in program
        assert "if reopen_only" not in program
        return SimpleNamespace(returncode=0, stdout=json.dumps(SAVED))

    monkeypatch.setattr(verifier.subprocess, "run", run)
    verifier.verify_private_case(
        RELEASE,
        reopen_only=reopen_only,
        image_sha256=IMAGE,
        existing_case_id=CASE_ID,
        previous_receipt=prior_receipt() if reopen_only else None,
    )


def test_private_failure_never_echoes_provider_output(monkeypatch):
    monkeypatch.setattr(verifier, "api_runtime_identity", lambda *a: RUNTIME)
    monkeypatch.setattr(
        verifier.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=1, stdout="private", stderr="sensitive"),
    )
    with pytest.raises(RuntimeError, match=r"^PRIVATE_CASE_ACCEPTANCE_FAILED$"):
        verifier.verify_private_case(
            RELEASE, reopen_only=False, image_sha256=IMAGE, existing_case_id=CASE_ID
        )
    with pytest.raises(RuntimeError, match="RELEASE_ID_INVALID"):
        verifier.verify_private_case(
            "sha-" + ";" * 40,
            reopen_only=False,
            image_sha256=IMAGE,
            existing_case_id=CASE_ID,
        )


@pytest.mark.parametrize(
    "defect,code",
    [
        ("missing", "PRE_RESTART_RECEIPT_REQUIRED"),
        ("same_pod", "API_RESTART_NOT_PROVEN"),
        ("old_release", "PRIOR_RELEASE_MISMATCH"),
        ("old_image", "PRIOR_IMAGE_MISMATCH"),
        ("same_container", "API_RESTART_NOT_PROVEN"),
        ("legacy_receipt", "PRIOR_CASE_NOT_VERIFIED"),
        ("missing_tenant", "PRIOR_CASE_NOT_VERIFIED"),
        ("missing_evidence", "PRIOR_CASE_NOT_VERIFIED"),
    ],
)
def test_reopen_requires_real_same_release_restart(monkeypatch, defect, code):
    monkeypatch.setattr(verifier, "api_runtime_identity", lambda *a: RUNTIME)
    monkeypatch.setattr(
        verifier.subprocess, "run", lambda *a, **k: pytest.fail("case request before validation")
    )
    prior = prior_receipt()
    if defect == "missing":
        prior = None
    elif defect == "same_pod":
        prior["private_case"]["runtime"] = RUNTIME
    elif defect == "old_release":
        prior["release_id"] = "sha-" + "c" * 40
    elif defect == "old_image":
        prior["private_case"]["runtime"]["image_id"] = "sha256:" + "c" * 64
    elif defect == "same_container":
        prior["private_case"]["runtime"]["container_id"] = RUNTIME["container_id"]
    elif defect == "legacy_receipt":
        prior["private_case"].pop("acceptance_mode")
    elif defect == "missing_tenant":
        prior["private_case"].pop("tenant_id")
    elif defect == "missing_evidence":
        prior["private_case"]["evidence_reference_count"] = 0
    with pytest.raises(RuntimeError, match=code):
        verifier.verify_private_case(
            RELEASE,
            reopen_only=True,
            image_sha256=IMAGE,
            existing_case_id=CASE_ID,
            previous_receipt=prior,
        )


@pytest.mark.parametrize(
    "field", ["case_id", "version", "tenant_id", "recent_note_count", "evidence_reference_count"]
)
def test_reopen_reconciles_exact_persisted_case(monkeypatch, field):
    monkeypatch.setattr(verifier, "api_runtime_identity", lambda *a: RUNTIME)
    saved = {**SAVED, field: "different"}
    monkeypatch.setattr(
        verifier.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout=json.dumps(saved)),
    )
    with pytest.raises(RuntimeError, match="PERSISTED_CASE_"):
        verifier.verify_private_case(
            RELEASE,
            reopen_only=True,
            image_sha256=IMAGE,
            existing_case_id=CASE_ID,
            previous_receipt=prior_receipt(),
        )


def test_runtime_requires_actual_content_hash(monkeypatch):
    pod = {
        "metadata": {"name": "api", "uid": "uid"},
        "status": {
            "containerStatuses": [
                {
                    "name": "api",
                    "ready": True,
                    "image": "ghcr.io/nicoceron/col-data-engine/api:" + RELEASE,
                    "imageID": "containerd://sha256:" + "c" * 64,
                    "containerID": "containerd://id",
                    "state": {"running": {"startedAt": "2026-09-07T00:00:00Z"}},
                }
            ]
        },
    }
    monkeypatch.setattr(
        verifier.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout=json.dumps({"items": [pod]})),
    )
    with pytest.raises(RuntimeError, match="RUNTIME_IMAGE_CONTENT_MISMATCH"):
        verifier.api_runtime_identity(RELEASE, IMAGE)
    pod["status"]["containerStatuses"][0]["imageID"] = "containerd://" + IMAGE
    assert verifier.api_runtime_identity(RELEASE, IMAGE)["pod_uid"] == "uid"
