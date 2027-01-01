"""Small escaped Markdown subset for research notes. Rejects raw HTML."""

from __future__ import annotations

import html
import re

HEADING_RE = re.compile(r"^(#{1,3})\s+(.*)$")
UL_RE = re.compile(r"^[-*]\s+(.*)$")
OL_RE = re.compile(r"^\d+\.\s+(.*)$")
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
CODE_RE = re.compile(r"`([^`]+)`")
BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
ITALIC_RE = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")
HTML_RE = re.compile(r"</?[A-Za-z][^>]*>")


class MarkdownError(ValueError):
    """Research Markdown failed validation."""


def _allowed_href(href: str) -> bool:
    if not href or href.startswith("//"):
        return False
    if href.startswith("#"):
        return True
    lowered = href.lower()
    if lowered.startswith("https://") or lowered.startswith("http://"):
        return True
    path = href.split("#", 1)[0].split("?", 1)[0]
    if ":" in path:
        return False
    return path.endswith(".html")


def _inline(text: str) -> str:
    if HTML_RE.search(text):
        raise MarkdownError("raw HTML is not allowed in research Markdown")
    escaped = html.escape(text, quote=True)

    def link(match: re.Match[str]) -> str:
        label = match.group(1)
        href = html.unescape(match.group(2))
        if not _allowed_href(href):
            raise MarkdownError(f"unsupported link {href}")
        return f'<a href="{html.escape(href, quote=True)}">{label}</a>'

    escaped = LINK_RE.sub(link, escaped)
    escaped = CODE_RE.sub(r"<code>\1</code>", escaped)
    escaped = BOLD_RE.sub(r"<strong>\1</strong>", escaped)
    escaped = ITALIC_RE.sub(r"<em>\1</em>", escaped)
    return escaped


def render_markdown(text: str) -> str:
    if HTML_RE.search(text or ""):
        raise MarkdownError("raw HTML is not allowed in research Markdown")
    blocks: list[str] = []
    paragraph: list[str] = []
    list_items: list[str] = []
    list_tag = ""

    def flush_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            blocks.append("<p>" + _inline(" ".join(paragraph)) + "</p>")
            paragraph = []

    def flush_list() -> None:
        nonlocal list_items, list_tag
        if list_items:
            items = "".join(f"<li>{item}</li>" for item in list_items)
            blocks.append(f"<{list_tag}>{items}</{list_tag}>")
            list_items = []
            list_tag = ""

    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush_paragraph()
            flush_list()
            continue
        heading = HEADING_RE.match(line)
        if heading:
            flush_paragraph()
            flush_list()
            level = len(heading.group(1)) + 1
            blocks.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            continue
        unordered = UL_RE.match(line)
        ordered = OL_RE.match(line)
        if unordered or ordered:
            flush_paragraph()
            tag = "ul" if unordered else "ol"
            if list_tag and list_tag != tag:
                flush_list()
            list_tag = tag
            list_items.append(_inline((unordered or ordered).group(1)))
            continue
        flush_list()
        paragraph.append(line.strip())
    flush_paragraph()
    flush_list()
    return "\n".join(blocks)
