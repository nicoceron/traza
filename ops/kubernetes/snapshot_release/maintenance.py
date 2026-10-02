"""Explicit, journaled Kubernetes maintenance fence; never a deployment side effect.

``close`` blocks ingress and launch paths; ``quiesce`` refuses until existing
Dagster runs and PVC Jobs have drained, then stops the five runtime Deployments.
Only ``reopen`` restores traffic, after independently retained pretraffic proof.
No command kills or cancels an active run, deletes a workload, or retries a failed
mutation. Receipts and JSON Patch tests bind every step to the observed objects.
"""

# ruff: noqa: S603, S607 -- fixed operator CLI and validated argv, never a shell.

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ops.kubernetes.snapshot_release import recovery
from ops.kubernetes.snapshot_release.common import (
    PREFIX,
    file_hash,
    read_json,
    snapshot_directory,
    source_metadata,
    write_exclusive,
)

NS = "cpdi"
DEPLOYMENTS = ("cpdi-api", "dagster-code", "dagster-daemon", "dagster-web", "cpdi-web")
CLOSED_SERVICES = ("api", "web", "dagster-web")
RUNTIME_SERVICES = (*CLOSED_SERVICES, "dagster-code")
PVC = "cpdi-data"
MARKER = "CPDI_MAINTENANCE_DRAIN_RESULT:"
DRAIN_SCRIPT = r"""
import json
from dagster import DagsterInstance, DagsterRunStatus, RunsFilter
terminal = {"SUCCESS", "FAILURE", "CANCELED"}
statuses = [status for status in DagsterRunStatus if status.value not in terminal]
assert statuses, "DAGSTER_STATUS_SET_EMPTY"
with DagsterInstance.get() as instance:
    active = instance.get_runs(filters=RunsFilter(statuses=statuses), limit=1)
print("CPDI_MAINTENANCE_DRAIN_RESULT:" + json.dumps({
    "nonterminal_runs": len(active), "checked_statuses": sorted(s.value for s in statuses)
}))
"""


def require(condition, code):
    if not condition:
        raise RuntimeError("MAINTENANCE_REFUSED:" + code)


