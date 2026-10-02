"""Read-only, receipt-bound acceptance before or after reopening a frozen release.

Never creates cases, documents, layers or source results. Checks:
  * five CPDI Deployments plus clamd Ready after traffic opens; pretraffic keeps
    the daemon at zero with no remaining pods. The others need one owned pod,
    every container Ready, restart counts reported, imageID == OCI config digest
    from <snapshot>/oci-runtime-identity.json (api AND api-internal),
  * ConfigMap release/activation/callback/new keys; Service api ports 8000+8001
    with both ports in the Endpoints after opening, no endpoints before opening,
  * in the api container: /health/ready (release id), app.sqlite migrations match
    the frozen context inventory
    and checksums equal /app/migrations/app (read-only),
    activation manifest hash == promotion receipt, clamd PING -> PONG over a raw
    Python socket to CPDI_CLAMD_HOST:CPDI_CLAMD_PORT,
  * in api-internal: /internal/health/details; from dagster-code: callback reachable
    via the verified API pod IP pretraffic and Service after opening. Every running
    Dagster pod must have the same activation hash,
  * web pod /healthz; NetworkPolicy: web pod must NOT reach clamd:3310,
  * posttraffic LAN ingress: application shell, /health/ready, public BFF readiness,
    /api/cpdi-geo?view=manifest|layers (geo catalog via the core API),
    /api/cpdi-counterparty fails closed (401 PORTAL_SESSION_REQUIRED).
Pretraffic verifies the web shell/static manifest in-pod and API reachability from
the web pod. The complete BFF/ingress journey remains a distinct posttraffic gate.
Explicit rollback verifies the prior context and backed-up activation identity.
Writes release-verification-<phase>-<UTC>.json under the plan (exclusive create).
"""

# ruff: noqa: S603, S607, S310 -- operator tools; explicit HTTP(S) origin checked before use.

import argparse
import ipaddress
import json
import re
import subprocess
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from ops.kubernetes.snapshot_release import recovery
from ops.kubernetes.snapshot_release.common import (
    app_migrations,
    file_hash,
    read_json,
    snapshot_directory,
)
from ops.kubernetes.snapshot_release.maintenance import DEPLOYMENTS, assert_closed
from ops.kubernetes.snapshot_release.rollout import Release, backup_receipt
from ops.kubernetes.snapshot_release.verify_oci_chain import Snapshot, context_check

NS = "cpdi"
EXPECTED = {
    "cpdi-api": ("pegasus", {"api": "api", "api-internal": "api"}),
    "dagster-code": ("pegasus", {"dagster-code": "dagster"}),
    "dagster-daemon": ("pegasus", {"dagster-daemon": "dagster"}),
    "dagster-web": ("pegasus", {"dagster-web": "dagster"}),
    "cpdi-web": ("thinker", {"web": "web"}),
    "clamd": ("thinker", {"clamd": None}),
}
NEW_KEYS = {
    "CPDI_BUYER_DISCOVERY_ENABLED": "true",
    "CPDI_CITY_GEO_ROOT": "/srv/cpdi/work/geo",
    "CPDI_DOCUMENT_STORE_LOCAL_ROOT": "/srv/cpdi/work/tenant-documents",
    "CPDI_CLAMD_HOST": "clamd.cpdi.svc.cluster.local",
    "CPDI_CLAMD_PORT": "3310",
    "INTERNAL_CALLBACK_URL": "http://api:8001",
}

