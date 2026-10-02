"""Read-only release acceptance must prove the selected phase without opening traffic."""

from __future__ import annotations

import copy
import json
import sys
from types import SimpleNamespace

import pytest
from ops.kubernetes.snapshot_release import verify_release as verify
from ops.kubernetes.snapshot_release.common import file_hash

NEW = "sha-" + "a" * 40
OLD = "sha-" + "b" * 40
DIGEST = "sha256:" + "c" * 64
ACTIVATION = "/srv/cpdi/work/release-evidence/" + NEW + "/activation-manifest-with-dane.json"
MANIFEST = "d" * 64


def fixture_runtime(phase):
    chain = {
        name: {"reference": "image/" + name + ":" + NEW, "config_digest": DIGEST}
        for name in ("api", "web", "dagster")
    }
    deployments, pods, replicasets = {}, [], {}
    for name, (node, containers) in verify.EXPECTED.items():
        images = [
            {
                "name": container,
                "image": chain[service]["reference"] if service else "clamd@" + DIGEST,
            }
            for container, service in containers.items()
        ]
        stopped = phase == "pretraffic" and name == "dagster-daemon"
        replicas = 0 if stopped else 1
        deployments[name] = {
            "metadata": {
                "name": name,
                "uid": name + "-uid",
                "generation": 2,
                "resourceVersion": "42",
            },
            "spec": {"replicas": replicas, "template": {"spec": {"containers": images}}},
            "status": {
                "observedGeneration": 2,
                "replicas": replicas,
                "readyReplicas": replicas,
                "updatedReplicas": replicas,
                "availableReplicas": replicas,
            },
        }
        if stopped:
            continue
        replica = {
            "metadata": {
                "name": name + "-rs",
                "uid": name + "-rs-uid",
                "ownerReferences": [
                    {"kind": "Deployment", "name": name, "uid": name + "-uid", "controller": True}
                ],
            }
        }
        replicasets[name + "-rs"] = replica
        pods.append(
            {
                "metadata": {
                    "name": name + "-pod",
                    "uid": name + "-pod-uid",
                    "labels": {"app.kubernetes.io/name": name},
                    "ownerReferences": [
                        {
                            "kind": "ReplicaSet",
                            "name": name + "-rs",
                            "uid": name + "-rs-uid",
                            "controller": True,
                        }
                    ],
                },
                "spec": {"nodeName": node, "containers": images},
                "status": {
                    "phase": "Running",
                    "podIP": "10.42.0.2",
                    "containerStatuses": [
                        {
                            "name": c["name"],
                            "imageID": "containerd://" + DIGEST,
                            "ready": True,
                            "restartCount": 0,
                            "state": {"running": {}},
                        }
                        for c in images
                    ],
                },
            }
        )
    return chain, deployments, pods, replicasets


@pytest.mark.parametrize(
    "fault",
    [
        "stale_generation",
        "terminating",
        "wrong_digest",
        "wrong_image",
        "not_running",
        "extra_container",
    ],
)
def test_runtime_acceptance_rejects_false_ready(fault):
    chain, deployments, pods, _ = fixture_runtime("posttraffic")
    deployment, pod = deployments["cpdi-api"], pods[0]
    if fault == "stale_generation":
        deployment["status"]["observedGeneration"] = 1
    elif fault == "terminating":
        pod["metadata"]["deletionTimestamp"] = "2026-10-02T00:00:00Z"
    elif fault == "wrong_digest":
        pod["status"]["containerStatuses"][0]["imageID"] = "sha256:" + "e" * 64
    elif fault == "wrong_image":
        pod["spec"]["containers"][0]["image"] = "other-image"
    elif fault == "not_running":
        pod["status"]["containerStatuses"][0]["state"] = {"terminated": {"exitCode": 0}}
    else:
        pod["spec"]["containers"].append({"name": "unexpected", "image": "other-image"})
    passed, _ = verify.deployment_check(
        deployment, [pod], "pegasus", verify.EXPECTED["cpdi-api"][1], chain
    )
    assert passed is False


def test_pretraffic_requires_daemon_absence_not_just_zero_desired_replicas():
    chain, deployments, pods, _ = fixture_runtime("posttraffic")
    daemon = deployments["dagster-daemon"]
    daemon["spec"]["replicas"] = 0
    passed, _ = verify.deployment_check(
        daemon, [pods[2]], "pegasus", {"dagster-daemon": "dagster"}, chain, stopped=True
    )
    assert passed is False
    daemon["status"] = {"observedGeneration": 2}
    assert verify.deployment_check(
        daemon, [], "pegasus", {"dagster-daemon": "dagster"}, chain, stopped=True
    )[0]