def kubectl(*args, stdin=None, timeout=60):
    result = subprocess.run(
        ["kubectl", "-n", NS, *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    require(result.returncode == 0, "KUBECTL_FAILED:" + ":".join(args[:2]))
    return result.stdout


def kjson(*args):
    return json.loads(kubectl(*args, "-o", "json"))


def _now():
    return datetime.now(UTC).isoformat()


def _base(snapshot, plan_dir):
    snapshot = snapshot_directory(snapshot)
    require(bool(re.fullmatch(r"plan(-retry[1-9])?", plan_dir)), "PLAN_DIRECTORY")
    base = snapshot / plan_dir
    require(base.is_dir() and base.resolve() == base, "PLAN_DIRECTORY")
    source = source_metadata(snapshot)
    plan = read_json(base / "rollout-plan.json")
    require(
        plan["release"] == source["release_id"]
        and re.fullmatch(r"sha-[a-f0-9]{40}", plan["prior"])
        and plan["prior"] != plan["release"],
        "RELEASE_BINDING",
    )
    return base, plan


def _bound(base, plan, receipt):
    require(
        receipt["release"] == plan["release"]
        and receipt["prior"] == plan["prior"]
        and receipt["rollout_plan_sha256"] == file_hash(base / "rollout-plan.json"),
        "RECEIPT_BINDING",
    )


def _unopened(snapshot):
    require(
        not list(Path(snapshot).glob("plan*/public-writes-open.json")),
        "PUBLIC_WRITES_ALREADY_OPENED",
    )


def load_receipt(snapshot: Path, plan_dir="plan") -> dict:
    base, plan = _base(snapshot, plan_dir)
    _unopened(snapshot)
    receipt = read_json(base / "maintenance.json")
    _bound(base, plan, receipt)
    require(receipt["status"] == "quiesced", "NOT_QUIESCED")
    return receipt


def _objects(resource):
    values = kjson("get", resource)["items"]
    result = {item["metadata"]["name"]: item for item in values}
    require(len(result) == len(values), "DUPLICATE_RESOURCE:" + resource)
    for item in values:
        meta = item["metadata"]
        require(
            meta.get("namespace") == NS
            and meta.get("uid")
            and meta.get("resourceVersion")
            and not meta.get("deletionTimestamp"),
            "RESOURCE_IDENTITY:" + resource,
        )
    return result


def _mounts_data(spec):
    return any(
        v.get("persistentVolumeClaim", {}).get("claimName") == PVC for v in spec.get("volumes", [])
    )


def _terminal_job(job):
    return not job.get("status", {}).get("active", 0) and any(
        condition.get("type") in {"Complete", "Failed"} and condition.get("status") == "True"
        for condition in job.get("status", {}).get("conditions", [])
    )


def _terminal_job_pod(pod, jobs):
    if pod.get("status", {}).get("phase") not in {"Succeeded", "Failed"}:
        return False
    owners = [
        owner
        for owner in pod["metadata"].get("ownerReferences", [])
        if owner.get("kind") == "Job" and owner.get("controller") is True
    ]
    if len(owners) != 1:
        return False
    job = jobs.get(owners[0]["name"])
    if not job or job["metadata"]["uid"] != owners[0]["uid"] or not _terminal_job(job):
        return False
    status = pod["status"]
    for field, declared in (
        ("containerStatuses", "containers"),
        ("initContainerStatuses", "initContainers"),
        ("ephemeralContainerStatuses", "ephemeralContainers"),
    ):
        expected = {item["name"] for item in pod["spec"].get(declared, [])}
        observed = status.get(field, [])
        if {item["name"] for item in observed} != expected or any(
            "terminated" not in item.get("state", {}) for item in observed
        ):
            return False
    return True


def _writers(*, allow_runtime):
    jobs = _objects("jobs")
    for name, job in jobs.items():
        if _mounts_data(job["spec"]["template"]["spec"]):
            require(_terminal_job(job), "PVC_JOB_NOT_DRAINED:" + name)
    # Include terminating pods: disappearance/terminal container state, not a
    # deletion request, proves the processes can no longer write the volume.
    pods = kjson("get", "pods")["items"]
    for pod in pods:
        runtime = pod["metadata"].get("labels", {}).get("app.kubernetes.io/name")
        if allow_runtime and runtime in set(DEPLOYMENTS) - {"dagster-daemon"}:
            continue
        if _mounts_data(pod["spec"]) or runtime in DEPLOYMENTS:
            require(_terminal_job_pod(pod, jobs), "POD_STILL_PRESENT:" + pod["metadata"]["name"])
    return pods


def _controllers(deployments, cronjobs):
    for name, value in deployments.items():
        require(
            name in DEPLOYMENTS or not _mounts_data(value["spec"]["template"]["spec"]),
            "UNKNOWN_PVC_DEPLOYMENT:" + name,
        )
    for resource in ("statefulsets", "daemonsets", "replicationcontrollers"):
        for name, value in _objects(resource).items():
            require(
                not _mounts_data(value["spec"]["template"]["spec"]),
                "UNKNOWN_PVC_CONTROLLER:" + name,
            )
    runtime_uids = {
        value["metadata"]["uid"] for name, value in deployments.items() if name in DEPLOYMENTS
    }
    for name, value in _objects("replicasets").items():
        if _mounts_data(value["spec"]["template"]["spec"]):
            require(
                any(
                    owner.get("kind") == "Deployment"
                    and owner.get("controller") is True
                    and owner.get("uid") in runtime_uids
                    for owner in value["metadata"].get("ownerReferences", [])
                ),
                "UNOWNED_PVC_REPLICASET:" + name,
            )
    for name, value in _objects("horizontalpodautoscalers").items():
        require(
            value["spec"].get("scaleTargetRef", {}).get("name") not in DEPLOYMENTS,
            "RUNTIME_AUTOSCALER:" + name,
        )
    return {
        name: value
        for name, value in cronjobs.items()
        if _mounts_data(value["spec"]["jobTemplate"]["spec"]["template"]["spec"])
    }


def _services_safe(services, deployments):
    require(set(RUNTIME_SERVICES) <= set(services), "RUNTIME_SERVICE_MISSING")
    for name, value in services.items():
        spec = value["spec"]
        require(
            spec.get("type", "ClusterIP") == "ClusterIP"
            and not spec.get("externalIPs")
            and not spec.get("externalName"),
            "EXTERNAL_SERVICE:" + name,
        )
        selector = spec.get("selector", {})
        if selector and name not in RUNTIME_SERVICES:
            for runtime in DEPLOYMENTS:
                labels = deployments[runtime]["spec"]["template"]["metadata"]["labels"]
                require(
                    not all(labels.get(key) == val for key, val in selector.items()),
                    "UNFENCED_RUNTIME_SERVICE:" + name,
                )


def _closed_ingress(value, sink):
    spec = copy.deepcopy(value["spec"])
    backends = [
        path["backend"]
        for rule in spec.get("rules", [])
        for path in rule.get("http", {}).get("paths", [])
    ]
    if "defaultBackend" in spec:
        backends.append(spec["defaultBackend"])
    require(bool(backends), "INGRESS_NO_BACKENDS")
    for backend in backends:
        require(
            set(backend) == {"service"} and backend["service"]["name"] in RUNTIME_SERVICES,
            "UNKNOWN_INGRESS_BACKEND",
        )
        backend["service"] = {"name": sink, "port": {"name": "http"}}
    return spec


def _journal(stream, value):
    stream.write(json.dumps({"at": _now(), **value}, sort_keys=True) + "\n")
    stream.flush()
    os.fsync(stream.fileno())


def _patch(stream, kind, value, spec):
    meta = value["metadata"]
    patch = [
        {"op": "test", "path": "/metadata/uid", "value": meta["uid"]},
        {"op": "test", "path": "/metadata/resourceVersion", "value": meta["resourceVersion"]},
        {"op": "test", "path": "/spec", "value": value["spec"]},
        {"op": "replace", "path": "/spec", "value": spec},
    ]
    identity = kind + "/" + meta["name"]
    _journal(
        stream, {"phase": "intent", "object": identity, "resource_version": meta["resourceVersion"]}
    )
    try:
        result = kjson("patch", kind, meta["name"], "--type=json", "-p", json.dumps(patch))
        require(
            result["metadata"]["uid"] == meta["uid"] and result["spec"] == spec,
            "PATCH_RESULT_CHANGED:" + identity,
        )
    except BaseException:
        _journal(stream, {"phase": "reconcile_required_do_not_retry", "object": identity})
        raise
    _journal(
        stream,
        {
            "phase": "committed",
            "object": identity,
            "resource_version": result["metadata"]["resourceVersion"],
        },
    )
    return result


def _same_uid(current, original):
    require(current["metadata"]["uid"] == original["metadata"]["uid"], "OBJECT_RECREATED")


def _fences(receipt, *, include_api):
    deployments, services = _objects("deployments"), _objects("services")
    require(set(DEPLOYMENTS) <= set(deployments), "RUNTIME_DEPLOYMENT_MISSING")
    _services_safe(services, deployments)
    require(receipt["sink_service"] not in services, "MAINTENANCE_SINK_HAS_SERVICE")
    for name in DEPLOYMENTS:
        _same_uid(deployments[name], receipt["deployments"][name])
    ingresses = _objects("ingresses")
    require(set(ingresses) == set(receipt["ingresses"]), "INGRESS_INVENTORY_CHANGED")
    for name, current in ingresses.items():
        _same_uid(current, receipt["ingresses"][name])
        require(current["spec"] == receipt["closed_ingress_specs"][name], "INGRESS_REOPENED")
    selected = CLOSED_SERVICES if include_api else ("web", "dagster-web")
    for name in selected:
        _same_uid(services[name], receipt["services"][name])
        require(
            services[name]["spec"].get("selector") == receipt["closed_selector"],
            "SERVICE_REOPENED:" + name,
        )
    for value in kjson("get", "endpointslices")["items"]:
        if value["metadata"].get("labels", {}).get("kubernetes.io/service-name") in selected:
            endpoints = value.get("endpoints")
            require(endpoints is None or isinstance(endpoints, list), "ENDPOINTS_INVALID")
            require(
                not any(endpoint.get("addresses") for endpoint in endpoints or []),
                "SERVICE_ENDPOINTS_NOT_CLOSED",
            )
    cronjobs = _controllers(deployments, _objects("cronjobs"))
    require(set(cronjobs) == set(receipt["cronjobs"]), "CRONJOB_INVENTORY_CHANGED")
    for name, current in cronjobs.items():
        _same_uid(current, receipt["cronjobs"][name])
        expected = {**receipt["cronjobs"][name]["spec"], "suspend": True}
        require(current["spec"] == expected, "CRONJOB_NOT_FENCED:" + name)
    require(deployments["dagster-daemon"]["spec"]["replicas"] == 0, "DAEMON_NOT_STOPPED")
    for pod in kjson("get", "pods")["items"]:
        labels = pod["metadata"].get("labels", {})
        require(
            not all(labels.get(key) == val for key, val in receipt["closed_selector"].items()),
            "MAINTENANCE_SELECTOR_MATCHES_POD",
        )
        require(labels.get("app.kubernetes.io/name") != "dagster-daemon", "DAEMON_POD_PRESENT")
    return {
        **receipt,
        "live_deployments": deployments,
        "live_services": services,
        "live_ingresses": ingresses,
        "live_cronjobs": cronjobs,
    }


def assert_closed(snapshot, plan_dir="plan") -> dict:
    return _fences(load_receipt(snapshot, plan_dir), include_api=True)


def assert_quiesced(snapshot, plan_dir="plan") -> dict:
    value = assert_closed(snapshot, plan_dir)
    require(
        all(value["live_deployments"][name]["spec"]["replicas"] == 0 for name in DEPLOYMENTS),
        "RUNTIME_NOT_STOPPED",
    )
    _replicasets_stopped(value["live_deployments"])
    _writers(allow_runtime=False)
    return value


def _replicasets_stopped(deployments):
    runtime_uids = {deployments[name]["metadata"]["uid"] for name in DEPLOYMENTS}
    for name, value in _objects("replicasets").items():
        if any(
            owner.get("controller") is True
            and owner.get("kind") == "Deployment"
            and owner.get("uid") in runtime_uids
            for owner in value["metadata"].get("ownerReferences", [])
        ):
            require(value["spec"].get("replicas", 1) == 0, "REPLICASET_NOT_STOPPED:" + name)


def close(snapshot, plan_dir="plan"):
    base, plan = _base(snapshot, plan_dir)
    _unopened(snapshot)
    require(not (base / "maintenance-inventory.json").exists(), "CLOSE_ALREADY_STARTED")
    deployments, services = _objects("deployments"), _objects("services")
    require(set(DEPLOYMENTS) <= set(deployments), "RUNTIME_DEPLOYMENT_MISSING")
    _services_safe(services, deployments)
    for name in DEPLOYMENTS:
        require(
            deployments[name]["metadata"]["resourceVersion"]
            == plan["deployments_before"][name]["resource_version"],
            "STALE_PLAN:" + name,
        )
    require(
        services["api"]["metadata"]["resourceVersion"] == plan["service_resource_version"],
        "STALE_API_SERVICE",
    )
    require(
        deployments["cpdi-api"]["spec"]["template"]["spec"] == plan["api_pod_spec_before"],
        "API_POD_SPEC_CHANGED",
    )
    config = kjson("get", "configmap", "cpdi-runtime")
    require(
        config["metadata"]["resourceVersion"] == plan["configmap_resource_version"]
        and config["data"]["CPDI_RELEASE_ID"] == plan["prior"],
        "STALE_CONFIG",
    )
    ingresses = _objects("ingresses")
    require(bool(ingresses), "INGRESS_INVENTORY_EMPTY")
    cronjobs = _controllers(deployments, _objects("cronjobs"))
    sink = "cpdi-maintenance-" + plan["release"][4:16]
    require(sink not in services, "MAINTENANCE_SINK_HAS_SERVICE")
    receipt = {
        "version": "cpdi-maintenance/1",
        "release": plan["release"],
        "prior": plan["prior"],
        "rollout_plan_sha256": file_hash(base / "rollout-plan.json"),
        "inventoried_at": _now(),
        "deployments": {name: deployments[name] for name in DEPLOYMENTS},
        "services": services,
        "ingresses": ingresses,
        "cronjobs": cronjobs,
        "api_pod_spec_before": plan["api_pod_spec_before"],
        "sink_service": sink,
        "closed_selector": {"cpdi.platform/maintenance": plan["release"]},
        "closed_ingress_specs": {
            name: _closed_ingress(value, sink) for name, value in ingresses.items()
        },
    }
    write_exclusive(base / "maintenance-inventory.json", receipt)
    with (base / "maintenance-close.jsonl").open("x") as journal:
        for name, value in ingresses.items():
            _patch(journal, "ingress", value, receipt["closed_ingress_specs"][name])
        for name in ("web", "dagster-web"):
            _patch(
                journal,
                "service",
                services[name],
                {**services[name]["spec"], "selector": receipt["closed_selector"]},
            )
        for value in cronjobs.values():
            if value["spec"].get("suspend") is not True:
                _patch(journal, "cronjob", value, {**value["spec"], "suspend": True})
        daemon = deployments["dagster-daemon"]
        _patch(journal, "deployment", daemon, {**daemon["spec"], "replicas": 0})
    write_exclusive(
        base / "maintenance-closed.json",
        {
            "status": "draining_not_quiesced",
            "closed_at": _now(),
            "inventory_sha256": file_hash(base / "maintenance-inventory.json"),
            "release": plan["release"],
            "prior": plan["prior"],
            "rollout_plan_sha256": receipt["rollout_plan_sha256"],
        },
    )
    return {"status": "draining_not_quiesced", "release": plan["release"]}


def quiesce(snapshot, plan_dir="plan", wait_seconds=300):
    require(1 <= wait_seconds <= 600, "WAIT_BOUND")
    base, plan = _base(snapshot, plan_dir)
    _unopened(snapshot)
    require(not (base / "maintenance-quiesce.jsonl").exists(), "QUIESCE_ALREADY_STARTED")
    closed = read_json(base / "maintenance-closed.json")
    _bound(base, plan, closed)
    require(
        closed["inventory_sha256"] == file_hash(base / "maintenance-inventory.json"),
        "INVENTORY_CHANGED",
    )
    receipt = read_json(base / "maintenance-inventory.json")
    _bound(base, plan, receipt)
    live = _fences(receipt, include_api=False)
    pods = _writers(allow_runtime=True)
    for name in DEPLOYMENTS:
        expected = {
            **receipt["deployments"][name]["spec"],
            "replicas": 0
            if name == "dagster-daemon"
            else receipt["deployments"][name]["spec"]["replicas"],
        }
        require(live["live_deployments"][name]["spec"] == expected, "RUNTIME_CHANGED:" + name)
    web = [
        pod
        for pod in pods
        if pod["metadata"].get("labels", {}).get("app.kubernetes.io/name") == "dagster-web"
        and not pod["metadata"].get("deletionTimestamp")
    ]
    require(len(web) == 1, "DAGSTER_INSPECTION_UNAVAILABLE")
    statuses = web[0]["status"].get("containerStatuses", [])
    require(
        {item["name"] for item in statuses} == {"dagster-web"}
        and all(item.get("ready") for item in statuses),
        "DAGSTER_INSPECTION_UNAVAILABLE",
    )
    output = kubectl(
        "exec", web[0]["metadata"]["name"], "-c", "dagster-web", "--", "python", "-c", DRAIN_SCRIPT
    )
    lines = [line for line in output.splitlines() if line.startswith(MARKER)]
    require(len(lines) == 1, "DAGSTER_DRAIN_UNVERIFIED")
    drain = json.loads(lines[0][len(MARKER) :])
    require(
        drain["nonterminal_runs"] == 0
        and set(drain["checked_statuses"])
        == {"QUEUED", "NOT_STARTED", "MANAGED", "STARTING", "STARTED", "CANCELING"},
        "DAGSTER_RUNS_NOT_DRAINED",
    )
    receipt["drain"] = {**drain, "checked_at": _now(), "pod_uid": web[0]["metadata"]["uid"]}
    with (base / "maintenance-quiesce.jsonl").open("x") as journal:
        api = live["live_services"]["api"]
        _patch(journal, "service", api, {**api["spec"], "selector": receipt["closed_selector"]})
        for name in DEPLOYMENTS:
            if name != "dagster-daemon":
                value = live["live_deployments"][name]
                _patch(journal, "deployment", value, {**value["spec"], "replicas": 0})
        for name in DEPLOYMENTS:
            kubectl(
                "wait",
                "--for=delete",
                "pod",
                "-l",
                "app.kubernetes.io/name=" + name,
                f"--timeout={wait_seconds}s",
                timeout=wait_seconds + 10,
            )
        final = _fences(receipt, include_api=True)
        require(
            all(final["live_deployments"][name]["spec"]["replicas"] == 0 for name in DEPLOYMENTS),
            "RUNTIME_NOT_STOPPED",
        )
        _replicasets_stopped(final["live_deployments"])
        _writers(allow_runtime=False)
    receipt.update(
        status="quiesced",
        quiesced_at=_now(),
        quiesced_deployments={name: final["live_deployments"][name] for name in DEPLOYMENTS},
        quiesced_services={name: final["live_services"][name] for name in CLOSED_SERVICES},
    )
    write_exclusive(base / "maintenance.json", receipt)
    return receipt


def halt(snapshot, plan_dir="plan", wait_seconds=300):
    """Stop pretraffic runtimes for reviewed recovery; never halt an opened release."""
    require(1 <= wait_seconds <= 600, "WAIT_BOUND")
    base, _ = _base(snapshot, plan_dir)
    current = assert_closed(snapshot, plan_dir)
    _writers(allow_runtime=True)
    path = base / "maintenance-halt.jsonl"
    require(not path.exists(), "HALT_ALREADY_STARTED")
    with path.open("x") as journal:
        for name in DEPLOYMENTS:
            value = current["live_deployments"][name]
            if value["spec"]["replicas"]:
                _patch(journal, "deployment", value, {**value["spec"], "replicas": 0})
        for name in DEPLOYMENTS:
            kubectl(
                "wait",
                "--for=delete",
                "pod",
                "-l",
                "app.kubernetes.io/name=" + name,
                f"--timeout={wait_seconds}s",
                timeout=wait_seconds + 10,
            )
        result = assert_quiesced(snapshot, plan_dir)
        _journal(journal, {"phase": "halted", "restore_not_executed": True})
    return result


def helper_manifest(receipt, name, image, script, args):
    """Bounded, explicit helper; never starts a server, reads secrets, or defaults an image."""
    require(bool(re.fullmatch(r"cpdi-[a-z0-9-]{1,50}", name)), "HELPER_NAME")
    require(bool(re.fullmatch(re.escape(PREFIX) + r"api:sha-[a-f0-9]{40}", image)), "HELPER_IMAGE")
    require(
        isinstance(script, str)
        and 0 < len(script) <= 50000
        and isinstance(args, list)
        and all(isinstance(arg, str) for arg in args),
        "HELPER_COMMAND",
    )
    original = receipt["api_pod_spec_before"]
    container = copy.deepcopy(
        next(item for item in original["containers"] if item["name"] == "api")
    )
    for key in (
        "ports",
        "args",
        "startupProbe",
        "readinessProbe",
        "livenessProbe",
        "lifecycle",
        "env",
        "envFrom",
    ):
        container.pop(key, None)
    container.update(
        name="helper", image=image, imagePullPolicy="Never", command=["python", "-c", script, *args]
    )
    container["volumeMounts"] = [
        item for item in container.get("volumeMounts", []) if item["name"] in {"data", "tmp"}
    ]
    spec = {
        key: copy.deepcopy(original[key])
        for key in ("nodeSelector", "securityContext", "tolerations")
        if key in original
    }
    spec.update(
        containers=[container],
        restartPolicy="Never",
        automountServiceAccountToken=False,
        enableServiceLinks=False,
        terminationGracePeriodSeconds=15,
        volumes=[
            copy.deepcopy(item) for item in original["volumes"] if item["name"] in {"data", "tmp"}
        ],
    )
    require(
        _mounts_data(spec) and {item["name"] for item in spec["volumes"]} == {"data", "tmp"},
        "HELPER_VOLUME_SCOPE",
    )
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": name,
            "namespace": NS,
            "labels": {"app.kubernetes.io/part-of": "cpdi"},
        },
        "spec": {
            "backoffLimit": 0,
            "activeDeadlineSeconds": 300,
            "ttlSecondsAfterFinished": 86400,
            "parallelism": 1,
            "completions": 1,
            "template": {"spec": spec},
        },
    }


