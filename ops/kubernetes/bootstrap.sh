#!/usr/bin/env bash
set -euo pipefail

root_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
namespace=cpdi

for command in kubectl openssl; do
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

runtime_secret_dir=""
entity_secret_dir=""
cleanup_secret_dirs() {
  if [[ -n "${runtime_secret_dir}" && -d "${runtime_secret_dir}" && "${runtime_secret_dir}" == /tmp/cpdi-secrets.* ]]; then
    rm -rf -- "${runtime_secret_dir}"
  fi
  if [[ -n "${entity_secret_dir}" && -d "${entity_secret_dir}" && "${entity_secret_dir}" == /tmp/cpdi-entity-secrets.* ]]; then
    rm -rf -- "${entity_secret_dir}"
  fi
}
trap cleanup_secret_dirs EXIT

if ! kubectl -n "${namespace}" get secret cpdi-runtime-secrets >/dev/null 2>&1; then
  runtime_secret_dir=$(mktemp -d /tmp/cpdi-secrets.XXXXXX)
  umask 077
  openssl rand -hex 32 > "${runtime_secret_dir}/internal_callback_secret"
  openssl rand -hex 32 > "${runtime_secret_dir}/app_token_pepper"
  kubectl -n "${namespace}" create secret generic cpdi-runtime-secrets \
    --from-file="${runtime_secret_dir}/internal_callback_secret" \
    --from-file="${runtime_secret_dir}/app_token_pepper" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
fi

if ! kubectl -n "${namespace}" get secret cpdi-entity-secrets >/dev/null 2>&1; then
  entity_secret_dir=$(mktemp -d /tmp/cpdi-entity-secrets.XXXXXX)
  umask 077
  openssl rand -hex 32 > "${entity_secret_dir}/entity_identifier_key"
  kubectl -n "${namespace}" create secret generic cpdi-entity-secrets \
    --from-file="${entity_secret_dir}/entity_identifier_key" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
fi

runtime_secret_keys=$(kubectl -n "${namespace}" get secret cpdi-runtime-secrets \
  -o go-template='{{range $key, $_ := .data}}{{$key}}{{"\n"}}{{end}}' | LC_ALL=C sort)
runtime_secret_ready=$(kubectl -n "${namespace}" get secret cpdi-runtime-secrets \
  -o go-template='{{if and (index .data "app_token_pepper") (index .data "internal_callback_secret")}}ready{{end}}')
expected_runtime_secret_keys=$(printf '%s\n' app_token_pepper internal_callback_secret)
[[ "${runtime_secret_keys}" == "${expected_runtime_secret_keys}" && \
  "${runtime_secret_ready}" == "ready" ]] || {
  echo "KUBERNETES_RUNTIME_SECRET_SCHEMA_INVALID" >&2
  exit 1
}

entity_secret_keys=$(kubectl -n "${namespace}" get secret cpdi-entity-secrets \
  -o go-template='{{range $key, $_ := .data}}{{$key}}{{"\n"}}{{end}}' | LC_ALL=C sort)
entity_secret_ready=$(kubectl -n "${namespace}" get secret cpdi-entity-secrets \
  -o go-template='{{if index .data "entity_identifier_key"}}ready{{end}}')
[[ "${entity_secret_keys}" == "entity_identifier_key" && \
  "${entity_secret_ready}" == "ready" ]] || {
  echo "KUBERNETES_ENTITY_SECRET_SCHEMA_INVALID" >&2
  exit 1
}

if kubectl -n "${namespace}" get configmap cpdi-runtime >/dev/null 2>&1; then
  activation_file=$(kubectl -n "${namespace}" get configmap cpdi-runtime \
    -o jsonpath='{.data.CPDI_API_ACTIVATION_FILE}')
  if [[ -n "${activation_file}" ]]; then
    kubectl -n "${namespace}" patch configmap cpdi-runtime --type=json \
      -p='[{"op":"remove","path":"/data/CPDI_API_ACTIVATION_FILE"}]' >/dev/null
  fi
fi

kubectl apply -k "${root_dir}/ops/kubernetes"
kubectl -n "${namespace}" wait pvc/cpdi-data \
  --for=jsonpath='{.status.phase}'=Bound --timeout=120s
for deployment in cpdi-api cpdi-web dagster-code dagster-web dagster-daemon; do
  kubectl -n "${namespace}" rollout status "deployment/${deployment}" --timeout=10m
done

"${root_dir}/ops/kubernetes/verify.sh"
