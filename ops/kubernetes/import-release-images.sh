#!/usr/bin/env bash
set -euo pipefail

root_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
release_sha=d08ec4c6ce1bf5e0d8d0fa5ec9be11cc66d9f768
artifact_root=${1:-}

[[ -n "${artifact_root}" && -d "${artifact_root}" ]] || {
  echo "KUBERNETES_IMAGE_ARTIFACT_ROOT_REQUIRED" >&2
  exit 1
}

for command in kubectl ssh scp sha256sum; do
  command -v "${command}" >/dev/null 2>&1 || {
    echo "KUBERNETES_IMAGE_IMPORT_TOOL_MISSING:${command}" >&2
    exit 1
  }
done

for image in api dagster; do
  artifact_dir="${artifact_root}/release-image-${image}-${release_sha}"
  [[ -d "${artifact_dir}" ]] || {
    echo "KUBERNETES_IMAGE_ARTIFACT_MISSING:${image}" >&2
    exit 1
  }
  (
    cd "${artifact_dir}"
    sha256sum --check "${image}.sha256"
  )
done

remote_dir="/home/ceron/cpdi-image-transfer/${release_sha}"
ssh pegasus install -d -m 0700 "${remote_dir}"
scp \
  "${artifact_root}/release-image-api-${release_sha}/api.image.tar.gz" \
  "${artifact_root}/release-image-dagster-${release_sha}/dagster.image.tar.gz" \
  "pegasus:${remote_dir}/"

kubectl -n kube-system delete job cpdi-release-image-import \
  --ignore-not-found --wait=true >/dev/null
kubectl apply -f "${root_dir}/ops/kubernetes/image-import.yaml" >/dev/null
import_complete=false
for ((attempt = 1; attempt <= 180; attempt++)); do
  complete=$(kubectl -n kube-system get job cpdi-release-image-import \
    -o jsonpath='{.status.conditions[?(@.type=="Complete")].status}')
  failed=$(kubectl -n kube-system get job cpdi-release-image-import \
    -o jsonpath='{.status.conditions[?(@.type=="Failed")].status}')
  if [[ "${complete}" == "True" ]]; then
    import_complete=true
    break
  fi
  if [[ "${failed}" == "True" ]]; then
    kubectl -n kube-system logs job/cpdi-release-image-import >&2
    echo "CPDI_RELEASE_IMAGE_IMPORT_FAILED" >&2
    exit 1
  fi
  sleep 5
done
[[ "${import_complete}" == "true" ]] || {
  echo "CPDI_RELEASE_IMAGE_IMPORT_TIMEOUT" >&2
  exit 1
}
kubectl -n kube-system logs job/cpdi-release-image-import

echo "CPDI_RELEASE_IMAGE_IMPORT_PASS:${release_sha}"
