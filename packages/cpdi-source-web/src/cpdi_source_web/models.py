"""Value objects for bounded page evidence and federated classification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

type WebResourceKind = Literal[
    "web_page",
    "web_attachment",
    "web_application",
    "web_dashboard",
    "federated_resource",
]
type WebInteractiveStatus = Literal["not_interactive", "interactive", "javascript_only"]


@dataclass(frozen=True, slots=True)
class WebPageDocument:
    request_url: str
    final_url: str
    status_code: int
    content_type: str
    html: str
    selected_headers: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class WebLinkEvidence:
    url: str
    text: str | None
    title: str | None
    rel: tuple[str, ...]
    element: str
    declared_type: str | None


@dataclass(frozen=True, slots=True)
class FederatedResourceDecision:
    canonical_url: str
    resource_kind: WebResourceKind
    authoritative_host: str
    next_source_family: Literal["web", "socrata", "nada", "arcgis", "external", "manual"]
    access_hint: str
    parser_hint: str | None
    media_type: str | None
    interactive_status: WebInteractiveStatus
    follow_in_web_crawl: bool
    reason_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ParsedWebPage:
    title: str | None
    canonical_url: str | None
    links: tuple[WebLinkEvidence, ...]
    script_count: int
    visible_text_chars: int
    warning_codes: tuple[str, ...]


__all__ = [
    "FederatedResourceDecision",
    "ParsedWebPage",
    "WebInteractiveStatus",
    "WebLinkEvidence",
    "WebPageDocument",
    "WebResourceKind",
]
