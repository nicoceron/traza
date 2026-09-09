"""Read-only live acceptance. Prints counts/status, never credentials or raw NITs."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlencode

import httpx


def verify(base: str, token_file: Path) -> dict:
    if base not in {"http://127.0.0.1:8000", "http://api:8000"}:
        raise ValueError("ACCEPTANCE_LOCAL_API_ONLY")
    token = token_file.read_text().strip()
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "X-Purpose-Code": "release_acceptance",
    }

    def read(path: str, **parameters):
        url = base + path + ("?" + urlencode(parameters) if parameters else "")
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=30) as client:
            with client.stream("GET", url, headers=headers) as response:
                payload = bytearray()
                for chunk in response.iter_bytes(65536):
                    payload.extend(chunk)
                    if len(payload) > 5_000_000:
                        raise ValueError("ACCEPTANCE_RESPONSE_BOUND")
                if response.status_code != 200:
                    # Preserve safe structured code only, never arbitrary upstream text.
                    try:
                        code = json.loads(payload).get("error", {}).get("code")
                    except (ValueError, AttributeError):
                        code = None
                    if not isinstance(code, str) or not re.fullmatch(r"[A-Z_0-9]{1,80}", code):
                        code = None
                    raise RuntimeError(f"ACCEPTANCE_HTTP_{response.status_code}:{code}")
                return json.loads(payload)

    page = read("/v1/surveys", limit=100)
    studies = list(page["items"])
    for offset in range(100, page["total"], 100):
        next_page = read("/v1/surveys", limit=100, offset=offset)
        if next_page["registry_revision"] != page["registry_revision"]:
            raise ValueError("ACCEPTANCE_SURVEY_REVISION_CHANGED")
        studies.extend(next_page["items"])
    if len(studies) != page["total"] or len({s["study_id"] for s in studies}) != len(studies):
        raise ValueError("ACCEPTANCE_SURVEY_PAGING_FAILED")
    indicator_checks = []
    for study in studies:
        if not study["indicator_count"]:
            continue
        result = read(f"/v1/surveys/{study['study_id']}/indicators", limit=100)
        if result["total"] != study["indicator_count"] or result["status"] != "published_estimates":
            raise ValueError("ACCEPTANCE_SURVEY_INDICATOR_COUNT")
        indicator_checks.append(
            {
                "study_id": study["study_id"],
                "family": study["family"],
                "total": result["total"],
                "status": result["status"],
            }
        )
    company_checks = []
    for name in ("NEQUI", "TRUORA", "RAPPI", "DISTRACOM"):
        result = read("/v1/organizations/discover", query=name, limit=20)
        company_checks.append(
            {
                "query": name,
                "candidate_count": len(result["candidates"]),
                "truncated": result["truncated"],
                "coverage": result["coverage"],
                "freshness": result["freshness"],
                "auto_merge": result["auto_merge"],
            }
        )
    hobbies = read("/v1/surveys", query="videojuegos", limit=100)
    return {
        "version": "survey-directory-live-acceptance/1",
        "read_only": True,
        "study_count": len(studies),
        "registry_revision": page["registry_revision"],
        "study_id_set_sha256": hashlib.sha256(
            json.dumps(sorted(s["study_id"] for s in studies)).encode()
        ).hexdigest(),
        "published_indicator_checks": indicator_checks,
        "videojuegos_matching_studies": hobbies["total"],
        "company_checks": company_checks,
        "all_companies_covered": False,
        "all_survey_semantics_approved": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--token-file", type=Path, default=Path("/srv/cpdi/state/bootstrap-api-token")
    )
    args = parser.parse_args()
    print(json.dumps(verify(args.base, args.token_file), sort_keys=True))
