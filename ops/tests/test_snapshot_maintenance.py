"""Offline maintenance cutover schedules; no real kubectl or cluster writes."""

import copy
import json
from datetime import UTC, datetime, timedelta

import pytest
from ops.kubernetes.snapshot_release import maintenance as m
from ops.kubernetes.snapshot_release.common import PREFIX, file_hash, read_json, write_exclusive
from ops.kubernetes.snapshot_release.rollout import apply_patch


def obj(kind, name, spec):
    return {
        "apiVersion": "test/v1",
        "kind": kind,
        "metadata": {
            "name": name,
            "namespace": "cpdi",
            "uid": "uid-" + name,
            "resourceVersion": "1",
        },
        "spec": spec,
    }


class Cluster:
    def __init__(self):
        self.prior, self.release = "sha-" + "b" * 40, "sha-" + "a" * 40
        self.values = {
            key: {}
            for key in (
                "deployments",
                "services",
                "ingresses",
                "cronjobs",
                "jobs",
                "pods",
                "endpointslices",
                "statefulsets",
                "daemonsets",
                "replicationcontrollers",
                "replicasets",
                "horizontalpodautoscalers",
                "configmaps",
            )
        }
        for name in m.DEPLOYMENTS:
            service = "api" if name == "cpdi-api" else "web" if name == "cpdi-web" else "dagster"
            container = {
                "name": "api" if service == "api" else "web" if service == "web" else name,
                "image": PREFIX + service + ":" + self.prior,
                "envFrom": [{"secretRef": {"name": "must-not-copy"}}],
                "env": [{"name": "TOKEN_FILE", "value": "/run/secrets/token"}],
                "ports": [{"containerPort": 8000}],
                "readinessProbe": {"httpGet": {"path": "/", "port": 8000}},
                "resources": {"limits": {"memory": "512Mi", "cpu": "1"}},
                "volumeMounts": [
                    {"name": key, "mountPath": "/" + key} for key in ("data", "tmp", "secret")
                ],
                "securityContext": {"readOnlyRootFilesystem": True},
            }
            pod_spec = {
                "containers": [container],
                "initContainers": [{"name": "forbidden-init"}],
                "nodeSelector": {"kubernetes.io/hostname": "pegasus"},
                "securityContext": {"runAsUser": 10001, "runAsNonRoot": True},
                "volumes": [
                    {"name": "data", "persistentVolumeClaim": {"claimName": "cpdi-data"}},
                    {"name": "tmp", "emptyDir": {}},
                    {"name": "secret", "secret": {"secretName": "must-not-copy"}},
                ],
            }
            if service == "web":
                pod_spec["volumes"] = []
            self.values["deployments"][name] = obj(
                "Deployment",
                name,
                {
                    "replicas": 1,
                    "template": {
                        "metadata": {"labels": {"app.kubernetes.io/name": name}},
                        "spec": pod_spec,
                    },
                },
            )
            self.add_pod(name)
        for name, runtime in (
            ("api", "cpdi-api"),
            ("web", "cpdi-web"),
            ("dagster-web", "dagster-web"),
            ("dagster-code", "dagster-code"),
        ):
            self.values["services"][name] = obj(
                "Service",
                name,
                {
                    "type": "ClusterIP",
                    "selector": {"app.kubernetes.io/name": runtime},
                    "ports": [{"name": "http", "port": 8000}],
                },
            )
        self.values["ingresses"]["cpdi-api"] = obj(
            "Ingress",
            "cpdi-api",
            {
                "rules": [
                    {
                        "http": {
                            "paths": [
                                {
                                    "path": "/",
                                    "backend": {
                                        "service": {"name": "web", "port": {"name": "http"}}
                                    },
                                }
                            ]
                        }
                    }
                ]
            },
        )
        self.values["cronjobs"]["source-refresh"] = obj(
            "CronJob",
            "source-refresh",
            {
                "suspend": False,
                "schedule": "* * * * *",
                "jobTemplate": {
                    "spec": {
                        "template": {
                            "spec": {
                                "volumes": [
                                    {
                                        "name": "data",
                                        "persistentVolumeClaim": {"claimName": "cpdi-data"},
                                    }
                                ]
                            }
                        }
                    }
                },
            },
        )
        self.values["configmaps"]["cpdi-runtime"] = obj("ConfigMap", "cpdi-runtime", {})
        self.values["configmaps"]["cpdi-runtime"]["data"] = {"CPDI_RELEASE_ID": self.prior}
        self.actions, self.active_runs, self.stale_next, self.fail_next = [], 0, False, False
        self.before_patch = lambda: None

    def add_pod(self, name):
        deployment = self.values["deployments"][name]
        rs = obj(
            "ReplicaSet", name + "-rs", {"template": copy.deepcopy(deployment["spec"]["template"])}
        )
        rs["metadata"]["ownerReferences"] = [
            {
                "kind": "Deployment",
                "name": name,
                "uid": deployment["metadata"]["uid"],
                "controller": True,
            }
        ]
        self.values["replicasets"][rs["metadata"]["name"]] = rs
        rs["spec"]["replicas"] = 1
        value = obj("Pod", name + "-pod", copy.deepcopy(deployment["spec"]["template"]["spec"]))
        value["metadata"]["labels"] = {"app.kubernetes.io/name": name}
        value["metadata"]["ownerReferences"] = [
            {
                "kind": "ReplicaSet",
                "name": rs["metadata"]["name"],
                "uid": rs["metadata"]["uid"],
                "controller": True,
            }
        ]
        value["spec"]["nodeName"] = "pegasus"
        value["status"] = {
            "phase": "Running",
            "containerStatuses": [
                {
                    "name": c["name"],
                    "ready": True,
                    "state": {"running": {}},
                    "imageID": "sha256:" + "c" * 64,
                }
                for c in value["spec"]["containers"]
            ],
        }
        self.values["pods"][value["metadata"]["name"]] = value

    def kjson(self, *args):
        verb, kind, *tail = args
        resource = "ingresses" if kind == "ingress" else kind if kind.endswith("s") else kind + "s"
        if verb == "get":
            return copy.deepcopy(
                self.values[resource][tail[0]]
                if tail
                else {"items": list(self.values[resource].values())}
            )
        assert verb == "patch"
        self.before_patch()
        name = tail[0]
        self.actions.append((kind, name))
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("simulated transport failure")
        value = self.values[resource][name]
        if self.stale_next:
            value["metadata"]["resourceVersion"] = "99"
            self.stale_next = False
        patch = json.loads(tail[tail.index("-p") + 1])
        result = apply_patch(value, patch)
        result["metadata"]["resourceVersion"] = str(int(value["metadata"]["resourceVersion"]) + 1)
        self.values[resource][name] = result
        if kind == "deployment" and result["spec"]["replicas"] == 0:
            self.values["pods"].pop(name + "-pod", None)
            self.values["replicasets"][name + "-rs"]["spec"]["replicas"] = 0
        return copy.deepcopy(result)

    def kubectl(self, *args, **kwargs):
        if args[0] == "exec":
            return m.MARKER + json.dumps(
                {
                    "nonterminal_runs": self.active_runs,
                    "checked_statuses": [
                        "QUEUED",
                        "NOT_STARTED",
                        "MANAGED",
                        "STARTING",
                        "STARTED",
                        "CANCELING",
                    ],
                }
            )
        assert args[0] == "wait"
        return "deleted"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    cluster = Cluster()
    write_exclusive(
        tmp_path / "source-snapshot.json",
        {
            "kind": "content_snapshot",
            "source_is_git_commit": False,
            "base_git_commit": "c" * 40,
            "context_tar_sha256": "a" * 64,
            "release_id": cluster.release,
        },
    )
    base = tmp_path / "plan"
    base.mkdir()
    write_exclusive(
        base / "rollout-plan.json",
        {
            "release": cluster.release,
            "prior": cluster.prior,
            "service_resource_version": "1",
            "configmap_resource_version": "1",
            "deployments_before": {name: {"resource_version": "1"} for name in m.DEPLOYMENTS},
            "api_pod_spec_before": cluster.values["deployments"]["cpdi-api"]["spec"]["template"][
                "spec"
            ],
        },
    )
    monkeypatch.setattr(m, "kjson", cluster.kjson)
    monkeypatch.setattr(m, "kubectl", cluster.kubectl)
    return tmp_path, base, cluster


