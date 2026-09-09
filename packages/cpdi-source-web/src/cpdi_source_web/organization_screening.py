"""Bounded organization-only sanctions projections and name candidates.

The OFAC functions below retain their existing callable contract. The additive
UN functions use the Security Council's official consolidated XML and retain
only entity fields needed for a review candidate. Individual records, addresses,
remarks, ID documents and unqualified aliases are never promoted to strong
aliases. A candidate is not an identity finding, clearance, or canonical-entity
merge.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from datetime import date

from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

from cpdi_contracts import ContractViolation

VERSION = "ofac-organization-names/1"
BASE_URL = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/"
SDN_URL = BASE_URL + "SDN.CSV"
ALT_URL = BASE_URL + "ALT.CSV"
MAX_ROWS = 100_000

# The Security Council page links this stable public locator. It currently
# redirects to a short-lived signed object on the host below. P07 owns the
# redirect policy, response cap, content-type check, receipt and raw retention.
UN_CONSOLIDATED_URL = "https://scsanctions.un.org/resources/xml/en/consolidated.xml"
UN_REDIRECT_HOSTS = ("unsolprodfiles.blob.core.windows.net",)
UN_EXPECTED_CONTENT_TYPES = ("application/xml", "text/xml")
UN_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
UN_MAX_CANDIDATES = 50
UN_SOURCE_ID = "UN_SECURITY_COUNCIL"
UN_SOURCE_SYSTEM_ID = "unsc-consolidated-sanctions"
UN_ORGANIZATION_VERSION = "unsc-organization-names/3"

_UN_ROOT_NAMES = frozenset({"CONSOLIDATED_LIST"})
_UN_DATE_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_UN_SOURCE_DATE_PATTERN = re.compile(
    r"^(?:[0-9]{4}-[0-9]{2}-[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})|"
    r"[0-9]{4}(?:-[0-9]{1,2}(?:-[0-9]{1,2})?)?(?:[T ][0-9:.+-]+Z?)?|n/?a)$",
    re.IGNORECASE,
)
_UN_NUMERIC_PATTERN = re.compile(r"^[0-9]{1,32}$")
_UN_REFERENCE_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_UN_SAFE_ERROR_PATTERN = re.compile(r"^[A-Z0-9_-]{1,80}$")
_UN_ALIAS_METHODS = frozenset(
    {
        "normalized_strong_alias",
        "normalized_un_aka",
        "normalized_un_fka",
        "normalized_un_alias",
    }
)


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


def _un_local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _un_children(parent: ET.Element, *names: str) -> list[ET.Element]:
    wanted = set(names)
    return [child for child in list(parent) if _un_local_name(child.tag) in wanted]


def _un_text(parent: ET.Element, *names: str, required: bool = True) -> str | None:
    values = [
        (child.text or "").strip()
        for child in _un_children(parent, *names)
        if (child.text or "").strip()
    ]
    if len(values) > 1:
        raise ContractViolation("UN entity field is duplicated.", code="UN_FORMAT_INVALID")
    if not values:
        if required:
            raise ContractViolation("UN entity field is missing.", code="UN_FORMAT_INVALID")
        return None
    value = values[0]
    if len(value) > 20_000:
        raise ContractViolation(
            "UN entity field exceeds the bounded size.", code="UN_FORMAT_INVALID"
        )
    return value


def _un_root_version(root: ET.Element) -> str | None:
    for key in ("dateGenerated", "DATE_GENERATED", "sourceVersion", "SOURCE_VERSION"):
        value = root.attrib.get(key)
        if value and value.strip():
            return value.strip()
    return _un_text(
        root,
        "DATE_GENERATED",
        "DATEGENERATED",
        "SOURCE_VERSION",
        required=False,
    )


def _un_source_date(value: str, *, field: str) -> str:
    """Retain a bounded source date token without upgrading its semantics.

    The UN publication is authoritative for the token but has one observed
    entity date outside the adapter's strict ISO/calendar shape. Dates are
    not used for matching, so preserving that source token is safer than
    dropping the entity or silently coercing it. Strict ISO dates still get
    calendar validation; other source-shaped tokens remain visibly source-
    declared values.
    """

    if not isinstance(value, str) or not value or len(value) > 64:
        raise ContractViolation(
            "UN source date token is missing or too large.",
            code="UN_FORMAT_INVALID",
            field=field,
        )
    if any(ord(character) < 0x20 for character in value):
        raise ContractViolation(
            "UN source date token contains control characters.",
            code="UN_FORMAT_INVALID",
            field=field,
        )
    if _UN_DATE_PATTERN.fullmatch(value):
        try:
            date.fromisoformat(value)
        except ValueError:
            # Keep the exact upstream token; do not claim it is a valid
            # calendar date or use it as identity evidence.
            return value
        return value
    # XSD date lexical space allows a timezone offset directly after the date:
    # https://www.w3.org/TR/xmlschema11-2/#date
    # Preserve it; never drop the entity or silently convert this to local time.
    if not _UN_SOURCE_DATE_PATTERN.fullmatch(value):
        raise ContractViolation(
            "UN source date token is outside the bounded source shape.",
            code="UN_FORMAT_INVALID",
            field=field,
        )
    return value


def _un_alias_method(quality: str | None, alias_type: str | None) -> str:
    """Preserve the source's alias strength instead of inferring it by name."""

    quality_key = (quality or "").casefold().strip()
    if quality_key in {"good", "good quality", "strong"}:
        return "normalized_strong_alias"
    source_key = " ".join(value for value in (quality_key, (alias_type or "").casefold()) if value)
    if any(value in source_key for value in ("f.k.a", "fka", "formerly known")):
        return "normalized_un_fka"
    if any(value in source_key for value in ("a.k.a", "aka", "also known")):
        return "normalized_un_aka"
    return "normalized_un_alias"


