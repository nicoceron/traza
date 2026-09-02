#!/usr/bin/env bash
set -euo pipefail

namespace=cpdi

for command in kubectl curl python3; do
  command -v "${command}" >/dev/null 2>&1 || {
    echo "KUBERNETES_VERIFY_TOOL_MISSING:${command}" >&2
    exit 1
  }
done

kubectl -n "${namespace}" get pods -l app.kubernetes.io/part-of=cpdi -o json \
  | python3 -c '
import json
import sys

pods = json.load(sys.stdin).get("items", [])
edge_count = 0
invalid = []
for pod in pods:
    metadata = pod.get("metadata", {})
    labels = metadata.get("labels", {})
    application = labels.get("app.kubernetes.io/name")
    edge_applications = {"cloudflared-quick-tunnel", "cpdi-web"}
    expected_node = "thinker" if application in edge_applications else "pegasus"
    edge_count += int(application == "cloudflared-quick-tunnel")
    observed_node = pod.get("spec", {}).get("nodeName")
    if observed_node != expected_node:
        invalid.append(f"{metadata.get('"'"'name'"'"')}:{observed_node}:{expected_node}")
if edge_count > 1:
    invalid.append(f"cloudflared-quick-tunnel-count:{edge_count}:0-or-1")
if invalid:
    raise SystemExit("CPDI_POD_PLACEMENT_INVALID:" + ",".join(invalid))
'

reclaim_policy=$(kubectl get pv cpdi-pegasus-data -o jsonpath='{.spec.persistentVolumeReclaimPolicy}')
[[ "${reclaim_policy}" == "Retain" ]] || {
  echo "CPDI_PV_RECLAIM_POLICY_INVALID:${reclaim_policy}" >&2
  exit 1
}