def _durable_receipt(path, value):
    # This is a safety interlock, not just an audit artifact: persist its bytes
    # and directory entry before making any write-enabling Kubernetes change.
    with path.open("x") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _accepted_pods(current, evidence):
    expected = set(DEPLOYMENTS) - {"dagster-daemon"}
    require(
        set(evidence["pod_uids"])
        == set(evidence["pod_image_ids"])
        == set(evidence.get("pod_nodes", {}))
        == expected,
        "ACCEPTANCE_POD_INVENTORY",
    )
    pods, replicasets = kjson("get", "pods")["items"], _objects("replicasets")
    for name in expected:
        deployment = current["live_deployments"][name]
        selected = [
            pod
            for pod in pods
            if pod["metadata"].get("labels", {}).get("app.kubernetes.io/name") == name
        ]
        require(len(selected) == 1, "ACCEPTANCE_POD_COUNT:" + name)
        pod = selected[0]
        require(
            pod["metadata"]["uid"] == evidence["pod_uids"][name]
            and not pod["metadata"].get("deletionTimestamp")
            and pod["status"].get("phase") == "Running",
            "ACCEPTANCE_POD_CHANGED:" + name,
        )
        owners = [
            owner
            for owner in pod["metadata"].get("ownerReferences", [])
            if owner.get("controller") is True
        ]
        require(len(owners) == 1 and owners[0].get("kind") == "ReplicaSet", "POD_OWNER")
        owner = owners[0]
        rs = replicasets.get(owner["name"])
        require(rs and rs["metadata"]["uid"] == owner["uid"], "POD_REPLICASET")
        rs_owners = [
            item
            for item in rs["metadata"].get("ownerReferences", [])
            if item.get("controller") is True
        ]
        require(
            len(rs_owners) == 1
            and rs_owners[0].get("kind") == "Deployment"
            and rs_owners[0].get("name") == name
            and rs_owners[0].get("uid") == deployment["metadata"]["uid"],
            "POD_DEPLOYMENT",
        )
        template = deployment["spec"]["template"]["spec"]
        images = {item["name"]: item["image"] for item in pod["spec"]["containers"]}
        statuses = {item["name"]: item for item in pod["status"].get("containerStatuses", [])}
        require(
            images == {item["name"]: item["image"] for item in template["containers"]}
            and set(statuses) == set(images)
            and {key: item.get("imageID") for key, item in statuses.items()}
            == evidence["pod_image_ids"][name]
            and all(
                item.get("imageID") and item.get("ready") and "running" in item.get("state", {})
                for item in statuses.values()
            )
            and bool(evidence["pod_nodes"][name])
            and pod["spec"].get("nodeName") == evidence["pod_nodes"][name],
            "ACCEPTANCE_POD_NOT_READY:" + name,
        )


