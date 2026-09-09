#!/usr/bin/env python3
"""Bounded LAN acceptance; retain counters and receipts, never queried organization rows."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from cpdi_api import OrganizationLookup, OrganizationScreening


def require(condition: bool, code: str) -> None:
    if not condition:
        raise RuntimeError(code)


def read(base: str, path: str, **query: str) -> dict:
    url = base + "/api/cpdi-public?" + urllib.parse.urlencode({"path": path, **query})
    with urllib.request.urlopen(url, timeout=115) as response:  # noqa: S310 - operator LAN origin
        require(response.headers.get_content_type() == "application/json", "CONTENT_TYPE")
        body = response.read(5_000_001)
    require(len(body) <= 5_000_000, "RESPONSE_BOUND")
    return json.loads(body)


def verify(base: str, release: str) -> dict:
    require(base in {"http://127.0.0.1:8080", "http://192.168.80.178"}, "UNAPPROVED_TEST_ORIGIN")
    require(bool(re.fullmatch(r"sha-[a-f0-9]{40}", release)), "RELEASE_ID_INVALID")
    health = read(base, "/health/ready")
    require(health.get("ready") is True, "API_NOT_READY")
    require(health["release_id"] == release, "RELEASE_MISMATCH")
    foundation = read(base, "/v1/ontology")["source_foundation"]
    require(foundation["accounting_validation"] == "pass", "FOUNDATION_INVALID")
    require(foundation["semantic_approval_from_accounting"] is False, "SEMANTIC_OVERCLAIM")
    lookup = read(base, "/v1/organizations/lookup", kind="name", value="DISTRACOM")
    OrganizationLookup.model_validate(lookup)
    require(bool(lookup["observations"]), "KNOWN_COMPANY_LOOKUP_EMPTY")
    reused = read(base, "/v1/organizations/lookup", kind="name", value="DISTRACOM")
    OrganizationLookup.model_validate(reused)
    require(reused["cache_status"] == "reused", "LOOKUP_NOT_REUSED")
    require(reused["evidence"] == lookup["evidence"], "LOOKUP_EVIDENCE_CHANGED")
    screening = read(base, "/v1/organizations/screening", name="DISTRACOM")
    OrganizationScreening.model_validate(screening)
    repeat = read(base, "/v1/organizations/screening", name="DISTRACOM")
    OrganizationScreening.model_validate(repeat)
    checks = {}
    for first, second in zip(screening["checks"], repeat["checks"], strict=True):
        require(first["source_id"] == second["source_id"], "SOURCE_CHECK_ORDER_CHANGED")
        require(not first["clearance"] and not second["clearance"], "FALSE_CLEARANCE")
        if first["status"] not in {"partial", "unavailable"}:
            require(second["cache_status"] == "reused", "LIST_NOT_REUSED")
            require(first["list_version"] == second["list_version"], "LIST_REVISION_CHANGED")
            require(first["evidence"] == second["evidence"], "LIST_EVIDENCE_CHANGED")
        checks[first["source_id"]] = {
            "status": second["status"],
            "cache_status": second["cache_status"],
            "list_version": second["list_version"],
            "source_receipts": len(second["evidence"]),
            "errors": second["errors"],
            "candidate_count": len(second["candidates"]),
            "clearance": False,
        }
    require(len(checks) == 2, "SOURCE_CHECKS_MISSING")
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "acceptance_scope": "public_company_lookup_and_independent_screening",
        "release_id": release,
        "status": "pass"
        if all(c["status"] not in {"partial", "unavailable"} for c in checks.values())
        else "partial",
        "source_accounting": {
            key: foundation[key]
            for key in (
                "version",
                "known_resource_records",
                "current_inventory_records",
                "first_layer_complete",
            )
        },
        "lookup": {
            "observations": len(lookup["observations"]),
            "reused": True,
            "projection_sha256": lookup["evidence"]["projection_sha256"],
        },
        "screening": checks,
        "raw_values_or_credentials_exported": False,
    }


def api_runtime_identity(release: str, image_sha256: str) -> dict:
    require(bool(re.fullmatch(r"sha256:[a-f0-9]{64}", image_sha256)), "IMAGE_ID_INVALID")
    result = subprocess.run(
        [  # noqa: S607 - fixed operator CLI, no shell
            "kubectl",
            "get",
            "pods",
            "-n",
            "cpdi",
            "-l",
            "app.kubernetes.io/name=cpdi-api",
            "-o",
            "json",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    require(result.returncode == 0, "RUNTIME_INSPECTION_FAILED")
    pods = [
        p for p in json.loads(result.stdout)["items"] if not p["metadata"].get("deletionTimestamp")
    ]
    require(len(pods) == 1, "ONE_API_POD_REQUIRED")
    pod = pods[0]
    statuses = [c for c in pod["status"].get("containerStatuses", []) if c["name"] == "api"]
    require(len(statuses) == 1 and statuses[0]["ready"], "API_CONTAINER_NOT_READY")
    status = statuses[0]
    reference = "ghcr.io/nicoceron/col-data-engine/api:" + release
    require(status["image"] == reference, "RUNTIME_IMAGE_REFERENCE_MISMATCH")
    require(
        status["imageID"].removeprefix("containerd://") == image_sha256,
        "RUNTIME_IMAGE_CONTENT_MISMATCH",
    )
    require(bool(status.get("containerID")), "RUNTIME_CONTAINER_ID_MISSING")
    return {
        "pod_name": pod["metadata"]["name"],
        "pod_uid": pod["metadata"]["uid"],
        "container_id": status["containerID"],
        "image_id": image_sha256,
        "image_reference": reference,
        "started_at": status["state"]["running"]["startedAt"],
    }


def verify_private_case(
    release: str,
    *,
    reopen_only: bool,
    image_sha256: str,
    existing_case_id: str | None = None,
    previous_receipt: dict | None = None,
) -> dict:
    """Read an operator-selected genuine case; never create or modify case contents."""
    require(bool(re.fullmatch(r"sha-[a-f0-9]{40}", release)), "RELEASE_ID_INVALID")
    require(
        isinstance(existing_case_id, str)
        and bool(re.fullmatch(r"case_[a-f0-9-]{36}", existing_case_id)),
        "EXISTING_GENUINE_CASE_ID_REQUIRED",
    )
    prior = None
    if reopen_only:
        require(isinstance(previous_receipt, dict), "PRE_RESTART_RECEIPT_REQUIRED")
        require(previous_receipt.get("release_id") == release, "PRIOR_RELEASE_MISMATCH")
        prior = previous_receipt.get("private_case", {})
        require(
            prior.get("acceptance_mode") == "existing_case_read_only/1"
            and prior.get("persistence_status") == "pass"
            and prior.get("tenant_verified") is True
            and prior.get("case_id") == existing_case_id
            and bool(prior.get("tenant_id"))
            and prior.get("evidence_reference_count", 0) > 0,
            "PRIOR_CASE_NOT_VERIFIED",
        )
        before = prior.get("runtime", {})
        require(before.get("image_id") == image_sha256, "PRIOR_IMAGE_MISMATCH")
    runtime = api_runtime_identity(release, image_sha256)
    if prior is not None:
        before = prior["runtime"]
        require(
            bool(before.get("pod_uid"))
            and bool(before.get("container_id"))
            and before["pod_uid"] != runtime["pod_uid"]
            and before["container_id"] != runtime["container_id"],
            "API_RESTART_NOT_PROVEN",
        )
    # Credential and private contents stay in the existing API pod. Only GET is
    # available, redirects are refused, and no case search/creation fallback exists.
    program = (
        f"release = {release!r}\ncase_id = {existing_case_id!r}\n"
        + """
