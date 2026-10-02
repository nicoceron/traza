#!/usr/bin/env bash
set -euo pipefail
IFS=$'\n\t'

readonly KUBE_SYSTEM_NAMESPACE="kube-system"
readonly COREDNS_CUSTOM_KEY="home-upstreams.override"
readonly VERIFY_POD_NAME="cpdi-home-cluster-network-verify"
readonly VERIFY_POD_LABEL="cpdi-home-cluster-network-verify"
readonly ROOT_HELPER_NAME="cpdi-home-cluster-root-helper"
readonly ROOT_HELPER_LABEL="cpdi-home-cluster-root-helper"
readonly DEFAULT_VERIFY_IMAGE="registry.access.redhat.com/ubi9/ubi@sha256:b8c53f907b7ea8934d6bb23b319ca7b5ab567e61a0806ffc80170631cabc7563"

die() {
  printf 'HOME_K3S_NETWORK_ERROR:%s\n' "$*" >&2
  exit 1
}

manual_pegasus_persistence() {
  local reason=$1
  cat >&2 <<EOF
HOME_K3S_PEGASUS_NETWORK_PERSISTENCE_REQUIRED
${reason}
The current Kubernetes node address is ${pegasus_ip} on interface ${pegasus_iface}.
No unambiguous, root-owned persistent K3s binding for that address and interface was
verified. No UFW rule or CoreDNS change was made.

Manually remediate Pegasus before rerunning this script:
  1. Ensure the router has a DHCP reservation, or configure a static address, so
     ${pegasus_ip} remains assigned to ${pegasus_iface} after reboot and reconnect.
  2. Create or replace a root-owned, non-group-writable persistent K3s config/drop-in
     containing exactly these reviewed settings:
       node-ip: ${pegasus_ip}
       flannel-iface: ${pegasus_iface}
  3. Remove or correct any older node-ip/flannel-iface drop-in that names another
     address or interface (including runtime-only /run-based fallbacks).
  4. Run on Pegasus: sudo systemctl daemon-reload, then sudo systemctl restart k3s-agent.
  5. Confirm kubectl reports ${pegasus_ip} as Pegasus's InternalIP and that the
     interface is present before rerunning this script.
EOF
  exit 1
}

usage() {
  cat <<'EOF'
Usage: configure-home-cluster-network.sh

Configure and verify the two-node home K3s network. The command must be run from a
host with kubectl access and non-interactive SSH to both nodes. It prefers
non-interactive sudo and otherwise uses a transient privileged K3s helper that is
removed on exit.

Optional environment variables:
  HOME_K3S_CONTEXT                 Expected kubectl context (default: default)
  HOME_K3S_POD_CIDR                Cluster pod CIDR (default: 10.42.0.0/16)
  HOME_K3S_SERVICE_CIDR            Cluster service CIDR (default: 10.43.0.0/16)
  HOME_K3S_COREDNS_UPSTREAMS       Space-separated IPv4 resolvers
                                    (default: 192.168.80.1 1.1.1.1)
  HOME_K3S_THINKER_SSH_TARGET      SSH target override (default: node InternalIP)
  HOME_K3S_PEGASUS_SSH_TARGET      SSH target override (default: node InternalIP)
  HOME_K3S_PEGASUS_INTERFACE       Expected Pegasus cluster interface (optional)
  HOME_K3S_DNS_PROBE_NAME          External name for the upstream DNS check
                                    (default: example.com)
  HOME_K3S_NETWORK_VERIFY_IMAGE    Immutable image for the temporary probe pod
  HOME_K3S_SSH_CONNECT_TIMEOUT      SSH connection timeout in seconds (default: 5)
EOF
}

