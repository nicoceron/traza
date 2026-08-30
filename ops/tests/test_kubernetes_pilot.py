"""Static acceptance for the two-node K3s pilot."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
KUBERNETES = ROOT / "ops" / "kubernetes"


def _documents(name: str) -> list[dict[str, Any]]:
    return [
        item
        for item in yaml.safe_load_all((KUBERNETES / name).read_text(encoding="utf-8"))
        if isinstance(item, dict)
    ]


def _deployments() -> list[dict[str, Any]]:
    return [
        item
        for name in ("api.yaml", "dagster.yaml")
        for item in _documents(name)
        if item["kind"] == "Deployment"
    ]


def test_static_local_volume_is_retained_and_bound_to_pegasus() -> None:
    documents = _documents("storage.yaml")
    pv = next(item for item in documents if item["kind"] == "PersistentVolume")
    pvc = next(item for item in documents if item["kind"] == "PersistentVolumeClaim")

    assert pv["spec"]["local"]["path"] == "/srv/cpdi"
    assert pv["spec"]["persistentVolumeReclaimPolicy"] == "Retain"
    assert pv["spec"]["accessModes"] == ["ReadWriteOnce"]
    expression = pv["spec"]["nodeAffinity"]["required"]["nodeSelectorTerms"][0]["matchExpressions"][
        0
    ]
    assert expression == {
        "key": "kubernetes.io/hostname",
        "operator": "In",
        "values": ["pegasus"],
    }
    assert pvc["spec"]["volumeName"] == pv["metadata"]["name"]
    assert pvc["spec"]["resources"]["requests"]["storage"] == "300Gi"


def test_node_bootstrap_is_one_shot_narrow_and_pinned_to_pegasus() -> None:
    job = _documents("node-bootstrap.yaml")[0]
    assert job["kind"] == "Job"
    assert job["metadata"]["namespace"] == "kube-system"
    assert job["spec"]["ttlSecondsAfterFinished"] == 300
    pod = job["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["nodeSelector"] == {"kubernetes.io/hostname": "pegasus"}
    assert pod["restartPolicy"] == "Never"
    container = pod["containers"][0]
    assert "@sha256:" in container["image"]
    assert container["securityContext"]["allowPrivilegeEscalation"] is False
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    host_path = pod["volumes"][0]["hostPath"]
    assert host_path == {"path": "/srv", "type": "DirectoryOrCreate"}


def test_image_import_is_one_shot_local_and_has_no_credentials() -> None:
    job = _documents("image-import.yaml")[0]
    assert job["kind"] == "Job"
    assert job["metadata"]["namespace"] == "kube-system"
    assert job["spec"]["ttlSecondsAfterFinished"] == 300
    pod = job["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["nodeSelector"] == {"kubernetes.io/hostname": "pegasus"}
    container = pod["containers"][0]
    assert container["securityContext"]["capabilities"] == {
        "drop": ["ALL"],
        "add": ["DAC_OVERRIDE"],
    }
    host_paths = {item["name"]: item["hostPath"] for item in pod["volumes"]}
    assert host_paths["transfer"]["path"].startswith("/home/ceron/cpdi-image-transfer/")
    assert host_paths["containerd-socket"] == {
        "path": "/run/k3s/containerd/containerd.sock",
        "type": "Socket",
    }
    assert host_paths["host-ctr"] == {
        "path": "/var/lib/rancher/k3s/data/current/bin/k3s",
        "type": "File",
    }
    assert "kind: Secret" not in (KUBERNETES / "image-import.yaml").read_text(encoding="utf-8")


def test_every_stateful_process_is_recreated_on_the_large_storage_node() -> None:
    deployments = _deployments()
    assert {item["metadata"]["name"] for item in deployments} == {
        "cpdi-api",
        "dagster-code",
        "dagster-web",
        "dagster-daemon",
    }
    for deployment in deployments:
        assert deployment["spec"]["strategy"] == {"type": "Recreate"}
        pod = deployment["spec"]["template"]["spec"]
        expression = pod["affinity"]["nodeAffinity"][
            "requiredDuringSchedulingIgnoredDuringExecution"
        ]["nodeSelectorTerms"][0]["matchExpressions"][0]
        assert expression == {
            "key": "cpdi.platform/storage",
            "operator": "In",
            "values": ["large"],
        }
        assert pod["automountServiceAccountToken"] is False
        assert pod["securityContext"]["runAsUser"] == 10001
        assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
        for container in pod["containers"]:
            security = container["securityContext"]
            assert security["allowPrivilegeEscalation"] is False
            assert security["readOnlyRootFilesystem"] is True
            assert security["capabilities"]["drop"] == ["ALL"]
            secret_mounts = [
                item for item in container["volumeMounts"] if item["name"] == "runtime-secrets"
            ]
            assert {(item["mountPath"], item["subPath"]) for item in secret_mounts} == {
                ("/run/secrets/internal_callback_secret", "internal_callback_secret"),
                ("/run/secrets/app_token_pepper", "app_token_pepper"),
            }


def test_pilot_limits_fit_pegasus_and_keep_all_concurrency_at_one() -> None:
    by_name = {item["metadata"]["name"]: item for item in _deployments()}
    expected_memory = {
        "cpdi-api": "1Gi",
        "dagster-code": "3Gi",
        "dagster-web": "512Mi",
        "dagster-daemon": "1Gi",
    }
    for name, memory in expected_memory.items():
        container = by_name[name]["spec"]["template"]["spec"]["containers"][0]
        assert container["resources"]["limits"]["memory"] == memory

    config = next(item for item in _documents("config.yaml") if item["kind"] == "ConfigMap")
    assert config["data"]["DAGSTER_MAX_CONCURRENT_RUNS"] == "1"
    assert config["data"]["QUERY_MAX_THREADS"] == "1"
    assert config["data"]["QUERY_MEMORY_LIMIT_MB"] == "512"
    assert config["data"]["LITESTREAM_ENABLED"] == "false"
    assert config["data"]["AGENT_ENABLED"] == "false"


def test_only_api_has_an_ingress_and_dagster_remains_cluster_private() -> None:
    ingress = _documents("ingress.yaml")
    assert len(ingress) == 1
    rule = ingress[0]["spec"]["rules"][0]
    assert rule["host"] == "cpdi.local"
    assert rule["http"]["paths"][0]["backend"]["service"]["name"] == "api"

    services = [
        item
        for name in ("api.yaml", "dagster.yaml")
        for item in _documents(name)
        if item["kind"] == "Service"
    ]
    assert all(item["spec"]["type"] == "ClusterIP" for item in services)
    assert {item["metadata"]["name"] for item in services} == {
        "api",
        "dagster-code",
        "dagster-web",
    }


def test_dagster_probes_do_not_spawn_slow_cli_processes() -> None:
    by_name = {item["metadata"]["name"]: item for item in _deployments()}
    code = by_name["dagster-code"]["spec"]["template"]["spec"]["containers"][0]
    for probe_name in ("startupProbe", "readinessProbe", "livenessProbe"):
        probe = code[probe_name]
        assert probe["grpc"] == {"port": 4000}
        assert "exec" not in probe

    daemon = by_name["dagster-daemon"]["spec"]["template"]["spec"]["containers"][0]
    assert "startupProbe" not in daemon
    assert "readinessProbe" not in daemon
    assert "livenessProbe" not in daemon


def test_verifier_selects_one_ipv4_address_on_dual_stack_nodes() -> None:
    verifier = (KUBERNETES / "verify.sh").read_text(encoding="utf-8")
    assert 'ipaddress.ip_address(item["address"]).version == 4' in verifier
    assert "len(addresses) != 1" in verifier


def test_manifest_images_are_release_scoped_and_no_secret_value_is_committed() -> None:
    rendered = "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(KUBERNETES.glob("*.yaml"))
    )
    assert "ghcr.io/nicoceron/col-data-engine/api:sha-c2f6dc8" in rendered
    assert "ghcr.io/nicoceron/col-data-engine/dagster:sha-c2f6dc8" in rendered
    assert "RELEASE_SHA" not in rendered
    assert "imagePullSecrets" not in rendered
    assert "kind: Secret" not in rendered
    assert "stringData:" not in rendered
    assert "password:" not in rendered.casefold()
    assert "gho_" not in rendered
