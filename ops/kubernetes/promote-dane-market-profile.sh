#!/usr/bin/env bash
set -euo pipefail

namespace="${CPDI_KUBERNETES_NAMESPACE:-cpdi}"
timeout_seconds="${CPDI_ROLLOUT_TIMEOUT_SECONDS:-600}"

fail() {
  printf '%s\n' "$1" >&2
  exit 1
}

command -v kubectl >/dev/null 2>&1 || fail "CPDI_DANE_PROMOTION_KUBECTL_MISSING"

release_id=$(kubectl -n "${namespace}" get configmap/cpdi-runtime -o jsonpath='{.data.CPDI_RELEASE_ID}') || \
  fail "CPDI_DANE_PROMOTION_RELEASE_UNAVAILABLE"
existing_manifest=$(kubectl -n "${namespace}" get configmap/cpdi-runtime -o jsonpath='{.data.CPDI_API_ACTIVATION_FILE}') || \
  fail "CPDI_DANE_PROMOTION_ACTIVATION_UNAVAILABLE"
[[ -n "${release_id}" && -n "${existing_manifest}" ]] || fail "CPDI_DANE_PROMOTION_ACTIVATION_UNAVAILABLE"

manifest_directory=${existing_manifest%/*}
combined_manifest="${manifest_directory}/activation-manifest-with-dane.json"

result=$(kubectl -n "${namespace}" exec deployment/cpdi-api -c api -- \
  python -m ops.runtime.promote_dane_profile \
    --existing-manifest "${existing_manifest}" \
    --output "${combined_manifest}" \
    --release-id "${release_id}") || fail "CPDI_DANE_PROMOTION_BUILD_FAILED"
printf '%s\n' "${result}" | grep -q '^CPDI_DANE_PROMOTION_RESULT:' || \
  fail "CPDI_DANE_PROMOTION_RESULT_MISSING"

patch_payload=$(python3 - "${combined_manifest}" <<'PY'
import json
import sys
print(json.dumps({"data": {"CPDI_API_ACTIVATION_FILE": sys.argv[1]}}))
PY
)
kubectl -n "${namespace}" patch configmap/cpdi-runtime --type=merge -p "${patch_payload}" >/dev/null || \
  fail "CPDI_DANE_PROMOTION_PATCH_FAILED"
kubectl -n "${namespace}" rollout restart deployment/cpdi-api >/dev/null || \
  fail "CPDI_DANE_PROMOTION_RESTART_FAILED"
kubectl -n "${namespace}" rollout status deployment/cpdi-api --timeout="${timeout_seconds}s" >/dev/null || \
  fail "CPDI_DANE_PROMOTION_ROLLOUT_FAILED"

kubectl -n "${namespace}" exec -i deployment/cpdi-api -c api -- python - "${release_id}" <<'PY' || \
  fail "CPDI_DANE_PROMOTION_LIVE_VERIFY_FAILED"
import json
import sys
import urllib.request
from pathlib import Path

release_id = sys.argv[1]
token = Path("/srv/cpdi/state/bootstrap-api-token").read_text(encoding="utf-8").strip()
request = urllib.request.Request(
    "http://127.0.0.1:8000/v1/geographies/geo-divipola-05/profile",
    headers={
        "Authorization": f"Bearer {token}",
        "X-Purpose-Code": "release_activation",
    },
)
with urllib.request.urlopen(request, timeout=15) as response:
    payload = json.load(response)
if payload.get("geography", {}).get("code") != "05":
    raise SystemExit("DANE_PROFILE_GEOGRAPHY_INVALID")
if len(payload.get("metrics", [])) != 11 or len(payload.get("source_revision_ids", [])) != 10:
    raise SystemExit("DANE_PROFILE_COVERAGE_INVALID")
with urllib.request.urlopen("http://127.0.0.1:8000/health/ready", timeout=5) as response:
    health = json.load(response)
if health.get("release_id") != release_id or "geography_profiles" in health.get("degraded_features", []):
    raise SystemExit("DANE_PROFILE_HEALTH_INVALID")
print(json.dumps({"status": "verified", "geography_code": "05", "metrics": 11, "source_revisions": 10}, sort_keys=True))
PY

printf '%s\n' "${result}"
