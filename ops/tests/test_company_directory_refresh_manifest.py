"""Static scheduling/security contract; not live refresh or deployment acceptance."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "ops/kubernetes/company-directory-refresh.yaml"


def manifest():
    documents = list(yaml.safe_load_all(MANIFEST.read_text()))
    assert len(documents) == 1
    return documents[0]


def test_directory_refresh_stays_suspended_daily_and_outside_default_rollout():
    cron = manifest()
    assert cron["apiVersion"] == "batch/v1"
    assert cron["kind"] == "CronJob"
    assert cron["metadata"]["namespace"] == "cpdi"
    spec = cron["spec"]
    assert spec["suspend"] is True
    assert spec["schedule"] == "17 3 * * *"
    assert spec["timeZone"] == "America/Bogota"
    assert spec["concurrencyPolicy"] == "Forbid"
    assert spec["startingDeadlineSeconds"] == 120
    assert spec["successfulJobsHistoryLimit"] == 1
    assert spec["failedJobsHistoryLimit"] == 2
    kustomization = yaml.safe_load((ROOT / "ops/kubernetes/kustomization.yaml").read_text())
    assert MANIFEST.name not in kustomization["resources"]


def test_directory_refresh_overrides_server_entrypoint_with_exact_bounded_cli():
    job = manifest()["spec"]["jobTemplate"]["spec"]
    assert job["parallelism"] == job["completions"] == 1
    assert job["backoffLimit"] == 0
    assert job["activeDeadlineSeconds"] == 600
    assert job["ttlSecondsAfterFinished"] == 86400
    pod = job["template"]["spec"]
    assert pod["restartPolicy"] == "Never"
    assert pod["terminationGracePeriodSeconds"] == 15
    assert len(pod["containers"]) == 1
    c = pod["containers"][0]
    assert c["image"] == "ghcr.io/nicoceron/col-data-engine/api:ACCEPTED_API_TAG"
    assert c["imagePullPolicy"] == "Never"
    assert c["workingDir"] == "/app"
    assert c["command"] == ["python", "-m", "ops.runtime.company_directory"]
    assert c["args"] == ["refresh", "--root", "/srv/cpdi/state/company-directory"]
    assert c["env"] == [
        {"name": "PYTHONDONTWRITEBYTECODE", "value": "1"},
        {"name": "PYTHONUNBUFFERED", "value": "1"},
    ]


def test_directory_refresh_is_secretless_nonroot_and_narrowly_pvc_bound():
    pod = manifest()["spec"]["jobTemplate"]["spec"]["template"]["spec"]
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
        k in pod
        for k in ("initContainers", "imagePullSecrets", "hostNetwork", "hostPID", "hostIPC")
    )
    assert pod["volumes"] == [
        {"name": "directory", "persistentVolumeClaim": {"claimName": "cpdi-data"}},
        {"name": "tmp", "emptyDir": {"medium": "Memory", "sizeLimit": "16Mi"}},
    ]
    c = pod["containers"][0]
    assert "envFrom" not in c
    assert c["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    assert c["volumeMounts"] == [
        {
            "name": "directory",
            "mountPath": "/srv/cpdi/state/company-directory",
            "subPath": "state/company-directory",
        },
        {"name": "tmp", "mountPath": "/tmp"},  # noqa: S108 - bounded pod-private emptyDir
    ]
    assert c["resources"] == {
        "requests": {"cpu": "50m", "memory": "64Mi", "ephemeral-storage": "16Mi"},
        "limits": {"cpu": "250m", "memory": "256Mi", "ephemeral-storage": "64Mi"},
    }