if [[ "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi
[[ $# -eq 0 ]] || die "UNEXPECTED_ARGUMENTS"

for command in kubectl python3 ssh; do
  command -v "${command}" >/dev/null 2>&1 || die "TOOL_MISSING:${command}"
done

expected_context=${HOME_K3S_CONTEXT:-default}
pod_cidr=${HOME_K3S_POD_CIDR:-10.42.0.0/16}
service_cidr=${HOME_K3S_SERVICE_CIDR:-10.43.0.0/16}
coredns_upstreams_value=${HOME_K3S_COREDNS_UPSTREAMS:-"192.168.80.1 1.1.1.1"}
dns_probe_name=${HOME_K3S_DNS_PROBE_NAME:-example.com}
verify_image=${HOME_K3S_NETWORK_VERIFY_IMAGE:-${DEFAULT_VERIFY_IMAGE}}
ssh_connect_timeout=${HOME_K3S_SSH_CONNECT_TIMEOUT:-5}

[[ -n "${expected_context}" && "${expected_context}" != *[[:space:]]* ]] || die "CONTEXT_INVALID"
[[ "${coredns_upstreams_value}" != *$'\n'* ]] || die "COREDNS_UPSTREAMS_INVALID"
[[ "${pod_cidr}" != *[[:space:]]* && "${service_cidr}" != *[[:space:]]* ]] || die "CIDR_INVALID"
[[ "${dns_probe_name}" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9]$ ]] || die "DNS_PROBE_NAME_INVALID"
[[ "${verify_image}" =~ ^[A-Za-z0-9./_-]+@sha256:[0-9a-f]{64}$ ]] || die "VERIFY_IMAGE_NOT_DIGEST_PINNED"
[[ "${ssh_connect_timeout}" =~ ^[1-9][0-9]*$ && "${ssh_connect_timeout}" -le 60 ]] || {
  die "SSH_CONNECT_TIMEOUT_INVALID"
}

IFS=' ' read -r -a coredns_upstreams <<< "${coredns_upstreams_value}"
[[ ${#coredns_upstreams[@]} -gt 0 && -n "${coredns_upstreams[0]}" ]] || die "COREDNS_UPSTREAMS_EMPTY"
python3 - "${coredns_upstreams[@]}" <<'PY'
import ipaddress
import sys

for value in sys.argv[1:]:
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise SystemExit("COREDNS_UPSTREAM_NOT_IPV4") from exc
    if (
        address.version != 4
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address.is_reserved
    ):
        raise SystemExit("COREDNS_UPSTREAM_UNSAFE")
PY
dns_upstream_line=$(IFS=' '; printf '%s' "${coredns_upstreams[*]}")
coredns_override="forward . ${dns_upstream_line}"

actual_context=$(kubectl config current-context 2>/dev/null) || die "CONTEXT_UNAVAILABLE"
[[ "${actual_context}" == "${expected_context}" ]] || {
  die "CONTEXT_MISMATCH:expected=${expected_context}:actual=${actual_context}"
}

node_json=$(kubectl get nodes thinker pegasus -o json 2>/dev/null) || die "NODES_UNAVAILABLE"
node_facts=$(
  printf '%s' "${node_json}" | python3 -c '
import ipaddress
import json
import sys

document = json.load(sys.stdin)
items = document.get("items", [])
expected = {"thinker", "pegasus"}
names = {item.get("metadata", {}).get("name") for item in items}
if len(items) != 2 or names != expected:
    raise SystemExit("NODE_SET_INVALID")

for item in sorted(items, key=lambda value: value["metadata"]["name"]):
    metadata = item["metadata"]
    status = item.get("status", {})
    spec = item.get("spec", {})
    name = metadata["name"]
    conditions = {condition.get("type"): condition.get("status") for condition in status.get("conditions", [])}
    if conditions.get("Ready") != "True":
        raise SystemExit(f"NODE_NOT_READY:{name}")
    if status.get("nodeInfo", {}).get("architecture") != "amd64":
        raise SystemExit(f"NODE_ARCHITECTURE_UNSUPPORTED:{name}")
    if status.get("nodeInfo", {}).get("operatingSystem") != "linux":
        raise SystemExit(f"NODE_OS_UNSUPPORTED:{name}")
    if "node-role.kubernetes.io/control-plane" not in metadata.get("labels", {}) and name == "thinker":
        raise SystemExit("THINKER_CONTROL_PLANE_LABEL_MISSING")
    if "node-role.kubernetes.io/worker" not in metadata.get("labels", {}) and name == "pegasus":
        raise SystemExit("PEGASUS_WORKER_LABEL_MISSING")
    if any(address.get("type") == "ExternalIP" for address in status.get("addresses", [])):
        raise SystemExit(f"NODE_EXTERNAL_IP_PRESENT:{name}")
    ipv4 = [
        ipaddress.ip_address(address["address"])
        for address in status.get("addresses", [])
        if address.get("type") == "InternalIP"
        and "." in address.get("address", "")
    ]
    if len(ipv4) != 1 or not ipv4[0].is_private:
        raise SystemExit(f"NODE_PRIVATE_IPV4_INVALID:{name}")
    pod_cidrs = spec.get("podCIDRs") or ([spec["podCIDR"]] if spec.get("podCIDR") else [])
    if len(pod_cidrs) != 1:
        raise SystemExit(f"NODE_POD_CIDR_INVALID:{name}")
    try:
        pod_network = ipaddress.ip_network(pod_cidrs[0], strict=False)
    except ValueError as exc:
        raise SystemExit(f"NODE_POD_CIDR_INVALID:{name}") from exc
    if pod_network.version != 4:
        raise SystemExit(f"NODE_IPV6_POD_CIDR_UNSUPPORTED:{name}")
    print(f"{name}\t{ipv4[0]}\t{pod_network}")
'
) || die "NODE_FACTS_INVALID"

thinker_ip=$(awk -F $'\t' '$1 == "thinker" {print $2}' <<< "${node_facts}")
pegasus_ip=$(awk -F $'\t' '$1 == "pegasus" {print $2}' <<< "${node_facts}")
thinker_pod_cidr=$(awk -F $'\t' '$1 == "thinker" {print $3}' <<< "${node_facts}")
pegasus_pod_cidr=$(awk -F $'\t' '$1 == "pegasus" {print $3}' <<< "${node_facts}")
[[ -n "${thinker_ip}" && -n "${pegasus_ip}" ]] || die "NODE_FACTS_MISSING"
[[ "${thinker_ip}" != "${pegasus_ip}" ]] || die "NODE_IPS_NOT_UNIQUE"

kube_dns_ip=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get service kube-dns \
  -o jsonpath='{.spec.clusterIP}' 2>/dev/null) || die "KUBE_DNS_SERVICE_UNAVAILABLE"
python3 - "${pod_cidr}" "${service_cidr}" "${kube_dns_ip}" "${thinker_pod_cidr}" "${pegasus_pod_cidr}" <<'PY'
import ipaddress
import sys

try:
    cluster_pods = ipaddress.ip_network(sys.argv[1], strict=True)
    cluster_services = ipaddress.ip_network(sys.argv[2], strict=True)
    kube_dns = ipaddress.ip_address(sys.argv[3])
    node_pods = [ipaddress.ip_network(value, strict=False) for value in sys.argv[4:]]
except ValueError as exc:
    raise SystemExit("CLUSTER_CIDR_INVALID") from exc

if cluster_pods.version != 4 or cluster_services.version != 4:
    raise SystemExit("CLUSTER_IPV6_UNSUPPORTED")
if cluster_pods.overlaps(cluster_services):
    raise SystemExit("CLUSTER_CIDR_OVERLAP")
if any(network.version != 4 or not network.subnet_of(cluster_pods) for network in node_pods):
    raise SystemExit("NODE_POD_CIDR_OUTSIDE_CLUSTER")
if kube_dns.version != 4 or kube_dns not in cluster_services:
    raise SystemExit("KUBE_DNS_OUTSIDE_SERVICE_CIDR")
PY

coredns_corefile=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get configmap coredns \
  -o jsonpath='{.data.Corefile}' 2>/dev/null) || die "COREDNS_CONFIG_UNAVAILABLE"
grep -Fq 'import /etc/coredns/custom/*.override' <<< "${coredns_corefile}" || {
  die "COREDNS_CUSTOM_IMPORT_MISSING"
}

custom_json=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get configmap coredns-custom \
  --ignore-not-found -o json 2>/dev/null) || die "COREDNS_CUSTOM_READ_FAILED"
if [[ -z "${custom_json}" ]]; then
  custom_state=ABSENT
else
  custom_state=$(
    printf '%s' "${custom_json}" | python3 -c '
import json
import sys

document = json.load(sys.stdin)
data = document.get("data") or {}
key = "home-upstreams.override"
expected = sys.argv[1]
if key not in data:
    print("ABSENT")
elif str(data[key]).strip() == expected:
    print("MATCH")
else:
    print("CONFLICT")
' "${coredns_override}"
  ) || die "COREDNS_CUSTOM_STATE_INVALID"
fi
[[ "${custom_state}" != "CONFLICT" ]] || die "COREDNS_CUSTOM_KEY_CONFLICT"

coredns_pod=""
coredns_ip=""
coredns_pod_facts=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get pods -l k8s-app=kube-dns \
  -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.spec.nodeName}{"\t"}{.status.podIP}{"\t"}{.status.containerStatuses[0].ready}{"\n"}{end}' \
  2>/dev/null) || die "COREDNS_POD_UNAVAILABLE"
while IFS=$'\t' read -r candidate_pod candidate_node candidate_ip candidate_ready; do
  if [[ "${candidate_node}" == "thinker" && "${candidate_ready}" == "true" && -n "${candidate_ip}" ]]; then
    coredns_pod=${candidate_pod}
    coredns_ip=${candidate_ip}
    break
  fi
done <<< "${coredns_pod_facts}"
[[ -n "${coredns_pod}" && -n "${coredns_ip}" ]] || die "COREDNS_NOT_READY_ON_THINKER"

thinker_ssh_target=${HOME_K3S_THINKER_SSH_TARGET:-${thinker_ip}}
pegasus_ssh_target=${HOME_K3S_PEGASUS_SSH_TARGET:-${pegasus_ip}}
for target in "${thinker_ssh_target}" "${pegasus_ssh_target}"; do
  [[ -n "${target}" && "${target}" != -* && "${target}" != *[[:space:]]* ]] || {
    die "SSH_TARGET_INVALID"
  }
done

ssh_options=(-o BatchMode=yes -o "ConnectTimeout=${ssh_connect_timeout}")

ssh_node() {
  local node=$1
  shift
  local target
  case "${node}" in
    thinker) target=${thinker_ssh_target} ;;
    pegasus) target=${pegasus_ssh_target} ;;
    *) die "UNKNOWN_NODE:${node}" ;;
  esac
  ssh "${ssh_options[@]}" "${target}" "$@"
}