thinker_ip=$(kubectl get node thinker -o json | python3 -c '
import ipaddress
import json
import sys

node = json.load(sys.stdin)
addresses = [
    item["address"]
    for item in node["status"]["addresses"]
    if item.get("type") == "InternalIP"
    and ipaddress.ip_address(item["address"]).version == 4
]
if len(addresses) != 1:
    raise SystemExit(f"THINKER_IPV4_INVALID:{addresses!r}")
print(addresses[0])
')
ready=$(curl --fail --silent --show-error \
  --connect-timeout 5 --max-time 15 \
  --header 'Host: cpdi.local' \
  "http://${thinker_ip}/health/ready")
expected_release=$(kubectl -n "${namespace}" get configmap/cpdi-runtime \
  -o jsonpath='{.data.CPDI_RELEASE_ID}')
[[ "${expected_release}" =~ ^sha-[0-9a-f]{40}$ ]] || {
  echo "CPDI_RELEASE_ID_INVALID" >&2
  exit 1
}
python3 -c '
import json
import sys

payload = json.loads(sys.stdin.read())
if payload.get("ready") is not True:
    raise SystemExit("CPDI_API_NOT_READY")
if payload.get("release_id") != sys.argv[1]:
    raise SystemExit("CPDI_API_RELEASE_MISMATCH")
' "${expected_release}" <<< "${ready}"

analyst_page=$(curl --fail --silent --show-error \
  --connect-timeout 5 --max-time 15 \
  --header 'Host: cpdi.local' \
  "http://${thinker_ip}/")
grep -Fq '<title>CPDI · Colombian Public Intelligence</title>' <<< "${analyst_page}" || {
  echo "CPDI_WEB_PAGE_INVALID" >&2
  exit 1
}

public_ready=$(curl --fail --silent --show-error \
  --connect-timeout 5 --max-time 30 \
  --header 'Host: cpdi.local' \
  "http://${thinker_ip}/api/cpdi-public?path=%2Fhealth%2Fready")
python3 -c '
import json
import sys

payload = json.loads(sys.stdin.read())
if payload.get("ready") is not True:
    raise SystemExit("CPDI_PUBLIC_PROXY_NOT_READY")
if payload.get("release_id") != sys.argv[1]:
    raise SystemExit("CPDI_PUBLIC_PROXY_RELEASE_MISMATCH")
' "${expected_release}" <<< "${public_ready}"

kubectl -n "${namespace}" exec deployment/cpdi-api -- python -c '
import json
import os
import sqlite3
from pathlib import Path

for path in (Path("/srv/cpdi/state/app.sqlite"), Path("/srv/cpdi/state/catalog.sqlite")):
    if not path.is_file():
        raise SystemExit(f"STATE_FILE_MISSING:{path.name}")
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        result = connection.execute("PRAGMA quick_check").fetchone()
    finally:
        connection.close()
    if result != ("ok",):
        raise SystemExit(f"STATE_INTEGRITY_FAILED:{path.name}")

catalog_path = Path(os.environ["CATALOG_DB_PATH"])
socrata_manifest = json.loads(
    Path(os.environ["CPDI_SOCRATA_PUBLIC_METADATA_MANIFEST_PATH"]).read_text(encoding="utf-8")
)
external_manifest = json.loads(
    Path(os.environ["CPDI_EXTERNAL_METADATA_MANIFEST_PATH"]).read_text(encoding="utf-8")
)
connection = sqlite3.connect(f"file:{catalog_path}?mode=ro", uri=True)
connection.row_factory = sqlite3.Row
try:
    canonical_active = connection.execute(
        "SELECT count(*) FROM registry_source_asset "
        "WHERE source_system_id = ? AND status = ?",
        ("source-socrata-materialized", "active"),
    ).fetchone()[0]
    expected_canonical = int(socrata_manifest["counts"]["datasets"])
    if canonical_active != expected_canonical:
        raise SystemExit(
            f"SOCRATA_ACTIVE_COUNT_MISMATCH:{canonical_active}:{expected_canonical}"
        )

    external_active = {}
    for source_id, expected_count in sorted(external_manifest["counts"]["by_source"].items()):
        observed_count = connection.execute(
            "SELECT count(*) FROM registry_source_asset "
            "WHERE source_system_id = ? AND status = ?",
            (source_id, "active"),
        ).fetchone()[0]
        if observed_count != int(expected_count):
            raise SystemExit(
                f"EXTERNAL_ACTIVE_COUNT_MISMATCH:{source_id}:{observed_count}:{expected_count}"
            )
        external_active[source_id] = observed_count

    active_overlap = connection.execute(
        "SELECT count(DISTINCT legacy.asset_id) "
        "FROM registry_source_asset AS legacy "
        "JOIN registry_source_asset AS canonical "
        "ON canonical.canonical_url = legacy.canonical_url "
        "WHERE legacy.source_system_id = ? AND legacy.status = ? "
        "AND canonical.source_system_id = ? AND canonical.status = ?",
        (
            "socrata-www-datos-gov-co",
            "active",
            "source-socrata-materialized",
            "active",
        ),
    ).fetchone()[0]
    if active_overlap:
        raise SystemExit(f"SOCRATA_ACTIVE_ALIAS_OVERLAP:{active_overlap}")

    legacy_active_datasets = connection.execute(
        "SELECT count(*) FROM registry_source_asset "
        "WHERE source_system_id = ? AND status = ? AND resource_kind = ?",
        ("socrata-www-datos-gov-co", "active", "native_dataset"),
    ).fetchone()[0]
    if legacy_active_datasets:
        raise SystemExit(f"SOCRATA_LEGACY_DATASETS_STILL_ACTIVE:{legacy_active_datasets}")

    legacy_statuses = {
        row["status"]: row["asset_count"]
        for row in connection.execute(
            "SELECT status, count(*) AS asset_count FROM registry_source_asset "
            "WHERE source_system_id = ? GROUP BY status ORDER BY status",
            ("socrata-www-datos-gov-co",),
        ).fetchall()
    }
finally:
    connection.close()

print(
    "CPDI_CATALOG_RECONCILIATION_PASS:"
    + json.dumps(
        {
            "canonical_socrata_active": canonical_active,
            "external_active": external_active,
            "legacy_socrata_statuses": legacy_statuses,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
)
'

kubectl -n "${namespace}" get pods -o wide
kubectl -n "${namespace}" get pvc
kubectl get pv cpdi-pegasus-data
echo "CPDI_KUBERNETES_VERIFY_PASS"