def quiesced(setup):
    root, base, cluster = setup
    m.close(root)
    result = m.quiesce(root)
    assert result["status"] == "quiesced"
    return root, base, cluster


def test_launch_paths_close_before_runtime_shutdown_and_receipt_requires_zero_writers(setup):
    root, base, cluster = setup
    m.close(root)
    assert cluster.actions == [
        ("ingress", "cpdi-api"),
        ("service", "web"),
        ("service", "dagster-web"),
        ("cronjob", "source-refresh"),
        ("deployment", "dagster-daemon"),
    ]
    assert cluster.values["services"]["api"]["spec"]["selector"] == {
        "app.kubernetes.io/name": "cpdi-api"
    }
    assert not (base / "maintenance.json").exists()
    m.quiesce(root)
    assert cluster.actions[5] == ("service", "api")
    assert not cluster.values["pods"]
    assert m.assert_quiesced(root)["release"] == cluster.release
    assert read_json(base / "maintenance.json")["drain"]["nonterminal_runs"] == 0


@pytest.mark.parametrize("active", [1, 10])
def test_nonterminal_dagster_runs_refuse_without_stopping_their_workers(setup, active):
    root, base, cluster = setup
    m.close(root)
    cluster.active_runs = active
    actions = list(cluster.actions)
    with pytest.raises(RuntimeError, match="DAGSTER_RUNS_NOT_DRAINED"):
        m.quiesce(root)
    assert cluster.actions == actions
    assert cluster.values["deployments"]["dagster-web"]["spec"]["replicas"] == 1
    assert not (base / "maintenance-quiesce.jsonl").exists()
    cluster.active_runs = 0
    m.quiesce(root)