def _un_last_day_updated(entity: ET.Element) -> list[str]:
    dates: list[str] = []
    for update_node in _un_children(entity, "LAST_DAY_UPDATED"):
        value_nodes = _un_children(update_node, "VALUE")
        if not value_nodes:
            raw = (update_node.text or "").strip()
            if raw and raw.casefold() != "na":
                dates.append(_un_source_date(raw, field="LAST_DAY_UPDATED"))
            continue
        for value_node in value_nodes:
            raw = (value_node.text or "").strip()
            if raw and raw.casefold() != "na":
                dates.append(_un_source_date(raw, field="LAST_DAY_UPDATED"))
    return dates


def _un_canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _un_projection_hash(payload: Mapping[str, object]) -> str:
    return hashlib.sha256(_un_canonical_json(payload)).hexdigest()


def _un_entity_projection(entity: ET.Element) -> dict[str, object]:
    listing_id = _un_text(entity, "DATAID")
    if listing_id is None or not _UN_NUMERIC_PATTERN.fullmatch(listing_id):
        raise ContractViolation(
            "UN entity DATAID must be a bounded numeric identifier.",
            code="UN_FORMAT_INVALID",
            field="DATAID",
        )
    version_num = _un_text(entity, "VERSIONNUM")
    if version_num is None or not _UN_NUMERIC_PATTERN.fullmatch(version_num):
        raise ContractViolation(
            "UN entity VERSIONNUM must be a bounded numeric value.",
            code="UN_FORMAT_INVALID",
            field="VERSIONNUM",
        )
    source_key = _un_text(entity, "REFERENCE_NUMBER")
    if source_key is None or not _UN_REFERENCE_PATTERN.fullmatch(source_key):
        raise ContractViolation(
            "UN entity REFERENCE_NUMBER is outside the source shape.",
            code="UN_FORMAT_INVALID",
            field="REFERENCE_NUMBER",
        )
    primary_name_fields = _un_children(entity, "NAME", "FIRST_NAME")
    if len(primary_name_fields) != 1:
        raise ContractViolation(
            "UN entity primary name field is missing or duplicated.",
            code="UN_FORMAT_INVALID",
            field="FIRST_NAME",
        )
    primary_name_field = _un_local_name(primary_name_fields[0].tag)
    name = _un_text(entity, primary_name_field)
    if name is None or name.casefold() == "na":
        raise ContractViolation(
            "UN entity primary name must be available.",
            code="UN_FORMAT_INVALID",
            field=primary_name_field,
        )
    listed_on = _un_text(entity, "LISTED_ON")
    if listed_on is None:
        raise ContractViolation(
            "UN entity LISTED_ON is required.", code="UN_FORMAT_INVALID", field="LISTED_ON"
        )
    listed_on = _un_source_date(listed_on, field="LISTED_ON")
    un_list_type = _un_text(entity, "UN_LIST_TYPE")
    if un_list_type is None:
        raise ContractViolation(
            "UN entity UN_LIST_TYPE is required.",
            code="UN_FORMAT_INVALID",
            field="UN_LIST_TYPE",
        )

    aliases: list[dict[str, str | None]] = []
    for alias_node in _un_children(entity, "ENTITY_ALIAS"):
        alias_name_fields = _un_children(alias_node, "ALIAS_NAME")
        if len(alias_name_fields) != 1:
            raise ContractViolation(
                "UN entity alias name field is missing or duplicated.",
                code="UN_FORMAT_INVALID",
                field="ALIAS_NAME",
            )
        alias_name = _un_text(alias_node, "ALIAS_NAME", required=False)
        # The official XML uses an empty ALIAS_NAME placeholder when an entity
        # has no alias. It is not an alias candidate and must not be treated as
        # malformed or as a match for a placeholder value.
        if alias_name is None or alias_name.casefold() == "na":
            continue
        quality = _un_text(alias_node, "QUALITY", required=False)
        alias_type = _un_text(alias_node, "TYPE", "ALIAS_TYPE", "ENTITY_ALIAS_TYPE", required=False)
        aliases.append(
            {
                "name": alias_name,
                "quality": quality,
                "alias_type": alias_type,
                "method": _un_alias_method(quality, alias_type),
                "source_field": "ENTITY_ALIAS/ALIAS_NAME",
            }
        )

    # Do not carry addresses, comments, original-script text, or any nested
    # individual data into the organization candidate projection.
    return {
        "listing_id": listing_id,
        "source_key": source_key,
        "version_num": version_num,
        "name": name,
        "primary_name_field": primary_name_field,
        "listed_on": listed_on,
        "last_day_updated": _un_last_day_updated(entity),
        "un_list_type": un_list_type,
        "aliases": aliases,
    }