ssh_node_script() {
  local node=$1
  shift
  local target
  case "${node}" in
    thinker) target=${thinker_ssh_target} ;;
    pegasus) target=${pegasus_ssh_target} ;;
    *) die "UNKNOWN_NODE:${node}" ;;
  esac
  ssh "${ssh_options[@]}" "${target}" bash -s -- "$@"
}

ssh_node_sudo_script() {
  local node=$1
  shift
  if [[ "${root_transport}" == ssh_sudo ]]; then
    local target
    case "${node}" in
      thinker) target=${thinker_ssh_target} ;;
      pegasus) target=${pegasus_ssh_target} ;;
      *) die "UNKNOWN_NODE:${node}" ;;
    esac
    ssh "${ssh_options[@]}" "${target}" sudo -n bash -s -- "$@"
    return
  fi
  local helper_pod
  helper_pod=$(root_helper_pod "${node}") || die "ROOT_HELPER_POD_UNAVAILABLE:${node}"
  kubectl -n "${KUBE_SYSTEM_NAMESPACE}" exec -i "${helper_pod}" -- \
    nsenter -t 1 -m -u -i -n -- bash -s -- "$@"
}

root_helper_created=false
root_transport=ssh_sudo

root_helper_pod() {
  local node=$1
  local helper_pod
  helper_pod=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get pods \
    -l "app.kubernetes.io/name=${ROOT_HELPER_LABEL}" \
    --field-selector "spec.nodeName=${node}" \
    -o jsonpath='{range .items[?(@.status.phase=="Running")]}{.metadata.name}{"\n"}{end}' \
    2>/dev/null) || return 1
  [[ "$(wc -l <<< "${helper_pod}")" -eq 1 && -n "${helper_pod}" ]] || return 1
  printf '%s\n' "${helper_pod}"
}