IN_API = r"""
import hashlib, json, os, socket, sqlite3, sys, urllib.error, urllib.request
from pathlib import Path


def get(url):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=10).read())
    except urllib.error.HTTPError as error:  # 503 bodies carry the safe codes
        return json.loads(error.read())


out = {}
ready = get("http://127.0.0.1:8000/health/ready")
out["ready"] = {
    "ready": ready["ready"],
    "release_id": ready["release_id"],
    "safe_codes": ready["safe_codes"],
    "degraded": ready["degraded_features"],
}
expected = {
    p.name.split("__", 1)[0]: hashlib.sha256(p.read_bytes()).hexdigest()
    for p in sorted(Path("/app/migrations/app").glob("p05_*.sql"))
}
c = sqlite3.connect("file:/srv/cpdi/state/app.sqlite?mode=ro", uri=True)
actual = dict(c.execute("SELECT migration_id, sha256 FROM schema_migration"))
c.close()
out["migrations"] = {
    "count": len(actual),
    "first": min(actual),
    "last": max(actual),
    "match_image_checksums": actual == expected,
}
p = Path(sys.argv[1])
out["activation_sha256"] = (
    hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() and not p.is_symlink() else None
)


def clamd(command):
    try:
        s = socket.create_connection(
            (os.environ["CPDI_CLAMD_HOST"], int(os.environ["CPDI_CLAMD_PORT"])), timeout=5
        )
        s.settimeout(10)
        s.sendall(b"z" + command + b"\0")
        reply = s.recv(256)
        s.close()
        return reply.split(b"\0", 1)[0].decode()[:80]
    except OSError as error:
        return "ERROR:" + type(error).__name__


out["clamd_ping"] = clamd(b"PING")
out["clamd_version"] = clamd(b"VERSION")
geo = Path(os.environ.get("CPDI_CITY_GEO_ROOT", ""))
out["geo_root"] = {
    "path": str(geo),
    "exists": geo.is_dir(),
    "layers": sorted(x.name for x in geo.iterdir() if x.is_dir() and not x.name.startswith("."))
    if geo.is_dir()
    else [],
}
print(json.dumps(out))
"""
IN_INTERNAL = r"""
import json, urllib.error, urllib.request

try:
    d = json.loads(
        urllib.request.urlopen("http://127.0.0.1:8001/internal/health/details", timeout=10).read()
    )
except urllib.error.HTTPError as error:
    d = json.loads(error.read())
print(
    json.dumps(
        {
            "startup": d["startup"]["status"],
            "ready": d["readiness"]["ready"],
            "release_id": d["live"]["release_id"],
            "safe_codes": d["readiness"]["safe_codes"],
        }
    )
)
"""
IN_DAGSTER = r"""
import hashlib, json, os, sys, urllib.request
from pathlib import Path

p = Path(sys.argv[1])
out = {
    "activation_sha256": hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None,
    "callback_url": os.environ.get("INTERNAL_CALLBACK_URL"),
}
if len(sys.argv) > 2:
    r = urllib.request.urlopen(
        sys.argv[2] + "/internal/health/details", timeout=10
    )
    out["internal_reachable"] = r.status
print(json.dumps(out))
"""
IN_WEB = (
    "const net=require('node:net');(async()=>{const h=await fetch('http://127.0.0.1:3000/healthz');"
    "const body=await h.text();"
    "const s=net.connect({host:'clamd.cpdi.svc.cluster.local',port:3310});"
    "const r=await new Promise(res=>{const t=setTimeout(()=>{s.destroy();res('timeout')},4000);"
    "s.on('connect',()=>{clearTimeout(t);s.destroy();res('connected')});"
    "s.on('error',e=>{clearTimeout(t);res('error:'+e.code)})});"
    "console.log(JSON.stringify({healthz_status:h.status,healthz:body,clamd_from_web:r}))})()"
)

IN_WEB_PRETRAFFIC = r"""
(async()=>{
  const local='http://127.0.0.1:3000';
  const shell=await fetch(local+'/',{signal:AbortSignal.timeout(10000)});
  const html=await shell.text();
  const manifest=await fetch(local+'/api/cpdi-geo?view=manifest',
    {signal:AbortSignal.timeout(30000)});
  const ready=await fetch(process.argv[1]+'/health/ready',
    {signal:AbortSignal.timeout(10000)});
  const token=process.env.CPDI_PUBLIC_READ_BEARER;
  if(!token) throw new Error('PUBLIC_READ_CREDENTIAL_UNAVAILABLE');
  const catalog=await fetch(process.argv[1]+'/v1/geo/catalog',
    {signal:AbortSignal.timeout(30000),redirect:'error',
     headers:{Authorization:'Bearer '+token,'X-Purpose-Code':'public_geo_analytics'}});
  console.log(JSON.stringify({
    shell_status:shell.status,
    shell_is_html:shell.headers.get('content-type')?.startsWith('text/html'),
    shell_has_app:html.includes('<div id="app"'),
    manifest_status:manifest.status,manifest:await manifest.json(),
    ready_status:ready.status,ready:await ready.json(),
    catalog_status:catalog.status,catalog:await catalog.json()
  }));
})().catch(()=>{console.error('PRETRAFFIC_PROBE_FAILED');process.exit(1)});
"""


def kubectl(*args, timeout=120):
    return subprocess.run(
        ["kubectl", "-n", NS, *args], capture_output=True, text=True, check=True, timeout=timeout
    ).stdout