def test_labels_alone_do_not_establish_pod_ownership():
    _, deployments, pods, replicasets = fixture_runtime("posttraffic")
    pod, deployment = pods[0], deployments["cpdi-api"]
    assert verify.owned_by_deployment(pod, deployment, replicasets)
    replicasets["cpdi-api-rs"]["metadata"]["ownerReferences"][0]["uid"] = "unrelated-deployment"
    assert not verify.owned_by_deployment(pod, deployment, replicasets)


@pytest.mark.parametrize("config_drift", [False, True])
@pytest.mark.parametrize(
    ("web_clamd", "api_clamd", "network_ok"),
    [
        ("timeout", "PONG", True),
        ("error:ETIMEDOUT", "PONG", True),
        ("error:ECONNREFUSED", "PONG", True),
        ("error:ECONNREFUSED", "error", False),
        ("timeout", "error", False),
        ("connected", "PONG", False),
        ("error:ENOTFOUND", "PONG", False),
    ],
)
def test_acceptance_phase_does_not_reopen_network_or_probe_lan(
    tmp_path, monkeypatch, config_drift, web_clamd, api_clamd, network_ok
):
    plan = tmp_path / "plan"
    plan.mkdir()
    for name in ("rollout-plan.json", "maintenance.json"):
        (plan / name).write_text("{}")
    chain, deployments, pods, replicasets = fixture_runtime("pretraffic")
    source = {"release_id": NEW, "files": {"migrations/app/p05_0030__test.sql": "a" * 64}}
    frozen = SimpleNamespace(prior=OLD, release=NEW)
    applied = {
        "deployment_specs": {
            name: {**deployments[name]["spec"], "replicas": 0} for name in verify.DEPLOYMENTS
        }
    }
    monkeypatch.setattr(verify, "verification_inputs", lambda *args: frozen)
    monkeypatch.setattr(
        verify, "target_context", lambda *args: (source, chain, NEW, ACTIVATION, MANIFEST, applied)
    )
    fences = []

    def assert_closed(*args):
        fences.append(True)
        return {"live_deployments": deployments}

    monkeypatch.setattr(verify, "assert_closed", assert_closed)
    config = {
        "metadata": {"resourceVersion": "51"},
        "data": {**verify.NEW_KEYS, "CPDI_RELEASE_ID": NEW, "CPDI_API_ACTIVATION_FILE": ACTIVATION},
    }

    applied["configmap_data"] = copy.deepcopy(config["data"])
    if config_drift:
        config["data"]["CPDI_UNREVIEWED_RUNTIME_FLAG"] = "changed"

    def kjson(*args):
        assert args[0] == "get", "acceptance must never mutate cluster state"
        return {
            "deployments": {"items": list(deployments.values())},
            "replicasets": {"items": list(replicasets.values())},
            "pods": {"items": pods},
            "configmap": config,
            "service": {
                "spec": {
                    "ports": [{"name": "http", "port": 8000}, {"name": "internal", "port": 8001}]
                }
            },
            "endpoints": {},
        }[args[1]]

    monkeypatch.setattr(verify, "kjson", kjson)
    execs = []

    def kubectl(*args, **kwargs):
        assert args[0] == "exec"
        execs.append(args)
        if verify.IN_API in args:
            return json.dumps(
                {
                    "ready": {"ready": True, "release_id": NEW},
                    "migrations": {
                        "count": 1,
                        "first": "p05_0030",
                        "last": "p05_0030",
                        "match_image_checksums": True,
                    },
                    "activation_sha256": MANIFEST,
                    "clamd_ping": api_clamd,
                    "clamd_version": "fixture",
                    "geo_root": {},
                }
            )
        if verify.IN_INTERNAL in args:
            return json.dumps({"ready": True, "release_id": NEW})
        if verify.IN_DAGSTER in args:
            if args[1] == "dagster-code-pod":
                assert args[-1] == "http://10.42.0.2:8001"
            return json.dumps(
                {
                    "activation_sha256": MANIFEST,
                    "callback_url": "http://api:8001",
                    "internal_reachable": 200,
                }
            )
        if verify.IN_WEB in args:
            return json.dumps(
                {"healthz_status": 200, "healthz": '{"ready":true}', "clamd_from_web": web_clamd}
            )
        assert verify.IN_WEB_PRETRAFFIC in args
        assert args[-1] == "http://10.42.0.2:8000"
        return json.dumps(
            {
                "shell_status": 200,
                "shell_is_html": True,
                "shell_has_app": True,
                "manifest_status": 200,
                "manifest": {"version": "geo-review/1"},
                "ready_status": 200,
                "ready": {"ready": True, "release_id": NEW},
                "catalog_status": 200,
                "catalog": {"layers": [], "unavailable": []},
            }
        )

    monkeypatch.setattr(verify, "kubectl", kubectl)

    def no_lan(*args, **kwargs):
        pytest.fail("Pretraffic acceptance must not contact the public routes")

    monkeypatch.setattr(verify, "lan", no_lan)
    monkeypatch.setattr(verify.urllib.request, "urlopen", no_lan)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "verify_release",
            "--snapshot",
            str(tmp_path),
            "--prior-oci-identity",
            str(tmp_path / "old.json"),
            "--phase",
            "pretraffic",
        ],
    )
    with pytest.raises(SystemExit) as ended:
        verify.main()
    assert ended.value.code == (1 if config_drift or not network_ok else 0)
    receipt = json.loads(next(plan.glob("release-verification-*.json")).read_text())
    assert receipt["status"] == ("fail" if config_drift or not network_ok else "pass")
    assert receipt["checks"]["configmap"]["status"] == ("fail" if config_drift else "pass")
    assert receipt["checks"]["networkpolicy/clamd_denies_web"]["status"] == (
        "pass" if network_ok else "fail"
    )
    assert receipt["phase"] == "pretraffic" and receipt["rollback"] is False
    assert receipt["release_id"] == NEW and receipt["prior_release_id"] == OLD
    assert receipt["maintenance_receipt_sha256"] == file_hash(plan / "maintenance.json")
    assert receipt["rollout_plan_sha256"] == file_hash(plan / "rollout-plan.json")
    assert receipt["deployment_resource_versions"] == {name: "42" for name in verify.DEPLOYMENTS}
    assert receipt["pod_nodes"] == {
        name: verify.EXPECTED[name][0] for name in verify.DEPLOYMENTS if name != "dagster-daemon"
    }
    assert receipt["configmap_resource_version"] == "51"
    assert receipt["checks"]["lan/ingress_and_bff"]["status"] == "deferred"
    assert fences and execs