def normalize_un_entities(body: bytes) -> dict[str, object]:
    """Return a hash-bound, organization-only projection of UN consolidated XML.

    The bytes are parsed transiently and never returned. The projection keeps
    only entities and their source-labelled names/aliases plus bounded source
    identity and revision metadata. ``source_status`` is ``available`` for a
    freshly normalized complete body and ``partial`` when usable entity records
    remain after a bounded schema rejection; the integration layer may copy the
    projection into its shared cache and set ``source_status`` to ``stale`` or
    ``unavailable`` without changing the retained source hashes.
    """

    if not isinstance(body, bytes):
        raise ContractViolation("UN publication must be bytes.", code="UN_FORMAT_INVALID")
    if not body or len(body) > UN_MAX_RESPONSE_BYTES:
        raise ContractViolation(
            "UN publication is empty or exceeds the bounded response cap.",
            code=(
                "UN_RESPONSE_TOO_LARGE"
                if len(body) > UN_MAX_RESPONSE_BYTES
                else "UN_EMPTY_PUBLICATION"
            ),
        )
    if b"<!doctype html" in body[:512].lower() or b"<html" in body[:512].lower():
        raise ContractViolation("UN returned HTML instead of XML.", code="UN_FORMAT_INVALID")
    if b"<!doctype" in body[:512].lower() or b"<!entity" in body[:512].lower():
        raise ContractViolation("UN XML declarations are not allowed.", code="UN_FORMAT_INVALID")

    try:
        root = DefusedET.fromstring(body)
    except (DefusedXmlException, ET.ParseError, UnicodeError, ValueError):
        raise ContractViolation(
            "UN publication failed XML validation.", code="UN_FORMAT_INVALID"
        ) from None
    if _un_local_name(root.tag) not in _UN_ROOT_NAMES:
        raise ContractViolation("UN publication has the wrong XML root.", code="UN_FORMAT_INVALID")

    sections = _un_children(root, "ENTITIES")
    if len(sections) != 1:
        raise ContractViolation(
            "UN entity section is missing or duplicated.", code="UN_FORMAT_INVALID"
        )
    entities = _un_children(sections[0], "ENTITY")
    if not entities:
        raise ContractViolation(
            "UN publication has no entity records.", code="UN_EMPTY_PUBLICATION"
        )
    if len(entities) > MAX_ROWS:
        raise ContractViolation(
            "UN entity count exceeds the bounded cap.", code="UN_RESPONSE_TOO_LARGE"
        )

    entries: list[dict[str, object]] = []
    rejected_entities = 0
    for entity in entities:
        try:
            entries.append(_un_entity_projection(entity))
        except ContractViolation as error:
            if error.to_error_detail().code != "UN_FORMAT_INVALID":
                raise
            rejected_entities += 1
    if not entries:
        raise ContractViolation(
            "UN publication has no usable entity records.", code="UN_EMPTY_PUBLICATION"
        )
    listing_ids = [str(entry["listing_id"]) for entry in entries]
    source_keys = [str(entry["source_key"]) for entry in entries]
    if len(set(listing_ids)) != len(listing_ids) or len(set(source_keys)) != len(source_keys):
        raise ContractViolation("UN entity identities are duplicated.", code="UN_FORMAT_INVALID")

    source_body_sha256 = hashlib.sha256(body).hexdigest()
    source_version = _un_root_version(root)
    strong_aliases = sum(
        1
        for entry in entries
        for alias in entry["aliases"]  # type: ignore[union-attr]
        if alias["method"] == "normalized_strong_alias"  # type: ignore[index]
    )
    payload: dict[str, object] = {
        "version": UN_ORGANIZATION_VERSION,
        "source_id": UN_SOURCE_ID,
        "source_system_id": UN_SOURCE_SYSTEM_ID,
        "source_url": UN_CONSOLIDATED_URL,
        "source_version": source_version,
        "source_updated_at": source_version,
        "retrieved_at": None,
        "source_status": "partial" if rejected_entities else "available",
        "cache_status": "fetched",
        "coverage": "partial" if rejected_entities else "complete",
        "scope": "entities_and_other_groups_only",
        "aliases_complete": not rejected_entities,
        "primary_organizations_checked": len(entries),
        "aliases_checked": sum(len(entry["aliases"]) for entry in entries),
        "strong_aliases_checked": strong_aliases,
        "source_records": len(entries),
        "source_records_seen": len(entities),
        "source_records_rejected": rejected_entities,
        "source_bytes": len(body),
        "source_body_sha256": source_body_sha256,
        "entries": entries,
    }
    if rejected_entities:
        payload["errors"] = ["UN_ENTITY_SCHEMA_PARTIAL"]
    return {**payload, "projection_sha256": _un_projection_hash(payload)}


