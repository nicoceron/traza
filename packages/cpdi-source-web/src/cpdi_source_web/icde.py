"""Pure ICDE metadata and geoservice catalog interpretation.

The live transport remains owned by P07.  This module only interprets bounded
GeoNetwork search responses and the public ICDE geoservice catalogue HTML.  It
intentionally excludes contact/user-account fields and never fetches feature
rows.
"""

from __future__ import annotations

import hashlib
import html
import ipaddress
import re
import unicodedata
from collections.abc import Mapping, Sequence
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from cpdi_contracts import ContractViolation, canonical_json_hash

ICDE_GEONETWORK_SEARCH_URL = (
    "https://metadatos.icde.gov.co/geonetwork/srv/api/search/records/_search"
)
ICDE_GEONETWORK_RECORD_BASE_URL = "https://metadatos.icde.gov.co/geonetwork/srv/api/records"
ICDE_GEOSERVICE_CATALOG_URL = "https://www.icde.gov.co/geoservicio"

_SEARCH_EXCLUDED_FIELDS = frozenset(
    {
        "document",
        "contact",
        "contactForResource",
        "groupOwner",
        "owner",
        "record",
        "recordOwner",
        "userSavedCount",
        "userinfo",
    }
)
_DISALLOWED_METADATA_KEYS = frozenset(
    re.sub(r"[^a-z0-9]+", "", item.casefold()) for item in _SEARCH_EXCLUDED_FIELDS
)
_SENSITIVE_METADATA_KEY_PARTS = frozenset(
    {
        "contact",
        "contacto",
        "correo",
        "email",
        "phone",
        "telephone",
        "telefono",
        "userinfo",
        "username",
    }
)
_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_TOTAL_RE = re.compile(r"Mostrando\s+\d+\s*-\s*\d+\s+de\s+([\d.,]+)", re.IGNORECASE)
_SERVICE_CODE_RE = re.compile(r"\((WMS|WFS|WCS|WMTS)\)", re.IGNORECASE)
_SOCRATA_ID_RE = re.compile(
    r"(?:/d/|/resource/|/api/views/|/foundry/[^/]+/)([a-z0-9]{4}-[a-z0-9]{4})(?:\b|/)",
    re.IGNORECASE,
)
_DATA_EXTENSIONS = frozenset(
    {
        ".7z",
        ".csv",
        ".geojson",
        ".gpkg",
        ".json",
        ".kml",
        ".kmz",
        ".ods",
        ".parquet",
        ".rar",
        ".shp",
        ".tsv",
        ".xls",
        ".xlsx",
        ".xml",
        ".zip",
    }
)
_DOCUMENT_EXTENSIONS = frozenset({".doc", ".docx", ".pdf", ".ppt", ".pptx"})
_SENSITIVE_QUERY_KEY_RE = re.compile(
    r"(?:^|[_-])(api[_-]?key|auth|authorization|credential|password|secret|signature|token)(?:$|[_-])",
    re.IGNORECASE,
)


def _clean_text(value: object, *, limit: int = 4_000) -> str | None:
    if value is None:
        return None
    text = " ".join(html.unescape(str(value)).split()).strip()
    return text[:limit] or None


def _localized(value: object, *, limit: int = 4_000) -> str | None:
    if isinstance(value, Mapping):
        preferred = value.get("default")
        if preferred is not None:
            return _clean_text(preferred, limit=limit)
        for key in sorted(value, key=str):
            candidate = _clean_text(value[key], limit=limit)
            if candidate:
                return candidate
        return None
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for item in value:
            candidate = _localized(item, limit=limit)
            if candidate:
                return candidate
        return None
    return _clean_text(value, limit=limit)


def _metadata_key_allowed(value: object) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "", str(value).casefold())
    return normalized not in _DISALLOWED_METADATA_KEYS and not any(
        part in normalized for part in _SENSITIVE_METADATA_KEY_PARTS
    )