import json, urllib.parse, urllib.request
from pathlib import Path
from cpdi_contracts import CaseDetail
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError('PRIVATE_REDIRECT_REFUSED')
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
token = Path('/srv/cpdi/state/bootstrap-api-token').read_text().strip()
headers = {'Authorization': 'Bearer ' + token, 'X-Purpose-Code': 'organization_due_diligence'}
case_path = '/v1/cases/' + urllib.parse.quote(case_id, safe='')
def req(path):
    if path not in {'/health/ready', '/v1/me', case_path}:
        raise RuntimeError('PRIVATE_READ_PATH_REFUSED')
    request = urllib.request.Request('http://127.0.0.1:8000' + path,
      headers=headers, method='GET')
    with opener.open(request, timeout=15) as response:
        if response.headers.get_content_type() != 'application/json':
            raise RuntimeError('PRIVATE_CONTENT_TYPE')
        body = response.read(5_000_001)
    if len(body) > 5_000_000: raise RuntimeError('PRIVATE_RESPONSE_BOUND')
    return json.loads(body)
health = req('/health/ready')
if not health['ready'] or health['release_id'] != release:
    raise RuntimeError('PRIVATE_RUNTIME_RELEASE_MISMATCH')
identity = req('/v1/me')
if not identity['tenant_id']: raise RuntimeError('TENANT_REQUIRED')
saved = CaseDetail.model_validate(req(case_path))
if saved.case_id != case_id: raise RuntimeError('PERSISTED_CASE_ID_CHANGED')
if saved.tenant_id != identity['tenant_id']: raise RuntimeError('TENANT_MISMATCH')
# Refuse known historical verifier cases; the operator remains responsible for
# selecting genuine work. A label heuristic cannot certify case authenticity.
if saved.title.startswith('CPDI synthetic release acceptance '):
    raise RuntimeError('SYNTHETIC_ACCEPTANCE_CASE_REFUSED')
if not saved.recent_notes: raise RuntimeError('CASE_EVIDENCE_REQUIRED')
evidence_count = 0
for note in saved.recent_notes:
    if note.tenant_id != saved.tenant_id or note.case_id != case_id:
        raise RuntimeError('NOTE_TENANT_OR_CASE_MISMATCH')
    for ref in note.evidence:
        if not ref.evidence_id.strip() or not ref.object_id.strip():
            raise RuntimeError('CASE_EVIDENCE_REFERENCE_INVALID')
        if ref.evidence_type == 'source_revision' and not ref.source_revision_id:
            raise RuntimeError('CASE_EVIDENCE_REVISION_REQUIRED')
        evidence_count += 1