def kjson(*args):
    return json.loads(kubectl(*args, "-o", "json"))


def lan(base, path):
    try:
        with urllib.request.urlopen(
            urllib.request.Request(base + path, headers={"Accept": "application/json"}), timeout=30
        ) as response:
            return response.status, json.loads(response.read(5_000_000) or b"null")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read(100_000) or b"null")
        except ValueError:
            return error.code, None


def deployment_check(deployment, pods, node, containers, chain, *, stopped=False):
    """Require observed rollout, one owned Ready pod, and exact OCI runtime identity."""
    detail = {"pods": len(pods), "expected_replicas": 0 if stopped else 1}
    if (
        deployment is None
        or deployment["status"].get("observedGeneration") != deployment["metadata"]["generation"]
    ):
        return False, detail
    if stopped:
        return (
            deployment["spec"].get("replicas") == 0
            and all(
                deployment["status"].get(key, 0) == 0
                for key in ("replicas", "readyReplicas", "updatedReplicas", "availableReplicas")
            )
            and not pods,
            detail,
        )
    if not (
        deployment["spec"].get("replicas")
        == deployment["status"].get("readyReplicas")
        == deployment["status"].get("updatedReplicas")
        == deployment["status"].get("replicas")
        == 1
        and len(pods) == 1
    ):
        return False, detail
    pod = pods[0]
    statuses = {s["name"]: s for s in pod["status"].get("containerStatuses", [])}
    images = {c["name"]: c["image"] for c in pod["spec"]["containers"]}
    expected_images = {
        c["name"]: c["image"] for c in deployment["spec"]["template"]["spec"]["containers"]
    }
    detail.update(
        node=pod["spec"].get("nodeName"),
        pod_uid=pod["metadata"].get("uid"),
        restarts={k: s["restartCount"] for k, s in statuses.items()},
        image_ids={k: s["imageID"] for k, s in statuses.items()},
    )
    ok = (
        not pod["metadata"].get("deletionTimestamp")
        and pod["status"].get("phase") == "Running"
        and pod["spec"].get("nodeName") == node
        and set(statuses) == set(containers) == set(images)
        and images == expected_images
        and all(s.get("ready") and "running" in s.get("state", {}) for s in statuses.values())
    )
    for container, service in containers.items():
        if container not in images or container not in statuses:
            return False, detail
        if service is None:
            ok = ok and bool(re.fullmatch(r".+@sha256:[a-f0-9]{64}", images[container]))
        else:
            record = chain[service]
            ok = (
                ok
                and images[container] == record["reference"]
                and statuses[container]["imageID"].removeprefix("containerd://").split("@")[-1]
                == record["config_digest"]
            )
    return ok, detail


def resource_versions(deployments):
    return {name: deployments[name]["metadata"]["resourceVersion"] for name in DEPLOYMENTS}


def pod_origin(pod, port):
    address = ipaddress.ip_address(pod["status"]["podIP"])
    host = f"[{address}]" if address.version == 6 else str(address)
    return f"http://{host}:{port}"


def owned_by_deployment(pod, deployment, replicasets):
    owners = [
        owner
        for owner in pod["metadata"].get("ownerReferences", [])
        if owner.get("controller") is True
    ]
    if len(owners) != 1 or owners[0].get("kind") != "ReplicaSet":
        return False
    replica = replicasets.get(owners[0]["name"])
    if replica is None or replica["metadata"]["uid"] != owners[0]["uid"]:
        return False
    parents = [
        owner
        for owner in replica["metadata"].get("ownerReferences", [])
        if owner.get("controller") is True
    ]
    return (
        len(parents) == 1
        and parents[0].get("kind") == "Deployment"
        and parents[0].get("uid") == deployment["metadata"]["uid"]
    )


def verification_inputs(
    snapshot, plan_dir, prior_identity, phase, rollback=False, recovery_mode="app-only"
):
    release = Release(snapshot, prior_identity, recovery_mode=recovery_mode)
    rollout_plan = read_json(snapshot / plan_dir / "rollout-plan.json")
    recovery.check_plan(release, snapshot / plan_dir)
    recovery.assert_restore_complete(snapshot, snapshot / plan_dir, rollback=rollback)
    if rollout_plan["release"] != release.release or rollout_plan["prior"] != release.prior:
        raise ValueError("ROLLOUT_PLAN_BINDING")
    if phase == "pretraffic":
        assert_closed(snapshot, plan_dir)
    else:
        reopened = read_json(snapshot / plan_dir / "maintenance-reopened.json")
        target = release.prior if rollback else release.release
        if reopened["status"] != "traffic_reopened" or reopened["release"] != target:
            raise ValueError("TRAFFIC_NOT_REOPENED")
    return release


