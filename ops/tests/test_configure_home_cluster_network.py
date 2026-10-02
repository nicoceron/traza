"""Static and fail-closed acceptance tests for the home K3s network script."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/kubernetes/configure-home-cluster-network.sh"


def _node(name: str, address: str, pod_cidr: str, labels: dict[str, str]) -> dict[str, object]:
    return {
        "metadata": {"name": name, "labels": labels},
        "spec": {"podCIDRs": [pod_cidr]},
        "status": {
            "conditions": [{"type": "Ready", "status": "True"}],
            "nodeInfo": {"architecture": "amd64", "operatingSystem": "linux"},
            "addresses": [{"type": "InternalIP", "address": address}],
        },
    }


def _nodes() -> list[dict[str, object]]:
    return [
        _node(
            "pegasus",
            "192.168.80.130",
            "10.42.1.0/24",
            {"node-role.kubernetes.io/worker": "true"},
        ),
        _node(
            "thinker",
            "192.168.80.178",
            "10.42.0.0/24",
            {"node-role.kubernetes.io/control-plane": "true"},
        ),
    ]


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _write_fake_kubectl(bin_dir: Path, log_path: Path, *, context: str = "default") -> None:
    nodes = repr(_nodes())
    content = f"""#!/usr/bin/env python3
import json
import os
import sys

NODES = {nodes}
COREfile = "import /etc/coredns/custom/*.override\\nforward . /etc/resolv.conf\\n"
args = sys.argv[1:]
log_path = os.environ["FAKE_KUBECTL_LOG"]
with open(log_path, "a", encoding="utf-8") as log:
    log.write(" ".join(args) + "\\n")

if args[:2] == ["config", "current-context"]:
    print({context!r})
    raise SystemExit(0)
if args[:2] == ["get", "nodes"]:
    print(json.dumps({{"apiVersion": "v1", "items": NODES}}))
    raise SystemExit(0)
if "service" in args and "kube-dns" in args:
    print("10.43.0.10")
    raise SystemExit(0)
if "configmap" in args and "coredns-custom" in args:
    raise SystemExit(0)
if "configmap" in args and "coredns" in args:
    print(COREfile, end="")
    raise SystemExit(0)
if "k8s-app=kube-dns" in args:
    print("coredns-test\\tthinker\\t10.42.0.11\\ttrue")
    raise SystemExit(0)
if "get" in args and "daemonset" in args and "cpdi-home-cluster-root-helper" in args:
    raise SystemExit(0)
if "create" in args and args[-2:] == ["-f", "-"]:
    body = sys.stdin.read()
    if "cpdi-home-cluster-root-helper" in body:
        raise SystemExit(0)
if "rollout" in args and "daemonset/cpdi-home-cluster-root-helper" in args:
    raise SystemExit(90)
if "delete" in args and "daemonset" in args and "cpdi-home-cluster-root-helper" in args:
    raise SystemExit(0)
if args and args[0] in {{"apply", "create", "delete", "wait", "exec"}}:
    raise SystemExit(90)
raise SystemExit(91)
"""
    _write_executable(bin_dir / "kubectl", content)


def _write_fake_ssh(
    bin_dir: Path,
    log_path: Path,
    *,
    ufw_status: str = "active",
    persistence_ok: bool = True,
    passwordless_sudo: bool = True,
) -> None:
    content = f"""#!/usr/bin/env python3
import os
import sys

args = sys.argv[1:]
positionals = []
index = 0
while index < len(args):
    if args[index] == "-o":
        index += 2
    else:
        positionals.append(args[index])
        index += 1
target = positionals[0]
command = positionals[1:]
with open(os.environ["FAKE_SSH_LOG"], "a", encoding="utf-8") as log:
    log.write(target + " " + " ".join(command) + "\\n")

if command[:3] == ["sudo", "-n", "true"]:
    raise SystemExit(0 if {passwordless_sudo!r} else 1)
if command[:4] == ["sudo", "-n", "ufw", "status"]:
    print("Status: {ufw_status}")
    print("Default: deny (incoming), allow (outgoing), deny (routed)")
    raise SystemExit(0)
if command[:4] == ["sudo", "-n", "ufw", "show"]:
    raise SystemExit(0)
if command[:3] == ["sudo", "-n", "ufw"]:
    with open(os.environ["FAKE_SSH_MUTATION_LOG"], "a", encoding="utf-8") as log:
        log.write("ufw mutation\\n")
    raise SystemExit(90)
if "bash" in command and "-s" in command:
    body = sys.stdin.read()
    if "PERSISTENCE_OK" in body:
        if {persistence_ok!r}:
            print("PERSISTENCE_OK")
            raise SystemExit(0)
        raise SystemExit(23)
    if "INTERFACE_OK" in body:
        print("INTERFACE_OK")
        raise SystemExit(0)
    if "HOST_NETWORK_OK" in body:
        print("HOST_NETWORK_OK")
        raise SystemExit(0)
    if "ROUTE_OK" in body:
        print("ROUTE_OK")
        raise SystemExit(0)
    if "DEFAULT" in body:
        print("DEFAULT")
        raise SystemExit(0)