if not evidence_count: raise RuntimeError('CASE_EVIDENCE_REQUIRED')
# Compare real contents in memory only, including notes and evidence references.
if CaseDetail.model_validate(req(case_path)) != saved:
    raise RuntimeError('CASE_CHANGED_DURING_READ')
print(json.dumps({'status': 'partial', 'acceptance_mode': 'existing_case_read_only/1',
  'persistence_status': 'pass', 'case_id': saved.case_id, 'version': saved.version,
  'tenant_id': saved.tenant_id, 'tenant_verified': True,
  'recent_note_count': len(saved.recent_notes), 'evidence_reference_count': evidence_count,
  'evidence_status': 'typed_persisted_references_not_independently_resolved',
  'reopened_without_writes': True}))
"""
    )
    compile(program, "<private-case-acceptance>", "exec")
    result = subprocess.run(  # noqa: S603 - Kubernetes pod identity, argv only, no shell
        [  # noqa: S607 - fixed operator CLI, no shell
            "kubectl",
            "exec",
            "-i",
            "-n",
            "cpdi",
            "pod/" + runtime["pod_name"],
            "-c",
            "api",
            "--",
            "python",
            "-",
        ],
        input=program,
        text=True,
        capture_output=True,
        timeout=100,
        check=False,
    )
    require(result.returncode == 0, "PRIVATE_CASE_ACCEPTANCE_FAILED")
    saved = json.loads(result.stdout)
    require(api_runtime_identity(release, image_sha256) == runtime, "API_CHANGED_DURING_ACCEPTANCE")
    if prior is not None:
        require(saved["case_id"] == prior["case_id"], "PERSISTED_CASE_ID_CHANGED")
        require(saved["version"] == prior["version"], "PERSISTED_CASE_VERSION_CHANGED")
        require(saved["tenant_id"] == prior["tenant_id"], "PERSISTED_CASE_TENANT_CHANGED")
        require(
            saved["evidence_reference_count"] == prior["evidence_reference_count"]
            and saved["recent_note_count"] == prior["recent_note_count"],
            "PERSISTED_CASE_EVIDENCE_COUNTS_CHANGED",
        )
    return {**saved, "runtime": runtime, "restart_verified": reopen_only}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--write-synthetic-case", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--existing-case-id",
        help="Explicit existing genuine case ID; only authenticated GET requests are made.",
    )
    parser.add_argument("--reopen-case-only", action="store_true")
    parser.add_argument(
        "--api-image-config-sha256",
        "--api-image-content-sha256",
        dest="api_image_content_sha256",
        help="Runtime config digest derived from the verified OCI index/manifest chain.",
    )
    parser.add_argument("--previous-receipt", type=Path)
    args = parser.parse_args()
    require(not args.write_synthetic_case, "SYNTHETIC_CASE_WRITES_FORBIDDEN")
    require(bool(re.fullmatch(r"sha-[a-f0-9]{40}", args.release_id)), "RELEASE_ID_INVALID")
    require(not args.reopen_case_only or bool(args.existing_case_id), "EXISTING_CASE_REQUIRED")
    require(
        args.previous_receipt is None or args.reopen_case_only,
        "PREVIOUS_RECEIPT_REQUIRES_REOPEN",
    )
    if args.existing_case_id:
        require(
            bool(re.fullmatch(r"case_[a-f0-9-]{36}", args.existing_case_id)),
            "EXISTING_GENUINE_CASE_ID_REQUIRED",
        )
        require(
            bool(re.fullmatch(r"sha256:[a-f0-9]{64}", args.api_image_content_sha256 or "")),
            "IMAGE_ID_INVALID",
        )
    result = (
        {"release_id": args.release_id}
        if args.reopen_case_only
        else verify(args.base_url, args.release_id)
    )
    if args.existing_case_id:
        result["private_case"] = verify_private_case(
            args.release_id,
            existing_case_id=args.existing_case_id,
            reopen_only=args.reopen_case_only,
            image_sha256=args.api_image_content_sha256 or "",
            previous_receipt=json.loads(args.previous_receipt.read_text())
            if args.previous_receipt
            else None,
        )
        # Reference presence is not independent evidence resolution or full UAT.
        result["status"] = "partial"
    else:
        result["private_case"] = {
            "status": "not_checked",
            "reason": "EXISTING_GENUINE_CASE_ID_NOT_SUPPLIED",
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result["acceptance_operator_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"output": str(args.output), "status": result.get("status", "pass")}))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Model/HTTP/provider exceptions may embed private response contents.
        code = str(error) if type(error) is RuntimeError else "PRODUCT_ACCEPTANCE_FAILED"
        if re.fullmatch(r"[A-Z0-9_]{1,100}", code) is None:
            code = "PRODUCT_ACCEPTANCE_FAILED"
        raise SystemExit(code) from None