def _paired_reopen_probe(snapshot, evidence):
    """Recheck the unbacked-up lake immediately before the irreversible marker."""
    paired = evidence["paired_recovery"]
    require(
        bool(re.fullmatch(r"app-state-backup(?:\.retry[1-9])?\.json", paired["backup_receipt"])),
        "PAIRED_BACKUP_NAME",
    )
    path = Path(snapshot) / paired["backup_receipt"]
    require(file_hash(path) == paired["backup_receipt_sha256"], "PAIRED_BACKUP_CHANGED")
    backup = read_json(path)
    binding = paired["binding"]
    require(
        binding["require_unchanged_lake"] is True
        and binding["lake"] == backup["lake"]
        and binding["lake_runtime_sha256"] == backup["lake_runtime_sha256"],
        # The closure covers accepted, previous and every retained candidate.
        "PAIRED_ACCEPTANCE_BINDING",
    )
    require(binding["generation_files"] == backup["generation_files"], "PAIRED_GENERATION_BINDING")
    pods = [
        pod
        for pod in _objects("pods").values()
        if pod["metadata"]["uid"] == evidence["pod_uids"]["cpdi-api"]
    ]
    require(len(pods) == 1, "PAIRED_PROBE_POD")
    result = json.loads(
        kubectl(
            "exec",
            pods[0]["metadata"]["name"],
            "-c",
            "api",
            "--",
            "python",
            "-c",
            recovery.helper_source(),
            "probe",
            json.dumps(binding),
        )
    )
    require(
        result == evidence["checks"]["recovery/paired_state"]["detail"]
        and result
        == {
            "status": "pass",
            "recovery_mode": "app-catalog",
            "lake": backup["lake"],
            "lake_unchanged_required": True,
            "generation_files": backup["generation_files"],
        },
        "PAIRED_REOPEN_PROBE",
    )