def _bounded_json(value: object, *, depth: int = 0) -> object:
    if depth > 8:
        raise ContractViolation(
            "GeoNetwork metadata exceeds the supported nesting depth.",
            code="ICDE_METADATA_DEPTH_EXCEEDED",
        )
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        redacted = _EMAIL_RE.sub("[redacted-email]", value)
        if len(redacted) > 1_000_000:
            raise ContractViolation(
                "GeoNetwork metadata string exceeds the supported bound.",
                code="ICDE_METADATA_STRING_TOO_LARGE",
            )
        return redacted
    if isinstance(value, Mapping):
        retained = [
            (key, item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if _metadata_key_allowed(key)
        ]
        if len(retained) > 500:
            raise ContractViolation(
                "GeoNetwork metadata object exceeds the supported key bound.",
                code="ICDE_METADATA_KEYS_EXCEEDED",
            )
        bounded: dict[str, object] = {}
        for key, item in retained:
            key_text = str(key)
            if len(key_text) > 256:
                raise ContractViolation(
                    "GeoNetwork metadata key exceeds the supported bound.",
                    code="ICDE_METADATA_KEY_TOO_LARGE",
                )
            if key_text in bounded:
                raise ContractViolation(
                    "GeoNetwork metadata keys are not uniquely representable.",
                    code="ICDE_METADATA_KEY_COLLISION",
                )
            bounded[key_text] = _bounded_json(item, depth=depth + 1)
        return bounded
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if len(value) > 10_000:
            raise ContractViolation(
                "GeoNetwork metadata list exceeds the supported item bound.",
                code="ICDE_METADATA_ITEMS_EXCEEDED",
            )
        return [_bounded_json(item, depth=depth + 1) for item in value]
    return _clean_text(value)


def canonical_public_url(value: str, *, base_url: str | None = None) -> str:
    """Canonicalize a public HTTP URL without preserving fragments or credentials."""

    absolute = urljoin(base_url or value, value)
    parsed = urlsplit(absolute)
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
        raise ContractViolation("External URL is not public HTTP.", code="EXTERNAL_URL_INVALID")
    if parsed.username or parsed.password:
        raise ContractViolation(
            "Credentials in an external URL are forbidden.",
            code="URL_CREDENTIALS_FORBIDDEN",
        )
    host = parsed.hostname.casefold().rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local")):
        raise ContractViolation("Private external URL is forbidden.", code="EXTERNAL_URL_PRIVATE")
    try:
        literal_address = ipaddress.ip_address(host)
    except ValueError:
        literal_address = None
    if literal_address is not None and not literal_address.is_global:
        raise ContractViolation("Private external URL is forbidden.", code="EXTERNAL_URL_PRIVATE")
    port = parsed.port
    default_port = (parsed.scheme.casefold(), port) in {("http", 80), ("https", 443)}
    netloc = host if port is None or default_port else f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    query_items = parse_qsl(parsed.query, keep_blank_values=True)
    if any(_SENSITIVE_QUERY_KEY_RE.search(key) for key, _ in query_items):
        raise ContractViolation(
            "Credentials in an external URL query are forbidden.",
            code="URL_QUERY_CREDENTIALS_FORBIDDEN",
        )
    query = urlencode(query_items)
    return urlunsplit((parsed.scheme.casefold(), netloc, path, query, ""))


def geonetwork_search_body(
    *, page_size: int, search_after: str | None = None, track_total_hits: bool = True
) -> dict[str, object]:
    """Build the documented bounded GeoNetwork Elasticsearch search request."""

    if not 1 <= page_size <= 1_000:
        raise ValueError("GeoNetwork page_size must be between 1 and 1000")
    body: dict[str, object] = {
        "size": page_size,
        "track_total_hits": track_total_hits,
        "query": {"bool": {"filter": [{"term": {"isTemplate": {"value": "n"}}}]}},
        "_source": {"excludes": sorted(_SEARCH_EXCLUDED_FIELDS)},
        "sort": [{"_id": "asc"}],
    }
    if search_after is not None:
        body["search_after"] = [search_after]
    return body


def parse_geonetwork_search_page(
    document: Mapping[str, Any],
) -> tuple[list[dict[str, object]], int, str | None]:
    """Interpret one GeoNetwork search page into privacy-bounded catalog records."""

    hits_container = document.get("hits")
    if not isinstance(hits_container, Mapping):
        raise ContractViolation("GeoNetwork response has no hits object.", code="ICDE_HITS_SHAPE")
    total_value = hits_container.get("total")
    if isinstance(total_value, Mapping):
        total_value = total_value.get("value")
    if not isinstance(total_value, int) or total_value < 0:
        raise ContractViolation("GeoNetwork total is invalid.", code="ICDE_TOTAL_SHAPE")
    hits = hits_container.get("hits")
    if not isinstance(hits, list):
        raise ContractViolation("GeoNetwork hit list is invalid.", code="ICDE_HITS_SHAPE")

    records: list[dict[str, object]] = []
    last_sort: str | None = None
    for hit in hits:
        if not isinstance(hit, Mapping):
            raise ContractViolation("GeoNetwork hit is invalid.", code="ICDE_HIT_SHAPE")
        source = hit.get("_source")
        if not isinstance(source, Mapping):
            raise ContractViolation("GeoNetwork hit is invalid.", code="ICDE_HIT_SHAPE")
        uuid = _clean_text(source.get("uuid") or hit.get("_id"), limit=128)
        if not uuid:
            raise ContractViolation("GeoNetwork record UUID is missing.", code="ICDE_UUID_MISSING")
        sort_value = hit.get("sort")
        if not isinstance(sort_value, list) or not sort_value or not isinstance(sort_value[0], str):
            raise ContractViolation("GeoNetwork sort cursor is missing.", code="ICDE_SORT_MISSING")
        last_sort = sort_value[0]
        safe_literal = {
            key: _bounded_json(source[key]) for key in sorted(source) if _metadata_key_allowed(key)
        }
        resource_types = source.get("resourceType")
        if isinstance(resource_types, Sequence) and not isinstance(resource_types, (str, bytes)):
            resource_type = _clean_text(resource_types[0] if resource_types else None, limit=128)
        else:
            resource_type = _clean_text(resource_types, limit=128)
        title = _localized(source.get("resourceTitleObject"), limit=1_000)
        organization = _localized(
            source.get("OrgForResourceObject")
            or source.get("originatorOrgObject")
            or source.get("resourceProviderOrgForResourceObject"),
            limit=1_000,
        )
        canonical_url = f"{ICDE_GEONETWORK_RECORD_BASE_URL}/{uuid}"
        normalized = {
            "abstract_untrusted": _localized(source.get("resourceAbstractObject")),
            "change_date": _clean_text(source.get("changeDate"), limit=128),
            "create_date": _clean_text(source.get("createDate"), limit=128),
            "document_standard": _clean_text(source.get("documentStandard"), limit=128),
            "metadata_identifier": _clean_text(source.get("metadataIdentifier"), limit=512),
            "organization_untrusted": organization,
            "resource_type": resource_type or "metadata_record",
            "title_untrusted": title,
        }
        identity = {"source": "icde-geonetwork", "uuid": uuid}
        records.append(
            {
                "source_system_id": "icde-geonetwork",
                "external_id": uuid,
                "canonical_url": canonical_url,
                "resource_kind": f"geonetwork_{resource_type or 'metadata_record'}",
                "title_untrusted": title,
                "access_class": "PUBLIC_METADATA",
                "source_metadata": {
                    "literal": safe_literal,
                    "normalized": normalized,
                    "trust_status": "source_metadata_untrusted",
                    "countability": "non_countable",
                    "countability_reason": "metadata_record_descriptor",
                    "exact_count": None,
                    "exact_count_evidence_sha256": None,
                    "raw_rows_retained": False,
                    "raw_pii_retained": False,
                },
                "fingerprint_sha256": canonical_json_hash(
                    {"identity": identity, "metadata": safe_literal}
                ),
                "review_required": True,
                "auto_queryable": False,
                "materialization_tier": 0,
            }
        )
    return records, total_value, last_sort


class _IcdeGeoserviceParser(HTMLParser):
    def __init__(self, page_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.page_url = page_url
        self.records: list[dict[str, object]] = []
        self._capture: str | None = None
        self._capture_tag: str | None = None
        self._capture_depth = 0
        self._text: list[str] = []
        self._entity: str | None = None
        self._title: str | None = None
        self._service_label: str | None = None

    @staticmethod
    def _classes(attrs: dict[str, str]) -> set[str]:
        return set(attrs.get("class", "").split())

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        attrs = {key: value or "" for key, value in attrs_list}
        classes = self._classes(attrs)
        if self._capture is not None:
            self._capture_depth += 1
        elif tag == "span" and "name-ide" in classes:
            self._capture, self._capture_tag, self._capture_depth = "entity", tag, 1
            self._text = []
        elif tag == "div" and "id-geo" in classes:
            self._capture, self._capture_tag, self._capture_depth = "title", tag, 1
            self._text = []
        elif tag == "div" and {"col-sm-3", "col-xs-4"}.issubset(classes):
            self._capture, self._capture_tag, self._capture_depth = "service", tag, 1
            self._text = []
        if tag == "a" and "btn-post" in classes and attrs.get("href"):
            try:
                url = canonical_public_url(attrs["href"], base_url=self.page_url)
            except ContractViolation:
                return
            label = _clean_text(self._service_label, limit=256) or "unknown"
            protocol_match = _SERVICE_CODE_RE.search(label)
            protocol = protocol_match.group(1).upper() if protocol_match else label
            title = _clean_text(self._title, limit=1_000)
            entity = _clean_text(self._entity, limit=1_000)
            fingerprint = canonical_json_hash(
                {"entity": entity, "protocol": protocol, "title": title, "url": url}
            )
            self.records.append(
                {
                    "source_system_id": "icde-geoservices",
                    "external_id": f"icde-geoservice:{fingerprint[:32]}",
                    "canonical_url": url,
                    "resource_kind": f"geoservice_{protocol.casefold().replace(' ', '_')}",
                    "title_untrusted": title,
                    "access_class": "PUBLIC_SERVICE",
                    "source_metadata": {
                        "literal": {
                            "entity": entity,
                            "service_type": label,
                            "title": title,
                            "url": url,
                        },
                        "normalized": {
                            "entity_untrusted": entity,
                            "protocol": protocol,
                            "title_untrusted": title,
                        },
                        "catalog_page": self.page_url,
                        "trust_status": "source_metadata_untrusted",
                        "countability": "non_countable",
                        "countability_reason": "geoservice_catalog_descriptor",
                        "exact_count": None,
                        "exact_count_evidence_sha256": None,
                        "raw_rows_retained": False,
                        "raw_pii_retained": False,
                    },
                    "fingerprint_sha256": fingerprint,
                    "review_required": True,
                    "auto_queryable": False,
                    "materialization_tier": 0,
                }
            )

    def handle_data(self, data: str) -> None:
        if self._capture is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._capture is None:
            return
        self._capture_depth -= 1
        if self._capture_depth > 0 or tag != self._capture_tag:
            return
        value = _clean_text(" ".join(self._text), limit=1_000)
        if self._capture == "entity":
            self._entity = value
        elif self._capture == "title":
            self._title = value
        elif self._capture == "service":
            self._service_label = value
        self._capture = None
        self._capture_tag = None
        self._capture_depth = 0
        self._text = []


def parse_icde_geoservice_page(
    document: str, *, page_url: str
) -> tuple[list[dict[str, object]], int | None]:
    """Parse one public ICDE Drupal result page without executing JavaScript."""

    parser = _IcdeGeoserviceParser(page_url)
    parser.feed(document)
    total_match = _TOTAL_RE.search(document)
    total = int(total_match.group(1).replace(".", "").replace(",", "")) if total_match else None
    return parser.records, total


class _ExternalLinkParser(HTMLParser):
    def __init__(self, base_url: str, max_links: int) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.max_links = max_links
        self.links: list[tuple[str, str | None, str]] = []
        self.limit_exceeded = False
        self._active_url: str | None = None
        self._active_element: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        attrs = {key: value or "" for key, value in attrs_list}
        raw = attrs.get("href") if tag in {"a", "link"} else attrs.get("src")
        if tag not in {"a", "iframe", "link"} or not raw:
            return
        if len(self.links) >= self.max_links:
            self.limit_exceeded = True
            return
        if raw.strip().casefold().startswith(("javascript:", "mailto:", "tel:", "data:")):
            return
        try:
            self._active_url = canonical_public_url(raw, base_url=self.base_url)
        except (ContractViolation, ValueError):
            return
        self._active_element = tag
        self._text = []
        if tag != "a":
            self.links.append((self._active_url, None, tag))
            self._active_url = None
            self._active_element = None

    def handle_data(self, data: str) -> None:
        if self._active_url is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._active_url is None or tag != self._active_element:
            return
        self.links.append((self._active_url, _clean_text(" ".join(self._text)), tag))
        self._active_url = None
        self._active_element = None
        self._text = []


def _link_classification(url: str, text: str | None) -> tuple[str, int, str | None]:
    parsed = urlsplit(url)
    path = parsed.path.casefold()
    combined = f"{url} {text or ''}".casefold()
    extension = "." + path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
    socrata = _SOCRATA_ID_RE.search(url)
    if socrata:
        return "socrata_dataset", 100, socrata.group(1).casefold()
    if any(token in combined for token in ("featureserver", "mapserver", "wfs", "wms", "wmts")):
        return "geoservice", 95, None
    if extension in _DATA_EXTENSIONS:
        return "data_download", 90, None
    api_tokens = ("/api/", "openapi", "swagger", "geonetwork", "arcgis/rest")
    if any(token in combined for token in api_tokens):
        return "api_or_catalog", 85, None
    if extension in _DOCUMENT_EXTENSIONS:
        return "document", 45, None
    if any(token in combined for token in ("datos abiertos", "open data", "descarga", "dataset")):
        return "data_landing_page", 60, None
    return "web_page", 10, None


def extract_external_candidates(
    document: str, *, base_url: str, max_links: int = 5_000
) -> list[dict[str, object]]:
    """Extract and rank direct data/API candidates from one reviewed seed page."""

    if not 1 <= max_links <= 20_000:
        raise ValueError("max_links must be between 1 and 20000")
    parser = _ExternalLinkParser(base_url, max_links)
    parser.feed(document)
    if parser.limit_exceeded:
        raise ContractViolation(
            "External discovery page exceeds the reviewed link bound.",
            code="EXTERNAL_LINK_LIMIT_EXCEEDED",
        )
    by_url: dict[str, dict[str, object]] = {}
    for url, text, element in parser.links:
        kind, score, socrata_id = _link_classification(url, text)
        from cpdi_source_web.candidate_scope import scoped_candidate

        record = scoped_candidate(
            {
                "canonical_url": url,
                "element": element,
                "kind": kind,
                "link_text_untrusted": text,
                "score": score,
                "socrata_dataset_id": socrata_id,
                "fingerprint_sha256": hashlib.sha256(url.encode("utf-8")).hexdigest(),
            }
        )
        prior = by_url.get(url)
        if prior is None or int(prior["score"]) < score:
            by_url[url] = record
    return sorted(
        by_url.values(),
        key=lambda item: (-int(item["score"]), str(item["canonical_url"])),
    )


def normalized_title_key(value: object) -> str | None:
    """Return a review-only exact title key; never an automatic identity decision."""

    text = _clean_text(value, limit=2_000)
    if not text:
        return None
    folded = unicodedata.normalize("NFKD", text.casefold())
    ascii_text = "".join(character for character in folded if not unicodedata.combining(character))
    key = re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()
    return key or None


__all__ = [
    "ICDE_GEONETWORK_RECORD_BASE_URL",
    "ICDE_GEONETWORK_SEARCH_URL",
    "ICDE_GEOSERVICE_CATALOG_URL",
    "canonical_public_url",
    "extract_external_candidates",
    "geonetwork_search_body",
    "normalized_title_key",
    "parse_geonetwork_search_page",
    "parse_icde_geoservice_page",
]
