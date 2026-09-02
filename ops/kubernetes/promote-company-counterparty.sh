#!/usr/bin/env bash
set -euo pipefail

root_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
namespace="cpdi"
evidence_path="${root_dir}/releases/native_stack_r1/company-counterparty-k3s-verification-2026-08-31.json"
asserted_release_id=""
timeout_seconds="1800"

usage() {
  cat >&2 <<'EOF'
Usage: promote-company-counterparty.sh [options]

Options:
  --evidence PATH          Secret-free, reconciled Company 360 evidence receipt
                           (default: the tracked home-K3s receipt).
  --release-id ID          Optional assertion for the currently deployed sha-* release.
  --namespace NAME         Kubernetes namespace (default: cpdi).
  --timeout-seconds N      Rollout/wait timeout, 30..3600 seconds (default: 1800).
  --help                   Show this usage text.
EOF
}

fail() {
  printf '%s\n' "$1" >&2
  exit 1
}

while (($# > 0)); do
  case "$1" in
    --evidence)
      (($# >= 2)) || fail "CPDI_PROMOTION_EVIDENCE_PATH_REQUIRED"
      evidence_path="$2"
      shift 2
      ;;
    --release-id)
      (($# >= 2)) || fail "CPDI_PROMOTION_RELEASE_ID_REQUIRED"
      asserted_release_id="$2"
      shift 2
      ;;
    --namespace)
      (($# >= 2)) || fail "CPDI_PROMOTION_NAMESPACE_REQUIRED"
      namespace="$2"
      shift 2
      ;;
    --timeout-seconds)
      (($# >= 2)) || fail "CPDI_PROMOTION_TIMEOUT_REQUIRED"
      timeout_seconds="$2"
      shift 2
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      fail "CPDI_PROMOTION_ARGUMENT_INVALID"
      ;;
  esac
done

[[ -n "${evidence_path}" ]] || fail "CPDI_PROMOTION_EVIDENCE_PATH_REQUIRED"
[[ "${evidence_path}" == /* ]] || fail "CPDI_PROMOTION_EVIDENCE_PATH_NOT_ABSOLUTE"
[[ "${namespace}" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ ]] || \
  fail "CPDI_PROMOTION_NAMESPACE_INVALID"
[[ "${timeout_seconds}" =~ ^[0-9]+$ ]] || fail "CPDI_PROMOTION_TIMEOUT_INVALID"
((timeout_seconds >= 30 && timeout_seconds <= 3600)) || fail "CPDI_PROMOTION_TIMEOUT_INVALID"

for command in kubectl python3; do
  command -v "${command}" >/dev/null 2>&1 || fail "CPDI_PROMOTION_TOOL_MISSING:${command}"
done

if [[ -n "${asserted_release_id}" ]]; then
  [[ "${asserted_release_id}" =~ ^sha-[0-9a-f]{40}$ ]] || \
    fail "CPDI_PROMOTION_RELEASE_ID_INVALID"
fi

deployed_release=$(kubectl -n "${namespace}" get configmap/cpdi-runtime \
  -o jsonpath='{.data.CPDI_RELEASE_ID}' 2>/dev/null) || \
  fail "CPDI_PROMOTION_RUNTIME_CONFIG_UNAVAILABLE"
[[ "${deployed_release}" =~ ^sha-[0-9a-f]{40}$ ]] || \
  fail "CPDI_PROMOTION_DEPLOYED_RELEASE_INVALID"
if [[ -n "${asserted_release_id}" && "${asserted_release_id}" != "${deployed_release}" ]]; then
  fail "CPDI_PROMOTION_RELEASE_ASSERTION_MISMATCH"
fi
release_id="${deployed_release}"

work_dir=$(kubectl -n "${namespace}" get configmap/cpdi-runtime \
  -o jsonpath='{.data.CPDI_WORK_DIR}' 2>/dev/null) || \
  fail "CPDI_PROMOTION_WORK_DIR_UNAVAILABLE"
[[ "${work_dir}" == "/srv/cpdi/work" ]] || fail "CPDI_PROMOTION_WORK_DIR_INVALID"
expected_manifest_path="${work_dir}/release-evidence/${release_id}/activation-manifest.json"

expected_api_image="ghcr.io/nicoceron/col-data-engine/api:${release_id}"
expected_dagster_image="ghcr.io/nicoceron/col-data-engine/dagster:${release_id}"
api_image=$(kubectl -n "${namespace}" get deployment/cpdi-api \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="api")].image}' 2>/dev/null) || \
  fail "CPDI_PROMOTION_API_DEPLOYMENT_UNAVAILABLE"
dagster_image=$(kubectl -n "${namespace}" get deployment/dagster-code \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="dagster-code")].image}' 2>/dev/null) || \
  fail "CPDI_PROMOTION_DAGSTER_DEPLOYMENT_UNAVAILABLE"
[[ "${api_image}" == "${expected_api_image}" ]] || fail "CPDI_PROMOTION_API_RELEASE_MISMATCH"
[[ "${dagster_image}" == "${expected_dagster_image}" ]] || \
  fail "CPDI_PROMOTION_DAGSTER_RELEASE_MISMATCH"

existing_activation_path=$(kubectl -n "${namespace}" get configmap/cpdi-runtime \
  -o jsonpath='{.data.CPDI_API_ACTIVATION_FILE}' 2>/dev/null) || \
  fail "CPDI_PROMOTION_ACTIVATION_CONFIG_UNAVAILABLE"
if [[ -n "${existing_activation_path}" && "${existing_activation_path}" != "${expected_manifest_path}" ]]; then
  fail "CPDI_PROMOTION_ACTIVATION_PATH_CONFLICT"
fi

kubectl -n "${namespace}" wait --for=condition=available deployment/cpdi-api \
  --timeout="${timeout_seconds}s" >/dev/null 2>&1 || fail "CPDI_PROMOTION_API_NOT_AVAILABLE"
kubectl -n "${namespace}" wait --for=condition=available deployment/dagster-code \
  --timeout="${timeout_seconds}s" >/dev/null 2>&1 || fail "CPDI_PROMOTION_DAGSTER_NOT_AVAILABLE"

if ! api_pod_image=$(kubectl -n "${namespace}" get pods -l app.kubernetes.io/name=cpdi-api \
  -o jsonpath='{.items[0].spec.containers[?(@.name=="api")].image}' 2>/dev/null); then
  fail "CPDI_PROMOTION_API_POD_UNAVAILABLE"
fi
[[ "${api_pod_image}" == "${expected_api_image}" ]] || fail "CPDI_PROMOTION_API_POD_RELEASE_MISMATCH"

if ! dagster_pod_image=$(kubectl -n "${namespace}" get pods -l app.kubernetes.io/name=dagster-code \
  -o jsonpath='{.items[0].spec.containers[?(@.name=="dagster-code")].image}' 2>/dev/null); then
  fail "CPDI_PROMOTION_DAGSTER_POD_UNAVAILABLE"
fi
[[ "${dagster_pod_image}" == "${expected_dagster_image}" ]] || \
  fail "CPDI_PROMOTION_DAGSTER_POD_RELEASE_MISMATCH"

python3 - "${evidence_path}" "${release_id}" <<'PY'
import json
import re
import sys
from pathlib import Path


class InvalidEvidence(Exception):
    pass


ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")
HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
FORBIDDEN_KEYS = {
    "access_token",
    "address",
    "api_token",
    "authorization",
    "company_name",
    "company_nit",
    "counterparty_name",
    "counterparty_nit",
    "credential",
    "credentials",
    "email",
    "entity_name",
    "identifier",
    "identifier_value",
    "identifiers",
    "literal_identifier",
    "names",
    "nit",
    "password",
    "person_name",
    "phone",
    "preferred_name",
    "raw_data",
    "raw_rows",
    "raw_values",
    "secret",
    "secrets",
}
TARGETS = {
    "entity_current": "gold.entity_current",
    "entity_relationship": "gold.entity_relationship",
    "quality_profiles": "gold.quality_profiles",
    "company_entity_profiles": "gold.company_counterparty_entity_profiles",
    "company_entity_relationships": "gold.company_counterparty_entity_relationships",
    "company_match_candidates": "gold.company_counterparty_match_candidates",
    "company_financial_observations": "gold.company_counterparty_financial_observations",
    "company_procurement_observations": "gold.company_counterparty_procurement_observations",
    "company_review_signals": "gold.company_counterparty_review_signals",
    "company_composite_lineage": "gold.company_counterparty_composite_lineage",
}
REQUIRED_QUERIES = {
    "company-counterparty-financials-v1",
    "company-counterparty-procurement-v1",
    "company-counterparty-profile-v1",
    "company-counterparty-relationships-v1",
    "company-counterparty-review-signals-v1",
}


def require(condition: bool, code: str) -> None:
    if not condition:
        raise InvalidEvidence(code)


def safe_id(value: object) -> bool:
    return isinstance(value, str) and ID_PATTERN.fullmatch(value) is not None


def safe_hash(value: object) -> bool:
    return isinstance(value, str) and HASH_PATTERN.fullmatch(value) is not None


def integer(value: object, *, minimum: int = 0) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def walk_for_forbidden_keys(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            require(isinstance(key, str), "NON_STRING_EVIDENCE_KEY")
            normalized = key.casefold().replace("-", "_")
            require(normalized not in FORBIDDEN_KEYS, "EVIDENCE_CONTAINS_SENSITIVE_FIELD")
            walk_for_forbidden_keys(child)
    elif isinstance(value, list):
        for child in value:
            walk_for_forbidden_keys(child)


def validate_k3s_evidence(evidence: dict[str, object], release_id: str) -> None:
    release = evidence.get("release")
    require(isinstance(release, dict), "RELEASE_EVIDENCE_REQUIRED")
    require(release.get("source_commit") == release_id.removeprefix("sha-"), "RELEASE_COMMIT_MISMATCH")
    require(release.get("release_id") == release_id, "RELEASE_ID_MISMATCH")
    require(release.get("image_pull_policy") == "Never", "RELEASE_IMAGE_POLICY_INVALID")

    privacy = evidence.get("privacy")
    require(isinstance(privacy, dict), "PRIVACY_EVIDENCE_REQUIRED")
    for field in (
        "contains_company_identifier",
        "contains_company_name",
        "contains_api_token",
        "contains_credentials",
        "contains_raw_rows",
        "contains_raw_values",
        "raw_or_bronze_public_api",
    ):
        require(privacy.get(field) is False, "PRIVACY_EVIDENCE_NOT_CLEAN")

    cluster = evidence.get("cluster")
    require(isinstance(cluster, dict), "CLUSTER_EVIDENCE_REQUIRED")
    require(cluster.get("application_pods") == 4, "APPLICATION_POD_COUNT_INVALID")
    require(cluster.get("ready_application_pods") == 4, "APPLICATION_PODS_NOT_READY")
    require(cluster.get("application_container_restarts") == 0, "APPLICATION_RESTARTS_PRESENT")
    volume = cluster.get("persistent_volume")
    require(isinstance(volume, dict) and volume.get("reclaim_policy") == "Retain", "PV_POLICY_INVALID")

    registry = evidence.get("registry_acceptance")
    require(isinstance(registry, dict) and registry.get("status") == "pass", "REGISTRY_NOT_ACCEPTED")
    require(registry.get("checks_passed") == registry.get("checks_total") == 11, "REGISTRY_CHECKS_INCOMPLETE")
    for field in (
        "current_resolution_gaps",
        "metadata_claim_disposition_gaps",
        "metadata_key_disposition_gaps",
        "current_field_disposition_gaps",
        "canonical_reference_gaps",
        "asset_metadata_gaps",
        "asset_ontology_gaps",
        "cross_source_column_disposition_gaps",
        "cross_source_family_coverage_gaps",
        "joins_reviewed_true",
        "automatic_duplicate_representatives",
    ):
        require(registry.get(field) == 0, "REGISTRY_GAP_PRESENT")
    require(registry.get("machine_resolution_coverage") == "complete_for_dated_evidence_set", "REGISTRY_COVERAGE_INCOMPLETE")
    require(registry.get("human_semantic_approval") == "not_asserted", "SEMANTIC_APPROVAL_OVERCLAIMED")
    require(registry.get("all_candidates_review_required") is True, "CANDIDATE_REVIEW_BYPASSED")
    require(registry.get("all_candidates_auto_usable") is False, "CANDIDATE_AUTO_USE_ENABLED")
    require(registry.get("all_joins_review_required") is True, "JOIN_REVIEW_BYPASSED")

    company = evidence.get("company_360")
    require(isinstance(company, dict), "COMPANY_EVIDENCE_REQUIRED")
    require(safe_id(company.get("materialization_id")), "MATERIALIZATION_ID_INVALID")
    require(company.get("catalog_discovered") == registry.get("socrata_current"), "CATALOG_COUNT_MISMATCH")
    require(company.get("catalog_terminal") is True, "CATALOG_NOT_TERMINAL")
    require(integer(company.get("bounded_source_receipts"), minimum=1), "SOURCE_EVIDENCE_REQUIRED")
    require(company.get("full_source_coverage_claimed") is False, "SOURCE_COVERAGE_OVERCLAIMED")
    require(company.get("raw_evidence_persisted") is True, "RAW_EVIDENCE_NOT_PERSISTED")
    require(company.get("transient_silver_persisted") is False, "TRANSIENT_SILVER_PERSISTED")
    require(company.get("atomic_gold_commits") == 10, "ATOMIC_COMMIT_COUNT_INVALID")
    gold = company.get("gold_counts")
    require(isinstance(gold, dict), "GOLD_COUNTS_REQUIRED")
    expected_gold = {
        "entity_current": 2,
        "entity_relationship": 1,
        "financial_observations": 5,
        "procurement_observations": 2,
        "company_profiles": 2,
        "company_relationships": 1,
        "match_candidates": 3,
        "review_signals": 2,
        "composite_lineage": 19,
        "quality_profiles": 1,
    }
    require(gold == expected_gold, "GOLD_COUNTS_MISMATCH")

    journey = company.get("api_journey")
    require(isinstance(journey, dict), "QUERY_EVIDENCE_REQUIRED")
    expected_rows = {
        "financials": 5,
        "procurement": 2,
        "profile": 1,
        "relationships_query": 1,
        "review_signals": 2,
    }
    for name, rows in expected_rows.items():
        item = journey.get(name)
        require(isinstance(item, dict) and item.get("status") == 200, "QUERY_EVIDENCE_NOT_PASS")
        require(item.get("rows") == rows, "QUERY_ROW_COUNT_INVALID")
        require(integer(item.get("evidence"), minimum=1), "QUERY_RECEIPT_MISSING")
        require(item.get("truncated") is False, "QUERY_EVIDENCE_TRUNCATED")
    wrong = journey.get("wrong_materialization")
    require(isinstance(wrong, dict) and wrong.get("status") == 200 and wrong.get("rows") == 0, "MATERIALIZATION_ISOLATION_FAILED")
    require(journey.get("unauthenticated_entity_detail_status") == 401, "ENTITY_AUTHORIZATION_FAILED")

    identity = company.get("identity_policy")
    require(isinstance(identity, dict), "IDENTITY_POLICY_REQUIRED")
    require(identity.get("name_only_merge") is False, "NAME_ONLY_MERGE_ENABLED")
    require(identity.get("candidate_auto_usable") is False, "CANDIDATE_AUTO_USE_ENABLED")
    require(identity.get("provider_collision_fails_closed") is True, "PROVIDER_COLLISION_POLICY_INVALID")
    require(identity.get("compliance_conclusion_automatic") is False, "COMPLIANCE_CONCLUSION_ENABLED")

    cleanup = evidence.get("cleanup")
    require(isinstance(cleanup, dict), "CLEANUP_EVIDENCE_REQUIRED")
    for field in (
        "per_run_secret_present",
        "per_run_configmap_present",
        "per_run_job_present",
        "network_debug_daemonset_present",
        "local_sensitive_working_copy_present",
    ):
        require(cleanup.get(field) is False, "SCRATCH_CLEANUP_INCOMPLETE")
    require(cleanup.get("retained_pegasus_evidence_present") is True, "RETAINED_EVIDENCE_MISSING")

    activation = evidence.get("activation")
    require(isinstance(activation, dict), "ACTIVATION_EVIDENCE_REQUIRED")
    require(activation.get("manifest_path") == f"/srv/cpdi/work/release-evidence/{release_id}/activation-manifest.json", "ACTIVATION_PATH_MISMATCH")
    require(safe_hash(activation.get("manifest_sha256")), "ACTIVATION_HASH_INVALID")
    require(activation.get("analytical_query") == "promoted", "ANALYTICAL_QUERY_NOT_PROMOTED")
    require(activation.get("entities") == "active", "ENTITIES_NOT_ACTIVE")


def validate() -> None:
    evidence_file = Path(sys.argv[1])
    release_id = sys.argv[2]
    require(evidence_file.is_absolute(), "EVIDENCE_PATH_NOT_ABSOLUTE")
    require(not evidence_file.is_symlink() and evidence_file.is_file(), "EVIDENCE_FILE_INVALID")
    require(0 < evidence_file.stat().st_size <= 64 * 1024 * 1024, "EVIDENCE_FILE_SIZE_INVALID")
    try:
        evidence = json.loads(evidence_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError):
        raise InvalidEvidence("EVIDENCE_JSON_INVALID") from None
    require(isinstance(evidence, dict), "EVIDENCE_OBJECT_REQUIRED")
    walk_for_forbidden_keys(evidence)
    require(evidence.get("status") == "pass", "EVIDENCE_STATUS_NOT_PASS")
    if evidence.get("schema_version") == "1.0":
        require(evidence.get("scope") == "home_k3s_pilot_registry_and_company_360_acceptance", "EVIDENCE_SCOPE_INVALID")
        validate_k3s_evidence(evidence, release_id)
        return
    require(evidence.get("schema_version") == "2.0", "EVIDENCE_SCHEMA_INVALID")
    require(
        evidence.get("scope") == "bounded_live_source_to_atomic_gold_and_approved_queries",
        "EVIDENCE_SCOPE_INVALID",
    )
    require(evidence.get("worktree_under_test") is False, "EVIDENCE_WORKTREE_NOT_REPRODUCIBLE")
    require(evidence.get("base_commit") == release_id.removeprefix("sha-"), "RELEASE_COMMIT_MISMATCH")

    privacy = evidence.get("privacy")
    require(isinstance(privacy, dict), "PRIVACY_EVIDENCE_REQUIRED")
    for field in (
        "contains_company_nit",
        "contains_names",
        "contains_raw_rows",
        "contains_credentials",
        "raw_or_bronze_public_api",
    ):
        require(privacy.get(field) is False, "PRIVACY_EVIDENCE_NOT_CLEAN")

    lane = evidence.get("lane")
    sources = evidence.get("sources")
    require(isinstance(lane, dict) and isinstance(sources, list) and sources, "SOURCE_EVIDENCE_REQUIRED")
    require(lane.get("status") == "complete", "SOURCE_LANE_NOT_COMPLETE")
    require(lane.get("receipt_status") == "complete", "SOURCE_RECEIPT_NOT_COMPLETE")
    require(lane.get("full_coverage_claimed") is False, "SOURCE_COVERAGE_OVERCLAIMED")
    require(lane.get("source_receipt_count") == len(sources), "SOURCE_RECEIPT_COUNT_MISMATCH")
    source_revisions = set()
    for source in sources:
        require(isinstance(source, dict), "SOURCE_RECEIPT_INVALID")
        revision_id = source.get("revision_id")
        require(safe_id(revision_id), "SOURCE_REVISION_INVALID")
        source_revisions.add(revision_id)
        for field in ("body_sha256", "manifest_hash", "row_hash"):
            require(safe_hash(source.get(field)), "SOURCE_HASH_INVALID")
        for field in ("byte_count", "page_count", "row_count"):
            require(integer(source.get(field)), "SOURCE_COUNT_INVALID")
        require(source.get("full_coverage_claimed") is False, "SOURCE_COVERAGE_OVERCLAIMED")

    materialization = evidence.get("materialization")
    require(isinstance(materialization, dict), "MATERIALIZATION_EVIDENCE_REQUIRED")
    require(safe_id(materialization.get("materialization_id")), "MATERIALIZATION_ID_INVALID")
    require(materialization.get("atomic_commit_count") == 10, "ATOMIC_COMMIT_COUNT_INVALID")
    require(materialization.get("raw_evidence_persisted") is True, "RAW_EVIDENCE_NOT_PERSISTED")
    require(materialization.get("transient_silver_persisted") is False, "TRANSIENT_SILVER_PERSISTED")
    materialization_revisions = set()
    for key, table_name in TARGETS.items():
        receipt = materialization.get(key)
        require(isinstance(receipt, dict), "MATERIALIZATION_COMMIT_MISSING")
        require(receipt.get("target_table") == table_name, "MATERIALIZATION_TARGET_MISMATCH")
        require(safe_id(receipt.get("snapshot_id")), "MATERIALIZATION_SNAPSHOT_INVALID")
        require(safe_hash(receipt.get("schema_hash")), "MATERIALIZATION_SCHEMA_HASH_INVALID")
        require(integer(receipt.get("rows_written")), "MATERIALIZATION_ROW_COUNT_INVALID")
        require(integer(receipt.get("files_written")), "MATERIALIZATION_FILE_COUNT_INVALID")
        if receipt["rows_written"] > 0:
            require(receipt["files_written"] > 0, "MATERIALIZATION_FILES_MISSING")
        revisions = receipt.get("source_revision_ids")
        require(isinstance(revisions, list) and revisions, "MATERIALIZATION_LINEAGE_MISSING")
        require(revisions == sorted(set(revisions)), "MATERIALIZATION_LINEAGE_NOT_DETERMINISTIC")
        require(all(safe_id(item) for item in revisions), "MATERIALIZATION_REVISION_INVALID")
        materialization_revisions.update(revisions)

    review = evidence.get("review_controls")
    cleanup = evidence.get("cleanup")
    require(isinstance(review, dict) and isinstance(cleanup, dict), "REVIEW_EVIDENCE_REQUIRED")
    normalization_issues = review.get("normalization_issues")
    pattern_signals = review.get("pattern_signals")
    require(isinstance(normalization_issues, list), "NORMALIZATION_EVIDENCE_INVALID")
    require(isinstance(pattern_signals, list), "PATTERN_EVIDENCE_INVALID")
    require(
        all(isinstance(item, dict) and item.get("review_required") is True for item in normalization_issues),
        "NORMALIZATION_REVIEW_BYPASSED",
    )
    require(
        all(isinstance(item, dict) and item.get("review_status") == "review_required" for item in pattern_signals),
        "PATTERN_REVIEW_BYPASSED",
    )
    absence_reason_codes = {
        item.get("reason_code") for item in pattern_signals if isinstance(item, dict)
    }

    for key in (
        "entity_current",
        "quality_profiles",
        "company_entity_profiles",
        "company_composite_lineage",
    ):
        require(materialization[key]["rows_written"] > 0, "MATERIALIZATION_REQUIRED_TABLE_EMPTY")
    if materialization["company_financial_observations"]["rows_written"] == 0:
        require(
            "supersociedades_profile_not_observed" in absence_reason_codes,
            "FINANCIAL_ABSENCE_NOT_EXPLAINED",
        )
    if materialization["company_procurement_observations"]["rows_written"] == 0:
        require(
            bool(
                {
                    "secop_provider_code_not_observed",
                    "bounded_contract_query_returned_no_rows",
                }
                & absence_reason_codes
            ),
            "PROCUREMENT_ABSENCE_NOT_EXPLAINED",
        )
    require(materialization_revisions == source_revisions, "MATERIALIZATION_SOURCE_LINEAGE_MISMATCH")

    queries = evidence.get("approved_query_verification")
    require(isinstance(queries, dict) and queries.get("status") == "pass", "QUERY_EVIDENCE_NOT_PASS")
    require(queries.get("contains_rows") is False, "QUERY_EVIDENCE_CONTAINS_ROWS")
    query_items = queries.get("queries")
    require(isinstance(query_items, dict) and set(query_items) == REQUIRED_QUERIES, "QUERY_EVIDENCE_SET_INVALID")
    for query_id, query in query_items.items():
        require(isinstance(query, dict), "QUERY_EVIDENCE_INVALID")
        require(safe_hash(query.get("query_hash")), "QUERY_HASH_INVALID")
        require(integer(query.get("row_count")), "QUERY_ROW_COUNT_INVALID")
        require(integer(query.get("column_count"), minimum=1), "QUERY_COLUMN_COUNT_INVALID")
        require(integer(query.get("evidence_count"), minimum=1), "QUERY_RECEIPT_MISSING")
        require(query.get("truncated") is False, "QUERY_EVIDENCE_TRUNCATED")
        if query_id == "company-counterparty-financials-v1":
            require(
                query["row_count"]
                == materialization["company_financial_observations"]["rows_written"],
                "QUERY_MATERIALIZATION_COUNT_MISMATCH",
            )
        elif query_id == "company-counterparty-procurement-v1":
            require(
                query["row_count"]
                == materialization["company_procurement_observations"]["rows_written"],
                "QUERY_MATERIALIZATION_COUNT_MISMATCH",
            )

    graph = evidence.get("graph")
    semantics = evidence.get("resolution_semantics")
    require(isinstance(graph, dict) and isinstance(semantics, dict), "GRAPH_EVIDENCE_REQUIRED")
    require(graph.get("candidate_auto_usable") is False, "CANDIDATE_AUTO_USE_ENABLED")
    require(graph.get("name_only_auto_merge") is False, "NAME_ONLY_MERGE_ENABLED")
    require(semantics.get("candidates_and_signals_auto_usable") is False, "SIGNAL_AUTO_USE_ENABLED")
    require(semantics.get("machine_disposition_coverage") == "complete", "GRAPH_DISPOSITION_INCOMPLETE")

    require(cleanup.get("status") == "clean", "SCRATCH_CLEANUP_INCOMPLETE")
    for field in ("remaining_paths", "tracked_paths"):
        require(cleanup.get(field) == 0, "SCRATCH_CLEANUP_INCOMPLETE")


try:
    validate()
except InvalidEvidence as error:
    raise SystemExit(f"CPDI_PROMOTION_EVIDENCE_INVALID:{error}") from None
except Exception:
    raise SystemExit("CPDI_PROMOTION_EVIDENCE_INVALID:EVIDENCE_VALIDATION_FAILED") from None
PY

if ! kubectl -n "${namespace}" exec deployment/cpdi-api -c api -- python -c '
import json
import sys
import urllib.request

with urllib.request.urlopen("http://127.0.0.1:8000/health/live", timeout=5) as response:
    payload = json.load(response)
if payload.get("status") != "ok" or payload.get("release_id") != sys.argv[1]:
    raise SystemExit("CPDI_API_LIVE_RELEASE_INVALID")
' "${release_id}" >/dev/null 2>&1; then
  fail "CPDI_PROMOTION_API_LIVE_CHECK_FAILED"
fi

stage_output=$(kubectl -n "${namespace}" exec -i deployment/dagster-code -c dagster-code -- \
  python -c '
import hashlib
import json
import os
import re
import sys
from pathlib import Path


class PromotionFailure(Exception):
    def __init__(self, code):
        self.code = code


def reject(code):
    raise PromotionFailure(code)


def require(condition, code):
    if not condition:
        reject(code)


def safe_hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def safe_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}", value) is not None


def integer(value, minimum=0):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def file_hash(path):
    require(path.is_absolute() and not path.is_symlink() and path.is_file(), "MANIFEST_FILE_INVALID")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


TARGETS = {
    "entity_current": "gold.entity_current",
    "entity_relationship": "gold.entity_relationship",
    "quality_profiles": "gold.quality_profiles",
    "company_entity_profiles": "gold.company_counterparty_entity_profiles",
    "company_entity_relationships": "gold.company_counterparty_entity_relationships",
    "company_match_candidates": "gold.company_counterparty_match_candidates",
    "company_financial_observations": "gold.company_counterparty_financial_observations",
    "company_procurement_observations": "gold.company_counterparty_procurement_observations",
    "company_review_signals": "gold.company_counterparty_review_signals",
    "company_composite_lineage": "gold.company_counterparty_composite_lineage",
}
K3S_COUNT_KEYS = {
    "entity_current": "entity_current",
    "entity_relationship": "entity_relationship",
    "quality_profiles": "quality_profiles",
    "company_entity_profiles": "company_profiles",
    "company_entity_relationships": "company_relationships",
    "company_match_candidates": "match_candidates",
    "company_financial_observations": "financial_observations",
    "company_procurement_observations": "procurement_observations",
    "company_review_signals": "review_signals",
    "company_composite_lineage": "composite_lineage",
}
MATERIALIZATION_SCOPED_KEYS = {
    "company_entity_profiles",
    "company_entity_relationships",
    "company_match_candidates",
    "company_financial_observations",
    "company_procurement_observations",
    "company_review_signals",
    "company_composite_lineage",
}
QUALITY_TARGETS = (
    "gold.company_counterparty_financial_observations",
    "gold.company_counterparty_procurement_observations",
    "gold.quality_profiles",
)
MINIMUM_ROWS = {
    "gold.entity_current",
    "gold.quality_profiles",
    "gold.company_counterparty_entity_profiles",
    "gold.company_counterparty_composite_lineage",
}
ACTIVATION_DOMAINS = {
    "analytical_query",
    "metric_execution",
    "document_search",
    "geography_profiles",
    "report_drafts",
    "agent",
}


def safe_stage_code(error):
    try:
        detail = error.to_error_detail()
        code = getattr(detail, "code", "")
    except Exception:
        code = ""
    if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,80}", code):
        return code
    return "RELEASE_EVIDENCE_STAGE_FAILED"


try:
    release_id = sys.argv[1]
    require(os.environ.get("CPDI_RELEASE_ID") == release_id, "RELEASE_ENV_MISMATCH")
    require(os.environ.get("CPDI_WORK_DIR") == "/srv/cpdi/work", "WORK_DIR_ENV_INVALID")
    try:
        evidence = json.load(sys.stdin)
    except (TypeError, ValueError, json.JSONDecodeError):
        reject("EVIDENCE_JSON_INVALID")
    require(isinstance(evidence, dict), "EVIDENCE_OBJECT_REQUIRED")
    require(evidence.get("status") == "pass", "EVIDENCE_STATUS_NOT_PASS")
    k3s_receipt = (
        evidence.get("schema_version") == "1.0"
        and evidence.get("scope") == "home_k3s_pilot_registry_and_company_360_acceptance"
    )
    if k3s_receipt:
        release = evidence.get("release")
        require(isinstance(release, dict), "RELEASE_EVIDENCE_REQUIRED")
        require(release.get("source_commit") == release_id.removeprefix("sha-"), "RELEASE_COMMIT_MISMATCH")
        require(release.get("release_id") == release_id, "RELEASE_ID_MISMATCH")
        privacy = evidence.get("privacy")
        require(isinstance(privacy, dict), "PRIVACY_EVIDENCE_REQUIRED")
        require(
            all(privacy.get(field) is False for field in (
                "contains_company_identifier",
                "contains_company_name",
                "contains_api_token",
                "contains_credentials",
                "contains_raw_rows",
                "contains_raw_values",
                "raw_or_bronze_public_api",
            )),
            "PRIVACY_EVIDENCE_NOT_CLEAN",
        )
        company = evidence.get("company_360")
        require(isinstance(company, dict), "COMPANY_EVIDENCE_REQUIRED")
        materialization_id = company.get("materialization_id")
        require(safe_id(materialization_id), "MATERIALIZATION_ID_INVALID")
        require(company.get("atomic_gold_commits") == 10, "ATOMIC_COMMIT_COUNT_INVALID")
        require(company.get("raw_evidence_persisted") is True, "RAW_EVIDENCE_NOT_PERSISTED")
        require(company.get("transient_silver_persisted") is False, "TRANSIENT_SILVER_PERSISTED")
        gold_counts = company.get("gold_counts")
        require(isinstance(gold_counts, dict), "GOLD_COUNTS_REQUIRED")
        materialization = None
        materialization_revisions = set()
    else:
        require(evidence.get("schema_version") == "2.0", "EVIDENCE_SCHEMA_INVALID")
        require(evidence.get("worktree_under_test") is False, "EVIDENCE_WORKTREE_NOT_REPRODUCIBLE")
        require(evidence.get("base_commit") == release_id.removeprefix("sha-"), "RELEASE_COMMIT_MISMATCH")
        privacy = evidence.get("privacy")
        require(isinstance(privacy, dict), "PRIVACY_EVIDENCE_REQUIRED")
        require(
            all(privacy.get(field) is False for field in (
                "contains_company_nit",
                "contains_names",
                "contains_raw_rows",
                "contains_credentials",
                "raw_or_bronze_public_api",
            )),
            "PRIVACY_EVIDENCE_NOT_CLEAN",
        )
        materialization = evidence.get("materialization")
        require(isinstance(materialization, dict), "MATERIALIZATION_EVIDENCE_REQUIRED")
        materialization_id = materialization.get("materialization_id")
        require(safe_id(materialization_id), "MATERIALIZATION_ID_INVALID")
        require(materialization.get("atomic_commit_count") == 10, "ATOMIC_COMMIT_COUNT_INVALID")
        require(materialization.get("raw_evidence_persisted") is True, "RAW_EVIDENCE_NOT_PERSISTED")
        require(materialization.get("transient_silver_persisted") is False, "TRANSIENT_SILVER_PERSISTED")
        materialization_revisions = set()
        for key, table_name in TARGETS.items():
            receipt = materialization.get(key)
            require(isinstance(receipt, dict), "MATERIALIZATION_COMMIT_MISSING")
            require(receipt.get("target_table") == table_name, "MATERIALIZATION_TARGET_MISMATCH")
            require(safe_id(receipt.get("snapshot_id")), "MATERIALIZATION_SNAPSHOT_INVALID")
            require(safe_hash(receipt.get("schema_hash")), "MATERIALIZATION_SCHEMA_HASH_INVALID")
            require(integer(receipt.get("rows_written")), "MATERIALIZATION_ROW_COUNT_INVALID")
            revisions = receipt.get("source_revision_ids")
            require(isinstance(revisions, list) and revisions, "MATERIALIZATION_LINEAGE_MISSING")
            materialization_revisions.update(revisions)

        sources = evidence.get("sources")
        require(isinstance(sources, list) and sources, "SOURCE_EVIDENCE_REQUIRED")
        source_revisions = {item.get("revision_id") for item in sources if isinstance(item, dict)}
        require(materialization_revisions == source_revisions, "MATERIALIZATION_SOURCE_LINEAGE_MISMATCH")

    from cpdi_contracts import ReadContext, canonical_json_hash
    from cpdi_metrics import P15_APPROVED_VIEWS
    from cpdi_orchestration.runtime import load_configured_resources

    resources = load_configured_resources()
    reader_factory = getattr(resources, "lake_reader_factory", None)
    require(callable(getattr(reader_factory, "open", None)), "LAKE_READER_UNAVAILABLE")
    metrics_runner = getattr(resources.metrics, "_runner", None)
    lake_contracts = getattr(metrics_runner, "lake_contracts", None)
    require(callable(getattr(lake_contracts, "values", None)), "LAKE_CONTRACTS_UNAVAILABLE")
    contracts_by_table = {
        str(contract.table_name): contract for contract in lake_contracts.values()
    }
    for table_name in QUALITY_TARGETS:
        contract = contracts_by_table.get(table_name)
        require(contract is not None, "QUALITY_TABLE_CONTRACT_MISSING")
        require(contract.write_mode == "merge", "QUALITY_TABLE_NOT_CUMULATIVE")
    current_snapshots = {}
    quality_statuses = set()
    observed_revisions = set()
    with reader_factory.open(
        ReadContext(
            trace_id=f"company-counterparty-promotion:{release_id}",
            purpose_code="release",
        ),
        purpose="metric",
    ) as reader:
        for key, table_name in TARGETS.items():
            current = reader.current_snapshot(table_name)
            require(current.table_name == table_name, "MATERIALIZATION_CURRENT_TABLE_MISMATCH")
            require(integer(current.row_count), "MATERIALIZATION_CURRENT_ROW_COUNT_INVALID")
            if k3s_receipt:
                expected_count = gold_counts.get(K3S_COUNT_KEYS[key])
                require(integer(expected_count), "GOLD_ROW_COUNT_INVALID")
                require(current.row_count == expected_count, "MATERIALIZATION_ROW_COUNT_MISMATCH")
                if key in MATERIALIZATION_SCOPED_KEYS:
                    rows = reader.execute_arrow_bounded(
                        f"SELECT count(*) AS row_count FROM {table_name} WHERE materialization_id = ?",
                        [materialization_id],
                        timeout_seconds=15,
                    ).to_pylist()
                    require(
                        len(rows) == 1 and rows[0].get("row_count") == expected_count,
                        "MATERIALIZATION_SCOPE_MISMATCH",
                    )
            else:
                receipt = materialization[key]
                require(str(current.snapshot_id) == str(receipt.get("snapshot_id")), "MATERIALIZATION_SNAPSHOT_MISMATCH")
                require(current.schema_hash.hex_digest == receipt.get("schema_hash"), "MATERIALIZATION_SCHEMA_HASH_MISMATCH")
            if table_name in MINIMUM_ROWS:
                require(current.row_count > 0, "MATERIALIZATION_CURRENT_TABLE_EMPTY")
            current_snapshots[table_name] = current

        for table_name in QUALITY_TARGETS:
            schema = reader.execute_arrow_bounded(
                f"SELECT * FROM {table_name} LIMIT 0", timeout_seconds=15
            ).schema.names
            if table_name == "gold.quality_profiles":
                require("source_revision_ids" in schema and "status" in schema, "QUALITY_SCHEMA_INVALID")
                rows = reader.execute_arrow_bounded(
                    "SELECT DISTINCT source_revision_ids, status FROM gold.quality_profiles",
                    timeout_seconds=15,
                ).to_pylist()
                for row in rows:
                    revisions = row.get("source_revision_ids")
                    require(isinstance(revisions, (list, tuple)) and revisions, "QUALITY_LINEAGE_MISSING")
                    observed_revisions.update(str(item) for item in revisions if str(item).strip())
                    status = row.get("status")
                    require(isinstance(status, str) and status.strip(), "QUALITY_STATUS_MISSING")
                    quality_statuses.add(status.casefold().strip())
            else:
                require("source_revision_id" in schema and "quality_status" in schema, "QUALITY_SCHEMA_INVALID")
                rows = reader.execute_arrow_bounded(
                    f"SELECT DISTINCT source_revision_id, quality_status FROM {table_name}",
                    timeout_seconds=15,
                ).to_pylist()
                for row in rows:
                    revision = row.get("source_revision_id")
                    status = row.get("quality_status")
                    require(isinstance(revision, str) and revision.strip(), "QUALITY_LINEAGE_MISSING")
                    require(isinstance(status, str) and status.strip(), "QUALITY_STATUS_MISSING")
                    observed_revisions.add(revision)
                    quality_statuses.add(status.casefold().strip())
    if k3s_receipt:
        require(observed_revisions, "QUALITY_SOURCE_LINEAGE_MISSING")
        materialization_revisions = observed_revisions
    else:
        # These are explicitly merge-mode, multi-company Gold tables. Prior
        # accepted materializations remain queryable, so their source revisions
        # legitimately remain in the current table lineage. The new bounded
        # materialization must be fully represented; an unrelated or missing
        # current revision is still rejected by the local evidence validator
        # and the materialization-scoped approved-query receipts above.
        require(
            materialization_revisions.issubset(observed_revisions),
            "QUALITY_SOURCE_LINEAGE_MISMATCH",
        )
    require(quality_statuses and quality_statuses.issubset({"pass", "warning"}), "QUALITY_STATUS_NOT_PASSING")

    views = [item.model_dump(mode="json") for item in P15_APPROVED_VIEWS]
    approved_view_registry_hash = canonical_json_hash(views)
    source_snapshots = [
        current_snapshots[table_name].model_dump(mode="json") for table_name in QUALITY_TARGETS
    ]
    payload = {
        "pipeline_run_id": f"company-counterparty-promotion-{release_id}",
        "idempotency_key": f"company-counterparty-promotion:{release_id}",
        "trace_id": f"company-counterparty-promotion:{release_id}",
        "requested_by": "company-counterparty-promotion",
        "release_id": release_id,
        "domains": {
            "analytical_query": {
                "kind": "approved_view_registry",
                "views": views,
                "approved_view_registry_hash": approved_view_registry_hash,
                "source_revision_ids": sorted(observed_revisions),
                "quality_statuses": sorted(quality_statuses),
                "source_snapshots": source_snapshots,
                "materialization_id": materialization_id,
            }
        },
    }
    root = Path("/srv/cpdi/work/release-evidence") / release_id
    require(not root.is_symlink() and (not root.exists() or root.is_dir()), "RELEASE_EVIDENCE_ROOT_INVALID")
    runner = getattr(resources.object_store, "run_stage", None)
    require(callable(runner), "RELEASE_EVIDENCE_STAGE_UNAVAILABLE")
    result = runner("release/evidence", payload)
    require(isinstance(result, dict), "RELEASE_EVIDENCE_RESULT_INVALID")
    require(result.get("release_id") == release_id, "RELEASE_EVIDENCE_RELEASE_MISMATCH")
    require(result.get("status") == "promoted", "RELEASE_EVIDENCE_NOT_PROMOTED")
    expected_manifest_path = str(root / "activation-manifest.json")
    require(result.get("manifest_path") == expected_manifest_path, "RELEASE_EVIDENCE_PATH_MISMATCH")
    manifest_path = Path(expected_manifest_path)
    manifest_hash = result.get("manifest_sha256")
    require(safe_hash(manifest_hash), "RELEASE_EVIDENCE_HASH_INVALID")
    require(file_hash(manifest_path) == manifest_hash, "RELEASE_EVIDENCE_HASH_MISMATCH")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError):
        reject("RELEASE_EVIDENCE_MANIFEST_INVALID")
    require(
        isinstance(manifest, dict)
        and manifest.get("schema_version") == "1.0"
        and manifest.get("release_id") == release_id,
        "RELEASE_EVIDENCE_MANIFEST_INVALID",
    )
    domains = manifest.get("domains")
    require(isinstance(domains, dict) and set(domains) == ACTIVATION_DOMAINS, "RELEASE_EVIDENCE_DOMAINS_INVALID")
    analytical = domains.get("analytical_query")
    require(isinstance(analytical, dict) and analytical.get("status") == "promoted", "RELEASE_EVIDENCE_DOMAIN_NOT_PROMOTED")
    for domain in ACTIVATION_DOMAINS - {"analytical_query"}:
        require(domains[domain] == {"status": "disabled"}, "RELEASE_EVIDENCE_UNREQUESTED_DOMAIN_ACTIVE")
    entries = analytical.get("evidence")
    require(isinstance(entries, list) and len(entries) == 1, "RELEASE_EVIDENCE_ARTIFACT_INVALID")
    entry = entries[0]
    require(isinstance(entry, dict) and entry.get("kind") == "approved_view_registry", "RELEASE_EVIDENCE_ARTIFACT_KIND_INVALID")
    evidence_id = entry.get("evidence_id")
    artifact_path = Path(entry.get("path", ""))
    require(safe_id(evidence_id), "RELEASE_EVIDENCE_ARTIFACT_ID_INVALID")
    require(artifact_path.parent == root and artifact_path.name == f"{evidence_id}.json", "RELEASE_EVIDENCE_ARTIFACT_PATH_INVALID")
    artifact_hash = entry.get("sha256")
    require(safe_hash(artifact_hash) and file_hash(artifact_path) == artifact_hash, "RELEASE_EVIDENCE_ARTIFACT_HASH_INVALID")
    try:
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError):
        reject("RELEASE_EVIDENCE_ARTIFACT_INVALID")
    require(
        isinstance(artifact, dict)
        and artifact.get("schema_version") == "1.0"
        and artifact.get("access_class") == "PUBLIC"
        and artifact.get("raw_or_bronze") is False
        and artifact.get("approved_view_registry_hash") == approved_view_registry_hash
        and canonical_json_hash(artifact.get("views")) == approved_view_registry_hash
        and artifact.get("source_revision_ids") == sorted(observed_revisions)
        and artifact.get("quality_statuses") == sorted(quality_statuses)
        and artifact.get("source_snapshots") == source_snapshots
        and artifact.get("materialization_id") == materialization_id,
        "RELEASE_EVIDENCE_ARTIFACT_CONTENT_INVALID",
    )
    artifacts = result.get("artifacts")
    require(isinstance(artifacts, list) and len(artifacts) == 1, "RELEASE_EVIDENCE_RESULT_ARTIFACT_INVALID")
    reported = artifacts[0]
    require(
        isinstance(reported, dict)
        and reported.get("domain") == "analytical_query"
        and reported.get("evidence_id") == evidence_id
        and reported.get("sha256") == artifact_hash
        and reported.get("snapshot_ids") == [item["snapshot_id"] for item in source_snapshots]
        and reported.get("source_revision_ids") == sorted(observed_revisions),
        "RELEASE_EVIDENCE_RESULT_ARTIFACT_MISMATCH",
    )
    safe_result = {
        "status": "promoted",
        "release_id": release_id,
        "manifest_path": expected_manifest_path,
        "manifest_sha256": manifest_hash,
        "artifacts": [{"domain": "analytical_query", "evidence_id": evidence_id, "sha256": artifact_hash}],
    }
    print("CPDI_PROMOTION_RESULT:" + json.dumps(safe_result, sort_keys=True, separators=(",", ":")))
except Exception as error:
    safe_code = error.code if isinstance(error, PromotionFailure) else safe_stage_code(error)
    print("CPDI_PROMOTION_RESULT:" + json.dumps({"status": "failed", "safe_code": safe_code}, sort_keys=True))
' "${release_id}" < "${evidence_path}" 2>/dev/null) || \
  fail "CPDI_PROMOTION_RELEASE_EVIDENCE_EXEC_FAILED"

stage_result_line=$(printf '%s\n' "${stage_output}" | awk '/^CPDI_PROMOTION_RESULT:/{line=$0} END{print line}')
[[ -n "${stage_result_line}" ]] || fail "CPDI_PROMOTION_RELEASE_EVIDENCE_RESULT_MISSING"

manifest_hash=$(python3 - "${stage_result_line#CPDI_PROMOTION_RESULT:}" \
  "${expected_manifest_path}" "${release_id}" <<'PY'
import json
import re
import sys

try:
    result = json.loads(sys.argv[1])
except (TypeError, ValueError, json.JSONDecodeError):
    raise SystemExit("CPDI_PROMOTION_RELEASE_EVIDENCE_RESULT_INVALID") from None
if result.get("status") != "promoted":
    code = result.get("safe_code")
    if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,80}", code):
        raise SystemExit(f"CPDI_PROMOTION_RELEASE_EVIDENCE_REJECTED:{code}")
    raise SystemExit("CPDI_PROMOTION_RELEASE_EVIDENCE_REJECTED")
if result.get("release_id") != sys.argv[3]:
    raise SystemExit("CPDI_PROMOTION_RELEASE_ID_MISMATCH")
if result.get("manifest_path") != sys.argv[2]:
    raise SystemExit("CPDI_PROMOTION_RELEASE_EVIDENCE_PATH_MISMATCH")
manifest_hash = result.get("manifest_sha256")
if not isinstance(manifest_hash, str) or re.fullmatch(r"[0-9a-f]{64}", manifest_hash) is None:
    raise SystemExit("CPDI_PROMOTION_RELEASE_EVIDENCE_HASH_INVALID")
artifacts = result.get("artifacts")
if not isinstance(artifacts, list) or len(artifacts) != 1:
    raise SystemExit("CPDI_PROMOTION_RELEASE_EVIDENCE_ARTIFACT_INVALID")
artifact = artifacts[0]
if (
    not isinstance(artifact, dict)
    or artifact.get("domain") != "analytical_query"
    or not isinstance(artifact.get("evidence_id"), str)
    or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}", artifact["evidence_id"]) is None
    or not isinstance(artifact.get("sha256"), str)
    or re.fullmatch(r"[0-9a-f]{64}", artifact["sha256"]) is None
):
    raise SystemExit("CPDI_PROMOTION_RELEASE_EVIDENCE_ARTIFACT_INVALID")
print(manifest_hash)
PY
) || fail "CPDI_PROMOTION_RELEASE_EVIDENCE_RESULT_INVALID"

if ! code_manifest_hash=$(kubectl -n "${namespace}" exec deployment/dagster-code -c dagster-code -- \
  python -c '
import hashlib
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.is_absolute() or path.is_symlink() or not path.is_file():
    raise SystemExit("CPDI_PROMOTION_MANIFEST_FILE_INVALID")
print(hashlib.sha256(path.read_bytes()).hexdigest())
' "${expected_manifest_path}" 2>/dev/null); then
  fail "CPDI_PROMOTION_MANIFEST_NOT_READABLE_IN_CODE_POD"
fi
[[ "${code_manifest_hash}" == "${manifest_hash}" ]] || fail "CPDI_PROMOTION_MANIFEST_CODE_HASH_MISMATCH"

if ! api_manifest_hash=$(kubectl -n "${namespace}" exec deployment/cpdi-api -c api -- \
  python -c '
import hashlib
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.is_absolute() or path.is_symlink() or not path.is_file():
    raise SystemExit("CPDI_PROMOTION_MANIFEST_FILE_INVALID")
print(hashlib.sha256(path.read_bytes()).hexdigest())
' "${expected_manifest_path}" 2>/dev/null); then
  fail "CPDI_PROMOTION_MANIFEST_NOT_READABLE_IN_API_POD"
fi
[[ "${api_manifest_hash}" == "${manifest_hash}" ]] || fail "CPDI_PROMOTION_MANIFEST_API_HASH_MISMATCH"

patch_payload="{\"data\":{\"CPDI_API_ACTIVATION_FILE\":\"${expected_manifest_path}\"}}"
kubectl -n "${namespace}" patch configmap/cpdi-runtime --type=merge \
  -p "${patch_payload}" >/dev/null 2>&1 || fail "CPDI_PROMOTION_ACTIVATION_PATCH_FAILED"

patched_activation_path=$(kubectl -n "${namespace}" get configmap/cpdi-runtime \
  -o jsonpath='{.data.CPDI_API_ACTIVATION_FILE}' 2>/dev/null) || \
  fail "CPDI_PROMOTION_ACTIVATION_VERIFY_FAILED"
[[ "${patched_activation_path}" == "${expected_manifest_path}" ]] || \
  fail "CPDI_PROMOTION_ACTIVATION_PATH_MISMATCH"
patched_release=$(kubectl -n "${namespace}" get configmap/cpdi-runtime \
  -o jsonpath='{.data.CPDI_RELEASE_ID}' 2>/dev/null) || \
  fail "CPDI_PROMOTION_RELEASE_VERIFY_FAILED"
[[ "${patched_release}" == "${release_id}" ]] || fail "CPDI_PROMOTION_RELEASE_CHANGED"

kubectl -n "${namespace}" rollout restart deployment/cpdi-api >/dev/null 2>&1 || \
  fail "CPDI_PROMOTION_API_RESTART_FAILED"
kubectl -n "${namespace}" rollout status deployment/cpdi-api \
  --timeout="${timeout_seconds}s" >/dev/null 2>&1 || fail "CPDI_PROMOTION_API_ROLLOUT_FAILED"
kubectl -n "${namespace}" wait --for=condition=available deployment/cpdi-api \
  --timeout="${timeout_seconds}s" >/dev/null 2>&1 || fail "CPDI_PROMOTION_API_WAIT_FAILED"

post_api_image=$(kubectl -n "${namespace}" get deployment/cpdi-api \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="api")].image}' 2>/dev/null) || \
  fail "CPDI_PROMOTION_API_DEPLOYMENT_VERIFY_FAILED"
[[ "${post_api_image}" == "${expected_api_image}" ]] || fail "CPDI_PROMOTION_API_RELEASE_CHANGED"

if ! kubectl -n "${namespace}" exec deployment/cpdi-api -c api -- python -c '
import json
import sys
import urllib.request

with urllib.request.urlopen("http://127.0.0.1:8000/health/ready", timeout=5) as response:
    payload = json.load(response)
if not isinstance(payload, dict) or payload.get("ready") is not True:
    raise SystemExit("CPDI_API_NOT_READY")
if payload.get("release_id") != sys.argv[1]:
    raise SystemExit("CPDI_API_RELEASE_MISMATCH")
with urllib.request.urlopen("http://127.0.0.1:8000/health/startup", timeout=5) as response:
    startup = json.load(response)
if not isinstance(startup, dict) or startup.get("release_id") != sys.argv[1]:
    raise SystemExit("CPDI_API_STARTUP_RELEASE_INVALID")
checks = startup.get("checks")
if not isinstance(checks, list):
    raise SystemExit("CPDI_API_STARTUP_PAYLOAD_INVALID")
checks_by_name = {
    item.get("name"): item for item in checks if isinstance(item, dict) and item.get("name")
}
required = {"analytical_query", "entities", "company_360"}
if any(checks_by_name.get(name, {}).get("status") != "ok" for name in required):
    raise SystemExit("CPDI_ANALYTICAL_READINESS_DEGRADED")
degraded = payload.get("degraded_features")
if not isinstance(degraded, list):
    raise SystemExit("CPDI_API_READINESS_PAYLOAD_INVALID")
if required.intersection(degraded):
    raise SystemExit("CPDI_ANALYTICAL_READINESS_DEGRADED")
safe_codes = payload.get("safe_codes")
if not isinstance(safe_codes, list):
    raise SystemExit("CPDI_API_READINESS_PAYLOAD_INVALID")
forbidden = {
    "APPROVED_VIEWS_NOT_PROMOTED",
    "ENTITY_GOLD_NOT_READY",
    "COMPANY_360_GOLD_NOT_MATERIALIZED",
}
if forbidden.intersection(safe_codes):
    raise SystemExit("CPDI_ANALYTICAL_READINESS_DEGRADED")
' "${release_id}" >/dev/null 2>&1; then
  fail "CPDI_PROMOTION_ANALYTICAL_READINESS_FAILED"
fi

printf '%s\n' "CPDI_COMPANY_COUNTERPARTY_PROMOTION_PASS"
printf 'release_id=%s\n' "${release_id}"
printf 'manifest_path=%s\n' "${expected_manifest_path}"
printf 'manifest_sha256=%s\n' "${manifest_hash}"