def reopen(snapshot, acceptance, plan_dir="plan", *, rollback=False):
    base, plan = _base(snapshot, plan_dir)
    recovery.assert_restore_complete(snapshot, base, rollback=rollback)
    current = assert_closed(snapshot, plan_dir)
    path = Path(acceptance)
    require(
        path.is_absolute() and path.resolve() == path and path.parent == base, "ACCEPTANCE_PATH"
    )
    evidence = read_json(path)
    release = plan["prior"] if rollback else plan["release"]
    prior = plan["release"] if rollback else plan["prior"]
    if rollback:
        restored = read_json(base / "rollback-restored.json")
        require(
            restored["status"] == "restored"
            and restored["release"] == plan["prior"]
            and restored["failed_release"] == plan["release"]
            and restored["rollout_plan_sha256"] == file_hash(base / "rollout-plan.json")
            and restored["maintenance_receipt_sha256"] == file_hash(base / "maintenance.json"),
            "ROLLBACK_RESTORE_BINDING",
        )
    checked = datetime.fromisoformat(evidence["checked_at"])
    require(
        checked.tzinfo is not None
        and timedelta(0) <= datetime.now(UTC) - checked <= timedelta(minutes=30),
        "ACCEPTANCE_EXPIRED",
    )
    require(
        evidence["status"] == "pass"
        and evidence.get("recovery_mode", "app-only") == plan.get("recovery_mode", "app-only")
        and evidence["phase"] == "pretraffic"
        and evidence.get("rollback", False) is rollback
        and evidence["release_id"] == release
        and evidence["prior_release_id"] == prior
        and evidence["rollout_plan_sha256"] == file_hash(base / "rollout-plan.json")
        and evidence["maintenance_receipt_sha256"] == file_hash(base / "maintenance.json"),
        "ACCEPTANCE_BINDING",
    )
    if plan.get("recovery_mode") == "app-catalog":
        require(
            evidence.get("checks", {}).get("recovery/paired_state", {}).get("status") == "pass",
            "PAIRED_ACCEPTANCE_MISSING",
        )
    require(
        evidence["deployment_resource_versions"]
        == {
            name: current["live_deployments"][name]["metadata"]["resourceVersion"]
            for name in DEPLOYMENTS
        },
        "ACCEPTANCE_RUNTIME_CHANGED",
    )
    config = kjson("get", "configmap", "cpdi-runtime")
    require(
        config["metadata"]["resourceVersion"] == evidence["configmap_resource_version"]
        and config["data"]["CPDI_RELEASE_ID"] == release,
        "ACCEPTANCE_CONFIG_CHANGED",
    )
    for name in DEPLOYMENTS:
        deployment = current["live_deployments"][name]
        require(
            deployment["spec"]["replicas"] == (0 if name == "dagster-daemon" else 1),
            "PRETRAFFIC_REPLICAS",
        )
        for container in deployment["spec"]["template"]["spec"]["containers"]:
            service = "api" if name == "cpdi-api" else "web" if name == "cpdi-web" else "dagster"
            require(container["image"] == PREFIX + service + ":" + release, "PRETRAFFIC_IMAGE")
    _writers(allow_runtime=True)
    _accepted_pods(current, evidence)
    if plan.get("recovery_mode") == "app-catalog":
        _paired_reopen_probe(snapshot, evidence)
    # Persist before the FIRST write-enabling mutation. An uncertain result is
    # enough to forbid restoring an old database over possible customer writes.
    _durable_receipt(
        base / "public-writes-open.json",
        {
            "status": "opening_irreversible_restore_prohibited",
            "at": _now(),
            "release": release,
            "prior": prior,
            "rollback": rollback,
            "acceptance_sha256": file_hash(path),
            "rollout_plan_sha256": current["rollout_plan_sha256"],
        },
    )
    with (base / "maintenance-reopen.jsonl").open("x") as journal:
        for name in CLOSED_SERVICES:
            value = current["live_services"][name]
            _patch(
                journal,
                "service",
                value,
                {**value["spec"], "selector": current["services"][name]["spec"]["selector"]},
            )
        for name, value in current["live_ingresses"].items():
            _patch(journal, "ingress", value, current["ingresses"][name]["spec"])
        daemon = current["live_deployments"]["dagster-daemon"]
        _patch(
            journal,
            "deployment",
            daemon,
            {
                **daemon["spec"],
                "replicas": current["deployments"]["dagster-daemon"]["spec"]["replicas"],
            },
        )
    # Retained CronJobs may still name old images or data contracts. Resuming
    # them requires separate review even after the runtime release is accepted.
    result = {
        "status": "traffic_reopened",
        "at": _now(),
        "release": release,
        "rollback": rollback,
        "posttraffic_acceptance_required": True,
        "deferred_cronjobs": sorted(
            name
            for name, value in current["cronjobs"].items()
            if value["spec"].get("suspend") is not True
        ),
    }
    write_exclusive(
        base / "maintenance-reopened.json",
        result,
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("close", "quiesce", "check", "halt", "reopen"))
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--plan-dir", default="plan")
    parser.add_argument("--acceptance")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--wait-seconds", type=int, default=300)
    args = parser.parse_args()
    require(not args.rollback or args.mode == "reopen", "ROLLBACK_REOPEN_ONLY")
    if args.mode == "close":
        result = close(args.snapshot, args.plan_dir)
    elif args.mode == "quiesce":
        result = quiesce(args.snapshot, args.plan_dir, args.wait_seconds)
    elif args.mode == "halt":
        result = halt(args.snapshot, args.plan_dir, args.wait_seconds)
    elif args.mode == "reopen":
        require(args.acceptance is not None, "ACCEPTANCE_REQUIRED")
        result = reopen(args.snapshot, args.acceptance, args.plan_dir, rollback=args.rollback)
    else:
        result = assert_quiesced(args.snapshot, args.plan_dir)
    print(json.dumps({key: result[key] for key in ("status", "release") if key in result}))


if __name__ == "__main__":
    main()
