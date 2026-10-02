"""Coordinated CPDI rollout: `plan` (read-only) and `apply` (operator).

Supports the transition adding the `api-internal` container, Service port 8001,
clamd and new ConfigMap keys as well as a steady-state image release: the prior release's OCI
identity is an explicit argument, every live container of a Deployment is checked
against it, and clamd objects are created only when absent; when present they must
already equal the repo manifest.

Approach (chosen after `kubectl diff` of the repo manifests against live, see README):
the repo manifests equal live except for those intended changes, but the repo
config.yaml carries a stale CPDI_RELEASE_ID and lacks the live-only
CPDI_API_ACTIVATION_FILE, and every live object carries a stale client-side
last-applied annotation. So we never `kubectl apply` the repo files. Instead:

plan  (read-only; kubectl get / diff / apply --dry-run=server / read-only exec)
  1. verifies release receipts (release-plan, oci-runtime-identity, scans),
  2. extracts api/dagster/web/clamd/config.yaml from the FROZEN context archive,
     checking each against source-snapshot.json, and renders the exact new tags,
  3. checks the live baseline (prior images, prior OCI config digests, Ready),
  4. builds one JSON patch per object, each starting with a resourceVersion `test`
     and `test`s of every value it replaces,
  5. PROVES each patch: it is applied locally to the live object and the result's
     spec/data must equal `kubectl apply --dry-run=server -o json` of the rendered
     manifest (so nothing the repo declares is missed and no live-only field is lost),
  6. writes rendered/, rollout-plan.json, rollback-plan.json,
     and kubectl-diff.txt under <snapshot>/plan/ (exclusive create).

Maintenance cutover (MUTATING; separate, explicit operator commands):
  verified writer quiescence -> prior-image backup -> guarded promotion -> apply
  at zero replicas -> start behind closed traffic -> pretraffic verification ->
  maintenance reopen. Rollback is allowed only before any reopen intent exists.
"""

# ruff: noqa: S603 -- operator-installed tools; validated argument lists, no shell.

import argparse
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ops.kubernetes.snapshot_release import recovery
from ops.kubernetes.snapshot_release.common import (
    PREFIX,
    app_migrations,
    file_hash as sha256_file,
    read_json,
    snapshot_directory,
    source_metadata,
    validate_scan,
    write_exclusive as write_x,
)
from ops.kubernetes.snapshot_release.verify_oci_chain import Snapshot, context_check

NS = "cpdi"
MANIFESTS = ("config", "api", "dagster", "web", "clamd")
# Deployment -> {container: image service}
IMAGES = {
    "cpdi-api": {"api": "api", "api-internal": "api"},
    "dagster-code": {"dagster-code": "dagster"},
    "dagster-daemon": {"dagster-daemon": "dagster"},
    "dagster-web": {"dagster-web": "dagster"},
    "cpdi-web": {"web": "web"},
}
ORDER = ("cpdi-api", "dagster-code", "dagster-daemon", "dagster-web", "cpdi-web")
NODES = {
    "cpdi-api": "pegasus",
    "dagster-code": "pegasus",
    "dagster-daemon": "pegasus",
    "dagster-web": "pegasus",
    "cpdi-web": "thinker",
    "clamd": "thinker",
}
CLAMD_OBJECTS = (
    ("configmap", "clamd-config"),
    ("deployment", "clamd"),
    ("service", "clamd"),
    ("networkpolicy", "clamd-api-only"),
)
# Live ConfigMap keys the repo intentionally changes; everything else must already agree.
CONFIG_CHANGES_ALLOWED = {"INTERNAL_CALLBACK_URL"}
CONFIG_LIVE_ONLY = {"CPDI_API_ACTIVATION_FILE"}


def require(ok, code):
    if not ok:
        raise SystemExit("ROLLOUT_REFUSED:" + code)


def kubectl(*args, namespace=NS, check=True, timeout=60, stdin=None):
    command = ["kubectl", *(["-n", namespace] if namespace else []), *args]
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, input=stdin)
    if check and result.returncode != 0:
        raise SystemExit(f"KUBECTL_FAILED:{' '.join(args[:3])}:{result.stderr.strip()[:500]}")
    return result


def kjson(*args, **kwargs):
    return json.loads(kubectl(*args, "-o", "json", **kwargs).stdout)


def parse_documents(text):
    """kubectl prints a List or concatenated objects; return the item list."""
    decoder, index, items = json.JSONDecoder(), 0, []
    while index < len(text):
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text):
            break
        value, index = decoder.raw_decode(text, index)
        items.extend(value["items"] if value.get("kind") == "List" else [value])
    return items


# ---------------------------------------------------------------- JSON patch (RFC 6902)
def _pointer(path):
    require(path.startswith("/"), "POINTER")
    return [p.replace("~1", "/").replace("~0", "~") for p in path[1:].split("/")]


def _walk(doc, parts):
    for part in parts:
        doc = doc[int(part)] if isinstance(doc, list) else doc[part]
    return doc


def apply_patch(document, patch):
    """Local, strict RFC 6902 subset (test/add/replace/remove) used to prove patches."""
    doc = copy.deepcopy(document)
    for op in patch:
        parts = _pointer(op["path"])
        parent, last = _walk(doc, parts[:-1]), parts[-1]
        if op["op"] == "test":
            current = parent[int(last)] if isinstance(parent, list) else parent.get(last, KeyError)
            require(current == op["value"], "LOCAL_TEST_FAILED:" + op["path"])
        elif op["op"] == "add":
            if isinstance(parent, list):
                parent.append(op["value"]) if last == "-" else parent.insert(int(last), op["value"])
            else:
                require(last not in parent, "LOCAL_ADD_EXISTS:" + op["path"])
                parent[last] = op["value"]
        elif op["op"] == "replace":
            require(
                (int(last) < len(parent)) if isinstance(parent, list) else (last in parent),
                "LOCAL_REPLACE_MISSING:" + op["path"],
            )
            parent[int(last) if isinstance(parent, list) else last] = op["value"]
        elif op["op"] == "remove":
            del parent[int(last) if isinstance(parent, list) else last]
        else:
            require(False, "LOCAL_OP:" + op["op"])
    return doc


