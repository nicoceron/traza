"""OFAC legacy SDN/ALT organization projection and name-candidate checks.

Field positions follow OFAC dat_spec.txt. Never retains individuals, addresses,
remarks, ID documents or weak aliases. A candidate is not an identity finding.
"""

from __future__ import annotations

import csv
import io
import unicodedata

from cpdi_contracts import ContractViolation

VERSION = "ofac-organization-names/1"
BASE_URL = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/"
SDN_URL = BASE_URL + "SDN.CSV"
ALT_URL = BASE_URL + "ALT.CSV"
MAX_ROWS = 100_000


def _rows(body: bytes, width: int):
    try:
        text = body.decode("utf-8-sig")
        # The live legacy publication ends with one DOS EOF marker (SUB).
        # Strip only that exact terminal framing, never malformed data rows.
        if text.endswith("\x1a"):
            text = text[:-1]
        reader = csv.reader(io.StringIO(text), strict=True)
        for ordinal, row in enumerate(reader, 1):
            if ordinal > MAX_ROWS or len(row) != width or any(len(cell) > 20_000 for cell in row):
                raise ValueError("invalid shape")
            if not row[0].strip().isdigit():
                raise ValueError("invalid listing key")
            yield [cell.strip() for cell in row]
    except (ValueError, UnicodeError, csv.Error):
        raise ContractViolation(
            "OFAC publication failed validation.", code="OFAC_FORMAT_INVALID"
        ) from None


def normalize_sdn(body: bytes) -> dict:
    entries, seen = [], set()
    total = 0
    for row in _rows(body, 12):
        total += 1
        if row[0] in seen or row[2].casefold() not in {
            "-0-",
            "entity",
            "individual",
            "vessel",
            "aircraft",
        }:
            raise ContractViolation("OFAC listing keys/types changed.", code="OFAC_FORMAT_INVALID")
        seen.add(row[0])
        # Legacy SDN CSV encodes organizations as an absent SDN_Type.
        if row[2].casefold() not in {"-0-", "entity"}:
            continue
        if not row[1] or row[1] == "-0-" or row[3] == "-0-":
            raise ContractViolation("OFAC organization is incomplete.", code="OFAC_FORMAT_INVALID")
        entries.append({"listing_id": row[0], "name": row[1], "programs": row[3]})
    if not total or not entries:
        raise ContractViolation(
            "OFAC returned no organization publication.", code="OFAC_EMPTY_PUBLICATION"
        )
    return {"entries": entries, "source_records": total, "scope": "sdn_organizations_primary_names"}


def normalize_aliases(body: bytes, organization_ids: set[str]) -> dict:
    aliases, seen = [], set()
    total = 0
    for row in _rows(body, 5):
        total += 1
        if not row[1].isdigit() or row[1] in seen or not row[3] or row[3] == "-0-":
            raise ContractViolation("OFAC aliases failed validation.", code="OFAC_FORMAT_INVALID")
        seen.add(row[1])
        if row[0] in organization_ids:
            aliases.append({"listing_id": row[0], "alias_id": row[1], "name": row[3]})
    if not total:
        raise ContractViolation("OFAC aliases publication is empty.", code="OFAC_EMPTY_PUBLICATION")
    return {
        "aliases": aliases,
        "source_records": total,
        "scope": "sdn_organizations_strong_aliases",
    }


def normalized_name(name: str) -> str:
    # Accent/case/punctuation equivalence only; no acronym or suffix deletion.
    value = unicodedata.normalize("NFKD", name).casefold()
    return " ".join(
        "".join(c if c.isalnum() else " " for c in value if not unicodedata.combining(c)).split()
    )


def screen_name(name: str, sdn: dict, aliases: dict | None) -> dict:
    needle = normalized_name(name)
    if not 3 <= len(needle) <= 160 or not any(c.isalpha() for c in needle):
        raise ContractViolation("Use an organization name.", code="SCREENING_NAME_INVALID")
    matches = []
    by_id = {row["listing_id"]: row for row in sdn["entries"]}
    for entry in sdn["entries"]:
        if normalized_name(entry["name"]) == needle:
            matches.append(
                {**entry, "matched_name": entry["name"], "method": "normalized_primary_name"}
            )
    for alias in (aliases or {}).get("aliases", []):
        if normalized_name(alias["name"]) == needle:
            matches.append(
                {
                    **by_id[alias["listing_id"]],
                    "matched_name": alias["name"],
                    "method": "normalized_strong_alias",
                }
            )
    return {
        "status": "candidates_require_review" if matches else "no_name_candidate_in_checked_scope",
        "candidates": matches[:50],
        "truncated": len(matches) > 50,
        "primary_organizations_checked": len(sdn["entries"]),
        "strong_aliases_checked": len((aliases or {}).get("aliases", [])),
        "aliases_complete": aliases is not None,
        "auto_merge": False,
        "clearance": False,
        "not_checked": [
            "fuzzy_name_variants",
            "weak_aliases",
            "identifier_identity_confirmation",
            "ownership_50_percent_rule",
            "non_sdn_lists",
            "UN_EU_UK_lists",
            "PEP",
            "judicial",
            "adverse_media",
        ],
    }
