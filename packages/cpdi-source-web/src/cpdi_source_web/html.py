"""Bounded standard-library HTML evidence parser."""

from __future__ import annotations

from html.parser import HTMLParser

from cpdi_source_web.models import ParsedWebPage, WebLinkEvidence


class _EvidenceParser(HTMLParser):
    def __init__(self, max_links: int) -> None:
        super().__init__(convert_charrefs=True)
        self.max_links = max_links
        self.links: list[WebLinkEvidence] = []
        self.title_parts: list[str] = []
        self.visible_text_chars = 0
        self.script_count = 0
        self.canonical_url: str | None = None
        self._active_anchor: dict[str, object] | None = None
        self._in_title = False
        self._hidden_depth = 0
        self.truncated = False

    @staticmethod
    def _attributes(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {key.casefold(): value or "" for key, value in attrs}

    def _append_link(
        self,
        *,
        url: str,
        text: str | None,
        title: str | None,
        rel: tuple[str, ...],
        element: str,
        declared_type: str | None,
    ) -> None:
        if not url:
            return
        if len(self.links) >= self.max_links:
            self.truncated = True
            return
        self.links.append(
            WebLinkEvidence(
                url=url,
                text=text.strip() if text and text.strip() else None,
                title=title.strip() if title and title.strip() else None,
                rel=rel,
                element=element,
                declared_type=declared_type or None,
            )
        )

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        values = self._attributes(attrs)
        if tag in {"script", "style", "noscript", "template"}:
            self._hidden_depth += 1
            if tag == "script":
                self.script_count += 1
        if tag == "title":
            self._in_title = True
        if tag == "a" and values.get("href"):
            self._active_anchor = {"values": values, "text": []}
        elif tag == "link" and values.get("href"):
            rel = tuple(sorted(set(values.get("rel", "").casefold().split())))
            if "canonical" in rel:
                self.canonical_url = values["href"]
            if "alternate" in rel or "canonical" in rel:
                self._append_link(
                    url=values["href"],
                    text=None,
                    title=values.get("title"),
                    rel=rel,
                    element="link",
                    declared_type=values.get("type"),
                )
        elif tag == "iframe" and values.get("src"):
            self._append_link(
                url=values["src"],
                text=None,
                title=values.get("title"),
                rel=(),
                element="iframe",
                declared_type=values.get("type"),
            )

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag == "a" and self._active_anchor is not None:
            values = self._active_anchor["values"]
            text = self._active_anchor["text"]
            if isinstance(values, dict) and isinstance(text, list):
                self._append_link(
                    url=str(values.get("href") or ""),
                    text=" ".join(str(item) for item in text),
                    title=str(values.get("title") or ""),
                    rel=tuple(sorted(set(str(values.get("rel") or "").casefold().split()))),
                    element="a",
                    declared_type=str(values.get("type") or ""),
                )
            self._active_anchor = None
        if tag == "title":
            self._in_title = False
        if tag in {"script", "style", "noscript", "template"} and self._hidden_depth:
            self._hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if self._active_anchor is not None:
            text = self._active_anchor.get("text")
            if isinstance(text, list):
                text.append(data)
        if not self._hidden_depth:
            self.visible_text_chars += len(data.strip())


def parse_web_page(html: str, *, max_links: int = 5_000) -> ParsedWebPage:
    if not 1 <= max_links <= 20_000:
        raise ValueError("max_links must be between 1 and 20000")
    parser = _EvidenceParser(max_links)
    parser.feed(html)
    parser.close()
    title = " ".join(" ".join(parser.title_parts).split()) or None
    warnings = ["WEB_LINK_LIMIT_REACHED"] if parser.truncated else []
    if parser.script_count and parser.visible_text_chars < 20 and not parser.links:
        warnings.append("WEB_JAVASCRIPT_ONLY")
    return ParsedWebPage(
        title=title,
        canonical_url=parser.canonical_url,
        links=tuple(parser.links),
        script_count=parser.script_count,
        visible_text_chars=parser.visible_text_chars,
        warning_codes=tuple(warnings),
    )


__all__ = ["parse_web_page"]