root_node_command() {
  local node=$1
  shift
  if [[ "${root_transport}" == ssh_sudo ]]; then
    ssh_node "${node}" sudo -n "$@"
    return
  fi
  local helper_pod
  helper_pod=$(root_helper_pod "${node}") || die "ROOT_HELPER_POD_UNAVAILABLE:${node}"
  kubectl -n "${KUBE_SYSTEM_NAMESPACE}" exec "${helper_pod}" -- \
    nsenter -t 1 -m -u -i -n -- "$@"
}

cleanup_root_helper() {
  if [[ "${root_helper_created}" == true ]]; then
    kubectl -n "${KUBE_SYSTEM_NAMESPACE}" delete daemonset "${ROOT_HELPER_NAME}" \
      --ignore-not-found --wait=true >/dev/null 2>&1 || {
      printf 'HOME_K3S_NETWORK_ERROR:ROOT_HELPER_CLEANUP_FAILED\n' >&2
      return 1
    }
  fi
}

cleanup_verify_pod() { :; }
cleanup_all() {
  local result=0
  cleanup_verify_pod || result=1
  cleanup_root_helper || result=1
  return "${result}"
}
trap cleanup_all EXIT

for node in thinker pegasus; do
  if ! ssh_node "${node}" sudo -n true >/dev/null 2>&1; then
    root_transport=kubernetes
    break
  fi
done

if [[ "${root_transport}" == kubernetes ]]; then
  existing_helper=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get daemonset "${ROOT_HELPER_NAME}" \
    --ignore-not-found -o name 2>/dev/null) || die "ROOT_HELPER_READ_FAILED"
  [[ -z "${existing_helper}" ]] || die "ROOT_HELPER_NAME_CONFLICT"
  kubectl -n "${KUBE_SYSTEM_NAMESPACE}" create -f - <<EOF >/dev/null
apiVersion: apps/v1
kind: DaemonSet
metadata:
  name: ${ROOT_HELPER_NAME}
  labels:
    app.kubernetes.io/name: ${ROOT_HELPER_LABEL}
    app.kubernetes.io/part-of: cpdi
spec:
  selector:
    matchLabels:
      app.kubernetes.io/name: ${ROOT_HELPER_LABEL}
  template:
    metadata:
      labels:
        app.kubernetes.io/name: ${ROOT_HELPER_LABEL}
        app.kubernetes.io/part-of: cpdi
    spec:
      automountServiceAccountToken: false
      enableServiceLinks: false
      hostNetwork: true
      hostPID: true
      affinity:
        nodeAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
            nodeSelectorTerms:
              - matchExpressions:
                  - key: kubernetes.io/hostname
                    operator: In
                    values: [thinker, pegasus]
      restartPolicy: Always
      terminationGracePeriodSeconds: 1
      tolerations:
        - operator: Exists
      containers:
        - name: root-helper
          image: ${verify_image}
          imagePullPolicy: IfNotPresent
          command: ["/bin/sh", "-ceu", "sleep 1800"]
          securityContext:
            privileged: true
            readOnlyRootFilesystem: true
          resources:
            requests:
              cpu: 10m
              memory: 16Mi
            limits:
              cpu: 50m
              memory: 32Mi
EOF
  root_helper_created=true
  kubectl -n "${KUBE_SYSTEM_NAMESPACE}" rollout status daemonset/${ROOT_HELPER_NAME} \
    --timeout=120s >/dev/null || die "ROOT_HELPER_NOT_READY"
  root_helper_pod thinker >/dev/null || die "ROOT_HELPER_POD_UNAVAILABLE:thinker"
  root_helper_pod pegasus >/dev/null || die "ROOT_HELPER_POD_UNAVAILABLE:pegasus"
fi

