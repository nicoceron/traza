"""Static resource and security contract of the one-table refresh Job.

This is not live refresh or deployment acceptance.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
JOB = ROOT / "ops/kubernetes/retained-tables-refresh.yaml"
GEO = ROOT / "ops/kubernetes/geo-city-refresh.yaml"
LOCK = "/srv/cpdi/work/locks/heavy-jobs.lock"


def document(path: Path) -> dict:
    documents = list(yaml.safe_load_all(path.read_text()))
    assert len(documents) == 1
    return documents[0]


def job_pod() -> dict:
    return document(JOB)["spec"]["template"]["spec"]


def test_job_refreshes_one_table_in_the_accepted_api_image_outside_rollout():
    job = document(JOB)
    assert (job["apiVersion"], job["kind"]) == ("batch/v1", "Job")
    assert job["metadata"]["namespace"] == "cpdi"
    assert job["spec"]["backoffLimit"] == 0
    assert job["spec"]["activeDeadlineSeconds"] == 4 * 3600
    container = job_pod()["containers"][0]
    assert container["image"] == "ghcr.io/nicoceron/col-data-engine/api:ACCEPTED_API_TAG"
    assert container["imagePullPolicy"] == "Never"
    assert container["command"] == ["python", "-m", "ops.runtime.retained_tables"]
    args = container["args"]
    assert args[:5] == ["refresh", "--root", "/srv/cpdi/work/tables", "--table", "TABLE_ID"]
    assert int(args[args.index("--deadline-seconds") + 1]) < job["spec"]["activeDeadlineSeconds"]
    assert args[args.index("--memory-mb") + 1] == "1536"
    kustomization = yaml.safe_load((ROOT / "ops/kubernetes/kustomization.yaml").read_text())
    assert JOB.name not in kustomization["resources"]


def test_limits_lock_and_volumes_are_bounded_and_shared_with_the_geo_refresh():
    pod = job_pod()
    container = pod["containers"][0]
    assert container["resources"]["limits"] == {
        "cpu": "2",
        "memory": "3Gi",
        "ephemeral-storage": "64Mi",
    }
    env = {item["name"]: item["value"] for item in container["env"]}
    assert env["CPDI_HEAVY_JOB_LOCK"] == LOCK
    assert int(env["CPDI_HEAVY_JOB_LOCK_WAIT_SECONDS"]) <= 3600
    assert env["CPDI_SOCRATA_APP_TOKEN_FILE"] == "/run/secrets/socrata/app_token"
    mounts = {item["mountPath"]: item for item in container["volumeMounts"]}
    assert mounts["/srv/cpdi/work/tables"]["subPath"] == "work/tables"
    assert mounts["/srv/cpdi/work/locks"]["subPath"] == "work/locks"
    assert mounts["/run/secrets/socrata"]["readOnly"] is True
    volumes = {item["name"]: item for item in pod["volumes"]}
    assert volumes["data"]["persistentVolumeClaim"] == {"claimName": "cpdi-data"}
    assert volumes["socrata"]["secret"]["optional"] is True
    assert volumes["tmp"]["emptyDir"] == {"medium": "Memory", "sizeLimit": "32Mi"}
    geo = document(GEO)["spec"]["template"]["spec"]["containers"][0]
    assert {"name": "CPDI_HEAVY_JOB_LOCK", "value": LOCK} in geo["env"]
    assert {"name": "geo", "mountPath": "/srv/cpdi/work/locks", "subPath": "work/locks"} in geo[
        "volumeMounts"
    ]


def test_pod_is_secretless_by_default_nonroot_and_pinned_to_the_data_node():
    pod = job_pod()
    assert pod["automountServiceAccountToken"] is False
    assert pod["enableServiceLinks"] is False
    assert pod["restartPolicy"] == "Never"
    assert pod["nodeSelector"] == {
        "kubernetes.io/hostname": "pegasus",
        "kubernetes.io/arch": "amd64",
        "cpdi.platform/storage": "large",
    }
    context = pod["securityContext"]
    assert (context["runAsNonRoot"], context["runAsUser"], context["runAsGroup"]) == (
        True,
        10001,
        10001,
    )
    assert context["seccompProfile"] == {"type": "RuntimeDefault"}
    container = pod["containers"][0]
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    assert "envFrom" not in container
    assert not any(key in pod for key in ("hostNetwork", "hostPID", "hostIPC", "initContainers"))