@pytest.mark.parametrize("suspended", [False, True])
def test_pending_or_suspended_pvc_job_is_not_a_proven_drain(setup, suspended):
    root, _, cluster = setup
    m.close(root)
    cluster.values["jobs"]["pending"] = obj(
        "Job",
        "pending",
        {
            "suspend": suspended,
            "template": {
                "spec": {
                    "volumes": [
                        {"name": "data", "persistentVolumeClaim": {"claimName": "cpdi-data"}}
                    ]
                }
            },
        },
    )
    with pytest.raises(RuntimeError, match="PVC_JOB_NOT_DRAINED"):
        m.quiesce(root)


def test_unknown_pvc_controller_and_hpa_refuse_before_mutation(setup):
    root, _, cluster = setup
    value = copy.deepcopy(cluster.values["deployments"]["cpdi-api"])
    value["metadata"].update(name="unknown-writer", uid="unknown")
    cluster.values["deployments"]["unknown-writer"] = value
    with pytest.raises(RuntimeError, match="UNKNOWN_PVC_DEPLOYMENT"):
        m.close(root)
    assert not cluster.actions
    del cluster.values["deployments"]["unknown-writer"]
    cluster.values["horizontalpodautoscalers"]["api"] = obj(
        "HorizontalPodAutoscaler", "api", {"scaleTargetRef": {"name": "cpdi-api"}}
    )
    with pytest.raises(RuntimeError, match="RUNTIME_AUTOSCALER"):
        m.close(root)


@pytest.mark.parametrize("endpoints", [None, []])
def test_empty_endpoint_slice_allows_quiescence_and_closed_check(setup, endpoints):
    root, _, cluster = setup
    for service in ("api", "web", "dagster-web"):
        value = obj("EndpointSlice", service, {})
        value["metadata"]["labels"] = {"kubernetes.io/service-name": service}
        value["endpoints"] = endpoints
        cluster.values["endpointslices"][service] = value
    m.close(root)
    m.quiesce(root)
    m.assert_closed(root)


