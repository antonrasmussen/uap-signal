"""Checks that keep Google interstitials, search pages, and empty feed text out of the digest."""

from __future__ import annotations

import html
import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

DIGEST_WINDOW_DAYS = 10
MIN_ARTICLE_CHARS = 400

_GOOGLE_HOST_RE = re.compile(r"(^|\.)google\.[a-z.]+$", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_TOKEN_RE = re.compile(r"[A-Za-z0-9']+")
_STOPWORDS = frozenset(
    {
        "about",
        "after",
        "from",
        "have",
        "into",
        "news",
        "over",
        "that",
        "their",
        "this",
        "with",
        "will",
    }
)
INTERSTITIAL_PHRASES = (
    "unusual traffic",
    "i'm feeling lucky",
    "im feeling lucky",
    "enable javascript",
    "enable cookies",
    "consent to continue",
    "before you continue",
    "redirect notice",
    "detected unusual traffic",
    "not a robot",
    "sorry, we can't find",
    "our systems have detected",
)


def decode_feed_text(value: object) -> str:
    """Turn feed HTML entities into characters. Angle brackets are neutralized later by ``plain_text``."""
    text = "" if value is None else str(value)
    return html.unescape(text).replace("\xa0", " ")


def plain_feed_text(value: object) -> str:
    """Decode feed entities, then drop tags so a headline fallback is readable text."""
    text = _TAG_RE.sub(" ", decode_feed_text(value))
    return " ".join(text.split())


def host_of(url: str | None) -> str:
    if not url:
        return ""
    return (urlparse(url).hostname or "").lower()


def is_google_host(url: str | None) -> bool:
    host = host_of(url)
    return bool(host) and bool(_GOOGLE_HOST_RE.search(host))


def is_google_search_url(url: str | None) -> bool:
    if not url or not is_google_host(url):
        return False
    parsed = urlparse(url)
    path = parsed.path or ""
    return path.startswith("/search") or path == "/url" or "btnI" in (parsed.query or "")


def is_google_news_url(url: str | None) -> bool:
    host = host_of(url)
    return host == "news.google.com" or host.endswith(".news.google.com")


def headline_tokens(title: str) -> list[str]:
    headline = re.sub(r"\s+[-–—]\s+[^-–—]+$", "", title or "")
    tokens = []
    for raw in _TOKEN_RE.findall(headline.lower()):
        if len(raw) >= 4 and raw not in _STOPWORDS:
            tokens.append(raw)
    return tokens


def article_text_is_usable(text: str | None, title: str | None) -> bool:
    body = decode_feed_text(text).strip()
    if len(body) < MIN_ARTICLE_CHARS:
        return False
    lowered = body.lower()
    if any(phrase in lowered for phrase in INTERSTITIAL_PHRASES):
        return False
    tokens = headline_tokens(title or "")
    if not tokens:
        return True
    hits = sum(1 for token in tokens if token in lowered)
    needed = 1 if len(tokens) == 1 else 2
    return hits >= min(needed, len(tokens))


def parse_published_date(value: str | None) -> date | None:
    if not value or not str(value).strip():
        return None
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[Tt ][^<>]*)?", text):
            return date.fromisoformat(text[:10])
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if parsed is None:
        return None
    if isinstance(parsed, datetime):
        return parsed.date()
    return None


def published_in_window(value: str | None, today: date, *, days: int = DIGEST_WINDOW_DAYS) -> bool:
    published = parse_published_date(value)
    if published is None:
        return False
    earliest = today - timedelta(days=days)
    latest = today + timedelta(days=1)
    return earliest <= published <= latest


def digest_item_is_usable(url: str | None, title: str | None, text: str | None, text_source: str | None) -> bool:
    """A digest item is usable when a person can open it and it is not a Google search or interstitial page."""
    if not (title or "").strip() or not (url or "").strip() or not (text or "").strip():
        return False
    if is_google_search_url(url):
        return False
    if is_google_host(url) and not is_google_news_url(url):
        return False
    if text_source == "article_extract":
        return (not is_google_host(url)) and article_text_is_usable(text, title)
    lowered = decode_feed_text(text).lower()
    return not any(phrase in lowered for phrase in INTERSTITIAL_PHRASES)


def send_gate_blocks(candidates: list, usable: list) -> bool:
    """Block a digest that has stories to consider but too few usable ones.

    An empty candidate list is a quiet week, not a failed digest.
    """
    if not candidates:
        return False
    if not usable:
        return True
    failed = len(candidates) - len(usable)
    return failed * 2 > len(candidates)


def repair_seen_news_urls(urls: list[str]) -> tuple[list[str], list[str]]:
    """Drop Google search / btnI URLs. Keep publisher URLs and news.google.com redirect URLs."""
    kept: list[str] = []
    removed: list[str] = []
    for url in urls:
        if is_google_search_url(url) or (is_google_host(url) and not is_google_news_url(url)):
            removed.append(url)
        else:
            kept.append(url)
    return kept, removed


def iso_week_id(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"
