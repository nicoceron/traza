#!/usr/bin/env bash
# Run one bounded geo layer refresh on Pegasus with the exact running API image.
#   ops/kubernetes/run-geo-refresh.sh LAYER_ID [LAYER_ID ...]
# Layers run sequentially; the script stops at the first failure and prints each
# structured receipt. It never edits the published revision itself.
set -euo pipefail

namespace="${CPDI_KUBERNETES_NAMESPACE:-cpdi}"
root_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
template="${root_dir}/ops/kubernetes/geo-city-refresh.yaml"

fail() {
  printf '%s\n' "$1" >&2
  exit 1
}

command -v kubectl >/dev/null 2>&1 || fail "CPDI_GEO_REFRESH_KUBECTL_MISSING"
[[ $# -ge 1 ]] || fail "CPDI_GEO_REFRESH_LAYER_REQUIRED"
image=$(kubectl -n "${namespace}" get deployment/cpdi-api \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="api")].image}') || \
  fail "CPDI_GEO_REFRESH_IMAGE_UNAVAILABLE"
tag=${image##*:}
[[ "${image}" == ghcr.io/nicoceron/col-data-engine/api:sha-* && "${tag}" =~ ^sha-[a-f0-9]{40}$ ]] || \
  fail "CPDI_GEO_REFRESH_IMAGE_UNEXPECTED"

for layer in "$@"; do
  [[ "${layer}" =~ ^[a-z][a-z0-9-]{2,63}$ ]] || fail "CPDI_GEO_REFRESH_LAYER_INVALID:${layer}"
  job="geo-city-refresh-${layer}"
  kubectl -n "${namespace}" delete job "${job}" --ignore-not-found --wait=true >/dev/null
  sed -e "s/LAYER_ID/${layer}/g" -e "s/ACCEPTED_API_TAG/${tag}/g" "${template}" | \
    kubectl -n "${namespace}" apply -f - >/dev/null || fail "CPDI_GEO_REFRESH_APPLY_FAILED:${layer}"
  if ! kubectl -n "${namespace}" wait --for=condition=complete "job/${job}" --timeout=3h >/dev/null 2>&1; then
    kubectl -n "${namespace}" logs "job/${job}" --tail=40 >&2 || true
    fail "CPDI_GEO_REFRESH_FAILED:${layer}"
  fi
  kubectl -n "${namespace}" logs "job/${job}" | grep '^{' | tail -1
done