raise SystemExit(91)
"""
    _write_executable(bin_dir / "ssh", content)


def _run_script(
    tmp_path: Path,
    *,
    context: str = "default",
    ufw_status: str = "active",
    persistence_ok: bool = True,
    passwordless_sudo: bool = True,
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kubectl_log = tmp_path / "kubectl.log"
    ssh_log = tmp_path / "ssh.log"
    mutation_log = tmp_path / "mutations.log"
    for path in (kubectl_log, ssh_log, mutation_log):
        path.touch()
    _write_fake_kubectl(bin_dir, kubectl_log, context=context)
    _write_fake_ssh(
        bin_dir,
        ssh_log,
        ufw_status=ufw_status,
        persistence_ok=persistence_ok,
        passwordless_sudo=passwordless_sudo,
    )
    environment = os.environ.copy()
    environment.update(
        {
            "PATH": f"{bin_dir}{os.pathsep}{environment['PATH']}",
            "FAKE_KUBECTL_LOG": str(kubectl_log),
            "FAKE_SSH_LOG": str(ssh_log),
            "FAKE_SSH_MUTATION_LOG": str(mutation_log),
            "HOME_K3S_CONTEXT": "default",
            "HOME_K3S_PEGASUS_INTERFACE": "enp4s0",
        }
    )
    result = subprocess.run(
        [str(SCRIPT)],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    return result, ssh_log, mutation_log


def test_script_is_strict_executable_and_network_scoped() -> None:
    content = SCRIPT.read_text(encoding="utf-8")

    assert content.startswith("#!/usr/bin/env bash\nset -euo pipefail")
    assert SCRIPT.stat().st_mode & stat.S_IXUSR
    for forbidden in (
        "ufw disable",
        "ufw default allow",
        "ufw allow 80",
        "ufw allow 443",
        "kubectl apply -k",
    ):
        assert forbidden not in content
    for required in (
        "home-upstreams.override",
        "coredns-custom",
        "10.42.0.0/16",
        "10.43.0.0/16",
        "ufw route allow",
        "port 8472 proto udp",
        "port 10250 proto tcp",
        "port 6443 proto tcp",
        "sudo -n",
        "PERSISTENCE_OK",
        "POD_DNS_VERIFY_FAILED",
        "CROSS_NODE_POD_NETWORK_FAILED",
        "CROSS_NODE_SERVICE_NETWORK_FAILED",
        "automountServiceAccountToken: false",
    ):
        assert required in content


def test_wrong_context_fails_before_ssh_or_any_mutation(tmp_path: Path) -> None:
    result, ssh_log, mutation_log = _run_script(tmp_path, context="wrong-context")

    assert result.returncode != 0
    assert "CONTEXT_MISMATCH" in result.stderr
    assert ssh_log.read_text(encoding="utf-8") == ""
    assert mutation_log.read_text(encoding="utf-8") == ""


def test_inactive_ufw_fails_closed_before_rule_mutation(tmp_path: Path) -> None:
    result, _ssh_log, mutation_log = _run_script(tmp_path, ufw_status="inactive")

    assert result.returncode != 0
    assert "UFW_NOT_ACTIVE" in result.stderr
    assert mutation_log.read_text(encoding="utf-8") == ""


def test_missing_pegasus_persistence_has_explicit_manual_instruction(tmp_path: Path) -> None:
    result, _ssh_log, mutation_log = _run_script(tmp_path, persistence_ok=False)

    assert result.returncode != 0
    assert "HOME_K3S_PEGASUS_NETWORK_PERSISTENCE_REQUIRED" in result.stderr
    assert "node-ip: 192.168.80.130" in result.stderr
    assert "flannel-iface: enp4s0" in result.stderr
    assert "sudo systemctl restart k3s-agent" in result.stderr
    assert "No UFW rule or CoreDNS change was made." in result.stderr
    assert mutation_log.read_text(encoding="utf-8") == ""


def test_missing_passwordless_sudo_uses_and_cleans_transient_root_helper(
    tmp_path: Path,
) -> None:
    result, _ssh_log, mutation_log = _run_script(
        tmp_path,
        passwordless_sudo=False,
    )

    assert result.returncode != 0
    assert "ROOT_HELPER_NOT_READY" in result.stderr
    kubectl_calls = (tmp_path / "kubectl.log").read_text(encoding="utf-8").splitlines()
    create_index = next(index for index, call in enumerate(kubectl_calls) if "create -f -" in call)
    rollout_index = next(
        index for index, call in enumerate(kubectl_calls) if "rollout status" in call
    )
    cleanup_index = next(
        index
        for index, call in enumerate(kubectl_calls)
        if "delete daemonset cpdi-home-cluster-root-helper" in call
    )
    assert create_index < rollout_index < cleanup_index
    assert mutation_log.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize(
    ("configuration", "expected_success"),
    [
        (
            {
                "systemd/system/k3s-agent.service.d/network.conf": (
                    '[Service]\nEnvironment="K3S_NODE_IP=192.168.80.130"\n'
                    'Environment="K3S_FLANNEL_IFACE=enp4s0"\n'
                )
            },
            False,
        ),
        ({"rancher/k3s/config.yaml": "node-ip: 192.168.80.130\nflannel-iface: enp4s0\n"}, True),
        (
            {
                "rancher/k3s/config.yaml": (
                    'node-ip: "192.168.80.130" # expected address\n'
                    "flannel-iface: 'enp4s0' # expected interface\n"
                    "tls-san:\n  - 192.168.80.130\n  - 'cpdi.local'\n"
                    'node-label:\n  - "role=worker"\n'
                    "resolv-conf: /etc/rancher/k3s/resolv.conf\n"
                )
            },
            True,
        ),
        (
            {
                "rancher/k3s/config.yaml.d/99-network.yaml": (
                    "node-ip: 192.168.80.130\nflannel-iface: enp4s0\n"
                )
            },
            True,
        ),
        (
            {
                "rancher/k3s/config.yaml": "node-ip: 192.168.80.130\nflannel-iface: enp4s0\n",
                "rancher/k3s/config.yaml.d/99-network.yaml": "node-ip: 192.168.80.143\n",
            },
            False,
        ),
        (
            {
                "rancher/k3s/config.yaml": "node-ip: 192.168.80.130\nflannel-iface: enp4s0\n",
                "systemd/system/k3s-agent.service.env": "K3S_CONFIG_FILE=/other/config.yaml\n",
            },
            False,
        ),
        *[
            (
                {
                    "rancher/k3s/config.yaml": "node-ip: 192.168.80.130\nflannel-iface: enp4s0\n",
                    "rancher/k3s/config.yaml.d/99-network.yaml": override,
                },
                False,
            )
            for override in (
                "node-ip: '192.168.80.143'\n",
                'node-ip: "192.168.80.143"\n',
                "node-ip:\n  - 192.168.80.143\n",
                "node-ip: [192.168.80.143]\n",
                "node-ip+: 192.168.80.143\n",
                "node-ip:\n",
                "node-ip: null\n",
                "node-ip: ~\n",
                "flannel-iface: 'wlan0'\n",
                "flannel-iface+: enp4s0\n",
                '"node-ip": 192.168.80.143\n',
                '"node\\x2dip": 192.168.80.143\n',
                "network: &pins {node-ip: 192.168.80.143}\n<<: *pins\n",
            )
        ],
        *[
            (
                {
                    "rancher/k3s/config.yaml": "node-ip: 192.168.80.130\nflannel-iface: enp4s0\n",
                    "systemd/system/k3s-agent.service": (
                        f"[Service]\nExecStart=/usr/local/bin/k3s agent {options}\n"
                    ),
                },
                False,
            )
            for options in (
                "--node-ip=192.168.80.143",
                "--node-ip='192.168.80.143'",
                "-i 192.168.80.143",
                "-i192.168.80.143",
                "--flannel-iface=wlan0",
                "-c /other/config.yaml",
                "-c/other/config.yaml",
                "--config=/other/config.yaml",
            )
        ],
    ],
)
def test_real_persistence_check_accepts_only_supported_configuration(
    tmp_path: Path, configuration: dict[str, str], expected_success: bool
) -> None:
    """Execute the actual remote preflight against an isolated host layout."""
    source = SCRIPT.read_text(encoding="utf-8")
    remote = source.split("<<'REMOTE_PERSISTENCE'\n", 1)[1].split("\nREMOTE_PERSISTENCE", 1)[0]
    etc = tmp_path / "etc"
    configuration = {
        "systemd/system/k3s-agent.service": "[Service]\nExecStart=/usr/local/bin/k3s agent\n",
        "netplan/50-network.yaml": "network:\n  ethernets:\n    enp4s0:\n      dhcp4: true\n",
        **configuration,
    }
    for name, value in configuration.items():
        path = etc / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # The fixture files belong to the test runner. Model the host's root-owned
    # files portably; all configuration discovery/parsing runs unchanged.
    _write_executable(
        bin_dir / "stat",
        "#!/bin/sh\ncase \"$2\" in '%u:%g') echo 0:0;; '%a') echo 644;; *) exit 1;; esac\n",
    )
    environment = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    result = subprocess.run(
        ["bash", "-s", "--", "192.168.80.130", "enp4s0"],
        input=remote.replace("/etc/", f"{etc}/"),
        text=True,
        capture_output=True,
        env=environment,
        check=False,
        timeout=10,
    )
    assert (result.returncode == 0) is expected_success, result.stderr
    assert ("PERSISTENCE_OK" in result.stdout) is expected_success