def target_context(frozen, base, prior_identity, rollback):
    """Bind accepted state to the selected applied/restore and backup receipts."""
    target = frozen.prior if rollback else frozen.release
    applied = read_json(base / ("rollback-restored.json" if rollback else "applied.json"))
    hashes = {
        "rollout_plan_sha256": file_hash(base / "rollout-plan.json"),
        "maintenance_receipt_sha256": file_hash(base / "maintenance.json"),
    }
    if applied["release"] != target or any(applied.get(key) != val for key, val in hashes.items()):
        raise ValueError("APPLIED_RECEIPT_BINDING")
    if applied.get("recovery_mode", "app-only") != recovery.mode_of(frozen):
        raise ValueError("APPLIED_RECOVERY_MODE")
    backup = backup_receipt(frozen, base, applied["backup_receipt"])
    if applied["backup_receipt_sha256"] != file_hash(frozen.dir / applied["backup_receipt"]):
        raise ValueError("BACKUP_RECEIPT_CHANGED")
    if rollback:
        prior = Snapshot(snapshot_directory(Path(prior_identity).parent))
        verified = context_check(prior)
        chain = read_json(Path(prior_identity))
        if prior.release != target or any(
            record["archived_file_manifest_sha256"] != verified["archived_file_manifest_sha256"]
            or record["context_sha256"] != prior.context
            or record["release_id"] != target
            for record in chain.values()
        ):
            raise ValueError("PRIOR_CONTEXT_BINDING")
        return (
            prior.source,
            chain,
            target,
            frozen.plan["prior_activation_manifest"],
            backup["prior_activation_sha256"],
            applied,
        )
    promoted = read_json(base / "promotion-state.json")
    if (
        promoted["release"] != target
        or promoted["prior"] != frozen.prior
        or any(promoted.get(key) != val for key, val in hashes.items())
        or promoted["backup_receipt"] != applied["backup_receipt"]
        or promoted["backup_receipt_sha256"] != applied["backup_receipt_sha256"]
        or promoted.get("recovery_mode", "app-only") != recovery.mode_of(frozen)
        or promoted["state"]["backup_sha256"]
        != (
            {k: v["backup_sha256"] for k, v in backup["stores"].items()}
            if recovery.mode_of(frozen) == "app-catalog"
            else backup["backup_sha256"]
        )
        or not re.fullmatch(r"[a-f0-9]{64}", promoted["state"]["activation_sha256"])
    ):
        raise ValueError("PROMOTION_RECEIPT_BINDING")
    return (
        frozen.source,
        frozen.chain,
        target,
        frozen.plan["expected_activation"],
        promoted["state"]["activation_sha256"],
        applied,
    )


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--snapshot", required=True, help="absolute frozen snapshot directory")
    parser.add_argument("--plan-dir", default="plan")
    parser.add_argument("--recovery-mode", choices=recovery.MODES, default="app-only")
    parser.add_argument("--phase", choices=("pretraffic", "posttraffic"), required=True)
    parser.add_argument("--prior-oci-identity", required=True)
    parser.add_argument(
        "--rollback", action="store_true", help="verify the explicitly restored prior release"
    )
    parser.add_argument("--lan", help="explicit HTTP(S) ingress origin; posttraffic only")
    args = parser.parse_args()
    require_name = re.fullmatch(r"plan(-retry[1-9])?", args.plan_dir)
    if not require_name:
        raise SystemExit("ARGS_INVALID")
    origin = urlsplit(args.lan or "")
    if args.phase == "posttraffic" and (
        origin.scheme not in {"http", "https"}
        or not origin.hostname
        or origin.username
        or origin.password
        or origin.path
        or origin.query
        or origin.fragment
    ):
        raise SystemExit("LAN_ORIGIN_INVALID")
    if args.phase == "pretraffic" and args.lan:
        raise SystemExit("PRETRAFFIC_LAN_PROBES_FORBIDDEN")
    snapshot = snapshot_directory(args.snapshot)
    frozen = verification_inputs(
        snapshot,
        args.plan_dir,
        args.prior_oci_identity,
        args.phase,
        args.rollback,
        args.recovery_mode,
    )
    source, chain, release, activation, manifest_sha, applied = target_context(
        frozen, snapshot / args.plan_dir, args.prior_oci_identity, args.rollback
    )
    migration_ids = app_migrations(source)
    if release != source["release_id"]:
        raise SystemExit("FROZEN_RELEASE_INVALID")
    checks, failures = {}, []

    def check(name, ok, detail):
        checks[name] = {"status": "pass" if ok else "fail", "detail": detail}
        if not ok:
            failures.append(name)

    deployments = {d["metadata"]["name"]: d for d in kjson("get", "deployments")["items"]}
    replicasets = {r["metadata"]["name"]: r for r in kjson("get", "replicasets")["items"]}
    pods = [
        p
        for p in kjson("get", "pods")["items"]
        if p["metadata"].get("labels", {}).get("app.kubernetes.io/name") in EXPECTED
    ]
    pod_names = {}
    own_pods = {}
    for name, (node, containers) in EXPECTED.items():
        d = deployments.get(name)
        own = [p for p in pods if p["metadata"]["labels"]["app.kubernetes.io/name"] == name]
        stopped = args.phase == "pretraffic" and name == "dagster-daemon"
        ok, detail = deployment_check(d, own, node, containers, chain, stopped=stopped)
        if name in DEPLOYMENTS and d is not None:
            expected_spec = {**applied["deployment_specs"][name], "replicas": 0 if stopped else 1}
            ok = ok and d["spec"] == expected_spec
        if own and d is not None:
            ok = ok and all(owned_by_deployment(p, d, replicasets) for p in own)
        if ok and not stopped:
            pod_names[name] = own[0]["metadata"]["name"]
            own_pods[name] = own[0]
        check("deployment/" + name, ok, detail)

    config = kjson("get", "configmap", "cpdi-runtime")
    cm = config["data"]
    check(
        "configmap",
        cm == applied["configmap_data"]
        and cm.get("CPDI_RELEASE_ID") == release
        and cm.get("CPDI_API_ACTIVATION_FILE") == activation
        and all(cm.get(k) == v for k, v in NEW_KEYS.items()),
        {k: cm.get(k) for k in ("CPDI_RELEASE_ID", "CPDI_API_ACTIVATION_FILE", *NEW_KEYS)},
    )
    service = kjson("get", "service", "api")
    endpoints = kjson("get", "endpoints", "api")
    ports = sorted((p["name"], p["port"]) for p in service["spec"]["ports"])
    ep_ports = sorted(
        {(p["name"], p["port"]) for s in endpoints.get("subsets", []) for p in s.get("ports", [])}
    )
    endpoint_ok = (
        not endpoints.get("subsets")
        if args.phase == "pretraffic"
        else ep_ports == [("http", 8000), ("internal", 8001)]
        and all(s.get("addresses") for s in endpoints.get("subsets", []))
    )
    check(
        "service/api",
        ports == [("http", 8000), ("internal", 8001)] and endpoint_ok,
        {"ports": ports, "endpoint_ports": ep_ports},
    )

    if "cpdi-api" in pod_names:
        if args.recovery_mode == "app-catalog":
            backup = backup_receipt(frozen, snapshot / args.plan_dir, applied["backup_receipt"])
            binding = {
                "migrations": recovery.paired_migrations(source),
                "lake": backup["lake"],
                "lake_runtime_sha256": backup["lake_runtime_sha256"],
                "generation_files": backup["generation_files"],
                "require_unchanged_lake": args.phase == "pretraffic",
            }
            # Prior/new startup may write legitimate app/catalog audit state.
            # Pretraffic checks migrations and the untouched lake, not old rows.
            paired = json.loads(
                kubectl(
                    "exec",
                    pod_names["cpdi-api"],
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
            check(
                "recovery/paired_state",
                paired
                == {
                    "status": "pass",
                    "recovery_mode": "app-catalog",
                    "lake": backup["lake"] if args.phase == "pretraffic" else None,
                    "lake_unchanged_required": args.phase == "pretraffic",
                    "generation_files": backup["generation_files"],
                },
                paired,
            )
        api = json.loads(
            kubectl(
                "exec", pod_names["cpdi-api"], "-c", "api", "--", "python", "-c", IN_API, activation
            )
        )
        check(
            "api/health_ready",
            api["ready"]["ready"] is True and api["ready"]["release_id"] == release,
            api["ready"],
        )
        m = api["migrations"]
        check(
            "api/migrations_match_frozen_context",
            m
            == {
                "count": len(migration_ids),
                "first": migration_ids[0],
                "last": migration_ids[-1],
                "match_image_checksums": True,
            },
            m,
        )
        check(
            "api/activation_manifest",
            api["activation_sha256"] == manifest_sha and manifest_sha is not None,
            {"sha256": api["activation_sha256"]},
        )
        check(
            "api/clamd_ping",
            api["clamd_ping"] == "PONG",
            {"reply": api["clamd_ping"], "version": api["clamd_version"]},
        )
        checks["api/geo_root"] = {"status": "info", "detail": api["geo_root"]}
        internal = json.loads(
            kubectl(
                "exec",
                pod_names["cpdi-api"],
                "-c",
                "api-internal",
                "--",
                "python",
                "-c",
                IN_INTERNAL,
            )
        )
        check(
            "api-internal/health",
            internal["ready"] is True and internal["release_id"] == release,
            internal,
        )
    for index, name in enumerate(("dagster-code", "dagster-daemon", "dagster-web")):
        if name in pod_names:
            extra = []
            if index == 0:
                if args.phase == "pretraffic":
                    if "cpdi-api" not in own_pods:
                        check("dagster-code/internal_probe", False, "API_POD_NOT_VERIFIED")
                        continue
                    extra = [pod_origin(own_pods["cpdi-api"], 8001)]
                else:
                    extra = ["http://api:8001"]
            result = json.loads(
                kubectl(
                    "exec", pod_names[name], "--", "python", "-c", IN_DAGSTER, activation, *extra
                )
            )
            ok = (
                result["activation_sha256"] == manifest_sha
                and result["callback_url"] == "http://api:8001"
            )
            if extra:
                ok = ok and result.get("internal_reachable") == 200
            check(name + "/activation_and_callback", ok, result)
    if "cpdi-web" in pod_names:
        web = json.loads(kubectl("exec", pod_names["cpdi-web"], "--", "node", "-e", IN_WEB))
        check(
            "web/healthz",
            web["healthz_status"] == 200 and json.loads(web["healthz"]) == {"ready": True},
            web,
        )
        check(
            "networkpolicy/clamd_denies_web",
            web["clamd_from_web"] in {"timeout", "error:ETIMEDOUT", "error:ECONNREFUSED"}
            and checks.get("api/clamd_ping", {}).get("status") == "pass",
            {
                "result": web["clamd_from_web"],
                "api_reachability_verified": checks.get("api/clamd_ping", {}).get("status")
                == "pass",
            },
        )

    if args.phase == "pretraffic":
        if "cpdi-web" in pod_names and "cpdi-api" in own_pods:
            probe = json.loads(
                kubectl(
                    "exec",
                    pod_names["cpdi-web"],
                    "--",
                    "node",
                    "-e",
                    IN_WEB_PRETRAFFIC,
                    pod_origin(own_pods["cpdi-api"], 8000),
                )
            )
            check(
                "pretraffic/web_app_shell",
                probe["shell_status"] == 200
                and probe["shell_is_html"] is True
                and probe["shell_has_app"] is True,
                {"status": probe["shell_status"]},
            )
            check(
                "pretraffic/web_geo_manifest",
                probe["manifest_status"] == 200
                and probe["manifest"].get("version") == "geo-review/1",
                {"status": probe["manifest_status"]},
            )
            check(
                "pretraffic/web_to_api_ready",
                probe["ready_status"] == 200
                and probe["ready"].get("ready") is True
                and probe["ready"].get("release_id") == release,
                {"status": probe["ready_status"]},
            )
            check(
                "pretraffic/web_to_api_geo",
                probe["catalog_status"] == 200 and isinstance(probe["catalog"].get("layers"), list),
                {
                    "status": probe["catalog_status"],
                    "layers": [item.get("layer_id") for item in probe["catalog"].get("layers", [])],
                    "unavailable": [
                        (item.get("layer_id"), item.get("code"))
                        for item in probe["catalog"].get("unavailable", [])
                    ],
                },
            )
        checks["lan/ingress_and_bff"] = {
            "status": "deferred",
            "detail": "Traffic is closed; BFF and ingress probes require posttraffic acceptance.",
        }
        final = assert_closed(snapshot, args.plan_dir)
        check(
            "maintenance/fences_unchanged",
            resource_versions(deployments) == resource_versions(final["live_deployments"]),
            {"phase": "closed"},
        )
    else:
        # The ingress sends the /health prefix to the API, so the web server's /healthz is
        # checked in the pod above; over the LAN the web serves the application shell.
        with urllib.request.urlopen(
            urllib.request.Request(args.lan + "/", headers={"Accept": "text/html"}), timeout=30
        ) as response:
            shell = response.read(1_000_000).decode("utf-8", "replace")
            check(
                "lan/web_app_shell",
                response.status == 200
                and '<div id="app"' in shell
                and response.headers.get_content_type() == "text/html",
                {"status": response.status},
            )
        status, body = lan(args.lan, "/health/ready")
        check(
            "lan/api_health_ready",
            status == 200 and body["release_id"] == release,
            {"status": status},
        )
        status, body = lan(args.lan, "/api/cpdi-public?path=/health/ready")
        check(
            "lan/bff_public_ready",
            status == 200 and body.get("release_id") == release,
            {"status": status},
        )
        status, body = lan(args.lan, "/api/cpdi-geo?view=manifest")
        check(
            "lan/bff_geo_manifest",
            status == 200 and body.get("version") == "geo-review/1",
            {"status": status},
        )
        status, body = lan(args.lan, "/api/cpdi-geo?view=layers")
        check(
            "lan/bff_geo_catalog",
            status == 200 and isinstance(body.get("layers"), list),
            {
                "status": status,
                "layers": [x.get("layer_id") for x in (body or {}).get("layers", [])],
                "unavailable": [
                    (x.get("layer_id"), x.get("code")) for x in (body or {}).get("unavailable", [])
                ],
            },
        )
        status, body = lan(args.lan, "/api/cpdi-counterparty?path=/v1/submissions/current")
        check("lan/bff_counterparty_fail_closed", status == 401, {"status": status, "body": body})

    final_config = kjson("get", "configmap", "cpdi-runtime")
    final_deployments = {d["metadata"]["name"]: d for d in kjson("get", "deployments")["items"]}
    check(
        "runtime/unchanged_during_verification",
        resource_versions(deployments) == resource_versions(final_deployments)
        and config["metadata"]["resourceVersion"] == final_config["metadata"]["resourceVersion"],
        {"configmap_resource_version": final_config["metadata"]["resourceVersion"]},
    )

    receipt = {
        "recovery_mode": args.recovery_mode,
        **(
            {
                "paired_recovery": {
                    "backup_receipt": applied["backup_receipt"],
                    "backup_receipt_sha256": file_hash(snapshot / applied["backup_receipt"]),
                    "binding": binding,
                }
            }
            if args.recovery_mode == "app-catalog" and "cpdi-api" in pod_names
            else {}
        ),
        "status": "pass" if not failures else "fail",
        "failures": failures,
        "release_id": release,
        "prior_release_id": frozen.release if args.rollback else frozen.prior,
        "phase": args.phase,
        "rollback": args.rollback,
        "rollout_plan_sha256": file_hash(snapshot / args.plan_dir / "rollout-plan.json"),
        "maintenance_receipt_sha256": file_hash(snapshot / args.plan_dir / "maintenance.json"),
        "deployment_resource_versions": resource_versions(final_deployments),
        "pod_uids": {
            name: pod["metadata"]["uid"] for name, pod in own_pods.items() if name in DEPLOYMENTS
        },
        "pod_nodes": {
            name: pod["spec"]["nodeName"] for name, pod in own_pods.items() if name in DEPLOYMENTS
        },
        "pod_image_ids": {
            name: {item["name"]: item["imageID"] for item in pod["status"]["containerStatuses"]}
            for name, pod in own_pods.items()
            if name in DEPLOYMENTS
        },
        "configmap_resource_version": final_config["metadata"]["resourceVersion"],
        "checked_at": datetime.now(UTC).isoformat(),
        "checks": checks,
        "synthetic_writes": False,
    }
    path = (
        snapshot
        / args.plan_dir
        / f"release-verification-{args.phase}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}.json"
    )
    with path.open("x") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")
    print(
        json.dumps(
            {"status": receipt["status"], "failures": failures, "receipt": str(path)}, indent=2
        )
    )
    raise SystemExit(0 if not failures else 1)


if __name__ == "__main__":
    main()
