#!/usr/bin/env bash
set -euo pipefail

root_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
release_sha=c5d6828654ef00689049f492758e9b4b19b77c7a
web_release_sha=6a2c5230b6f9b7c23b56145eaeb226d57eeddcd3
api_digest=sha256:6876d5ee0c6a37409d756c3d2a485523fb5665a4fdb3df3f2d977b62ed228a8f
dagster_digest=sha256:0e9b3c282428d8be958ba30481c6ff04af73b99a53d2229b3ab11a5f030bf0c4
web_digest=sha256:82d2cf97ec86c6ef8a38c33b4e8ce3315d65cc3ebf3adfbc1569912bb95b1115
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

release_for_image() {
  if [[ "$1" == "web" ]]; then
    printf '%s' "${web_release_sha}"
  else
    printf '%s' "${release_sha}"
  fi
}

for image in api dagster web; do
  image_release_sha=$(release_for_image "${image}")
  artifact_dir="${artifact_root}/release-image-${image}-${image_release_sha}"
  [[ -d "${artifact_dir}" ]] || {
    echo "KUBERNETES_IMAGE_ARTIFACT_MISSING:${image}" >&2
    exit 1
  }
  (
    cd "${artifact_dir}"
    sha256sum --check "${image}.sha256"
  )
  expected_tag="ghcr.io/nicoceron/col-data-engine/${image}:sha-${image_release_sha}"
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

pegasus_ssh_target=${CPDI_PEGASUS_SSH_TARGET:-pegasus}
thinker_ssh_target=${CPDI_THINKER_SSH_TARGET:-thinker}

transfer_image() {
  local image=$1
  local ssh_target=$2
  local image_release_sha
  image_release_sha=$(release_for_image "${image}")
  local remote_dir="/home/ceron/cpdi-image-transfer/${image_release_sha}"
  local local_archive="${artifact_root}/release-image-${image}-${image_release_sha}/${image}.image.tar.gz"
  local remote_archive="${remote_dir}/${image}.image.tar.gz"
  ssh "${ssh_target}" install -d -m 0700 "${remote_dir}"
  local local_checksum
  local remote_checksum
  local_checksum=$(sha256sum "${local_archive}" | awk '{print $1}')
  remote_checksum=$(
    ssh "${ssh_target}" \
      "test -f '${remote_archive}' && sha256sum '${remote_archive}' | cut -d ' ' -f 1" \
      2>/dev/null || true
  )
  if [[ "${remote_checksum}" != "${local_checksum}" ]]; then
    rsync -a --partial --inplace \
      "${local_archive}" "${ssh_target}:${remote_archive}"
    remote_checksum=$(
      ssh "${ssh_target}" \
        "sha256sum '${remote_archive}' | cut -d ' ' -f 1"
    )
  fi
  [[ "${remote_checksum}" == "${local_checksum}" ]] || {
    echo "KUBERNETES_IMAGE_REMOTE_CHECKSUM_MISMATCH:${image}" >&2
    exit 1
  }
}

for image in api dagster; do
  transfer_image "${image}" "${pegasus_ssh_target}"
done
transfer_image web "${thinker_ssh_target}"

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

kubectl -n kube-system delete job cpdi-web-image-import \
  --ignore-not-found --wait=true >/dev/null
kubectl apply -f "${root_dir}/ops/kubernetes/image-import-web.yaml" >/dev/null
web_import_complete=false
for ((attempt = 1; attempt <= 180; attempt++)); do
  complete=$(kubectl -n kube-system get job cpdi-web-image-import \
    -o jsonpath='{.status.conditions[?(@.type=="Complete")].status}')
  failed=$(kubectl -n kube-system get job cpdi-web-image-import \
    -o jsonpath='{.status.conditions[?(@.type=="Failed")].status}')
  if [[ "${complete}" == "True" ]]; then
    web_import_complete=true
    break
  fi
  if [[ "${failed}" == "True" ]]; then
    kubectl -n kube-system logs job/cpdi-web-image-import >&2
    echo "CPDI_WEB_IMAGE_IMPORT_FAILED" >&2
    exit 1
  fi
  sleep 5
done
[[ "${web_import_complete}" == "true" ]] || {
  echo "CPDI_WEB_IMAGE_IMPORT_TIMEOUT" >&2
  exit 1
}
kubectl -n kube-system logs job/cpdi-web-image-import

echo "CPDI_RELEASE_IMAGE_IMPORT_PASS:${release_sha}"