@pytest.mark.parametrize("target", ["applied", "promotion", "backup"])
def test_selected_backup_and_promotion_receipts_cannot_be_swapped(tmp_path, monkeypatch, target):
    base = tmp_path / "plan"
    base.mkdir()
    for name in ("rollout-plan.json", "maintenance.json"):
        (base / name).write_text("{}")
    (tmp_path / "app-state-backup.json").write_text("{}")
    hashes = {
        "rollout_plan_sha256": file_hash(base / "rollout-plan.json"),
        "maintenance_receipt_sha256": file_hash(base / "maintenance.json"),
    }
    common = {
        **hashes,
        "release": NEW,
        "backup_receipt": "app-state-backup.json",
        "backup_receipt_sha256": file_hash(tmp_path / "app-state-backup.json"),
    }
    applied = copy.deepcopy(common)
    promoted = {
        **copy.deepcopy(common),
        "prior": OLD,
        "state": {"backup_sha256": "e" * 64, "activation_sha256": MANIFEST},
    }
    if target == "applied":
        applied["maintenance_receipt_sha256"] = "0" * 64
    elif target == "promotion":
        promoted["backup_receipt"] = "app-state-backup.retry1.json"
    else:
        applied["backup_receipt_sha256"] = "0" * 64
    (base / "applied.json").write_text(json.dumps(applied))
    (base / "promotion-state.json").write_text(json.dumps(promoted))
    frozen = SimpleNamespace(release=NEW, prior=OLD, dir=tmp_path)
    monkeypatch.setattr(verify, "backup_receipt", lambda *args: {"backup_sha256": "e" * 64})
    with pytest.raises(ValueError, match=r"RECEIPT_BINDING|RECEIPT_CHANGED"):
        verify.target_context(frozen, base, str(tmp_path / "prior.json"), False)


def test_in_pod_catalog_probe_uses_normal_public_reader_without_disclosing_it():
    import os
    import subprocess

    transport = r"""
const assert=require('node:assert/strict');
let calls=0;
globalThis.fetch=async (url,options)=>{
  calls++;
  const path=new URL(url).pathname;
  if(path==='/v1/geo/catalog') {
    assert.equal(options.headers.Authorization,'Bearer isolated-probe-fixture');
    assert.equal(options.headers['X-Purpose-Code'],'public_geo_analytics');
    assert.equal(options.redirect,'error');
  }
  return {status:200,headers:{get:()=> 'text/html'},text:async()=>'<div id="app"></div>',
          json:async()=>path==='/v1/geo/catalog'?{layers:[]}:{ready:true}};
};
process.on('exit',()=>{assert.equal(calls,4)});
"""
    result = subprocess.run(
        ["node", "-e", transport + verify.IN_WEB_PRETRAFFIC, "http://10.42.0.2:8000"],
        env={**os.environ, "CPDI_PUBLIC_READ_BEARER": "isolated-probe-fixture"},
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    assert json.loads(result.stdout)["catalog_status"] == 200
    assert "isolated-probe-fixture" not in result.stdout + result.stderr
