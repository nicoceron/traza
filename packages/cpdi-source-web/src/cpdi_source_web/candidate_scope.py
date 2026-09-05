"""Eligibility is independent of transport reachability; never certify by title."""

from urllib.parse import urlsplit


def scoped_candidate(candidate: dict) -> dict:
    result = dict(candidate)
    host = (urlsplit(str(result.get("canonical_url", ""))).hostname or "").lower()
    if result.get("kind") == "socrata_dataset" and host not in {"www.datos.gov.co", "datos.gov.co"}:
        result.update(
            {
                "original_kind": "socrata_dataset",
                "kind": "foreign_socrata_reference",
                "eligibility": "excluded_from_colombia_activation",
                "eligibility_reason": "SOCRATA_DOMAIN_NOT_APPROVED_FOR_COLOMBIA",
                "review_required": True,
            }
        )
    # SODA developer docs/examples describe an API, not a Colombian dataset.
    if host == "dev.socrata.com" and result.get("kind") in {"api_or_catalog", "data_download"}:
        result.update(
            {
                "original_kind": result["kind"],
                "kind": "documentation_reference",
                "eligibility": "documentation_only",
                "eligibility_reason": "API_DOCUMENTATION_IS_NOT_DATA",
                "review_required": True,
            }
        )
    return result