@pytest.mark.parametrize("endpoints", [False, {}, ""])
def test_invalid_endpoint_slice_refuses_quiescence_before_mutation(setup, endpoints):
    root, base, cluster = setup
    m.close(root)
    value = obj("EndpointSlice", "web", {})
    value["metadata"]["labels"] = {"kubernetes.io/service-name": "web"}
    value["endpoints"] = endpoints
    cluster.values["endpointslices"]["web"] = value
    with pytest.raises(RuntimeError, match="ENDPOINTS_INVALID"):
        m.quiesce(root)
    assert not (base / "maintenance-quiesce.jsonl").exists()


def test_closure_rechecks_endpoints_new_cronjobs_ingresses_and_pod_selectors(setup):
    root, _, cluster = quiesced(setup)
    value = obj("EndpointSlice", "stale", {})
    value["metadata"]["labels"] = {"kubernetes.io/service-name": "api"}
    value["endpoints"] = [{"addresses": ["10.0.0.7"], "conditions": {"ready": False}}]
    cluster.values["endpointslices"]["stale"] = value
    with pytest.raises(RuntimeError, match="ENDPOINTS_NOT_CLOSED"):
        m.assert_closed(root)
    cluster.values["endpointslices"].clear()
    cluster.values["cronjobs"]["source-refresh"]["spec"]["suspend"] = False
    with pytest.raises(RuntimeError, match="CRONJOB_NOT_FENCED"):
        m.assert_closed(root)


def test_terminating_or_unknown_pvc_pods_block_quiescence(setup):
    root, _, cluster = quiesced(setup)
    value = obj(
        "Pod",
        "orphan",
        {
            "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": "cpdi-data"}}],
            "containers": [],
        },
    )
    value["metadata"]["deletionTimestamp"] = datetime.now(UTC).isoformat()
    value["status"] = {"phase": "Running"}
    cluster.values["pods"]["orphan"] = value
    with pytest.raises(RuntimeError, match="POD_STILL_PRESENT"):
        m.assert_quiesced(root)


def test_only_owned_terminal_job_pods_with_all_containers_terminated_are_safe(setup):
    root, _, cluster = quiesced(setup)
    pod = obj(
        "Pod",
        "helper-pod",
        {
            "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": "cpdi-data"}}],
            "containers": [{"name": "helper"}],
        },
    )
    pod["metadata"]["ownerReferences"] = [
        {"kind": "Job", "name": "helper", "uid": "uid-helper", "controller": True}
    ]
    pod["status"] = {
        "phase": "Succeeded",
        "containerStatuses": [{"name": "helper", "state": {"terminated": {"exitCode": 0}}}],
    }
    job = obj("Job", "helper", {"template": {"spec": pod["spec"]}})
    job["status"] = {"active": 0, "conditions": [{"type": "Complete", "status": "True"}]}
    cluster.values["jobs"]["helper"], cluster.values["pods"]["helper-pod"] = job, pod
    m.assert_quiesced(root)
    pod["status"]["containerStatuses"][0]["state"] = {"running": {}}
    with pytest.raises(RuntimeError, match="POD_STILL_PRESENT"):
        m.assert_quiesced(root)


def test_cas_failure_keeps_fence_failed_and_refuses_blind_retry(setup):
    root, base, cluster = setup
    cluster.stale_next = True
    with pytest.raises(SystemExit, match="LOCAL_TEST_FAILED"):
        m.close(root)
    lines = [
        json.loads(line) for line in (base / "maintenance-close.jsonl").read_text().splitlines()
    ]
    assert lines[-1]["phase"] == "reconcile_required_do_not_retry"
    assert len(cluster.actions) == 1
    with pytest.raises(RuntimeError, match="CLOSE_ALREADY_STARTED"):
        m.close(root)
    assert not (base / "maintenance-closed.json").exists()