for node in thinker pegasus; do
  case "${node}" in
    thinker) node_ip=${thinker_ip} ;;
    pegasus) node_ip=${pegasus_ip} ;;
  esac
  if ! host_network_result=$(ssh_node_script "${node}" "${node}" "${node_ip}" <<'REMOTE_HOST_NETWORK'
set -euo pipefail
expected_node=$1
expected_ip=$2
[[ "$(hostname -s)" == "${expected_node}" ]]
matches=$(ip -4 -o addr show scope global | awk -v expected="${expected_ip}" '
  index($4, expected "/") == 1 {print $2}
')
[[ "$(wc -l <<< "${matches}")" -eq 1 ]]
interface=${matches}
[[ "$(cat "/sys/class/net/${interface}/operstate")" == "up" ]]
printf '%s\n' HOST_NETWORK_OK
REMOTE_HOST_NETWORK
  ); then
    die "REMOTE_NODE_NETWORK_INVALID:${node}"
  fi
  [[ "${host_network_result}" == "HOST_NETWORK_OK" ]] || die "REMOTE_NODE_NETWORK_INVALID:${node}"
done

legacy_pegasus_iface=${HOME_K3S_PEGASUS_WIFI_INTERFACE:-}
pegasus_iface=${HOME_K3S_PEGASUS_INTERFACE:-${legacy_pegasus_iface}}
if [[ -n "${HOME_K3S_PEGASUS_INTERFACE:-}" && -n "${legacy_pegasus_iface}" \
  && "${HOME_K3S_PEGASUS_INTERFACE}" != "${legacy_pegasus_iface}" ]]; then
  die "PEGASUS_INTERFACE_CONFLICT"
fi
if [[ -n "${pegasus_iface}" ]]; then
  [[ "${pegasus_iface}" =~ ^[A-Za-z0-9_.-]+$ ]] || die "PEGASUS_INTERFACE_INVALID"
  if ! interface_check=$(ssh_node_script pegasus "${pegasus_ip}" "${pegasus_iface}" <<'REMOTE_INTERFACE_CHECK'
set -euo pipefail
expected_ip=$1
expected_interface=$2
ip -4 -o addr show dev "${expected_interface}" scope global | awk -v expected="${expected_ip}" '
  index($4, expected "/") == 1 {found=1}
  END {exit(found ? 0 : 1)}
'
[[ "$(cat "/sys/class/net/${expected_interface}/operstate")" == "up" ]]
printf '%s\n' INTERFACE_OK
REMOTE_INTERFACE_CHECK
  ); then
    manual_pegasus_persistence "The configured interface did not carry the current Pegasus address or was not active."
  fi
  [[ "${interface_check}" == "INTERFACE_OK" ]] || manual_pegasus_persistence "The configured Pegasus interface could not be verified."
else
  if ! pegasus_iface=$(ssh_node_script pegasus "${pegasus_ip}" <<'REMOTE_INTERFACE_DISCOVERY'
set -euo pipefail
expected_ip=$1
matches=$(ip -4 -o addr show scope global | awk -v expected="${expected_ip}" '
  index($4, expected "/") == 1 {print $2}
')
[[ "$(wc -l <<< "${matches}")" -eq 1 ]]
interface=${matches}
[[ "$(cat "/sys/class/net/${interface}/operstate")" == "up" ]]
printf '%s\n' "${interface}"
REMOTE_INTERFACE_DISCOVERY
  ); then
    pegasus_iface=unknown
    manual_pegasus_persistence "The current Pegasus address was not found on exactly one active interface."
  fi
  [[ "${pegasus_iface}" =~ ^[A-Za-z0-9_.-]+$ ]] || manual_pegasus_persistence "The discovered Pegasus interface name is invalid."
fi

if ! ssh_node_sudo_script pegasus "${pegasus_ip}" "${pegasus_iface}" <<'REMOTE_PERSISTENCE'
set -euo pipefail
expected_ip=$1
expected_iface=$2

config_files=()
yaml_files=()
for directory in /etc/rancher/k3s /etc/rancher/k3s/config.yaml.d /etc/systemd/system/k3s-agent.service.d; do
  [[ ! -L "${directory}" ]]
done
for file in \
  /etc/rancher/k3s/config.yaml \
  /etc/rancher/k3s/config.yaml.d/*.yaml; do
  if [[ -e "${file}" || -L "${file}" ]]; then
    yaml_files+=("${file}")
    config_files+=("${file}")
  fi
done
for file in \
  /etc/systemd/system/k3s-agent.service \
  /etc/systemd/system/k3s-agent.service.env \
  /etc/default/k3s-agent \
  /etc/sysconfig/k3s-agent \
  /etc/systemd/system/k3s-agent.service.d/*.conf; do
  [[ -e "${file}" || -L "${file}" ]] && config_files+=("${file}")
done
[[ ${#config_files[@]} -gt 0 ]]

for file in "${config_files[@]}"; do
  [[ ! -L "${file}" ]]
  [[ "$(stat -c '%u:%g' "${file}")" == "0:0" ]]
  permissions=$(stat -c '%a' "${file}")
  (( ((8#${permissions}) & 18) == 0 ))
done

netplan_ok=false
while IFS= read -r file; do
  if grep -Eq '^[[:space:]]*(ethernets|wifis):[[:space:]]*$' "${file}" \
    && grep -Eq "^[[:space:]]*${expected_iface}:[[:space:]]*$" "${file}"; then
    netplan_ok=true
  fi
done < <(find /etc/netplan -maxdepth 1 -type f \( -name '*.yaml' -o -name '*.yml' \) -print | sort)
[[ "${netplan_ok}" == true ]]

# K3s exposes neither K3S_NODE_IP nor K3S_FLANNEL_IFACE as environment
# variables. This preflight attests only consistent pins in default-path YAML.
# CLI pins (including -i), custom config paths (-c), and complex YAML require
# manual review; do not guess at systemd quoting or K3s merge precedence.
config_override_pattern="K3S_CONFIG_FILE|--config|--node-ip|--flannel-iface|(^|[[:space:]\"'])-[ci]"
if grep -Eq -- "${config_override_pattern}" "${config_files[@]}"; then
  exit 1
fi
[[ ${#yaml_files[@]} -gt 0 ]]
# Validate complete documents in a deliberately small YAML subset, so quoted
# keys, aliases, merges or multiline scalars cannot hide an overriding pin.
# Unrelated top-level scalars and scalar lists are accepted. Every pin across
# all files must be the same nonempty scalar; pin lists/appends/nulls are refused.
awk -v expected_ip="${expected_ip}" -v expected_iface="${expected_iface}" '
function trim(value) {
  sub(/^[[:space:]]+/, "", value)
  sub(/[[:space:]]+$/, "", value)
  return value
}
function scalar(value, quote) {
  value = trim(value)
  quote = substr(value, 1, 1)
  if (quote == "\"" || quote == sprintf("%c", 39)) {
    value = substr(value, 2)
    closing = index(value, quote)
    if (!closing || substr(value, 1, closing - 1) ~ /\\/) return 0
    tail = substr(value, closing + 1)
    if (tail !~ /^([[:space:]]+#.*)?$/) return 0
    parsed_scalar = substr(value, 1, closing - 1)
  } else {
    if (value !~ /^[A-Za-z0-9_.\/:@,=+-]+([[:space:]]+#.*)?$/) return 0
    sub(/[[:space:]]+#.*$/, "", value)
    parsed_scalar = value
  }
  return 1
}
FNR == 1 { list_key = ""; content_seen = 0; document_seen = 0 }
/^[[:space:]]*(#.*)?$/ { next }
/^---[[:space:]]*$/ {
  if (content_seen || document_seen) exit 1
  document_seen = 1
  next
}
{
  content_seen = 1
  if ($0 ~ /^[[:space:]]/) {
    if (list_key == "" || $0 !~ /^[[:space:]]+-[[:space:]]+/) exit 1
    value = $0
    sub(/^[[:space:]]+-[[:space:]]+/, "", value)
    if (!scalar(value)) exit 1
    next
  }
  if ($0 !~ /^[A-Za-z][A-Za-z0-9_-]*[+]?:([[:space:]]|$)/) exit 1
  separator = index($0, ":")
  key = substr($0, 1, separator - 1)
  if (seen[FILENAME SUBSEP key]++) exit 1
  value = trim(substr($0, separator + 1))
  pin = key == "node-ip" || key == "flannel-iface"
  if (key == "node-ip+" || key == "flannel-iface+") exit 1
  list_key = ""
  if (value == "" || value ~ /^#/) {
    if (pin) exit 1
    list_key = key
    next
  }
  if (!scalar(value)) exit 1
  if (key == "node-ip") {
    if (parsed_scalar != expected_ip) exit 1
    ip_seen = 1
  }
  if (key == "flannel-iface") {
    if (parsed_scalar != expected_iface) exit 1
    iface_seen = 1
  }
}
END { if (!ip_seen || !iface_seen) exit 1 }
' "${yaml_files[@]}"
printf '%s\n' PERSISTENCE_OK
REMOTE_PERSISTENCE
then
  manual_pegasus_persistence "The default-path K3s pin check needs manual review: missing, conflicting, complex, overridden, or not safely owned configuration."
fi

for node in thinker pegasus; do
  case "${node}" in
    thinker) peer_ip=${pegasus_ip} ;;
    pegasus) peer_ip=${thinker_ip} ;;
  esac
  if ! route_result=$(ssh_node_script "${node}" "${peer_ip}" <<'REMOTE_ROUTE_CHECK'
set -euo pipefail
ip route get "$1" >/dev/null
printf '%s\n' ROUTE_OK
REMOTE_ROUTE_CHECK
  ); then
    die "NODE_ROUTE_UNAVAILABLE:${node}"
  fi
  [[ "${route_result}" == "ROUTE_OK" ]] || die "NODE_ROUTE_UNAVAILABLE:${node}"
done

detect_flannel_backend() {
  local node=$1
  ssh_node_sudo_script "${node}" <<'REMOTE_FLANNEL_BACKEND'
set -euo pipefail
files=(
  /etc/rancher/k3s/config.yaml
  /etc/systemd/system/k3s.service
  /etc/systemd/system/k3s-agent.service
  /etc/systemd/system/k3s.service.env
  /etc/systemd/system/k3s-agent.service.env
)
for directory in /etc/systemd/system/k3s.service.d /etc/systemd/system/k3s-agent.service.d; do
  if [[ -d "${directory}" ]]; then
    while IFS= read -r file; do files+=("${file}"); done < <(find "${directory}" -maxdepth 1 -type f -name '*.conf' -print | sort)
  fi
done
values=()
for file in "${files[@]}"; do
  [[ -f "${file}" ]] || continue
  while IFS= read -r value; do values+=("${value}"); done < <(
    grep -Eho -- '(--flannel-backend[=:[:space:]]+|flannel-backend:[[:space:]]*)(vxlan|host-gw|wireguard-native|none)' "${file}" 2>/dev/null \
      | sed -E 's/.*(vxlan|host-gw|wireguard-native|none).*/\1/' || true
  )
done
if [[ ${#values[@]} -eq 0 ]]; then
  printf '%s\n' DEFAULT
else
  printf '%s\n' "${values[@]}" | sort -u
fi
REMOTE_FLANNEL_BACKEND
}

thinker_backend=$(detect_flannel_backend thinker) || die "FLANNEL_BACKEND_UNAVAILABLE:thinker"
pegasus_backend=$(detect_flannel_backend pegasus) || die "FLANNEL_BACKEND_UNAVAILABLE:pegasus"
[[ "${thinker_backend}" == "${pegasus_backend}" ]] || die "FLANNEL_BACKEND_MISMATCH"
flannel_backend=${thinker_backend}
[[ "${flannel_backend}" == "DEFAULT" || "${flannel_backend}" == "vxlan" ]] || {
  die "FLANNEL_BACKEND_UNSUPPORTED:${flannel_backend}"
}

assert_ufw_secure() {
  local node=$1
  local status
  status=$(root_node_command "${node}" ufw status verbose 2>/dev/null) || die "UFW_STATUS_UNAVAILABLE:${node}"
  grep -Eq '^Status:[[:space:]]+active$' <<< "${status}" || die "UFW_NOT_ACTIVE:${node}"
  grep -Fq 'Default: deny (incoming), allow (outgoing), deny (routed)' <<< "${status}" || {
    die "UFW_DEFAULTS_NOT_FAIL_CLOSED:${node}"
  }
}

for node in thinker pegasus; do
  assert_ufw_secure "${node}"
done

ufw_has_fragment() {
  local node=$1
  local fragment=$2
  local added
  added=$(root_node_command "${node}" ufw show added 2>/dev/null) || die "UFW_RULES_UNAVAILABLE:${node}"
  grep -Fq -- "${fragment}" <<< "${added}"
}

ensure_ufw_rule() {
  local node=$1
  local fragment=$2
  shift 2
  if ufw_has_fragment "${node}" "${fragment}"; then
    return 0
  fi
  root_node_command "${node}" ufw "$@" >/dev/null || die "UFW_RULE_ADD_FAILED:${node}"
  ufw_has_fragment "${node}" "${fragment}" || die "UFW_RULE_VERIFY_FAILED:${node}"
}

for node in thinker pegasus; do
  ensure_ufw_rule "${node}" \
    "ufw allow from ${pod_cidr} comment 'k3s-pods'" \
    allow from "${pod_cidr}" to any comment k3s-pods
  ensure_ufw_rule "${node}" \
    "ufw allow from ${service_cidr} comment 'k3s-services'" \
    allow from "${service_cidr}" to any comment k3s-services
  ensure_ufw_rule "${node}" \
    "ufw route allow from ${pod_cidr} comment 'k3s-pod-routing'" \
    route allow from "${pod_cidr}" to any comment k3s-pod-routing
done

ensure_ufw_rule thinker \
  "ufw allow from ${pegasus_ip} to any port 6443 proto tcp" \
  allow from "${pegasus_ip}" to any port 6443 proto tcp comment k3s-api-from-pegasus

for node in thinker pegasus; do
  case "${node}" in
    thinker) peer_ip=${pegasus_ip} ;;
    pegasus) peer_ip=${thinker_ip} ;;
  esac
  ensure_ufw_rule "${node}" \
    "ufw allow from ${peer_ip} to any port 8472 proto udp" \
    allow from "${peer_ip}" to any port 8472 proto udp comment k3s-flannel-vxlan
  ensure_ufw_rule "${node}" \
    "ufw allow from ${peer_ip} to any port 10250 proto tcp" \
    allow from "${peer_ip}" to any port 10250 proto tcp comment k3s-kubelet
done

if [[ "${custom_state}" == ABSENT ]]; then
  kubectl -n "${KUBE_SYSTEM_NAMESPACE}" create configmap coredns-custom \
    --from-literal="${COREDNS_CUSTOM_KEY}=${coredns_override}" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null || die "COREDNS_CUSTOM_APPLY_FAILED"
fi

for ((attempt = 0; attempt < 60; attempt++)); do
  coredns_pod_facts=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get pods -l k8s-app=kube-dns \
    -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.spec.nodeName}{"\t"}{.status.podIP}{"\t"}{.status.containerStatuses[0].ready}{"\n"}{end}' \
    2>/dev/null || true)
  while IFS=$'\t' read -r candidate_pod candidate_node candidate_ip candidate_ready; do
    if [[ "${candidate_node}" == "thinker" && "${candidate_ready}" == "true" && -n "${candidate_ip}" ]]; then
      coredns_pod=${candidate_pod}
      coredns_ip=${candidate_ip}
      break 2
    fi
  done <<< "${coredns_pod_facts}"
  sleep 2