def _un_safe_errors(projection: Mapping[str, object]) -> list[str]:
    raw_errors = projection.get("errors", [])
    if raw_errors is None:
        return []
    if not isinstance(raw_errors, list) or any(not isinstance(value, str) for value in raw_errors):
        raise ContractViolation(
            "UN source errors are not a safe code list.", code="UN_PROJECTION_INVALID"
        )
    errors = [value for value in raw_errors if _UN_SAFE_ERROR_PATTERN.fullmatch(value)]
    if len(errors) != len(raw_errors):
        raise ContractViolation(
            "UN source errors must be safe codes.", code="UN_PROJECTION_INVALID"
        )
    return errors[:20]


def _un_source_status(projection: Mapping[str, object]) -> tuple[str, str]:
    raw = projection.get("source_status", projection.get("cache_status", "available"))
    if not isinstance(raw, str):
        raise ContractViolation("UN source status is invalid.", code="UN_PROJECTION_INVALID")
    if raw in {"available", "fetched", "reused"}:
        status = "available"
    elif raw == "stale":
        status = "stale"
    elif raw == "unavailable":
        status = "unavailable"
    elif raw in {"partial", "source_partial"}:
        status = "available"
    else:
        raise ContractViolation("UN source status is invalid.", code="UN_PROJECTION_INVALID")
    coverage = (
        "partial"
        if raw in {"partial", "source_partial"}
        else projection.get("coverage", "complete")
    )
    if coverage not in {"complete", "partial"}:
        raise ContractViolation("UN source coverage is invalid.", code="UN_PROJECTION_INVALID")
    return status, str(coverage)