def differences(a, b, path=""):
    if type(a) is not type(b):
        return [path or "/"]
    if isinstance(a, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                out.append(f"{path}/{key}")
            else:
                out.extend(differences(a[key], b[key], f"{path}/{key}"))
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [f"{path}[len {len(a)}!={len(b)}]"]
        return [
            d
            for i, (x, y) in enumerate(zip(a, b, strict=True))
            for d in differences(x, y, f"{path}/{i}")
        ]
    return [] if a == b else [path]


def unchanged_non_app_migrations(source, prior_source):
    """App-only recovery cannot roll back changes to either other state store."""
    for store in ("catalog", "ducklake"):
        prefix = f"migrations/{store}/"
        current = {
            path: digest
            for path, digest in source["files"].items()
            if path.startswith(prefix) and path.endswith(".sql")
        }
        prior = {
            path: digest
            for path, digest in prior_source["files"].items()
            if path.startswith(prefix) and path.endswith(".sql")
        }
        require(
            current
            and prior
            and all(re.fullmatch(r"[a-f0-9]{64}", digest) for digest in current.values())
            and all(re.fullmatch(r"[a-f0-9]{64}", digest) for digest in prior.values()),
            "NON_APP_MIGRATIONS_MISSING_OR_INVALID:" + store,
        )
        require(current == prior, "NON_APP_MIGRATIONS_CHANGED_APP_ONLY_BACKUP:" + store)


# ---------------------------------------------------------------- receipts
class Release:
    def __init__(
        self, snapshot, prior_identity, allow_missing_scans=False, recovery_mode="app-only"
    ):
        require(recovery_mode in recovery.MODES, "RECOVERY_MODE")
        self.recovery_mode = recovery_mode
        self.dir = snapshot_directory(snapshot)
        self.source = source_metadata(self.dir)
        verified_context = context_check(Snapshot(self.dir))
        self.plan = self.read("release-plan.json")
        self.chain = self.read("oci-runtime-identity.json")
        self.release = self.plan["release_id"]
        self.prior = self.plan["prior_release_id"]
        context = self.source["context_tar_sha256"]
        require(
            self.release == self.source["release_id"] == "sha-" + context[:40]
            and self.plan["context_sha256"] == context,
            "RELEASE_BINDING",
        )
        require(
            re.fullmatch(r"sha-[a-f0-9]{40}", self.prior) and self.prior != self.release,
            "PRIOR_BINDING",
        )
        require(
            self.plan["expected_activation"]
            == f"/srv/cpdi/work/release-evidence/{self.release}/activation-manifest-with-dane.json"
            and self.plan["prior_activation_manifest"]
            == f"/srv/cpdi/work/release-evidence/{self.prior}/activation-manifest-with-dane.json",
            "ACTIVATION_BINDING",
        )
        require(set(self.chain) == {"api", "dagster", "web"}, "CHAIN_SERVICES")
        for service, record in self.chain.items():
            require(
                record["status"] == "pass"
                and record["reference"] == self.ref(service)
                and record["context_sha256"] == context
                and record["release_id"] == self.release
                and record["platform"] == "linux/amd64"
                and record["archived_file_manifest_sha256"]
                == verified_context["archived_file_manifest_sha256"]
                and re.fullmatch(r"sha256:[a-f0-9]{64}", record["config_digest"])
                and self.plan["images"][service]["content_sha256"] == record["index_digest"]
                and self.plan["archive_sha256"][service] == record["archive_sha256"],
                "CHAIN_BINDING:" + service,
            )
            scan = self.dir / (service + ".trivy.json")
            if not scan.exists():
                require(allow_missing_scans, "SCAN_MISSING:" + service)
                continue
            report = read_json(scan)
            validate_scan(report, reference=record["reference"], image_id=record["index_digest"])
        prior_path = Path(prior_identity).resolve()
        require(
            prior_path.is_file() and prior_path.name == "oci-runtime-identity.json",
            "PRIOR_IDENTITY_PATH",
        )
        prior = read_json(prior_path)
        self.prior_source = source_metadata(prior_path.parent)
        prior_context = context_check(Snapshot(prior_path.parent))
        require(self.prior_source["release_id"] == self.prior, "PRIOR_SOURCE_BINDING")
        self.prior_migrations = app_migrations(self.prior_source)
        if recovery_mode == "app-catalog":
            recovery.paired_compatibility(self.source, self.prior_source)
        else:
            unchanged_non_app_migrations(self.source, self.prior_source)
        self.prior_configs = {}
        for service in ("api", "dagster", "web"):
            require(
                prior[service]["reference"] == PREFIX + service + ":" + self.prior,
                "PRIOR_IDENTITY_TAG",
            )
            require(
                prior[service].get("status") == "pass"
                and prior[service].get("platform") == "linux/amd64"
                and prior[service].get("release_id") == self.prior
                and prior[service].get("context_sha256") == self.prior_source["context_tar_sha256"]
                and prior[service].get("archived_file_manifest_sha256")
                == prior_context["archived_file_manifest_sha256"]
                and re.fullmatch(r"sha256:[a-f0-9]{64}", prior[service]["config_digest"]),
                "PRIOR_IDENTITY_UNVERIFIED",
            )
            self.prior_configs[service] = prior[service]["config_digest"]

    def read(self, name):
        return read_json(self.dir / name)

    def ref(self, service, release=None):
        return f"{PREFIX}{service}:{release or self.release}"


def wait_helper_job(created, *, timeout=300, clock=time.monotonic, sleep=time.sleep):
    """FailureTarget stops observation, but does not establish writer quiescence."""
    deadline = clock() + timeout
    name, uid = created["metadata"]["name"], created["metadata"]["uid"]
    observed = created
    while clock() < deadline:
        observed = kjson("get", "job", name, timeout=30)
        require(observed["metadata"]["uid"] == uid, "HELPER_JOB_UID_CHANGED")
        require(not observed["metadata"].get("deletionTimestamp"), "HELPER_JOB_TERMINATING")
        conditions = {
            item["type"]
            for item in observed.get("status", {}).get("conditions", [])
            if item.get("status") == "True"
        }
        if conditions & {"Failed", "FailureTarget"}:
            return observed, "failed"
        if "Complete" in conditions:
            return observed, "complete"
        sleep(min(2, max(0, deadline - clock())))
    return observed, "deadline_exceeded"


def helper_evidence(base, name, retained):
    """Retain bounded diagnostics before interpreting a terminal helper outcome."""
    write_x(base / f"{name}.observed-job.json", retained)
    pods = kjson("get", "pods", "-l", "job-name=" + name, timeout=30)["items"]
    write_x(base / f"{name}.pods.json", pods)
    require(len(pods) <= 5, "HELPER_POD_COUNT")
    logs = []
    for index, pod in enumerate(pods):
        owners = [
            row for row in pod["metadata"].get("ownerReferences", []) if row.get("controller")
        ]
        require(
            len(owners) == 1
            and owners[0].get("kind") == "Job"
            and owners[0].get("uid") == retained["metadata"]["uid"],
            "HELPER_POD_BINDING",
        )
        result = kubectl(
            "logs",
            pod["metadata"]["name"],
            "-c",
            "helper",
            "--limit-bytes=10485760",
            timeout=30,
            check=False,
        )
        filename = f"{name}.pod-{index}.log"
        write_x(base / filename, result.stdout)
        logs.append(
            {
                "pod_uid": pod["metadata"]["uid"],
                "path": filename,
                "returncode": result.returncode,
                "stderr": result.stderr,
                "may_be_truncated": len(result.stdout.encode()) >= 10485760,
            }
        )
    write_x(base / f"{name}.logs.json", logs)
    return pods, logs


def run_helper(release, maintenance, base, name, script, arguments):
    """One bounded prior-image stdlib Job while application writers are stopped."""
    from ops.kubernetes.snapshot_release.maintenance import helper_manifest

    job = helper_manifest(maintenance, name, release.ref("api", release.prior), script, arguments)
    path = base / f"{name}.json"
    write_x(path, job)
    for durable in (path, base):
        fd = os.open(durable, os.O_RDONLY)
        os.fsync(fd)
        os.close(fd)
    created = json.loads(
        kubectl("create", "-f", "-", "-o", "json", namespace=None, stdin=json.dumps(job)).stdout
    )
    write_x(base / f"{name}.created-job.json", created)
    require(
        created["metadata"]["name"] == name and bool(created["metadata"]["uid"]),
        "HELPER_CREATED_IDENTITY",
    )
    retained, outcome = wait_helper_job(created)
    pods, logs = helper_evidence(base, name, retained)
    require(outcome == "complete", "HELPER_" + outcome.upper())
    require(
        retained["status"].get("succeeded") == 1
        and not retained["status"].get("active", 0)
        and not retained["status"].get("terminating", 0)
        and len(pods) == 1,
        "HELPER_NOT_COMPLETE",
    )
    pod = pods[0]
    require(
        any(
            o.get("controller") and o["uid"] == retained["metadata"]["uid"]
            for o in pod["metadata"].get("ownerReferences", [])
        )
        and pod["spec"]["nodeName"] == "pegasus"
        and pod["status"].get("phase") == "Succeeded"
        and not pod["metadata"].get("deletionTimestamp"),
        "HELPER_POD_BINDING",
    )
    statuses = pod["status"].get("containerStatuses", [])
    require(
        len(statuses) == 1
        and statuses[0].get("state", {}).get("terminated", {}).get("exitCode") == 0
        and statuses[0]["image"] == release.ref("api", release.prior)
        and statuses[0]["imageID"].removeprefix("containerd://").split("@")[-1]
        == release.prior_configs["api"],
        "HELPER_PRIOR_IMAGE",
    )
    require(
        logs[0]["returncode"] == 0 and not logs[0]["may_be_truncated"], "HELPER_LOG_UNAVAILABLE"
    )
    output = (base / logs[0]["path"]).read_text()
    write_x(base / f"{name}.log", output)
    return output, {
        "job_name": name,
        "job_uid": retained["metadata"]["uid"],
        "pod_uid": pod["metadata"]["uid"],
    }


def extract_manifests(release):
    """Read the five manifests out of the frozen context; hash-check each member."""
    wanted = {f"ops/kubernetes/{name}.yaml": name for name in MANIFESTS}
    found = {}
    with tarfile.open(release.dir / "context.tar.gz", "r|gz") as tar:
        for member in tar:
            if member.name in wanted:
                require(member.isfile() and member.name not in found, "MANIFEST_MEMBER")
                found[member.name] = tar.extractfile(member).read()
    require(found.keys() == wanted.keys(), "MANIFEST_MISSING")
    texts = {}
    for path, data in found.items():
        require(
            hashlib.sha256(data).hexdigest() == release.source["files"][path],
            "MANIFEST_HASH:" + path,
        )
        texts[wanted[path]] = data.decode()
    return texts


def to_objects(yaml_text):
    """YAML -> JSON with kubectl itself (purely client-side; no PyYAML dependency)."""
    out = kubectl(
        "create", "--dry-run=client", "-o", "json", "-f", "-", namespace=None, stdin=yaml_text
    )
    return parse_documents(out.stdout)


def render(release, texts, live_cm):
    rendered = {}
    for name, text in texts.items():
        objects = to_objects(text)
        for obj in objects:
            require(obj["metadata"].get("namespace") == NS, "MANIFEST_NAMESPACE")
            if obj["kind"] == "Deployment" and name != "clamd":
                mapping = IMAGES[obj["metadata"]["name"]]
                containers = obj["spec"]["template"]["spec"]["containers"]
                require({c["name"] for c in containers} == set(mapping), "MANIFEST_CONTAINERS")
                for container in containers:
                    service = mapping[container["name"]]
                    require(
                        re.fullmatch(
                            re.escape(PREFIX + service) + r":sha-[a-f0-9]{40}", container["image"]
                        )
                        and container["imagePullPolicy"] == "Never",
                        "MANIFEST_IMAGE",
                    )
                    container["image"] = release.ref(service)
            if obj["kind"] == "Deployment" and name == "clamd":
                image = obj["spec"]["template"]["spec"]["containers"][0]["image"]
                require(
                    re.fullmatch(r"docker\.io/clamav/clamav:[0-9.]+@sha256:[a-f0-9]{64}", image),
                    "CLAMD_IMAGE_PIN",
                )
            if obj["kind"] == "ConfigMap" and obj["metadata"]["name"] == "cpdi-runtime":
                data = obj["data"]
                # The repo pins a stale release; the live-only activation path is preserved.
                data["CPDI_RELEASE_ID"] = release.release
                data["CPDI_API_ACTIVATION_FILE"] = release.plan["expected_activation"]
                for key in set(live_cm["data"]) - set(data):
                    require(key in CONFIG_LIVE_ONLY, "LIVE_ONLY_CONFIG_KEY:" + key)
        rendered[name] = {"apiVersion": "v1", "kind": "List", "items": objects}
    return rendered


def dry_run(path):
    result = kubectl("apply", "--dry-run=server", "-o", "json", "-f", str(path), namespace=None)
    require(
        "PodSecurity" not in result.stderr, "POD_SECURITY_WARNING:" + result.stderr.strip()[:300]
    )
    return {(o["kind"], o["metadata"]["name"]): o for o in parse_documents(result.stdout)}


def live_baseline(release):
    deployments = {d["metadata"]["name"]: d for d in kjson("get", "deployments", *ORDER)["items"]}
    require(set(deployments) == set(ORDER), "DEPLOYMENTS_MISSING")
    pods = [p for p in kjson("get", "pods")["items"] if not p["metadata"].get("deletionTimestamp")]
    before = {}
    for name, d in deployments.items():
        require(d["spec"]["replicas"] == d["status"].get("readyReplicas") == 1, "NOT_READY:" + name)
        require(
            d["status"].get("observedGeneration") == d["metadata"]["generation"],
            "GENERATION:" + name,
        )
        require(
            d["status"].get("updatedReplicas") == d["status"].get("availableReplicas") == 1,
            "REPLICAS:" + name,
        )
        require(d["spec"]["strategy"]["type"] == "Recreate", "STRATEGY:" + name)
        containers = d["spec"]["template"]["spec"]["containers"]
        mapping = IMAGES[name]
        # Live containers are a prefix of the declared set, each on the prior release.
        require(
            [c["name"] for c in containers] == list(mapping)[: len(containers)],
            "PRIOR_CONTAINERS:" + name,
        )
        for container in containers:
            require(
                container["image"] == release.ref(mapping[container["name"]], release.prior),
                "PRIOR_IMAGE:" + name + "/" + container["name"],
            )
        own = [
            p for p in pods if p["metadata"].get("labels", {}).get("app.kubernetes.io/name") == name
        ]
        require(len(own) == 1, "POD_COUNT:" + name)
        statuses = {s["name"]: s for s in own[0]["status"]["containerStatuses"]}
        require(
            set(statuses) == {c["name"] for c in containers}
            and all(s["ready"] for s in statuses.values()),
            "POD_READY:" + name,
        )
        for container in containers:
            image_id = (
                statuses[container["name"]]["imageID"].removeprefix("containerd://").split("@")[-1]
            )
            require(
                image_id == release.prior_configs[mapping[container["name"]]],
                "PRIOR_IMAGE_ID:" + name + "/" + container["name"],
            )
        require(own[0]["spec"]["nodeName"] == NODES[name], "PLACEMENT:" + name)
        before[name] = {
            "images": {c["name"]: c["image"] for c in containers},
            "resource_version": d["metadata"]["resourceVersion"],
            "generation": d["metadata"]["generation"],
            "pod_uid": own[0]["metadata"]["uid"],
            "pod_node": own[0]["spec"]["nodeName"],
            "image_ids": {n: s["imageID"] for n, s in statuses.items()},
            "resources": {c["name"]: c["resources"] for c in containers},
            "restart_counts": {n: s["restartCount"] for n, s in statuses.items()},
        }
    return deployments, before


def deployment_patch(live, desired, release):
    name = live["metadata"]["name"]
    base = "/spec/template/spec"
    patch = [
        {
            "op": "test",
            "path": "/metadata/resourceVersion",
            "value": live["metadata"]["resourceVersion"],
        }
    ]
    live_c, want_c = (
        live["spec"]["template"]["spec"]["containers"],
        desired["spec"]["template"]["spec"]["containers"],
    )
    require(len(live_c) <= len(want_c), "CONTAINER_REMOVAL_NOT_PLANNED:" + name)
    for index, container in enumerate(want_c):
        if index < len(live_c):
            require(live_c[index]["name"] == container["name"], "CONTAINER_ORDER:" + name)
            patch += [
                {
                    "op": "test",
                    "path": f"{base}/containers/{index}/name",
                    "value": container["name"],
                },
                {
                    "op": "test",
                    "path": f"{base}/containers/{index}/image",
                    "value": live_c[index]["image"],
                },
                {
                    "op": "replace",
                    "path": f"{base}/containers/{index}/image",
                    "value": container["image"],
                },
            ]
        else:
            patch.append({"op": "add", "path": f"{base}/containers/-", "value": container})
    live_v, want_v = (
        live["spec"]["template"]["spec"].get("volumes", []),
        desired["spec"]["template"]["spec"].get("volumes", []),
    )
    require(
        [v["name"] for v in live_v] == [v["name"] for v in want_v[: len(live_v)]],
        "VOLUME_ORDER:" + name,
    )
    for volume in want_v[len(live_v) :]:
        patch.append({"op": "add", "path": f"{base}/volumes/-", "value": volume})
    return patch


def plan_dir(release, name):
    require(re.fullmatch(r"plan(-retry[1-9])?", name), "PLAN_DIR_NAME")
    base = release.dir / name
    require(base.resolve() == base and not base.is_symlink(), "PLAN_DIR_CANONICAL")
    if (base / "rollout-plan.json").exists():
        recovery.check_plan(release, base)
    return base


def rollback_note(recovery_mode):
    require(recovery_mode in recovery.MODES, "RECOVERY_MODE")
    databases = (
        "app.sqlite and catalog.sqlite as one bound recovery set"
        if recovery_mode == "app-catalog"
        else "app.sqlite"
    )
    return (
        "Apply ONLY via the documented rollback procedure, "
        f"after scaling writers to 0 and restoring {databases}."
    )


def plan(args):
    release = Release(
        args.snapshot,
        args.prior_identity,
        args.allow_missing_scans,
        getattr(args, "recovery_mode", "app-only"),
    )
    base = plan_dir(release, args.plan_dir)
    base.mkdir(exist_ok=False)
    out = base / "rendered"
    out.mkdir()
    cm = kjson("get", "configmap", "cpdi-runtime")
    if release.recovery_mode == "app-catalog":
        recovery.validate_paths(cm["data"])
    require(
        cm["data"]["CPDI_RELEASE_ID"] == release.prior
        and cm["data"]["CPDI_API_ACTIVATION_FILE"] == release.plan["prior_activation_manifest"],
        "LIVE_CONFIG_BASELINE",
    )
    texts = extract_manifests(release)
    rendered = render(release, texts, cm)
    for name, value in rendered.items():
        write_x(out / f"{name}.json", value)
    present = {
        name: kubectl("get", kind, name, check=False).returncode == 0
        for kind, name in CLAMD_OBJECTS
    }
    require(len(set(present.values())) == 1, "CLAMD_PARTIALLY_PRESENT:" + json.dumps(present))
    clamd_action = "unchanged" if all(present.values()) else "create"
    deployments, before = live_baseline(release)
    service = kjson("get", "service", "api")
    dagster_cm = kjson("get", "configmap", "cpdi-dagster")

    desired = {}
    for name in MANIFESTS:
        desired.update(dry_run(out / f"{name}.json"))
    patches, proofs, clamd_before = {}, {}, {}
    # ConfigMap cpdi-runtime: replace changed keys, add new keys, keep live-only keys.
    want = desired[("ConfigMap", "cpdi-runtime")]["data"]
    if release.recovery_mode == "app-catalog":
        recovery.validate_paths(want)
    p = [
        {
            "op": "test",
            "path": "/metadata/resourceVersion",
            "value": cm["metadata"]["resourceVersion"],
        }
    ]
    for key in sorted(want):
        if key not in cm["data"]:
            p.append({"op": "add", "path": "/data/" + key, "value": want[key]})
        elif cm["data"][key] != want[key]:
            require(
                key in CONFIG_CHANGES_ALLOWED | {"CPDI_RELEASE_ID", "CPDI_API_ACTIVATION_FILE"},
                "UNEXPECTED_CONFIG_DRIFT:" + key,
            )
            p += [
                {"op": "test", "path": "/data/" + key, "value": cm["data"][key]},
                {"op": "replace", "path": "/data/" + key, "value": want[key]},
            ]
    patches[("configmap", "cpdi-runtime")] = p
    proofs["configmap/cpdi-runtime"] = differences(apply_patch(cm, p)["data"], want)
    proofs["configmap/cpdi-dagster"] = differences(
        dagster_cm["data"], desired[("ConfigMap", "cpdi-dagster")]["data"]
    )
    # Service api: add the internal port.
    want_ports = desired[("Service", "api")]["spec"]["ports"]
    live_ports = service["spec"]["ports"]
    require(
        [x["name"] for x in live_ports] == [x["name"] for x in want_ports[: len(live_ports)]],
        "SERVICE_PORTS",
    )
    p = [
        {
            "op": "test",
            "path": "/metadata/resourceVersion",
            "value": service["metadata"]["resourceVersion"],
        }
    ]
    p += [
        {"op": "add", "path": "/spec/ports/-", "value": port}
        for port in want_ports[len(live_ports) :]
    ]
    patches[("service", "api")] = p
    proofs["service/api"] = differences(
        apply_patch(service, p)["spec"], desired[("Service", "api")]["spec"]
    )
    if clamd_action == "unchanged":
        for kind, name in CLAMD_OBJECTS:
            live = kjson("get", kind, name)
            field = "data" if kind == "configmap" else "spec"
            declared = desired[
                (
                    {
                        "configmap": "ConfigMap",
                        "deployment": "Deployment",
                        "service": "Service",
                        "networkpolicy": "NetworkPolicy",
                    }[kind],
                    name,
                )
            ]
            proofs[f"{kind}/{name}"] = differences(live[field], declared[field])
            clamd_before[f"{kind}/{name}"] = live
    for kind, name in (("Service", "web"), ("Service", "dagster-code"), ("Service", "dagster-web")):
        proofs[f"service/{name}"] = differences(
            kjson("get", "service", name)["spec"], desired[(kind, name)]["spec"]
        )
    for name in ORDER:
        p = deployment_patch(deployments[name], desired[("Deployment", name)], release)
        patches[("deployment", name)] = p
        proofs[f"deployment/{name}"] = differences(
            apply_patch(deployments[name], p)["spec"], desired[("Deployment", name)]["spec"]
        )
    drift = {k: v for k, v in proofs.items() if v}
    require(not drift, "PATCH_DOES_NOT_REPRODUCE_REPO_MANIFEST:" + json.dumps(drift)[:1500])

    diff_text = []
    for name in MANIFESTS:
        result = kubectl("diff", "-f", str(out / f"{name}.json"), namespace=None, check=False)
        require(result.returncode in (0, 1), "KUBECTL_DIFF_FAILED:" + result.stderr[:300])
        diff_text.append(
            f"### kubectl diff -f rendered/{name}.json (exit {result.returncode})\n{result.stdout}"
        )
    write_x(base / "kubectl-diff.txt", "\n".join(diff_text))

    rollback = {
        "note": rollback_note(release.recovery_mode),
        "configmap/cpdi-runtime": [
            {"op": "test", "path": "/data/CPDI_RELEASE_ID", "value": release.release},
            *[
                {"op": "replace", "path": "/data/" + k, "value": cm["data"][k]}
                for k in sorted(cm["data"])
                if want.get(k) != cm["data"][k]
            ],
            *[{"op": "remove", "path": "/data/" + k} for k in sorted(set(want) - set(cm["data"]))],
        ],
        "service/api": [
            op
            for i in reversed(range(len(live_ports), len(want_ports)))
            for op in (
                {"op": "test", "path": f"/spec/ports/{i}/name", "value": want_ports[i]["name"]},
                {"op": "remove", "path": f"/spec/ports/{i}"},
            )
        ],
    }
    for name in ORDER:
        live_spec = deployments[name]["spec"]["template"]["spec"]
        want_spec = desired[("Deployment", name)]["spec"]["template"]["spec"]
        ops = []
        for index, container in enumerate(want_spec["containers"]):
            ops.append(
                {
                    "op": "test",
                    "path": f"/spec/template/spec/containers/{index}/image",
                    "value": container["image"],
                }
            )
        for index in reversed(range(len(live_spec["containers"]), len(want_spec["containers"]))):
            ops += [
                {
                    "op": "test",
                    "path": f"/spec/template/spec/containers/{index}/name",
                    "value": want_spec["containers"][index]["name"],
                },
                {"op": "remove", "path": f"/spec/template/spec/containers/{index}"},
            ]
        for index in reversed(
            range(len(live_spec.get("volumes", [])), len(want_spec.get("volumes", [])))
        ):
            ops += [
                {
                    "op": "test",
                    "path": f"/spec/template/spec/volumes/{index}/name",
                    "value": want_spec["volumes"][index]["name"],
                },
                {"op": "remove", "path": f"/spec/template/spec/volumes/{index}"},
            ]
        for index, container in enumerate(live_spec["containers"]):
            ops.append(
                {
                    "op": "replace",
                    "path": f"/spec/template/spec/containers/{index}/image",
                    "value": container["image"],
                }
            )
        rollback["deployment/" + name] = ops
    write_x(base / "rollback-plan.json", rollback)
    record = {
        "recovery_mode": release.recovery_mode,
        "planned_at": datetime.now(UTC).isoformat(),
        "release": release.release,
        "prior": release.prior,
        "configmap_resource_version": cm["metadata"]["resourceVersion"],
        "configmap_before": cm,
        "service_before": service,
        "service_resource_version": service["metadata"]["resourceVersion"],
        "deployments_before": before,
        "patches": {f"{k}/{n}": v for (k, n), v in patches.items()},
        "proof": (
            "each patch applied locally == kubectl apply --dry-run=server of rendered manifest"
        ),
        "rendered_sha256": {n: sha256_file(out / f"{n}.json") for n in MANIFESTS},
        "configmap_keys_added": sorted(set(want) - set(cm["data"])),
        "configmap_keys_changed": sorted(
            k for k in cm["data"] if k in want and want[k] != cm["data"][k]
        ),
        "clamd_action": clamd_action,
        "clamd_before": clamd_before,
        "api_pod_spec_before": deployments["cpdi-api"]["spec"]["template"]["spec"],
    }
    write_x(base / "rollout-plan.json", record)
    print(
        json.dumps(
            {
                "status": "planned",
                "release": release.release,
                "configmap_keys_added": record["configmap_keys_added"],
                "configmap_keys_changed": record["configmap_keys_changed"],
                "patch_ops": {k: len(v) for k, v in record["patches"].items()},
                "clamd_action": clamd_action,
                "clamd_objects_to_create": [n for _, n in CLAMD_OBJECTS]
                if clamd_action == "create"
                else [],
            },
            indent=2,
        )
    )


RESTORE = r"""
import fcntl, hashlib, json, os, sqlite3, sys
from pathlib import Path

backup, expected, aside = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
state = Path("/srv/cpdi/state/app.sqlite")
assert backup.is_file() and not backup.is_symlink(), "BACKUP_PATH"
assert hashlib.sha256(backup.read_bytes()).hexdigest() == expected, "BACKUP_HASH"
expected_ids, expected_content = json.loads(sys.argv[4]), sys.argv[5]
precheck = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
assert precheck.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "BACKUP_INTEGRITY"
backup_ids = [r[0] for r in precheck.execute(
    "SELECT migration_id FROM schema_migration ORDER BY 1")]
assert backup_ids == expected_ids, "BACKUP_MIGRATIONS"
backup_content = hashlib.sha256("\n".join(precheck.iterdump()).encode()).hexdigest()
assert backup_content == expected_content, "BACKUP_CONTENT"
precheck.close()
assert not state.is_symlink() and not Path(str(state) + ".restoring").exists(), "RESTORE_PATH"
lock = os.open("/srv/cpdi/state/.api-runtime.lock", os.O_CREAT | os.O_RDWR, 0o600)
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
aside.mkdir(parents=True, exist_ok=False)
moved = []
for suffix in ("", "-wal", "-shm", "-journal"):
    path = Path(str(state) + suffix)
    if path.exists():
        os.replace(path, aside / path.name)
        moved.append(path.name)
staging = Path(str(state) + ".restoring")
os.close(os.open(staging, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
source = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
target = sqlite3.connect(staging)
source.backup(target)
target.execute("PRAGMA journal_mode=DELETE")
target.close()
source.close()
check = sqlite3.connect(staging)
assert check.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "RESTORED_INTEGRITY"
ids = [r[0] for r in check.execute("SELECT migration_id FROM schema_migration ORDER BY 1")]
assert ids == expected_ids, "RESTORED_MIGRATIONS"
restored_content = hashlib.sha256("\n".join(check.iterdump()).encode()).hexdigest()
assert restored_content == expected_content, "RESTORED_CONTENT"
check.close()
fd = os.open(staging, os.O_RDONLY)
os.fsync(fd)
os.close(fd)
os.chmod(staging, 0o664)
os.replace(staging, state)
for durable in (state, aside, aside.parent, state.parent):
    fd = os.open(durable, os.O_RDONLY)
    os.fsync(fd)
    os.close(fd)
print(
    "CPDI_APP_STATE_RESTORE_RESULT:"
    + json.dumps(
        {"status": "restored", "migrations": ids, "moved_aside": moved, "aside": str(aside)}
    )
)
"""


def backup_receipt(release, base, name="app-state-backup.json", max_age=None):
    require(re.fullmatch(r"app-state-backup(?:\.retry[1-9])?\.json", name), "BACKUP_NAME")
    backup = release.read(name)
    recovery.validate_pair(release, backup)
    paired = recovery.mode_of(release) == "app-catalog"
    require(
        backup["status"] == "backed_up"
        and backup["new_release"] == release.release
        and backup["prior_release"] == release.prior
        and backup["prior_api_config_digest"] == release.prior_configs["api"]
        and backup["integrity"] == "ok"
        and backup["live_unchanged_during_backup"] is True
        and (paired or backup["migrations"] == release.prior_migrations)
        and backup["maintenance_receipt_sha256"] == sha256_file(base / "maintenance.json")
        and backup["rollout_plan_sha256"] == sha256_file(base / "rollout-plan.json")
        and re.fullmatch(r"[a-f0-9]{64}", backup["prior_activation_sha256"])
        and (
            paired
            or (
                re.fullmatch(r"[a-f0-9]{64}", backup["backup_sha256"])
                and re.fullmatch(r"[a-f0-9]{64}", backup["content_sha256"])
                and re.fullmatch(
                    r"/srv/cpdi/work/release-backups/"
                    + release.release
                    + r"/app\.sqlite\.pre-"
                    + release.release
                    + r"\.[0-9]{8}T[0-9]{6}Z",
                    backup["backup_path"],
                )
            )
        ),
        "BACKUP_RECEIPT",
    )
    taken = datetime.fromisoformat(backup["taken_at"])
    require(taken.tzinfo is not None, "BACKUP_TIMEZONE")
    age = datetime.now(UTC) - taken
    require(age >= timedelta(0), "BACKUP_FUTURE")
    if max_age is not None:
        require(age <= timedelta(minutes=max_age), "BACKUP_TOO_OLD")
    return backup


def restore_job(args):
    """Render a prior-image restore only while traffic and every writer remain stopped."""
    from ops.kubernetes.snapshot_release.maintenance import assert_quiesced, helper_manifest

    release = Release(
        args.snapshot, args.prior_identity, recovery_mode=getattr(args, "recovery_mode", "app-only")
    )
    base = plan_dir(release, args.plan_dir)
    maintenance = assert_quiesced(release.dir, args.plan_dir)
    backup = backup_receipt(release, base, args.backup_receipt)
    require(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", args.stamp), "RESTORE_STAMP")
    script, arguments = restore_program(release, base, backup, args)
    job = helper_manifest(
        maintenance,
        "cpdi-restore-" + release.release[4:16],
        release.ref("api", release.prior),
        script,
        arguments,
    )
    path = base / f"rollback-restore-template-{args.stamp}.json"
    write_x(path, {"job": job})
    print(json.dumps({"status": "rendered_not_created", "path": str(path)}))


def restore_program(release, base, backup, args):
    if release.recovery_mode == "app-catalog":
        binding = recovery.restore_binding(
            release,
            base,
            backup,
            args.backup_receipt,
            args.stamp,
            resume=getattr(args, "resume_restore", False),
        )
        return recovery.helper_source(), ["restore", json.dumps(binding)]
    require(not getattr(args, "resume_restore", False), "APP_ONLY_RESTORE_RECONCILE_MANUALLY")
    return RESTORE, [
        backup["backup_path"],
        backup["backup_sha256"],
        f"/srv/cpdi/work/release-backups/{release.release}/failed-{args.stamp}",
        json.dumps(release.prior_migrations),
        backup["content_sha256"],
    ]


FINGERPRINT = r"""
import hashlib, json, sqlite3, sys
from pathlib import Path

c = sqlite3.connect("file:/srv/cpdi/state/app.sqlite?mode=ro", uri=True)
dump = "\n".join(c.iterdump()).encode()
ids = [r[0] for r in c.execute("SELECT migration_id FROM schema_migration ORDER BY 1")]
b = sys.argv[1]
print(
    json.dumps(
        {
            "content_sha256": hashlib.sha256(dump).hexdigest(),
            "migrations": ids,
            "backup_sha256": hashlib.sha256(Path(b).read_bytes()).hexdigest(),
            "activation_sha256": hashlib.sha256(Path(sys.argv[2]).read_bytes()).hexdigest(),
        }
    )
)
"""


PROMOTION_GUARD = r"""
import hashlib, json, sqlite3, subprocess, sys
from pathlib import Path
binding, command = json.loads(sys.argv[1]), json.loads(sys.argv[2])
def fingerprint():
    c = sqlite3.connect("file:/srv/cpdi/state/app.sqlite?mode=ro", uri=True)
    ids = [r[0] for r in c.execute("SELECT migration_id FROM schema_migration ORDER BY 1")]
    value = {"content_sha256": hashlib.sha256("\n".join(c.iterdump()).encode()).hexdigest(),
             "migrations": ids}
    c.close()
    return value
backup = Path(binding["backup_path"])
assert backup.is_file() and not backup.is_symlink(), "BACKUP_PATH"
assert hashlib.sha256(backup.read_bytes()).hexdigest() == binding["backup_sha256"], "BACKUP_HASH"
before = {k: binding[k] for k in ("content_sha256", "migrations")}
assert fingerprint() == before, "PRE_PROMOTION_STATE_CHANGED"
for path, digest in binding["inputs"].items():
    p = Path(path)
    assert p.is_file() and not p.is_symlink(), "PROMOTION_INPUT_PATH"
    assert hashlib.sha256(p.read_bytes()).hexdigest() == digest, "PROMOTION_INPUT_HASH"
subprocess.run(command, check=True)
state = fingerprint()
state["backup_sha256"] = hashlib.sha256(backup.read_bytes()).hexdigest()
activation = Path(binding["activation_path"])
state["activation_sha256"] = hashlib.sha256(activation.read_bytes()).hexdigest()
print("CPDI_PROMOTION_STATE_RESULT:" + json.dumps(state), flush=True)
"""


def promotion_result(release):
    job_name = release.plan["promotion_job"]
    job = kjson("get", "job", job_name)
    require(job["status"].get("succeeded") == 1, "PROMOTION_NOT_SUCCEEDED")
    pods = kjson("get", "pods", "-l", "job-name=" + job_name)["items"]
    require(
        len(pods) == 1
        and any(
            o.get("controller") and o["uid"] == job["metadata"]["uid"]
            for o in pods[0]["metadata"].get("ownerReferences", [])
        ),
        "PROMOTION_POD",
    )
    status = pods[0]["status"]["containerStatuses"]
    require(
        len(status) == 1
        and status[0]["state"]["terminated"]["exitCode"] == 0
        and status[0]["image"] == release.chain["dagster"]["reference"]
        and status[0]["imageID"].removeprefix("containerd://").split("@")[-1]
        == release.chain["dagster"]["config_digest"],
        "PROMOTION_IMAGE",
    )
    logs = kubectl("logs", "job/" + job_name).stdout

    def one(prefix):
        results = [
            json.loads(line.split(":", 1)[1])
            for line in logs.splitlines()
            if line.startswith(prefix + ":")
        ]
        require(len(results) == 1, "PROMOTION_RESULT:" + prefix)
        return results[0]

    receipt = one("CPDI_EXISTING_EVIDENCE_PROMOTION_RESULT")
    state = one("CPDI_PROMOTION_STATE_RESULT")
    require(
        receipt["status"] == "promoted"
        and receipt["new_release_id"] == release.release
        and receipt["old_release_id"] == release.prior
        and receipt["manifest_path"] == release.plan["expected_activation"]
        and receipt["release_identity_sha256"] == sha256_file(release.dir / "release-identity.json")
        and receipt["manifest_sha256"] == state["activation_sha256"],
        "PROMOTION_RECEIPT",
    )
    return job, state


def promote(args):
    from ops.kubernetes.snapshot_release.maintenance import assert_quiesced

    release = Release(
        args.snapshot, args.prior_identity, recovery_mode=getattr(args, "recovery_mode", "app-only")
    )
    base = plan_dir(release, args.plan_dir)
    assert_quiesced(release.dir, args.plan_dir)
    backup = backup_receipt(release, base, args.backup_receipt, args.max_backup_age_minutes)
    recovery.assert_restore_complete(release.dir, base)
    template = release.dir / "promotion-template.json"
    require(
        sha256_file(template) == release.plan["promotion_template_sha256"], "PROMOTION_TEMPLATE"
    )
    job = read_json(template)["job"]
    require(job["metadata"]["name"] == release.plan["promotion_job"], "PROMOTION_JOB_NAME")
    container = job["spec"]["template"]["spec"]["containers"][0]
    require(container["image"] == release.ref("dagster"), "PROMOTION_TEMPLATE_IMAGE")
    paired = release.recovery_mode == "app-catalog"
    binding = (
        recovery.pair_binding(backup, release.plan["expected_activation"])
        if paired
        else {
            k: backup[k] for k in ("backup_path", "backup_sha256", "content_sha256", "migrations")
        }
    )
    binding["inputs"] = {
        release.plan["provenance_dir"] + "/promote-existing-evidence.py": release.source["files"][
            "ops/kubernetes/promote-existing-evidence.py"
        ],
        release.plan["provenance_dir"] + "/release-identity.json": sha256_file(
            release.dir / "release-identity.json"
        ),
    }
    binding["activation_path"] = release.plan["expected_activation"]
    if paired:
        binding["expected_migrations"] = recovery.paired_migrations(release.source)
    container["args"] = [
        "python",
        "-c",
        recovery.helper_source() if paired else PROMOTION_GUARD,
        *(["promote"] if paired else []),
        json.dumps(binding),
        json.dumps(container["args"]),
    ]
    write_x(base / "promotion-job.json", job)
    for durable in (base / "promotion-job.json", base):
        fd = os.open(durable, os.O_RDONLY)
        os.fsync(fd)
        os.close(fd)
    # Exclusive manifest is also the mutation journal: uncertain outcomes require reconciliation.
    kubectl("create", "-f", "-", namespace=None, stdin=json.dumps(job))
    kubectl(
        "wait",
        "--for=condition=complete",
        "job/" + job["metadata"]["name"],
        "--timeout=600s",
        timeout=610,
    )
    retained, state = promotion_result(release)
    assert_quiesced(release.dir, args.plan_dir)
    if paired:
        require(
            state["backup_sha256"] == {k: v["backup_sha256"] for k, v in backup["stores"].items()},
            "PROMOTION_BACKUP_CHANGED",
        )
        require(
            {k: v["migration_sha256"] for k, v in state["stores"].items()}
            == recovery.paired_migrations(release.source),
            "PROMOTION_MIGRATIONS",
        )
    else:
        require(state["backup_sha256"] == backup["backup_sha256"], "PROMOTION_BACKUP_CHANGED")
        require(state["migrations"] == app_migrations(release.source), "PROMOTION_MIGRATIONS")
    write_x(
        base / "promotion-state.json",
        {
            "recovery_mode": release.recovery_mode,
            "release": release.release,
            "prior": release.prior,
            "job_uid": retained["metadata"]["uid"],
            "state": state,
            "backup_receipt": args.backup_receipt,
            "backup_receipt_sha256": sha256_file(release.dir / args.backup_receipt),
            "maintenance_receipt_sha256": sha256_file(base / "maintenance.json"),
            "rollout_plan_sha256": sha256_file(base / "rollout-plan.json"),
        },
    )
    print("PROMOTED_WHILE_QUIESCED")


def apply(args):
    from ops.kubernetes.snapshot_release.maintenance import assert_quiesced

    release = Release(
        args.snapshot, args.prior_identity, False, getattr(args, "recovery_mode", "app-only")
    )
    base = plan_dir(release, args.plan_dir)
    recovery.assert_restore_complete(release.dir, base)
    maintenance = assert_quiesced(release.dir, args.plan_dir)
    record = read_json(base / "rollout-plan.json")
    require(
        record["release"] == release.release and record["prior"] == release.prior, "PLAN_BINDING"
    )
    out = base / "rendered"
    for name, digest in record["rendered_sha256"].items():
        require(sha256_file(out / f"{name}.json") == digest, "RENDERED_CHANGED:" + name)
    backup = backup_receipt(release, base, args.backup_receipt)
    promoted = read_json(base / "promotion-state.json")
    job, state = promotion_result(release)
    require(
        promoted["release"] == release.release
        and promoted.get("recovery_mode", "app-only") == release.recovery_mode
        and promoted["prior"] == release.prior
        and promoted["job_uid"] == job["metadata"]["uid"]
        and promoted["state"] == state
        and promoted["backup_receipt"] == args.backup_receipt
        and promoted["backup_receipt_sha256"] == sha256_file(release.dir / args.backup_receipt)
        and promoted["maintenance_receipt_sha256"] == sha256_file(base / "maintenance.json")
        and promoted["rollout_plan_sha256"] == sha256_file(base / "rollout-plan.json"),
        "PROMOTION_STATE_BINDING",
    )
    paired = release.recovery_mode == "app-catalog"
    output, _ = run_helper(
        release,
        maintenance,
        base,
        "cpdi-fingerprint-" + release.release[4:16],
        recovery.helper_source() if paired else FINGERPRINT,
        [
            "fingerprint",
            json.dumps(recovery.pair_binding(backup, release.plan["expected_activation"])),
        ]
        if paired
        else [backup["backup_path"], release.plan["expected_activation"]],
    )
    now = json.loads(output)
    require(
        now == state
        and now["backup_sha256"]
        == (
            {k: v["backup_sha256"] for k, v in backup["stores"].items()}
            if paired
            else backup["backup_sha256"]
        ),
        "POST_PROMOTION_STATE_CHANGED",
    )
    maintenance = assert_quiesced(release.dir, args.plan_dir)
    patches = copy.deepcopy(record["patches"])
    expected_deployments = {}
    for name in ORDER:
        current = maintenance["live_deployments"][name]
        original = maintenance["deployments"][name]
        expected = copy.deepcopy(original["spec"])
        expected["replicas"] = 0
        require(current["spec"] == expected, "DEPLOYMENT_CHANGED_SINCE_QUIESCE:" + name)
        patch = patches["deployment/" + name]
        require(patch[0]["path"] == "/metadata/resourceVersion", "PATCH_CAS")
        patch[0]["value"] = current["metadata"]["resourceVersion"]
        patch.insert(1, {"op": "test", "path": "/spec/replicas", "value": 0})
        expected_deployments[name] = apply_patch(current, patch)["spec"]
    service = maintenance["live_services"]["api"]
    expected_service = copy.deepcopy(maintenance["services"]["api"]["spec"])
    expected_service["selector"] = maintenance["closed_selector"]
    require(service["spec"] == expected_service, "API_SERVICE_CHANGED_SINCE_QUIESCE")
    patches["service/api"][0]["value"] = service["metadata"]["resourceVersion"]
    expected_service = apply_patch(service, patches["service/api"])["spec"]
    present = [
        kubectl("get", kind, name, check=False).returncode == 0 for kind, name in CLAMD_OBJECTS
    ]
    require(
        all(present) if record["clamd_action"] == "unchanged" else not any(present),
        "CLAMD_CHANGED_SINCE_PLAN",
    )
    for identity, original in record["clamd_before"].items():
        kind, name = identity.split("/")
        current = kjson("get", kind, name)
        field = "data" if kind == "configmap" else "spec"
        require(
            current["metadata"]["uid"] == original["metadata"]["uid"]
            and current[field] == original[field],
            "CLAMD_DRIFT:" + identity,
        )
    journal_path = base / "rollout-progress.jsonl"
    with journal_path.open("x") as journal:

        def mutate(label, *command):
            journal.write(
                json.dumps({"requested_at": datetime.now(UTC).isoformat(), "step": label}) + "\n"
            )
            journal.flush()
            os.fsync(journal.fileno())
            result = kubectl(
                *command, namespace=None if command[0] == "create" else NS, check=False, timeout=120
            )
            if result.returncode != 0:
                journal.write(
                    json.dumps(
                        {
                            "step": label,
                            "status": "reconcile_required_do_not_retry",
                            "stderr": result.stderr.strip()[:500],
                        }
                    )
                    + "\n"
                )
                journal.flush()
                raise SystemExit("ROLLOUT_STEP_FAILED:" + label)
            journal.write(
                json.dumps(
                    {"step": label, "status": "acknowledged", "stdout": result.stdout.strip()[:300]}
                )
                + "\n"
            )
            journal.flush()
            print(label, result.stdout.strip(), flush=True)

        mutate(
            "configmap/cpdi-runtime",
            "patch",
            "configmap",
            "cpdi-runtime",
            "--type=json",
            "-p",
            json.dumps(patches["configmap/cpdi-runtime"]),
        )
        mutate(
            "service/api",
            "patch",
            "service",
            "api",
            "--type=json",
            "-p",
            json.dumps(patches["service/api"]),
        )
        if record["clamd_action"] == "create":
            mutate("clamd/create", "create", "--save-config", "-f", str(out / "clamd.json"))
        for name in ORDER:
            mutate(
                "deployment/" + name,
                "patch",
                "deployment",
                name,
                "--type=json",
                "-p",
                json.dumps(patches["deployment/" + name]),
            )
    write_x(
        base / "applied.json",
        {
            "recovery_mode": release.recovery_mode,
            "release": release.release,
            "deployment_specs": expected_deployments,
            "backup_receipt": args.backup_receipt,
            "backup_receipt_sha256": sha256_file(release.dir / args.backup_receipt),
            "service_spec": expected_service,
            "configmap_data": apply_patch(
                record["configmap_before"], record["patches"]["configmap/cpdi-runtime"]
            )["data"],
            "rollout_plan_sha256": sha256_file(base / "rollout-plan.json"),
            "maintenance_receipt_sha256": sha256_file(base / "maintenance.json"),
        },
    )
    print("ROLLOUT_PATCHED_AT_ZERO_NOT_YET_STARTED", flush=True)


def mutation_patch(journal, kind, current, field, value):
    """CAS a complete reviewed field; journal the intent before requesting mutation."""
    label = kind + "/" + current["metadata"]["name"]
    journal.write(json.dumps({"requested_at": datetime.now(UTC).isoformat(), "step": label}) + "\n")
    journal.flush()
    os.fsync(journal.fileno())
    patch = [
        {"op": "test", "path": "/metadata/uid", "value": current["metadata"]["uid"]},
        {
            "op": "test",
            "path": "/metadata/resourceVersion",
            "value": current["metadata"]["resourceVersion"],
        },
        {"op": "test", "path": "/" + field, "value": current[field]},
        {"op": "replace", "path": "/" + field, "value": value},
    ]
    result = kjson(
        "patch", kind, current["metadata"]["name"], "--type=json", "-p", json.dumps(patch)
    )
    require(result[field] == value, "PATCH_RESPONSE:" + label)
    journal.write(json.dumps({"step": label, "status": "acknowledged"}) + "\n")
    journal.flush()
    os.fsync(journal.fileno())


def start(args):
    from ops.kubernetes.snapshot_release.maintenance import assert_quiesced

    release = Release(
        args.snapshot, args.prior_identity, recovery_mode=getattr(args, "recovery_mode", "app-only")
    )
    base = plan_dir(release, args.plan_dir)
    recovery.assert_restore_complete(release.dir, base, rollback=args.rollback)
    maintenance = assert_quiesced(release.dir, args.plan_dir)
    filename = "rollback-restored.json" if args.rollback else "applied.json"
    receipt = read_json(base / filename)
    expected_release = release.prior if args.rollback else release.release
    require(
        receipt["release"] == expected_release
        and receipt.get("recovery_mode", "app-only") == release.recovery_mode
        and receipt["rollout_plan_sha256"] == sha256_file(base / "rollout-plan.json")
        and receipt["maintenance_receipt_sha256"] == sha256_file(base / "maintenance.json"),
        "START_BINDING",
    )
    cm = kjson("get", "configmap", "cpdi-runtime")
    require(
        cm["data"]["CPDI_RELEASE_ID"] == expected_release
        and cm["data"] == receipt["configmap_data"],
        "START_CONFIG",
    )
    for name in ORDER:
        require(
            maintenance["live_deployments"][name]["spec"] == receipt["deployment_specs"][name],
            "START_DEPLOYMENT_CHANGED:" + name,
        )
    with (base / ("rollback-start.jsonl" if args.rollback else "start.jsonl")).open("x") as journal:
        for name in ORDER:
            if name == "dagster-daemon":
                continue
            current = maintenance["live_deployments"][name]
            desired = copy.deepcopy(current["spec"])
            desired["replicas"] = maintenance["deployments"][name]["spec"]["replicas"]
            require(desired["replicas"] == 1, "START_REPLICA_COUNT")
            mutation_patch(journal, "deployment", current, "spec", desired)
    print("STARTED_BEHIND_MAINTENANCE_PRETRAFFIC_VERIFICATION_REQUIRED")


def rollback(args):
    from ops.kubernetes.snapshot_release.maintenance import assert_quiesced

    release = Release(
        args.snapshot, args.prior_identity, recovery_mode=getattr(args, "recovery_mode", "app-only")
    )
    base = plan_dir(release, args.plan_dir)
    maintenance = assert_quiesced(release.dir, args.plan_dir)
    backup = backup_receipt(release, base, args.backup_receipt)
    record = read_json(base / "rollout-plan.json")
    require(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", args.stamp), "RESTORE_STAMP")
    old_cm = record["configmap_before"]
    current_cm = kjson("get", "configmap", "cpdi-runtime")
    new_cm = apply_patch(old_cm, record["patches"]["configmap/cpdi-runtime"])
    require(
        current_cm["metadata"]["uid"] == old_cm["metadata"]["uid"]
        and current_cm["data"] in (old_cm["data"], new_cm["data"]),
        "ROLLBACK_CONFIG_DRIFT",
    )
    desired = {}
    for name in ORDER:
        old = maintenance["deployments"][name]
        newer = apply_patch(old, record["patches"]["deployment/" + name])
        prior_spec, next_spec = copy.deepcopy(old["spec"]), copy.deepcopy(newer["spec"])
        prior_spec["replicas"] = next_spec["replicas"] = 0
        require(
            maintenance["live_deployments"][name]["spec"] in (prior_spec, next_spec),
            "ROLLBACK_DEPLOYMENT_DRIFT:" + name,
        )
        desired[name] = prior_spec
    original_service = maintenance["services"]["api"]
    next_service = apply_patch(original_service, record["patches"]["service/api"])
    service_spec = copy.deepcopy(original_service["spec"])
    next_service_spec = copy.deepcopy(next_service["spec"])
    service_spec["selector"] = next_service_spec["selector"] = maintenance["closed_selector"]
    require(
        maintenance["live_services"]["api"]["spec"] in (service_spec, next_service_spec),
        "ROLLBACK_SERVICE_DRIFT",
    )
    paired = release.recovery_mode == "app-catalog"
    script, arguments = restore_program(release, base, backup, args)
    attempt = getattr(args, "restore_attempt", "initial")
    require(re.fullmatch(r"initial|retry[1-9]", attempt), "RESTORE_ATTEMPT")
    require(
        (attempt != "initial") == getattr(args, "resume_restore", False), "RESTORE_RETRY_EXPLICIT"
    )
    if paired:
        recovery.begin_restore(release, base, json.loads(arguments[1]))
    output, helper = run_helper(
        release,
        maintenance,
        base,
        "cpdi-restore-" + release.release[4:16] + ("-" + attempt if paired else ""),
        script,
        arguments,
    )
    lines = (
        [line for line in output.splitlines() if line.startswith("CPDI_APP_STATE_RESTORE_RESULT:")]
        if not paired
        else [output]
    )
    require(len(lines) == 1, "RESTORE_RESULT")
    restored = json.loads(lines[0] if paired else lines[0].split(":", 1)[1])
    require(
        restored["status"] == "restored"
        and (
            restored["stores"]
            == {
                name: {k: record[k] for k in ("content_sha256", "migration_sha256")}
                for name, record in backup["stores"].items()
            }
            and restored["lake"] == backup["lake"]
            and restored["generation_files"] == backup["generation_files"]
            if paired
            else restored["migrations"] == release.prior_migrations
        ),
        "RESTORE_MIGRATIONS",
    )
    maintenance = assert_quiesced(release.dir, args.plan_dir)
    progress = base / "rollback-progress.jsonl"
    if paired and args.resume_restore and progress.exists():
        # Retain the original journal, including an uncertain last request. Fresh
        # whole-field CAS below accepts only the known prior/new configurations.
        require(progress.is_file() and not progress.is_symlink(), "ROLLBACK_JOURNAL_PATH")
    with progress.open("a" if paired and args.resume_restore else "x") as journal:
        # Re-read CAS inputs after the helper; every earlier check must still hold.
        cm = kjson("get", "configmap", "cpdi-runtime")
        require(
            cm["metadata"]["resourceVersion"] == current_cm["metadata"]["resourceVersion"],
            "ROLLBACK_CONFIG_CHANGED",
        )
        mutation_patch(journal, "configmap", cm, "data", old_cm["data"])
        service = maintenance["live_services"]["api"]
        require(service["spec"] in (service_spec, next_service_spec), "ROLLBACK_SERVICE_CHANGED")
        mutation_patch(journal, "service", service, "spec", service_spec)
        for name in ORDER:
            current = maintenance["live_deployments"][name]
            # Whole-spec and current resource-version tests reject unrelated drift.
            original = read_json(base / "maintenance.json")["deployments"][name]
            newer = apply_patch(original, record["patches"]["deployment/" + name])["spec"]
            newer["replicas"] = 0
            require(current["spec"] in (desired[name], newer), "ROLLBACK_DEPLOYMENT_CHANGED")
            mutation_patch(journal, "deployment", current, "spec", desired[name])
    recovery.durable_new(
        base / "rollback-restored.json",
        {
            "status": "restored",
            "recovery_mode": release.recovery_mode,
            **(
                {
                    "paired_restore_intent_sha256": sha256_file(
                        base / "paired-restore-intent.json"
                    ),
                    "restored_pair": restored,
                }
                if paired
                else {}
            ),
            "release": release.prior,
            "failed_release": release.release,
            "deployment_specs": desired,
            "configmap_data": old_cm["data"],
            "backup_receipt": args.backup_receipt,
            "backup_receipt_sha256": sha256_file(release.dir / args.backup_receipt),
            "maintenance_receipt_sha256": sha256_file(base / "maintenance.json"),
            "rollout_plan_sha256": sha256_file(base / "rollout-plan.json"),
            **helper,
        },
    )
    print("RESTORED_PRIOR_AT_ZERO_PRETRAFFIC_START_REQUIRED")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("plan", help="read-only")
    p.add_argument("--allow-missing-scans", action="store_true", help="trial only")
    a = sub.add_parser("apply", help="MUTATING: patch runtime at zero replicas")
    a.add_argument("--i-have-reviewed-kubectl-diff", action="store_true", required=True)
    m = sub.add_parser("promote", help="MUTATING: guarded promotion after quiesced backup")
    m.add_argument("--max-backup-age-minutes", type=int, default=30)
    r = sub.add_parser("restore-job", help="render a recovery Job during verified quiescence")
    r.add_argument("--stamp", required=True)
    b = sub.add_parser(
        "rollback", help="MUTATING: restore prior database and templates behind maintenance"
    )
    b.add_argument("--stamp", required=True)
    b.add_argument(
        "--resume-restore",
        action="store_true",
        help="reconcile the same paired restore intent after an interrupted attempt",
    )
    b.add_argument("--restore-attempt", default="initial", help="initial or retry1 through retry9")
    t = sub.add_parser("start", help="MUTATING: start four runtimes behind maintenance")
    t.add_argument("--rollback", action="store_true")
    for command in (a, m, r, b):
        command.add_argument("--backup-receipt", default="app-state-backup.json")
    for command in (p, a, m, r, b, t):
        command.add_argument("--prior-identity", required=True)
        command.add_argument("--snapshot", required=True)
        command.add_argument("--plan-dir", default="plan")
        command.add_argument("--recovery-mode", choices=recovery.MODES, default="app-only")
    args = parser.parse_args()
    if args.mode == "promote":
        require(1 <= args.max_backup_age_minutes <= 60, "BACKUP_AGE_BOUND")
    {
        "plan": plan,
        "apply": apply,
        "promote": promote,
        "restore-job": restore_job,
        "start": start,
        "rollback": rollback,
    }[args.mode](args)


if __name__ == "__main__":
    sys.exit(main())
