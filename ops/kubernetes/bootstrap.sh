#!/usr/bin/env bash
set -euo pipefail

root_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
namespace=cpdi

for command in kubectl gh openssl python3; do
  command -v "${command}" >/dev/null 2>&1 || {
    echo "KUBERNETES_BOOTSTRAP_TOOL_MISSING:${command}" >&2
    exit 1
  }
done

for node in thinker pegasus; do
  status=$(kubectl get node "${node}" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}')
  architecture=$(kubectl get node "${node}" -o jsonpath='{.status.nodeInfo.architecture}')
  [[ "${status}" == "True" ]] || {
    echo "KUBERNETES_NODE_NOT_READY:${node}" >&2
    exit 1
  }
  [[ "${architecture}" == "amd64" ]] || {
    echo "KUBERNETES_NODE_ARCHITECTURE_UNSUPPORTED:${node}:${architecture}" >&2
    exit 1
  }
done

kubectl apply -f "${root_dir}/ops/kubernetes/namespace.yaml" >/dev/null
kubectl label node thinker cpdi.platform/role=brain --overwrite >/dev/null
kubectl label node pegasus cpdi.platform/role=data cpdi.platform/storage=large --overwrite >/dev/null

kubectl -n kube-system delete job cpdi-pegasus-bootstrap \
  --ignore-not-found --wait=true >/dev/null
kubectl apply -f "${root_dir}/ops/kubernetes/node-bootstrap.yaml" >/dev/null
kubectl -n kube-system wait job/cpdi-pegasus-bootstrap \
  --for=condition=complete --timeout=120s >/dev/null

if ! kubectl -n "${namespace}" get secret cpdi-runtime-secrets >/dev/null 2>&1; then
  secret_dir=$(mktemp -d /tmp/cpdi-secrets.XXXXXX)
  cleanup_secret_dir() {
    if [[ -d "${secret_dir}" && "${secret_dir}" == /tmp/cpdi-secrets.* ]]; then
      rm -rf -- "${secret_dir}"
    fi
  }
  trap cleanup_secret_dir EXIT
  umask 077
  openssl rand -hex 32 > "${secret_dir}/internal_callback_secret"
  openssl rand -hex 32 > "${secret_dir}/app_token_pepper"
  kubectl -n "${namespace}" create secret generic cpdi-runtime-secrets \
    --from-file="${secret_dir}/internal_callback_secret" \
    --from-file="${secret_dir}/app_token_pepper" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
fi

gh auth token | python3 -c '
import base64
import json
import sys

token = sys.stdin.read().strip()
if not token:
    raise SystemExit("GITHUB_TOKEN_UNAVAILABLE")
username = "nicoceron"
docker = {
    "auths": {
        "ghcr.io": {
            "username": username,
            "password": token,
            "auth": base64.b64encode(f"{username}:{token}".encode()).decode(),
        }
    }
}
secret = {
    "apiVersion": "v1",
    "kind": "Secret",
    "metadata": {"name": "cpdi-ghcr", "namespace": "cpdi"},
    "type": "kubernetes.io/dockerconfigjson",
    "data": {
        ".dockerconfigjson": base64.b64encode(
            json.dumps(docker, separators=(",", ":")).encode()
        ).decode()
    },
}
print(json.dumps(secret, separators=(",", ":")))
' | kubectl apply -f - >/dev/null

kubectl apply -k "${root_dir}/ops/kubernetes"
kubectl -n "${namespace}" wait pvc/cpdi-data \
  --for=jsonpath='{.status.phase}'=Bound --timeout=120s
for deployment in cpdi-api dagster-code dagster-web dagster-daemon; do
  kubectl -n "${namespace}" rollout status "deployment/${deployment}" --timeout=10m
done

"${root_dir}/ops/kubernetes/verify.sh"