def test_bounded_helper_has_no_server_entrypoint_secret_or_init_container(setup):
    root, _, cluster = quiesced(setup)
    receipt = m.load_receipt(root)
    job = m.helper_manifest(
        receipt, "cpdi-backup-test", PREFIX + "api:" + cluster.prior, "print('safe')", []
    )
    spec = job["spec"]["template"]["spec"]
    container = spec["containers"][0]
    assert container["command"] == ["python", "-c", "print('safe')"]
    assert not {"env", "envFrom", "ports", "readinessProbe"} & container.keys()
    assert "initContainers" not in spec and spec["automountServiceAccountToken"] is False
    assert {value["name"] for value in spec["volumes"]} == {"data", "tmp"}
    assert job["spec"]["backoffLimit"] == 0 and job["spec"]["activeDeadlineSeconds"] == 300


def acceptance(setup):
    root, base, cluster = quiesced(setup)
    for name in m.DEPLOYMENTS:
        deployment = cluster.values["deployments"][name]
        deployment["spec"]["replicas"] = 0 if name == "dagster-daemon" else 1
        for item in deployment["spec"]["template"]["spec"]["containers"]:
            item["image"] = item["image"].replace(cluster.prior, cluster.release)
        if name != "dagster-daemon":
            cluster.add_pod(name)
    cluster.values["configmaps"]["cpdi-runtime"]["data"]["CPDI_RELEASE_ID"] = cluster.release
    evidence = {
        "status": "pass",
        "phase": "pretraffic",
        "release_id": cluster.release,
        "prior_release_id": cluster.prior,
        "checked_at": datetime.now(UTC).isoformat(),
        "rollout_plan_sha256": file_hash(base / "rollout-plan.json"),
        "maintenance_receipt_sha256": file_hash(base / "maintenance.json"),
        "deployment_resource_versions": {
            name: cluster.values["deployments"][name]["metadata"]["resourceVersion"]
            for name in m.DEPLOYMENTS
        },
        "pod_uids": {
            name: cluster.values["pods"][name + "-pod"]["metadata"]["uid"]
            for name in m.DEPLOYMENTS
            if name != "dagster-daemon"
        },
        "pod_nodes": {
            name: cluster.values["pods"][name + "-pod"]["spec"]["nodeName"]
            for name in m.DEPLOYMENTS
            if name != "dagster-daemon"
        },
        "pod_image_ids": {
            name: {
                item["name"]: item["imageID"]
                for item in cluster.values["pods"][name + "-pod"]["status"]["containerStatuses"]
            }
            for name in m.DEPLOYMENTS
            if name != "dagster-daemon"
        },
        "configmap_resource_version": "1",
    }
    path = base / "release-verification-test.json"
    write_exclusive(path, evidence)
    return root, base, cluster, path


@pytest.mark.parametrize("fault", ["stale", "changed-rv", "wrong-hash", "wrong-phase"])
def test_reopen_requires_fresh_exact_pretraffic_proof(setup, fault):
    root, base, cluster, path = acceptance(setup)
    evidence = read_json(path)
    if fault == "stale":
        evidence["checked_at"] = (datetime.now(UTC) - timedelta(minutes=31)).isoformat()
    elif fault == "changed-rv":
        cluster.values["deployments"]["cpdi-web"]["metadata"]["resourceVersion"] = "99"
    elif fault == "wrong-hash":
        evidence["maintenance_receipt_sha256"] = "0" * 64
    else:
        evidence["phase"] = "posttraffic"
    path.write_text(json.dumps(evidence))
    count = len(cluster.actions)
    with pytest.raises(RuntimeError, match="ACCEPTANCE"):
        m.reopen(root, path)
    assert len(cluster.actions) == count and not (base / "public-writes-open.json").exists()


