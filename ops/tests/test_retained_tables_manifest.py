"""Static scheduling, resource and security contract of the retained-table refresh.

This is not live refresh or deployment acceptance.
"""

import copy
from pathlib import Path

import yaml

from cpdi_source_socrata import table_definitions

ROOT = Path(__file__).resolve().parents[2]
NIGHTLY = ROOT / "ops/kubernetes/retained-tables-nightly.yaml"
EVENING = ROOT / "ops/kubernetes/retained-tables-evening.yaml"
JOB = ROOT / "ops/kubernetes/retained-tables-refresh.yaml"
GEO = ROOT / "ops/kubernetes/geo-city-refresh.yaml"
LOCK = "/srv/cpdi/work/locks/heavy-jobs.lock"


def document(path: Path) -> dict:
    documents = list(yaml.safe_load_all(path.read_text()))
    assert len(documents) == 1
    return documents[0]


def cron_pod(path: Path = NIGHTLY) -> dict:
    return document(path)["spec"]["jobTemplate"]["spec"]["template"]["spec"]


def arguments(pod: dict) -> list[str]:
    return pod["containers"][0]["args"]


def tables(args: list[str]) -> list[str]:
    return [args[index + 1] for index, item in enumerate(args) if item == "--table"]


def deadline(args: list[str]) -> int:
    return int(args[args.index("--deadline-seconds") + 1])


def test_cronjobs_run_at_quiet_bogota_hours_forbid_and_suspended_outside_rollout():
    kustomization = yaml.safe_load((ROOT / "ops/kubernetes/kustomization.yaml").read_text())
    for path, schedule, hours in ((NIGHTLY, "30 4 * * *", 4), (EVENING, "0 21 * * *", 6)):
        cron = document(path)
        assert (cron["apiVersion"], cron["kind"]) == ("batch/v1", "CronJob")
        assert cron["metadata"]["namespace"] == "cpdi"
        spec = cron["spec"]
        assert spec["schedule"] == schedule
        assert spec["timeZone"] == "America/Bogota"
        assert spec["suspend"] is True
        assert spec["concurrencyPolicy"] == "Forbid"
        assert spec["startingDeadlineSeconds"] == 1800
        job = spec["jobTemplate"]["spec"]
        assert job["parallelism"] == job["completions"] == 1
        assert job["backoffLimit"] == 0
        assert job["activeDeadlineSeconds"] <= hours * 3600
        assert path.name not in kustomization["resources"]
    assert JOB.name not in kustomization["resources"]
    # The evening run, started late by up to 30 minutes and killed at its
    # deadline, still ends before the nightly run starts at 04:30.
    evening = document(EVENING)["spec"]
    latest_end = 21 * 3600 + 1800 + evening["jobTemplate"]["spec"]["activeDeadlineSeconds"]
    assert latest_end <= (24 + 4) * 3600 + 1800


def test_every_table_is_scheduled_exactly_once():
    scheduled = tables(arguments(cron_pod(NIGHTLY))) + tables(arguments(cron_pod(EVENING)))
    assert sorted(scheduled) == sorted(item.table_id for item in table_definitions())
    assert tables(arguments(cron_pod(NIGHTLY))) == [
        "secop.bids",
        "secop.suppliers",
        "secop.processes",
        "secop.contracts",
    ]
    assert tables(arguments(cron_pod(EVENING))) == ["secop.plans", "secop.contract_changes"]


def test_refresh_runs_in_the_accepted_api_image_within_each_job_deadline():
    for path in (NIGHTLY, EVENING):
        container = cron_pod(path)["containers"][0]
        assert container["image"] == "ghcr.io/nicoceron/col-data-engine/api:ACCEPTED_API_TAG"
        assert container["imagePullPolicy"] == "Never"
        assert container["command"] == ["python", "-m", "ops.runtime.retained_tables"]
        args = container["args"]
        assert args[:3] == ["refresh", "--root", "/srv/cpdi/work/tables"]
        assert "--all" not in args and "--full" not in args
        # The CLI stops starting requests before Kubernetes kills the pod.
        limit = document(path)["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"]
        assert deadline(args) <= limit - 600
        assert args[args.index("--memory-mb") + 1] == "1536"


def test_limits_lock_and_volumes_are_bounded_and_shared_with_the_geo_refresh():
    pod = cron_pod()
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
    pod = cron_pod()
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


def without_tables(pod: dict) -> tuple[dict, list[str]]:
    """The pod with its args removed, and the args without the table selection."""

    pod = copy.deepcopy(pod)
    args = pod["containers"][0].pop("args")
    kept = [
        item
        for index, item in enumerate(args)
        if item != "--table" and (index == 0 or args[index - 1] != "--table")
    ]
    kept[kept.index("--deadline-seconds") + 1] = "DEADLINE"
    return pod, kept


def test_both_cronjobs_and_the_one_table_job_run_the_same_pod():
    job = document(JOB)
    assert (job["kind"], job["metadata"]["name"]) == ("Job", "retained-tables-TABLE_JOB")
    single = job["spec"]["template"]["spec"]
    assert tables(arguments(single)) == ["TABLE_ID"]
    reference = without_tables(cron_pod(NIGHTLY))
    assert without_tables(cron_pod(EVENING)) == reference
    assert without_tables(single) == reference
    # A first full load of the largest table has the evening run's time.
    evening = document(EVENING)["spec"]["jobTemplate"]["spec"]
    assert job["spec"]["activeDeadlineSeconds"] == evening["activeDeadlineSeconds"]
    assert deadline(arguments(single)) == deadline(arguments(cron_pod(EVENING)))
