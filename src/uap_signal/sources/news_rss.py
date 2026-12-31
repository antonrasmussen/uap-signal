"""Google News RSS source fetcher with publisher URL resolution.

Discovery stays on Google News RSS. The article URL is resolved by following the
Google News link. A Google host is never treated as the publisher article.
"""

from __future__ import annotations

import time
from datetime import date
from urllib.parse import parse_qs, urlparse

import feedparser
import httpx
import trafilatura

from uap_signal.http import DEFAULT_HEADERS
from uap_signal.models import ContentType, Release, SourceTrust
from uap_signal.news_quality import (
    article_text_is_usable,
    is_google_host,
    plain_feed_text,
)

QUERY = (
    "UAP OR UFO OR USO OR Pentagon UFO OR declassified UAP OR AARO OR "
    "all-domain anomaly resolution"
)

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

NEWS_HEADERS = {
    **DEFAULT_HEADERS,
    "User-Agent": BROWSER_UA,
}


def _rss_url() -> str:
    from urllib.parse import quote_plus

    return f"https://news.google.com/rss/search?q={quote_plus(QUERY)}&hl=en-US&gl=US&ceid=US:en"


def _unwrap_google_url(url: str) -> str:
    parsed = urlparse(url)
    if is_google_host(url) and parsed.path == "/url":
        target = parse_qs(parsed.query).get("q", [None])[0]
        if target:
            return target
    return url


def _resolve_publisher_url(google_news_url: str) -> str | None:
    """Follow a Google News link and return the publisher URL, or None if Google never hands off."""
    if not google_news_url:
        return None
    try:
        with httpx.Client(follow_redirects=True, headers=NEWS_HEADERS, timeout=15) as client:
            resp = client.get(google_news_url)
        if resp.status_code != 200:
            return None
        final = _unwrap_google_url(str(resp.url))
        if not final.startswith("http") or is_google_host(final):
            return None
        return final
    except Exception:
        return None


def _extract_article_text(url: str) -> str | None:
    if not url or is_google_host(url):
        return None
    try:
        with httpx.Client(follow_redirects=True, headers=NEWS_HEADERS, timeout=30) as client:
            resp = client.get(url)
        if resp.status_code != 200 or is_google_host(str(resp.url)):
            return None
        content_type = (resp.headers.get("content-type") or "").lower()
        if content_type and "html" not in content_type and "text/plain" not in content_type:
            return None
        text = trafilatura.extract(resp.text, include_comments=False, include_tables=False)
        return text.strip() if text else None
    except Exception:
        return None


def _source_fields(entry: dict) -> tuple[str | None, str | None]:
    source = entry.get("source") or {}
    if isinstance(source, dict):
        return source.get("title"), source.get("href")
    return getattr(source, "title", None), getattr(source, "href", None)


def fetch(target_date: date, extract_content: bool = True) -> list[Release]:
    parsed = feedparser.parse(_rss_url())
    status = getattr(parsed, "status", None)
    if not parsed.entries and (getattr(parsed, "bozo", False) or (isinstance(status, int) and status >= 400)):
        detail = getattr(parsed, "bozo_exception", None) or f"HTTP {status}"
        raise RuntimeError(f"Google News RSS fetch failed: {detail}")
    releases: list[Release] = []
    seen_urls: set[str] = set()

    for entry in parsed.entries:
        title = plain_feed_text(entry.get("title", "Untitled news item")) or "Untitled news item"
        summary_clean = plain_feed_text(entry.get("summary", "")) or title
        google_rss_url = entry.get("link") or ""
        publisher, _source_href = _source_fields(entry)

        real_url = None
        full_text = summary_clean
        text_source = "feed_snippet"

        if extract_content and google_rss_url:
            real_url = _resolve_publisher_url(google_rss_url)
            if real_url:
                extracted = _extract_article_text(real_url)
                if extracted and article_text_is_usable(extracted, title):
                    full_text = extracted
                    text_source = "article_extract"
                time.sleep(1.5)

        url = real_url if text_source == "article_extract" and real_url else google_rss_url
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)

        releases.append(
            Release(
                url=url,
                title=title,
                source_name="news_rss",
                source_trust=SourceTrust.MAJOR_NEWS,
                content_type=ContentType.RSS_ENTRY,
                first_seen_date=target_date.isoformat(),
                published_date=entry.get("published"),
                raw_text=full_text,
                metadata={
                    "publisher": publisher,
                    "google_rss_url": google_rss_url,
                    "text_source": text_source,
                },
            )
        )

    return releases
