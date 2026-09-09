from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "ops" / "kubernetes" / "promote-company-counterparty.sh"
LIVE_EVIDENCE = (
    REPO_ROOT
    / "releases"
    / "native_stack_r1"
    / "company-counterparty-k3s-verification-2026-08-31.json"
)
RELEASE_ID = "sha-670c2919e754132a99f3cf587d8f880d5b967bb9"


@pytest.fixture
def promotion_tmp_path() -> Iterator[Path]:
    # Concurrent pytest runs share the configured artifacts/tmp basetemp and
    # can delete each other's executable mocks. Keep this protocol self-contained.
    with TemporaryDirectory(prefix="cpdi-promotion-test-") as directory:
        yield Path(directory)


def test_promotion_script_is_shell_valid_and_uses_closed_release_path() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    result = subprocess.run(["/bin/bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    embedded_python = re.findall(r"python -c '(.*?)'", source, flags=re.DOTALL)
    assert len(embedded_python) == 5
    for index, block in enumerate(embedded_python, 1):
        compile(block, f"<promotion-python-{index}>", "exec")

    required_fragments = (
        "set -euo pipefail",
        "CPDI_RELEASE_ID",
        "release/evidence",
        "load_configured_resources",
        "resources.object_store",
        "current_snapshot",
        "quality_statuses",
        "P15_APPROVED_VIEWS",
        "CPDI_API_ACTIVATION_FILE",
        "patch configmap/cpdi-runtime",
        "rollout restart deployment/cpdi-api",
        "rollout status deployment/cpdi-api",
        "/health/ready",
        "/health/startup",
        '"analytical_query"',
        '"entities"',
        '"company_360"',
        "manifest_sha256",
        "sha256",
        "supersociedades_profile_not_observed",
        "bounded_contract_query_returned_no_rows",
        "FINANCIAL_ABSENCE_NOT_EXPLAINED",
        "PROCUREMENT_ABSENCE_NOT_EXPLAINED",
        "QUERY_MATERIALIZATION_COUNT_MISMATCH",
        "materialization_revisions.issubset(observed_revisions)",
        'contract.write_mode == "merge"',
    )
    for fragment in required_fragments:
        assert fragment in source

    forbidden_operations = (
        "kubectl apply",
        "kubectl create",
        "kubectl delete",
        "kubectl logs",
        "port-forward",
        "Authorization",
        "Bearer ",
        "/run/secrets",
        "bootstrap-api-token",
        "entity_identifier_key",
    )
    for fragment in forbidden_operations:
        assert fragment not in source


def test_local_candidate_is_rejected_before_any_promotion_mutation(
    promotion_tmp_path: Path,
) -> None:
    tmp_path = promotion_tmp_path
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    log_path = tmp_path / "kubectl.log"
    fake_kubectl = fake_bin / "kubectl"
    fake_kubectl.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
printf '%s\\0' "$*" >> "${KUBECTL_LOG}"
if [[ "$*" == *"CPDI_RELEASE_ID"* ]]; then
  printf '%s' "${CPDI_TEST_RELEASE}"
elif [[ "$*" == *"CPDI_WORK_DIR"* ]]; then
  printf '%s' '/srv/cpdi/work'
elif [[ "$*" == *"CPDI_API_ACTIVATION_FILE"* ]]; then
  exit 0
elif [[ "$*" == *"get deployment/cpdi-api"* ]]; then
  printf '%s' "${CPDI_TEST_API_IMAGE}"
elif [[ "$*" == *"get deployment/dagster-code"* ]]; then
  printf '%s' "${CPDI_TEST_DAGSTER_IMAGE}"
elif [[ "$*" == *"get pods"*"cpdi-api"* ]]; then
  printf '%s' "${CPDI_TEST_API_IMAGE}"
elif [[ "$*" == *"get pods"*"dagster-code"* ]]; then
  printf '%s' "${CPDI_TEST_DAGSTER_IMAGE}"
elif [[ "$*" == *"wait"* ]]; then
  exit 0
else
  exit 97
fi
""",
        encoding="utf-8",
    )
    fake_kubectl.chmod(0o755)
    evidence_path = tmp_path / "candidate.json"
    evidence_path.write_text(
        json.dumps(
            {
                "schema_version": "2.0",
                "status": "pass",
                "scope": "bounded_live_source_to_atomic_gold_and_approved_queries",
                "worktree_under_test": True,
            }
        ),
        encoding="utf-8",
    )

    environment = os.environ.copy()
    environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
    environment["KUBECTL_LOG"] = str(log_path)
    environment["CPDI_TEST_RELEASE"] = RELEASE_ID
    environment["CPDI_TEST_API_IMAGE"] = f"ghcr.io/nicoceron/col-data-engine/api:{RELEASE_ID}"
    environment["CPDI_TEST_DAGSTER_IMAGE"] = (
        f"ghcr.io/nicoceron/col-data-engine/dagster:{RELEASE_ID}"
    )
    result = subprocess.run(
        [
            "/bin/bash",
            str(SCRIPT),
            "--evidence",
            str(evidence_path),
            "--release-id",
            RELEASE_ID,
            "--timeout-seconds",
            "30",
        ],
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode != 0
    assert (
        result.stderr.strip()
        == "CPDI_PROMOTION_EVIDENCE_INVALID:EVIDENCE_WORKTREE_NOT_REPRODUCIBLE"
    )
    kubectl_calls = log_path.read_text(encoding="utf-8").split("\0")[:-1]
    assert not any("patch configmap" in call for call in kubectl_calls)
    assert not any("rollout restart" in call for call in kubectl_calls)
    assert not any("release/evidence" in call for call in kubectl_calls)


@pytest.mark.parametrize(
    "runtime_config_available", [True, False], ids=["success", "config-unavailable"]
)
def test_mocked_success_requires_hash_checks_patch_restart_and_readiness(
    promotion_tmp_path: Path,
    runtime_config_available: bool,
) -> None:
    tmp_path = promotion_tmp_path
    evidence = json.loads(LIVE_EVIDENCE.read_text(encoding="utf-8"))
    evidence_path = tmp_path / "reconciled-receipt.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")

    manifest_path = f"/srv/cpdi/work/release-evidence/{RELEASE_ID}/activation-manifest.json"
    manifest_hash = "a" * 64
    artifact_hash = "b" * 64
    evidence_id = "p21-analytical_query-" + "c" * 32
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    log_path = tmp_path / "kubectl.log"
    state_path = tmp_path / "patched"
    fake_kubectl = fake_bin / "kubectl"
    fake_kubectl.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
printf '%s\\0' "$*" >> "${KUBECTL_LOG}"
if [[ "$*" == *"patch configmap/cpdi-runtime"* ]]; then
  : > "${KUBECTL_STATE}"
elif [[ "$*" == *"get configmap/cpdi-runtime"* && "$*" == *"CPDI_RELEASE_ID"* ]]; then
  if [[ "${CPDI_TEST_CONFIG_AVAILABLE}" != "1" ]]; then
    exit 98
  fi
  printf '%s' "${CPDI_TEST_RELEASE}"
elif [[ "$*" == *"get configmap/cpdi-runtime"* && "$*" == *"CPDI_WORK_DIR"* ]]; then
  printf '%s' '/srv/cpdi/work'
elif [[ "$*" == *"get configmap/cpdi-runtime"* && "$*" == *"CPDI_API_ACTIVATION_FILE"* ]]; then
  if [[ -f "${KUBECTL_STATE}" ]]; then
    printf '%s' "${CPDI_TEST_MANIFEST_PATH}"
  fi
elif [[ "$*" == *"get deployment/cpdi-api"* ]]; then
  printf '%s' "${CPDI_TEST_API_IMAGE}"
elif [[ "$*" == *"get deployment/dagster-code"* ]]; then
  printf '%s' "${CPDI_TEST_DAGSTER_IMAGE}"
elif [[ "$*" == *"get pods"*"cpdi-api"* ]]; then
  printf '%s' "${CPDI_TEST_API_IMAGE}"
elif [[ "$*" == *"get pods"*"dagster-code"* ]]; then
  printf '%s' "${CPDI_TEST_DAGSTER_IMAGE}"
elif [[ "$*" == *"/health/live"* \\
    || "$*" == *"/health/ready"* \\
    || "$*" == *"/health/startup"* ]]; then
  exit 0
elif [[ "$*" == *"release/evidence"* ]]; then
  printf -v result '%s%s%s%s%s%s%s%s%s%s%s' \\
    '{"artifacts":[{"domain":"analytical_query","evidence_id":"' \\
    "${CPDI_TEST_EVIDENCE_ID}" \\
    '","sha256":"' \\
    "${CPDI_TEST_ARTIFACT_HASH}" \\
    '"}],"manifest_path":"' \\
    "${CPDI_TEST_MANIFEST_PATH}" \\
    '","manifest_sha256":"' \\
    "${CPDI_TEST_MANIFEST_HASH}" \\
    '","release_id":"' \\
    "${CPDI_TEST_RELEASE}" \\
    '","status":"promoted"}'
  printf '%s\\n' "CPDI_PROMOTION_RESULT:${result}"
elif [[ "$*" == *"MANIFEST_FILE_INVALID"* ]]; then
  printf '%s' "${CPDI_TEST_MANIFEST_HASH}"
elif [[ "$*" == *"rollout restart"* || "$*" == *"rollout status"* || "$*" == *"wait"* ]]; then
  exit 0
else
  exit 99
fi
""",
        encoding="utf-8",
    )
    fake_kubectl.chmod(0o755)

    environment = os.environ.copy()
    environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
    environment["KUBECTL_LOG"] = str(log_path)
    environment["KUBECTL_STATE"] = str(state_path)
    environment["CPDI_TEST_CONFIG_AVAILABLE"] = "1" if runtime_config_available else "0"
    environment["CPDI_TEST_RELEASE"] = RELEASE_ID
    environment["CPDI_TEST_MANIFEST_PATH"] = manifest_path
    environment["CPDI_TEST_MANIFEST_HASH"] = manifest_hash
    environment["CPDI_TEST_ARTIFACT_HASH"] = artifact_hash
    environment["CPDI_TEST_EVIDENCE_ID"] = evidence_id
    environment["CPDI_TEST_API_IMAGE"] = f"ghcr.io/nicoceron/col-data-engine/api:{RELEASE_ID}"
    environment["CPDI_TEST_DAGSTER_IMAGE"] = (
        f"ghcr.io/nicoceron/col-data-engine/dagster:{RELEASE_ID}"
    )
    result = subprocess.run(
        [
            "/bin/bash",
            str(SCRIPT),
            "--evidence",
            str(evidence_path),
            "--release-id",
            RELEASE_ID,
            "--timeout-seconds",
            "30",
        ],
        capture_output=True,
        text=True,
        env=environment,
    )

    kubectl_log = log_path.read_text(encoding="utf-8") if log_path.exists() else "<no mock calls>"
    # Each exec includes multiline Python; NUL separates whole command calls.
    kubectl_calls = kubectl_log.split("\0")[:-1]
    release_query = "-n cpdi get configmap/cpdi-runtime -o jsonpath={.data.CPDI_RELEASE_ID}"
    assert kubectl_calls and kubectl_calls[0] == release_query, (result.stderr, kubectl_log)
    if not runtime_config_available:
        assert result.returncode != 0
        assert result.stderr.strip() == "CPDI_PROMOTION_RUNTIME_CONFIG_UNAVAILABLE"
        assert kubectl_calls == [release_query]
        assert not state_path.exists()
        assert "CPDI_COMPANY_COUNTERPARTY_PROMOTION_PASS" not in result.stdout
        return

    assert result.returncode == 0, (result.stderr, kubectl_log)
    assert "CPDI_COMPANY_COUNTERPARTY_PROMOTION_PASS" in result.stdout
    assert f"manifest_sha256={manifest_hash}" in result.stdout
    assert kubectl_calls[1] == (
        "-n cpdi get configmap/cpdi-runtime -o jsonpath={.data.CPDI_WORK_DIR}"
    )
    stage_index = next(
        index for index, call in enumerate(kubectl_calls) if "release/evidence" in call
    )
    patch_index = next(
        index for index, call in enumerate(kubectl_calls) if "patch configmap" in call
    )
    restart_index = next(
        index for index, call in enumerate(kubectl_calls) if "rollout restart" in call
    )
    assert stage_index < patch_index < restart_index
    activation_query = (
        "-n cpdi get configmap/cpdi-runtime -o jsonpath={.data.CPDI_API_ACTIVATION_FILE}"
    )
    assert activation_query in kubectl_calls[:stage_index]
    assert activation_query in kubectl_calls[patch_index + 1 : restart_index]
    assert release_query in kubectl_calls[patch_index + 1 : restart_index]
    # Both pods independently validate the staged manifest before config mutation.
    hash_checks = [
        index
        for index, call in enumerate(kubectl_calls)
        if index > stage_index and "MANIFEST_FILE_INVALID" in call
    ]
    assert len(hash_checks) == 2
    assert all(stage_index < index < patch_index for index in hash_checks)
    assert kubectl_calls[hash_checks[0]].startswith(
        "-n cpdi exec deployment/dagster-code -c dagster-code -- python -c "
    )
    assert kubectl_calls[hash_checks[1]].startswith(
        "-n cpdi exec deployment/cpdi-api -c api -- python -c "
    )
    assert all(kubectl_calls[index].endswith(manifest_path) for index in hash_checks)
    assert any("/health/ready" in call for call in kubectl_calls[restart_index + 1 :])
    assert any("/health/startup" in call for call in kubectl_calls[restart_index + 1 :])
    assert any("rollout status" in call for call in kubectl_calls)
    assert any("/health/ready" in call for call in kubectl_calls)