def test_reopen_marks_restore_prohibited_before_first_exposure_even_on_failure(setup):
    root, base, cluster, path = acceptance(setup)
    cluster.before_patch = lambda: read_json(base / "public-writes-open.json")
    cluster.fail_next = True
    with pytest.raises(RuntimeError, match="transport failure"):
        m.reopen(root, path)
    with pytest.raises(RuntimeError, match="PUBLIC_WRITES_ALREADY_OPENED"):
        m.assert_quiesced(root)
    assert "reconcile_required_do_not_retry" in (base / "maintenance-reopen.jsonl").read_text()


@pytest.mark.parametrize("fault", ["wrong_mode", "missing_pair_proof"])
def test_paired_plan_reopen_rejects_app_only_or_missing_pair_acceptance(setup, fault):
    _, base, _ = setup
    plan = read_json(base / "rollout-plan.json")
    plan["recovery_mode"] = "app-catalog"
    (base / "rollout-plan.json").write_text(json.dumps(plan))
    root, base, cluster, path = acceptance(setup)
    evidence = read_json(path)
    if fault == "missing_pair_proof":
        evidence["recovery_mode"] = "app-catalog"
        path.write_text(json.dumps(evidence))
    before = len(cluster.actions)
    with pytest.raises(RuntimeError, match="ACCEPTANCE"):
        m.reopen(root, path)
    assert len(cluster.actions) == before
    assert not (base / "public-writes-open.json").exists()


@pytest.mark.parametrize("affinity", [False, True])
def test_reopen_restores_only_reviewed_original_launch_and_access_paths(setup, affinity):
    if affinity:
        _, base, cluster = setup
        for deployment in cluster.values["deployments"].values():
            spec = deployment["spec"]["template"]["spec"]
            del spec["nodeSelector"]
            spec["affinity"] = {
                "nodeAffinity": {
                    "requiredDuringSchedulingIgnoredDuringExecution": {
                        "nodeSelectorTerms": [
                            {
                                "matchExpressions": [
                                    {
                                        "key": "cpdi.platform/storage",
                                        "operator": "In",
                                        "values": ["large"],
                                    }
                                ]
                            }
                        ]
                    }
                }
            }
        plan = read_json(base / "rollout-plan.json")
        plan["api_pod_spec_before"] = cluster.values["deployments"]["cpdi-api"]["spec"]["template"][
            "spec"
        ]
        (base / "rollout-plan.json").write_text(json.dumps(plan))
    root, base, cluster, path = acceptance(setup)
    cluster.before_patch = lambda: read_json(base / "public-writes-open.json")
    assert m.reopen(root, path)["status"] == "traffic_reopened"
    assert cluster.values["services"]["api"]["spec"]["selector"] == {
        "app.kubernetes.io/name": "cpdi-api"
    }
    assert cluster.values["deployments"]["dagster-daemon"]["spec"]["replicas"] == 1
    assert cluster.values["cronjobs"]["source-refresh"]["spec"]["suspend"] is True
    assert read_json(base / "maintenance-reopened.json")["deferred_cronjobs"] == ["source-refresh"]
    assert read_json(base / "maintenance-reopened.json")["posttraffic_acceptance_required"] is True


def test_halt_stops_pretraffic_runtime_without_reopening_or_restoring_state(setup):
    root, base, cluster, _ = acceptance(setup)
    m.halt(root)
    assert all(
        cluster.values["deployments"][name]["spec"]["replicas"] == 0 for name in m.DEPLOYMENTS
    )
    m.assert_quiesced(root)
    assert "restore_not_executed" in (base / "maintenance-halt.jsonl").read_text()


