#!/usr/bin/env bash
set -euo pipefail

root_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
release_sha=52f6c67c6183f2f0601cf4ed7f0b41f5557316aa
api_digest=sha256:c6308f40302c4234c102e21eb559a7313c87db2601bcbc7ab7ca2e84acb6c80a
dagster_digest=sha256:6943a76946d6b17c51a47113254fbafd037114e2ba8e1cbd4262a3e10938bc44
artifact_root=${1:-}

[[ -n "${artifact_root}" && -d "${artifact_root}" ]] || {
  echo "KUBERNETES_IMAGE_ARTIFACT_ROOT_REQUIRED" >&2
  exit 1
}

for command in jq kubectl rsync sha256sum ssh; do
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
  expected_tag="ghcr.io/nicoceron/col-data-engine/${image}:sha-${release_sha}"
  expected_digest_variable="${image}_digest"
  expected_digest="${!expected_digest_variable}"
  observed_tag=$(jq -er '.[0].RepoTags | if length == 1 then .[0] else error("tag count") end' \
    "${artifact_dir}/${image}.inspect.json")
  observed_digest=$(jq -er '.[0].RepoDigests | if length == 1 then .[0] else error("digest count") end' \
    "${artifact_dir}/${image}.inspect.json")
  [[ "${observed_tag}" == "${expected_tag}" ]] || {
    echo "KUBERNETES_IMAGE_TAG_MISMATCH:${image}" >&2
    exit 1
  }
  [[ "${observed_digest}" == "ghcr.io/nicoceron/col-data-engine/${image}@${expected_digest}" ]] || {
    echo "KUBERNETES_IMAGE_DIGEST_MISMATCH:${image}" >&2
    exit 1
  }
done

remote_dir="/home/ceron/cpdi-image-transfer/${release_sha}"
pegasus_ssh_target=${CPDI_PEGASUS_SSH_TARGET:-pegasus}
ssh "${pegasus_ssh_target}" install -d -m 0700 "${remote_dir}"
for image in api dagster; do
  local_archive="${artifact_root}/release-image-${image}-${release_sha}/${image}.image.tar.gz"
  remote_archive="${remote_dir}/${image}.image.tar.gz"
  local_checksum=$(sha256sum "${local_archive}" | awk '{print $1}')
  remote_checksum=$(
    ssh "${pegasus_ssh_target}" \
      "test -f '${remote_archive}' && sha256sum '${remote_archive}' | cut -d ' ' -f 1" \
      2>/dev/null || true
  )
  if [[ "${remote_checksum}" != "${local_checksum}" ]]; then
    rsync -a --partial --inplace \
      "${local_archive}" "${pegasus_ssh_target}:${remote_archive}"
    remote_checksum=$(
      ssh "${pegasus_ssh_target}" \
        "sha256sum '${remote_archive}' | cut -d ' ' -f 1"
    )
  fi
  [[ "${remote_checksum}" == "${local_checksum}" ]] || {
    echo "KUBERNETES_IMAGE_REMOTE_CHECKSUM_MISMATCH:${image}" >&2
    exit 1
  }
done

kubectl -n kube-system delete job cpdi-release-image-import \
  --ignore-not-found --wait=true >/dev/null
kubectl apply -f "${root_dir}/ops/kubernetes/image-import.yaml" >/dev/null
import_complete=false
for ((attempt = 1; attempt <= 360; attempt++)); do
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
