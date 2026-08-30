#!/usr/bin/env bash
set -euo pipefail

namespace=cpdi

for command in kubectl curl python3; do
  command -v "${command}" >/dev/null 2>&1 || {
    echo "KUBERNETES_VERIFY_TOOL_MISSING:${command}" >&2
    exit 1
  }
done

unexpected_nodes=$(kubectl -n "${namespace}" get pods \
  -l app.kubernetes.io/part-of=cpdi \
  -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.spec.nodeName}{"\n"}{end}' \
  | awk '$2 != "pegasus" {print $1 ":" $2}')
[[ -z "${unexpected_nodes}" ]] || {
  echo "CPDI_POD_PLACEMENT_INVALID:${unexpected_nodes}" >&2
  exit 1
}

reclaim_policy=$(kubectl get pv cpdi-pegasus-data -o jsonpath='{.spec.persistentVolumeReclaimPolicy}')
[[ "${reclaim_policy}" == "Retain" ]] || {
  echo "CPDI_PV_RECLAIM_POLICY_INVALID:${reclaim_policy}" >&2
  exit 1
}

thinker_ip=$(kubectl get node thinker -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}')
ready=$(curl --fail --silent --show-error \
  --connect-timeout 5 --max-time 15 \
  --header 'Host: cpdi.local' \
  "http://${thinker_ip}/health/ready")
python3 -c '
import json
import sys

payload = json.loads(sys.stdin.read())
if payload.get("ready") is not True:
    raise SystemExit("CPDI_API_NOT_READY")
' <<< "${ready}"

kubectl -n "${namespace}" exec deployment/cpdi-api -- python -c '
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
'

kubectl -n "${namespace}" get pods -o wide
kubectl -n "${namespace}" get pvc
kubectl get pv cpdi-pegasus-data
echo "CPDI_KUBERNETES_VERIFY_PASS"