done
[[ -n "${coredns_pod}" && -n "${coredns_ip}" ]] || die "COREDNS_OVERRIDE_NOT_LOADED"

existing_pod_name=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get pod "${VERIFY_POD_NAME}" \
  --ignore-not-found -o name 2>/dev/null) || die "VERIFY_POD_READ_FAILED"
if [[ -n "${existing_pod_name}" ]]; then
  existing_label=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get pod "${VERIFY_POD_NAME}" \
    -o jsonpath='{.metadata.labels.app\.kubernetes\.io/name}' 2>/dev/null || true)
  [[ "${existing_label}" == "${VERIFY_POD_LABEL}" ]] || die "VERIFY_POD_NAME_CONFLICT"
  kubectl -n "${KUBE_SYSTEM_NAMESPACE}" delete pod "${VERIFY_POD_NAME}" --wait=true >/dev/null \
    || die "VERIFY_POD_CLEANUP_FAILED"
fi

verify_pod_created=false
cleanup_verify_pod() {
  if [[ "${verify_pod_created}" == true ]]; then
    kubectl -n "${KUBE_SYSTEM_NAMESPACE}" delete pod "${VERIFY_POD_NAME}" \
      --ignore-not-found --wait=true >/dev/null 2>&1 || {
      printf 'HOME_K3S_NETWORK_ERROR:VERIFY_POD_CLEANUP_FAILED\n' >&2
      return 1
    }
  fi
}
trap cleanup_all EXIT

