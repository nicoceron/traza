"""Canonical URL and deterministic DANE/federated resource classification."""

from __future__ import annotations

import ipaddress
import posixpath
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit

from cpdi_contracts import ContractViolation
from cpdi_source_web.models import FederatedResourceDecision

_DANE_HOSTS = frozenset({"www.dane.gov.co", "dane.gov.co"})
_APPROVED_ROOTS = (
    "/index.php/estadisticas-por-tema",
    "/index.php/estadisticas-por-tema-2",
)
_TRACKING_QUERY_KEYS = frozenset({"fbclid", "gclid", "highlight"})
_ATTACHMENTS: dict[str, tuple[str, str]] = {
    ".csv": ("text/csv", "delimited-text"),
    ".tsv": ("text/tab-separated-values", "delimited-text"),
    ".xls": ("application/vnd.ms-excel", "spreadsheet"),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "spreadsheet",
    ),
    ".zip": ("application/zip", "archive"),
    ".json": ("application/json", "json"),
    ".geojson": ("application/geo+json", "geojson-arcgis"),
    ".xml": ("application/xml", "xml-ddi"),
    ".pdf": ("application/pdf", "pdf-metadata-only"),
    ".parquet": ("application/vnd.apache.parquet", "parquet"),
    ".gpkg": ("application/geopackage+sqlite3", "spatial-file-handoff"),
    ".shp": ("application/x-esri-shapefile", "spatial-file-handoff"),
}
_DASHBOARD_HOSTS = frozenset({"app.powerbi.com", "public.tableau.com", "lookerstudio.google.com"})
_APPLICATION_MARKERS = (
    "consulta",
    "consultas",
    "redatam",
    "visor",
    "visualizador",
    "geovisor",
    "aplicacion",
    "aplicación",
)


def canonicalize_web_url(value: str, *, base_url: str | None = None) -> str:
    """Canonicalize an HTTP link while rejecting active, local, or credentialed targets."""
    joined = urljoin(base_url, value) if base_url else value
    parsed = urlsplit(joined)
    scheme = parsed.scheme.casefold()
    host = (parsed.hostname or "").casefold().rstrip(".")
    if scheme == "http" and host in _DANE_HOSTS:
        scheme = "https"
    if scheme != "https" or not host or parsed.username is not None or parsed.password is not None:
        raise ContractViolation("Web link must be credential-free HTTPS.", code="WEB_UNSAFE_URL")
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ContractViolation(
            "Web link targets a non-public IP literal.", code="WEB_SSRF_ADDRESS_REJECTED"
        )
    if host == "dane.gov.co":
        host = "www.dane.gov.co"
    decoded_path = unquote(parsed.path or "/")
    normalized_path = posixpath.normpath(decoded_path)
    if decoded_path.endswith("/") and normalized_path != "/":
        normalized_path += "/"
    if not normalized_path.startswith("/") or normalized_path.startswith("//"):
        raise ContractViolation("Web link path is invalid.", code="WEB_UNSAFE_PATH")
    query = []
    for key, item in parse_qsl(parsed.query, keep_blank_values=True):
        folded = key.casefold()
        if folded.startswith("utm_") or folded in _TRACKING_QUERY_KEYS:
            continue
        query.append((key, item))
    query.sort()
    path = quote(normalized_path, safe="/%:@!$&'()*+,;=-._~")
    return urlunsplit((scheme, host, path, urlencode(query, doseq=True), ""))