def _un_unavailable_result(
    projection: Mapping[str, object] | None, errors: list[str]
) -> dict[str, object]:
    return {
        "version": UN_ORGANIZATION_VERSION,
        "source_id": UN_SOURCE_ID,
        "status": "unavailable",
        "candidates": [],
        "alias_methods_not_checked": [],
        "evidence": [],
        "errors": errors or ["UN_SOURCE_UNAVAILABLE"],
        "clearance": False,
        "auto_merge": False,
        "not_checked": [
            "source_publication",
            "primary_organizations",
            "source_aliases",
            "source_identity_confirmation",
            "canonical_entity_merge",
        ],
        "aliases_complete": False,
        "primary_organizations_checked": 0,
        "strong_aliases_checked": 0,
        "truncated": False,
        "list_version": projection.get("source_version") if projection else None,
        "checked_at": projection.get("retrieved_at") if projection else None,
        "source_system_id": UN_SOURCE_SYSTEM_ID,
    }


def _un_evidence(projection: Mapping[str, object], coverage: str) -> dict[str, object]:
    digest = projection.get("source_body_sha256")
    projection_digest = projection.get("projection_sha256")
    for field, value in (("source_body_sha256", digest), ("projection_sha256", projection_digest)):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ContractViolation(
                "UN source evidence hash is missing or invalid.",
                code="UN_PROJECTION_INVALID",
                field=field,
            )
    source_bytes = projection.get("source_bytes")
    if not isinstance(source_bytes, int) or isinstance(source_bytes, bool) or source_bytes < 0:
        raise ContractViolation("UN source byte count is invalid.", code="UN_PROJECTION_INVALID")
    return {
        "source_system_id": str(projection.get("source_system_id", UN_SOURCE_SYSTEM_ID)),
        "source_url": str(projection.get("source_url", UN_CONSOLIDATED_URL)),
        "retrieved_at": projection.get("retrieved_at"),
        "source_updated_at": projection.get("source_updated_at"),
        "source_version": projection.get("source_version"),
        "source_body_sha256": digest,
        "source_bytes": source_bytes,
        "projection_sha256": projection_digest,
        "coverage": coverage,
        "cache_status": projection.get("cache_status", "fetched"),
        "content_type": projection.get("content_type"),
        "final_url": projection.get("final_url"),
        "redirect_hosts": list(UN_REDIRECT_HOSTS),
    }