kubectl -n "${KUBE_SYSTEM_NAMESPACE}" create -f - <<EOF >/dev/null
apiVersion: v1
kind: Pod
metadata:
  name: ${VERIFY_POD_NAME}
  labels:
    app.kubernetes.io/name: ${VERIFY_POD_LABEL}
    app.kubernetes.io/part-of: cpdi
spec:
  automountServiceAccountToken: false
  enableServiceLinks: false
  nodeName: pegasus
  restartPolicy: Never
  securityContext:
    runAsNonRoot: true
    runAsUser: 1000
    runAsGroup: 1000
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: verify
      image: ${verify_image}
      imagePullPolicy: IfNotPresent
      command: ["/bin/sh", "-ceu", "sleep 300"]
      resources:
        requests:
          cpu: 10m
          memory: 16Mi
        limits:
          cpu: 50m
          memory: 32Mi
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop: ["ALL"]
EOF
verify_pod_created=true

kubectl -n "${KUBE_SYSTEM_NAMESPACE}" wait pod/${VERIFY_POD_NAME} \
  --for=condition=Ready --timeout=120s >/dev/null || die "VERIFY_POD_NOT_READY"
verify_node=$(kubectl -n "${KUBE_SYSTEM_NAMESPACE}" get pod "${VERIFY_POD_NAME}" \
  -o jsonpath='{.spec.nodeName}' 2>/dev/null) || die "VERIFY_POD_FACTS_UNAVAILABLE"