@pytest.mark.parametrize(
    "fault", ["uid", "owner", "image", "not-ready", "terminating", "node", "missing-node-proof"]
)
def test_reopen_refuses_changed_pods_despite_unchanged_deployment_version(setup, fault):
    root, base, cluster, path = acceptance(setup)
    pod = cluster.values["pods"]["cpdi-api-pod"]
    if fault == "uid":
        pod["metadata"]["uid"] = "replacement"
    elif fault == "owner":
        cluster.values["replicasets"]["cpdi-api-rs"]["metadata"]["ownerReferences"][0]["uid"] = (
            "replacement"
        )
    elif fault == "image":
        pod["status"]["containerStatuses"][0]["imageID"] = "sha256:" + "e" * 64
    elif fault == "not-ready":
        pod["status"]["containerStatuses"][0]["ready"] = False
    elif fault == "node":
        pod["spec"]["nodeName"] = "unverified-node"
    elif fault == "missing-node-proof":
        evidence = read_json(path)
        del evidence["pod_nodes"]
        path.write_text(json.dumps(evidence))
    else:
        pod["metadata"]["deletionTimestamp"] = datetime.now(UTC).isoformat()
    count = len(cluster.actions)
    with pytest.raises(RuntimeError, match=r"POD|REPLICASET"):
        m.reopen(root, path)
    assert len(cluster.actions) == count and not (base / "public-writes-open.json").exists()


def test_reopen_durable_interlock_precedes_any_exposure(setup, monkeypatch):
    root, base, cluster, path = acceptance(setup)
    fsyncs = []
    monkeypatch.setattr(m.os, "fsync", lambda fd: fsyncs.append(fd))
    observed = []
    cluster.before_patch = lambda: observed.append(
        (len(fsyncs), (base / "public-writes-open.json").exists())
    )
    m.reopen(root, path)
    assert observed[0][0] >= 2 and observed[0][1]


def test_rollback_reopen_requires_restored_receipt_and_explicit_prior_acceptance(setup):
    root, base, cluster, path = acceptance(setup)
    evidence = read_json(path)
    evidence.update(rollback=True, release_id=cluster.prior, prior_release_id=cluster.release)
    path.write_text(json.dumps(evidence))
    for name in m.DEPLOYMENTS:
        for item in cluster.values["deployments"][name]["spec"]["template"]["spec"]["containers"]:
            item["image"] = item["image"].replace(cluster.release, cluster.prior)
        if name != "dagster-daemon":
            cluster.add_pod(name)
    cluster.values["configmaps"]["cpdi-runtime"]["data"]["CPDI_RELEASE_ID"] = cluster.prior
    with pytest.raises(RuntimeError, match="ACCEPTANCE_BINDING"):
        m.reopen(root, path)
    with pytest.raises(ValueError, match=r"INPUT_FILE_UNSAFE:rollback-restored\.json"):
        m.reopen(root, path, rollback=True)
    receipt = {
        "status": "restored",
        "release": cluster.prior,
        "failed_release": cluster.release,
        "rollout_plan_sha256": file_hash(base / "rollout-plan.json"),
        "maintenance_receipt_sha256": file_hash(base / "maintenance.json"),
    }
    write_exclusive(base / "rollback-restored.json", receipt)
    result = m.reopen(root, path, rollback=True)
    assert result["release"] == cluster.prior and result["rollback"] is True
    assert result["deferred_cronjobs"] == ["source-refresh"]
    with pytest.raises(RuntimeError, match="PUBLIC_WRITES_ALREADY_OPENED"):
        m.load_receipt(root)


def test_reopen_marker_blocks_alternative_plan_guard(setup):
    root, base, _ = quiesced(setup)
    retry = root / "plan-retry1"
    retry.mkdir()
    write_exclusive(retry / "public-writes-open.json", {"status": "uncertain"})
    with pytest.raises(RuntimeError, match="PUBLIC_WRITES_ALREADY_OPENED"):
        m.load_receipt(root)
    assert not (base / "public-writes-open.json").exists()


def test_quiescence_requires_replicaset_scale_reconciliation_even_before_pod_recreation(setup):
    root, _, cluster = quiesced(setup)
    assert not cluster.values["pods"]
    cluster.values["replicasets"]["cpdi-api-rs"]["spec"]["replicas"] = 1
    with pytest.raises(RuntimeError, match="REPLICASET_NOT_STOPPED:cpdi-api-rs"):
        m.assert_quiesced(root)