def _un_candidate(
    entry: Mapping[str, object],
    *,
    matched_name: str,
    method: str,
    source_field: str,
    alias: Mapping[str, object] | None = None,
) -> dict[str, object]:
    listing_id = entry["listing_id"]
    source_key = entry["source_key"]
    source_identity = {
        "source_system_id": UN_SOURCE_SYSTEM_ID,
        "listing_id": listing_id,
        "source_key": source_key,
        "version_num": entry["version_num"],
        "listed_on": entry["listed_on"],
    }
    return {
        "listing_id": listing_id,
        "source_key": source_key,
        "name": entry["name"],
        "programs": entry["un_list_type"],
        "matched_name": matched_name,
        "method": method,
        "alias_quality": alias.get("quality") if alias else None,
        "alias_type": alias.get("alias_type") if alias else None,
        "listed_on": entry["listed_on"],
        "last_day_updated": entry.get("last_day_updated", []),
        "version_num": entry["version_num"],
        "source_identity": source_identity,
        "matching_evidence": {
            "source_field": source_field,
            "normalization": "accent_case_punctuation_exact",
            "identity_confirmation": False,
        },
        "identity_status": "source_observation_not_canonical",
    }


def screen_un_name(
    name: str,
    projection: Mapping[str, object] | None,
    *,
    strong_aliases_only: bool = False,
) -> dict[str, object]:
    """Screen one organization name against a normalized UN entity projection.

    A fresh complete projection yields ``matched``, ``no_match`` or
    ``ambiguous``. A stale cached projection yields ``stale`` while retaining
    its underlying candidates; a missing/failed source yields ``unavailable``.
    A partial projection never produces a fresh ``no_match`` because absence in
    an incomplete source is inconclusive. ``strong_aliases_only`` is an
    integration narrowing switch; it never upgrades an unqualified alias.
    """

    needle = normalized_name(name) if isinstance(name, str) else ""
    if not 3 <= len(needle) <= 160 or not any(character.isalpha() for character in needle):
        raise ContractViolation("Use an organization name.", code="SCREENING_NAME_INVALID")
    if projection is None:
        return _un_unavailable_result(None, ["UN_SOURCE_UNAVAILABLE"])
    if not isinstance(projection, Mapping):
        raise ContractViolation("UN projection must be a mapping.", code="UN_PROJECTION_INVALID")

    source_status, coverage = _un_source_status(projection)
    errors = _un_safe_errors(projection)
    if source_status == "unavailable":
        return _un_unavailable_result(projection, errors)

    entries = projection.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ContractViolation(
            "UN projection has no entity entries.", code="UN_PROJECTION_INVALID"
        )
    if any(not isinstance(entry, Mapping) for entry in entries):
        raise ContractViolation(
            "UN projection entity entries are invalid.", code="UN_PROJECTION_INVALID"
        )

    aliases_complete = bool(projection.get("aliases_complete", coverage == "complete"))
    candidates: list[dict[str, object]] = []
    aliases_checked = 0
    strong_aliases_checked = 0
    weak_unqualified_aliases = 0
    alias_methods_not_checked: set[str] = set()
    listing_ids: set[str] = set()
    for entry_value in entries:
        entry = entry_value
        required = (
            "listing_id",
            "source_key",
            "name",
            "version_num",
            "listed_on",
            "un_list_type",
        )
        if any(key not in entry or not isinstance(entry[key], str) for key in required):
            raise ContractViolation(
                "UN projection entity fields are incomplete.", code="UN_PROJECTION_INVALID"
            )
        if not _UN_NUMERIC_PATTERN.fullmatch(entry["listing_id"]):
            raise ContractViolation(
                "UN projection listing_id is invalid.", code="UN_PROJECTION_INVALID"
            )
        aliases = entry.get("aliases", [])
        if not isinstance(aliases, list) or any(
            not isinstance(alias, Mapping) for alias in aliases
        ):
            raise ContractViolation(
                "UN projection aliases are invalid.", code="UN_PROJECTION_INVALID"
            )

        if normalized_name(entry["name"]) == needle:
            candidate = _un_candidate(
                entry,
                matched_name=entry["name"],
                method="normalized_primary_name",
                source_field=str(entry.get("primary_name_field", "NAME")),
            )
            candidates.append(candidate)
            listing_ids.add(entry["listing_id"])

        for alias_value in aliases:
            alias = alias_value
            alias_name = alias.get("name")
            method = alias.get("method")
            if not isinstance(alias_name, str) or not isinstance(method, str):
                raise ContractViolation(
                    "UN projection alias fields are incomplete.", code="UN_PROJECTION_INVALID"
                )
            if method not in _UN_ALIAS_METHODS:
                raise ContractViolation(
                    "UN projection alias method is invalid.",
                    code="UN_PROJECTION_INVALID",
                    field="method",
                )
            aliases_checked += 1
            if method == "normalized_strong_alias":
                quality = alias.get("quality")
                if not isinstance(quality, str) or quality.casefold().strip() not in {
                    "good",
                    "good quality",
                    "strong",
                }:
                    raise ContractViolation(
                        "UN strong alias lacks explicit source quality.",
                        code="UN_PROJECTION_INVALID",
                        field="QUALITY",
                    )
                strong_aliases_checked += 1
            else:
                weak_unqualified_aliases += 1
                alias_methods_not_checked.add(method)
                # P20's typed candidate contract only permits primary names
                # and explicitly strong aliases. Preserve the exact UN alias
                # method in the result instead of mislabelling it.
                continue
            if normalized_name(alias_name) == needle:
                candidates.append(
                    _un_candidate(
                        entry,
                        matched_name=alias_name,
                        method=method,
                        source_field=str(alias.get("source_field", "ENTITY_ALIAS/ALIAS_NAME")),
                        alias=alias,
                    )
                )
                listing_ids.add(entry["listing_id"])

    truncated = len(candidates) > UN_MAX_CANDIDATES
    underlying_status = (
        "ambiguous"
        if len(listing_ids) > 1 or (not candidates and coverage == "partial")
        else "matched"
        if candidates
        else "no_match"
    )
    status = "stale" if source_status == "stale" else underlying_status
    not_checked = [
        "fuzzy_name_variants",
        "source_identity_confirmation",
        "canonical_entity_merge",
        "ownership_50_percent_rule",
        "other_UN_committee_lists_not_in_consolidated_snapshot",
        "OFAC_EU_UK_lists",
        "PEP",
        "judicial",
        "adverse_media",
    ]
    if weak_unqualified_aliases:
        not_checked.append("UN_alias_quality_not_explicitly_strong")
        not_checked.append("weak_unqualified_aliases")
    if alias_methods_not_checked:
        not_checked.extend(f"alias_method_{method}" for method in sorted(alias_methods_not_checked))
    if coverage == "partial":
        not_checked.append("source_partial_coverage")
    result: dict[str, object] = {
        "version": UN_ORGANIZATION_VERSION,
        "source_id": UN_SOURCE_ID,
        "status": status,
        "underlying_status": underlying_status,
        "candidates": candidates[:UN_MAX_CANDIDATES],
        "alias_methods_not_checked": sorted(alias_methods_not_checked),
        "evidence": [_un_evidence(projection, coverage)],
        "errors": errors,
        "clearance": False,
        "auto_merge": False,
        "not_checked": not_checked,
        "aliases_complete": aliases_complete,
        "primary_organizations_checked": len(entries),
        "strong_aliases_checked": strong_aliases_checked,
        "aliases_checked": aliases_checked,
        "truncated": truncated,
        "list_version": projection.get("source_version"),
        "checked_at": projection.get("retrieved_at"),
        "source_system_id": str(projection.get("source_system_id", UN_SOURCE_SYSTEM_ID)),
    }
    return result