[[ "${verify_node}" == pegasus ]] || die "VERIFY_POD_WRONG_NODE"

dns_verified=false
for ((attempt = 0; attempt < 60; attempt++)); do
  if kubectl -n "${KUBE_SYSTEM_NAMESPACE}" exec "${VERIFY_POD_NAME}" -- sh -ceu '
getent ahostsv4 kubernetes.default.svc.cluster.local >/dev/null
getent ahostsv4 kube-dns.kube-system.svc.cluster.local >/dev/null
getent ahostsv4 "$1" >/dev/null
' -- "${dns_probe_name}"; then
    dns_verified=true
    break
  fi
  sleep 2
done
[[ "${dns_verified}" == true ]] || die "POD_DNS_VERIFY_FAILED"

kubectl -n "${KUBE_SYSTEM_NAMESPACE}" exec "${VERIFY_POD_NAME}" -- \
  curl --fail --silent --show-error --connect-timeout 3 --max-time 5 \
  "http://${coredns_ip}:8080/health" >/dev/null || die "CROSS_NODE_POD_NETWORK_FAILED"

kubectl -n "${KUBE_SYSTEM_NAMESPACE}" exec "${VERIFY_POD_NAME}" -- sh -ceu '
status=$(curl --silent --show-error --insecure --connect-timeout 3 --max-time 5 \
  --output /dev/null --write-out "%{http_code}" \
  https://kubernetes.default.svc.cluster.local:443/version)
[[ "${status}" != 000 ]]
' || die "CROSS_NODE_SERVICE_NETWORK_FAILED"

printf 'HOME_K3S_HOME_NETWORK_PASS\n'