def is_approved_dane_page(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.hostname == "www.dane.gov.co" and any(
        parsed.path == root or parsed.path.startswith(f"{root}/") for root in _APPROVED_ROOTS
    )


class FederatedResourceClassifier:
    """Classify a link and identify its authority/handoff without following external hosts."""

    def classify(
        self,
        value: str,
        *,
        base_url: str | None = None,
        element: str = "a",
        visible_text: str | None = None,
    ) -> FederatedResourceDecision:
        url = canonicalize_web_url(value, base_url=base_url)
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        path_text = unquote(parsed.path).casefold()
        text = (visible_text or "").casefold()
        suffix = PurePosixPath(path_text).suffix
        attachment = _ATTACHMENTS.get(suffix)
        reasons: list[str] = []
        if attachment:
            media_type, parser_hint = attachment
            reasons.append(
                "WEB_STRUCTURED_ATTACHMENT" if suffix != ".pdf" else "WEB_DOCUMENT_ATTACHMENT"
            )
        else:
            media_type = None
            parser_hint = None

        if host == "www.dane.gov.co":
            if attachment or path_text.startswith("/files/"):
                return FederatedResourceDecision(
                    canonical_url=url,
                    resource_kind="web_attachment",
                    authoritative_host=host,
                    next_source_family="web",
                    access_hint="PUBLIC",
                    parser_hint=parser_hint,
                    media_type=media_type,
                    interactive_status="not_interactive",
                    follow_in_web_crawl=False,
                    reason_codes=tuple(reasons or ["WEB_DANE_ATTACHMENT"]),
                )
            if is_approved_dane_page(url):
                return FederatedResourceDecision(
                    canonical_url=url,
                    resource_kind="web_page",
                    authoritative_host=host,
                    next_source_family="web",
                    access_hint="PUBLIC",
                    parser_hint="html-text",
                    media_type="text/html",
                    interactive_status="not_interactive",
                    follow_in_web_crawl=True,
                    reason_codes=("WEB_APPROVED_DANE_PAGE",),
                )
            if element == "iframe" or any(
                marker in f"{path_text} {text}" for marker in _APPLICATION_MARKERS
            ):
                return FederatedResourceDecision(
                    canonical_url=url,
                    resource_kind="web_application",
                    authoritative_host=host,
                    next_source_family="manual",
                    access_hint="PUBLIC",
                    parser_hint=None,
                    media_type="text/html",
                    interactive_status="javascript_only",
                    follow_in_web_crawl=False,
                    reason_codes=("WEB_INTERACTIVE_ONLY", "WEB_OUTSIDE_APPROVED_CRAWL_ROOT"),
                )
            return FederatedResourceDecision(
                canonical_url=url,
                resource_kind="federated_resource",
                authoritative_host=host,
                next_source_family="web",
                access_hint="PUBLIC",
                parser_hint=parser_hint,
                media_type=media_type,
                interactive_status="not_interactive",
                follow_in_web_crawl=False,
                reason_codes=("WEB_DANE_OUTSIDE_APPROVED_CRAWL_ROOT",),
            )

        if host == "microdatos.dane.gov.co":
            family = "nada"
            reasons.append("WEB_HANDOFF_NADA")
        elif host == "geoportal.dane.gov.co":
            family = "arcgis" if "/rest/services" in path_text else "external"
            reasons.append(
                "WEB_HANDOFF_ARCGIS" if family == "arcgis" else "WEB_GEOPORTAL_APPLICATION"
            )
        elif host == "datos.gov.co" or host.endswith(".datos.gov.co"):
            family = "socrata"
            reasons.append("WEB_HANDOFF_SOCRATA")
        else:
            family = "external"
            reasons.append("WEB_EXTERNAL_AUTHORITY")
        dashboard = host in _DASHBOARD_HOSTS or element == "iframe"
        if dashboard:
            reasons.append("WEB_JAVASCRIPT_ONLY")
        if attachment:
            reasons.append("WEB_EXTERNAL_ATTACHMENT")
        return FederatedResourceDecision(
            canonical_url=url,
            resource_kind="web_dashboard" if dashboard else "federated_resource",
            authoritative_host=host,
            next_source_family=family,
            access_hint="UNKNOWN_EXTERNAL" if family == "external" else "PUBLIC",
            parser_hint=parser_hint,
            media_type=media_type or ("text/html" if dashboard else None),
            interactive_status="javascript_only" if dashboard else "not_interactive",
            follow_in_web_crawl=False,
            reason_codes=tuple(dict.fromkeys(reasons)),
        )


__all__ = [
    "FederatedResourceClassifier",
    "canonicalize_web_url",
    "is_approved_dane_page",
]
