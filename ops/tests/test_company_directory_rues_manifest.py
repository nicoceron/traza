"""Static operator contract only: no acquisition, cluster or memory acceptance."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "ops/kubernetes/company-directory-rues-job.yaml"


def manifest():
    documents = list(yaml.safe_load_all(MANIFEST.read_text()))
    assert len(documents) == 1
    return documents[0]


def test_rues_is_suspended_one_shot_outside_default_rollout():
    job = manifest()
    assert job["apiVersion"] == "batch/v1"
    assert job["kind"] == "Job"
    assert job["metadata"]["namespace"] == "cpdi"
    spec = job["spec"]
    assert spec["suspend"] is True
    assert spec["parallelism"] == spec["completions"] == 1
    assert spec["backoffLimit"] == 0
    assert spec["activeDeadlineSeconds"] == 3600
    assert spec["ttlSecondsAfterFinished"] == 86400
    assert "schedule" not in spec
    kustomization = yaml.safe_load((ROOT / "ops/kubernetes/kustomization.yaml").read_text())
    assert MANIFEST.name not in kustomization["resources"]


def test_rues_uses_exact_new_image_cli_and_approved_compute_budget():
    pod = manifest()["spec"]["template"]["spec"]
    assert pod["restartPolicy"] == "Never"
    assert pod["terminationGracePeriodSeconds"] == 15
    assert len(pod["containers"]) == 1
    container = pod["containers"][0]
    assert container["image"] == "ghcr.io/nicoceron/col-data-engine/api:ACCEPTED_API_TAG"
    assert container["imagePullPolicy"] == "Never"
    assert container["workingDir"] == "/app"
    assert container["command"] == ["python", "-m", "ops.runtime.company_directory"]
    assert container["args"] == ["refresh-rues", "--root", "/srv/cpdi/state/company-directory"]
    assert container["env"] == [
        {"name": "PYTHONDONTWRITEBYTECODE", "value": "1"},
        {"name": "PYTHONUNBUFFERED", "value": "1"},
        {"name": "SQLITE_TMPDIR", "value": "/srv/cpdi/state/company-directory"},
    ]
    assert container["resources"] == {
        "requests": {"cpu": "2", "memory": "2Gi", "ephemeral-storage": "16Mi"},
        "limits": {"cpu": "2", "memory": "2Gi", "ephemeral-storage": "64Mi"},
    }


def test_rues_has_only_narrow_pvc_access_and_no_privileges_or_secrets():
    pod = manifest()["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["enableServiceLinks"] is False
    assert pod["nodeSelector"] == {
        "kubernetes.io/hostname": "pegasus",
        "kubernetes.io/arch": "amd64",
        "cpdi.platform/storage": "large",
    }
    assert pod["securityContext"] == {
        "runAsNonRoot": True,
        "runAsUser": 10001,
        "runAsGroup": 10001,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    assert not any(
        key in pod
        for key in ("initContainers", "imagePullSecrets", "hostNetwork", "hostPID", "hostIPC")
    )
    assert pod["volumes"] == [
        {"name": "directory", "persistentVolumeClaim": {"claimName": "cpdi-data"}},
        {"name": "tmp", "emptyDir": {"medium": "Memory", "sizeLimit": "16Mi"}},
    ]
    container = pod["containers"][0]
    assert "envFrom" not in container
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    assert container["volumeMounts"] == [
        {
            "name": "directory",
            "mountPath": "/srv/cpdi/state/company-directory",
            "subPath": "state/company-directory",
        },
        {"name": "tmp", "mountPath": "/tmp"},  # noqa: S108 - bounded pod-private emptyDir
    ]


def test_rues_sqlite_spill_is_bound_to_cli_root_not_memory_tmp():
    pod = manifest()["spec"]["template"]["spec"]
    container = pod["containers"][0]
    env = {item["name"]: item["value"] for item in container["env"]}
    assert env["SQLITE_TMPDIR"] == container["args"][2]
    assert env["SQLITE_TMPDIR"] == container["volumeMounts"][0]["mountPath"]
    cron = yaml.safe_load((ROOT / "ops/kubernetes/company-directory-refresh.yaml").read_text())
    cron_env = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["env"]
    assert "SQLITE_TMPDIR" not in {item["name"] for item in cron_env}
