"""Bounded provider-injected discovery for approved DANE publication roots."""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Awaitable, Callable, Mapping
from copy import deepcopy
from typing import Any

from cpdi_contracts import (
    ContractViolation,
    DiscoveredResource,
    DiscoveryBatch,
    DiscoveryCursor,
    DiscoveryRequest,
    HashRef,
    SourcePureDependencies,
    canonical_json_hash,
)
from cpdi_source_web.classification import (
    FederatedResourceClassifier,
    canonicalize_web_url,
    is_approved_dane_page,
)
from cpdi_source_web.contracts import WEB_SOURCE_DESCRIPTOR, WEB_SOURCE_SYSTEM_ID
from cpdi_source_web.html import parse_web_page
from cpdi_source_web.models import FederatedResourceDecision, WebLinkEvidence, WebPageDocument

type WebPageLoader = Callable[
    [str], WebPageDocument | Mapping[str, Any] | Awaitable[WebPageDocument | Mapping[str, Any]]
]


def web_external_identity(url: str) -> str:
    return f"www.dane.gov.co:web:{hashlib.sha256(url.encode('utf-8')).hexdigest()[:40]}"


def _page_document(value: object, request_url: str) -> WebPageDocument:
    if isinstance(value, WebPageDocument):
        return value
    if not isinstance(value, Mapping):
        raise ContractViolation(
            "Web provider returned an invalid document.", code="WEB_DOCUMENT_SHAPE"
        )
    try:
        headers = value.get("selected_headers") or {}
        if isinstance(headers, Mapping):
            header_items = tuple(sorted((str(key), str(item)) for key, item in headers.items()))
        elif isinstance(headers, list):
            header_items = tuple((str(key), str(item)) for key, item in headers)
        else:
            header_items = ()
        return WebPageDocument(
            request_url=str(value.get("request_url") or request_url),
            final_url=str(value.get("final_url") or request_url),
            status_code=int(value["status_code"]),
            content_type=str(value.get("content_type") or "text/html"),
            html=str(value.get("html") or ""),
            selected_headers=header_items,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ContractViolation(
            "Web provider returned an invalid document.", code="WEB_DOCUMENT_SHAPE"
        ) from error


class DaneWebDiscoverer:
    """Discover page and link evidence without executing site JavaScript."""

    descriptor = WEB_SOURCE_DESCRIPTOR

    def __init__(
        self,
        dependencies: SourcePureDependencies,
        page_loader: WebPageLoader | None = None,
        classifier: FederatedResourceClassifier | None = None,
        *,
        max_depth: int = 6,
        max_requests: int = 500,
        max_links_per_page: int = 5_000,
        max_html_chars: int = 20_000_000,
    ) -> None:
        if not 0 <= max_depth <= 20:
            raise ValueError("max_depth must be between 0 and 20")
        if not 1 <= max_requests <= 10_000:
            raise ValueError("max_requests must be between 1 and 10000")
        if not 1 <= max_html_chars <= 100_000_000:
            raise ValueError("max_html_chars must be between 1 and 100000000")
        self._dependencies = dependencies
        self._page_loader = page_loader
        self.classifier = classifier or FederatedResourceClassifier()
        self.max_depth = max_depth
        self.max_requests = max_requests
        self.max_links_per_page = max_links_per_page
        self.max_html_chars = max_html_chars

    async def _load(self, url: str) -> WebPageDocument:
        if self._page_loader is None:
            raise ContractViolation(
                "A managed web page provider must be injected by composition.",
                code="WEB_PAGE_PROVIDER_REQUIRED",
            )
        result = self._page_loader(url)
        if inspect.isawaitable(result):
            result = await result
        document = _page_document(result, url)
        if len(document.html) > self.max_html_chars:
            raise ContractViolation("HTML page exceeds the evidence cap.", code="WEB_HTML_LIMIT")
        return document

    @staticmethod
    def _token(seed: str, state: Mapping[str, Any]) -> str:
        return canonical_json_hash({"connector": "dane-web", "seed": seed, "state": state})

    def _initial_state(self, request: DiscoveryRequest, seed: str) -> dict[str, Any]:
        if request.cursor is None:
            return {
                "pages": [{"url": seed, "depth": 0, "parent_external_id": None}],
                "pending": [],
                "seen_resources": [],
                "visited_pages": [],
                "requests": 0,
            }
        state = request.cursor.state
        if request.cursor.token != self._token(request.seed, state):
            raise ContractViolation("Web cursor integrity failed.", code="WEB_BAD_CURSOR")
        required = ("pages", "pending", "seen_resources", "visited_pages", "requests")
        if any(key not in state for key in required):
            raise ContractViolation("Web cursor shape is invalid.", code="WEB_BAD_CURSOR")
        return deepcopy(dict(state))

    @staticmethod
    def _page_resource(
        request_url: str,
        canonical_url: str,
        document: WebPageDocument,
        *,
        title: str | None,
        parent_external_id: str | None,
        warnings: list[str],
    ) -> DiscoveredResource:
        evidence = {
            "canonical_url": canonical_url,
            "content_type": document.content_type,
            "final_url": document.final_url,
            "html_sha256": hashlib.sha256(document.html.encode("utf-8")).hexdigest(),
            "request_url": request_url,
            "selected_headers": [list(item) for item in document.selected_headers],
            "status_code": document.status_code,
            "warning_codes": warnings,
        }
        return DiscoveredResource(
            source_system_id=WEB_SOURCE_SYSTEM_ID,
            external_id=web_external_identity(canonical_url),
            canonical_url=canonical_url,
            resource_kind="web_page",
            title=title,
            parent_external_id=parent_external_id,
            relation_type="linked_page" if parent_external_id else None,
            source_metadata={"literal": evidence, "normalized": evidence},
            access_hint="PUBLIC",
            fingerprint=HashRef(hex_digest=canonical_json_hash(evidence)),
        )

    @staticmethod
    def _relation(
        decision: FederatedResourceDecision,
        link: WebLinkEvidence,
        *,
        parent_url: str,
        parent_title: str | None,
    ) -> str:
        if "alternate" in link.rel:
            return "alternate"
        text = f"{link.text or ''} {link.title or ''} {decision.canonical_url}".casefold()
        historical_context = "histor" in f"{parent_url} {parent_title or ''}".casefold()
        if decision.resource_kind == "web_attachment" and "anex" in text and historical_context:
            return "historical_annex"
        if decision.resource_kind == "web_attachment":
            return "attachment"
        if decision.resource_kind == "web_page":
            return "linked_page"
        if decision.resource_kind in {"web_application", "web_dashboard"}:
            return "interactive_application"
        return "federated_from_dane_portal"

    def _link_resource(
        self,
        link: WebLinkEvidence,
        decision: FederatedResourceDecision,
        *,
        parent_url: str,
        parent_title: str | None,
    ) -> DiscoveredResource:
        relation = self._relation(decision, link, parent_url=parent_url, parent_title=parent_title)
        literal = {
            "declared_type": link.declared_type,
            "element": link.element,
            "parent_url": parent_url,
            "rel": list(link.rel),
            "text": link.text,
            "title": link.title,
            "url": link.url,
        }
        normalized = {
            "authoritative_host": decision.authoritative_host,
            "canonical_url": decision.canonical_url,
            "follow_in_web_crawl": decision.follow_in_web_crawl,
            "interactive_status": decision.interactive_status,
            "media_type": decision.media_type,
            "next_source_family": decision.next_source_family,
            "parser_hint": decision.parser_hint,
            "reason_codes": list(decision.reason_codes),
            "relation_type": relation,
        }
        return DiscoveredResource(
            source_system_id=WEB_SOURCE_SYSTEM_ID,
            external_id=web_external_identity(decision.canonical_url),
            canonical_url=decision.canonical_url,
            resource_kind=decision.resource_kind,
            title=link.text or link.title,
            parent_external_id=web_external_identity(parent_url),
            relation_type=relation,
            source_metadata={"literal": literal, "normalized": normalized},
            access_hint=decision.access_hint,
            fingerprint=HashRef(
                hex_digest=canonical_json_hash({"literal": literal, "normalized": normalized})
            ),
        )

    async def discover(self, request: DiscoveryRequest):
        if request.source_system_id != WEB_SOURCE_SYSTEM_ID:
            raise ContractViolation("Discovery source is not DANE web.", code="WEB_SOURCE_MISMATCH")
        seed = canonicalize_web_url(request.seed)
        if not is_approved_dane_page(seed):
            raise ContractViolation(
                "Web seed escaped approved DANE publication roots.", code="WEB_SCOPE_ESCAPE"
            )
        state = self._initial_state(request, seed)
        pages = list(state["pages"])
        pending = [DiscoveredResource.model_validate(item) for item in state["pending"]]
        seen_resources = {str(item) for item in state["seen_resources"]}
        visited_pages = {str(item) for item in state["visited_pages"]}
        request_count = int(state["requests"])
        emitted: list[DiscoveredResource] = []
        duplicate_links = 0
        unsafe_links = 0
        scope_rejections = 0
        while pending and len(emitted) < request.max_items:
            emitted.append(pending.pop(0))
        while pages and len(emitted) < request.max_items and request_count < self.max_requests:
            raw_node = pages.pop(0)
            if not isinstance(raw_node, Mapping):
                raise ContractViolation("Web page queue is invalid.", code="WEB_BAD_CURSOR")
            page_url = canonicalize_web_url(str(raw_node.get("url") or ""))
            depth = int(raw_node.get("depth", 0))
            parent_external_id = (
                str(raw_node["parent_external_id"])
                if raw_node.get("parent_external_id") is not None
                else None
            )
            if page_url in visited_pages:
                continue
            if not is_approved_dane_page(page_url):
                scope_rejections += 1
                continue
            visited_pages.add(page_url)
            request_count += 1
            document = await self._load(page_url)
            final_url = canonicalize_web_url(document.final_url, base_url=page_url)
            if not is_approved_dane_page(final_url):
                raise ContractViolation(
                    "Managed redirect escaped approved DANE crawl scope.",
                    code="WEB_REDIRECT_SCOPE_ESCAPE",
                )
            parsed = parse_web_page(document.html, max_links=self.max_links_per_page)
            warnings = list(parsed.warning_codes)
            if document.status_code >= 400:
                warnings.append("WEB_BROKEN_PAGE")
            canonical_url = final_url
            if parsed.canonical_url:
                try:
                    declared = canonicalize_web_url(parsed.canonical_url, base_url=final_url)
                    if is_approved_dane_page(declared):
                        canonical_url = declared
                    else:
                        warnings.append("WEB_CANONICAL_SCOPE_REJECTED")
                except ContractViolation:
                    warnings.append("WEB_CANONICAL_INVALID")
            candidates = [
                self._page_resource(
                    page_url,
                    canonical_url,
                    document,
                    title=parsed.title,
                    parent_external_id=parent_external_id,
                    warnings=warnings,
                )
            ]
            if document.status_code < 400:
                for link in parsed.links:
                    raw_url = link.url.strip()
                    if not raw_url or raw_url.startswith(("#", "mailto:", "tel:", "javascript:")):
                        continue
                    try:
                        decision = self.classifier.classify(
                            raw_url,
                            base_url=final_url,
                            element=link.element,
                            visible_text=link.text or link.title,
                        )
                    except ContractViolation:
                        unsafe_links += 1
                        continue
                    resource = self._link_resource(
                        link,
                        decision,
                        parent_url=canonical_url,
                        parent_title=parsed.title,
                    )
                    candidates.append(resource)
                    is_navigation = not ({"alternate", "canonical"} & set(link.rel))
                    if decision.follow_in_web_crawl and is_navigation and depth < self.max_depth:
                        child = decision.canonical_url
                        if child not in visited_pages:
                            pages.append(
                                {
                                    "url": child,
                                    "depth": depth + 1,
                                    "parent_external_id": web_external_identity(canonical_url),
                                }
                            )
                    elif decision.follow_in_web_crawl and is_navigation and depth >= self.max_depth:
                        scope_rejections += 1
            for candidate in candidates:
                identity = str(candidate.canonical_url)
                if identity in seen_resources:
                    duplicate_links += 1
                    continue
                seen_resources.add(identity)
                if len(emitted) < request.max_items:
                    emitted.append(candidate)
                else:
                    pending.append(candidate)
        budget_exhausted = bool(pages and request_count >= self.max_requests)
        terminal = (not pages and not pending) or budget_exhausted
        cursor = None
        if not terminal:
            cursor_state = {
                "pages": pages,
                "pending": [item.model_dump(mode="json") for item in pending],
                "seen_resources": sorted(seen_resources),
                "visited_pages": sorted(visited_pages),
                "requests": request_count,
            }
            cursor = DiscoveryCursor(
                token=self._token(request.seed, cursor_state), state=cursor_state
            )
        yield DiscoveryBatch(
            items=emitted,
            next_cursor=cursor,
            terminal=terminal,
            observations={
                "budget_exhausted": budget_exhausted,
                "duplicate_links": duplicate_links,
                "emitted": len(emitted),
                "pending": len(pending),
                "queued_pages": len(pages),
                "request_count": request_count,
                "scope_rejections": scope_rejections,
                "unsafe_links": unsafe_links,
                "visited_pages": len(visited_pages),
                "observed_at": self._dependencies.clock.now_utc().isoformat(),
            },
        )


def build_discoverer(dependencies: SourcePureDependencies) -> DaneWebDiscoverer:
    return DaneWebDiscoverer(dependencies)


__all__ = [
    "DaneWebDiscoverer",
    "WebPageLoader",
    "build_discoverer",
    "web_external_identity",
]
