"""Cluster syndicated headlines and rank digest stories with an explainable rule."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from uap_signal.models import Release
from uap_signal.news_quality import parse_published_date

RANKING_RULE = (
    "Stories are ranked by readable article before headline-only, then newer published time, then cluster size."
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_DOTTED_ABBREV_RE = re.compile(r"(?<![A-Za-z])(?:[A-Za-z]\.)+[A-Za-z]\.?")
_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "news",
        "ufo",
        "uap",
        "of",
        "in",
        "on",
        "to",
        "at",
        "by",
        "or",
        "as",
        "is",
        "it",
        "an",
    }
)
_NEGATION = frozenset({"not", "no", "never", "without"})


@dataclass
class NewsCluster:
    representative: Release
    members: list[Release] = field(default_factory=list)

    @property
    def extra_outlets(self) -> int:
        outlets = {_outlet_id(item) for item in self.members}
        outlets.discard("")
        return max(0, len(outlets) - 1)

    @property
    def urls(self) -> list[str]:
        return [item.url for item in self.members]


def headline_key(title: str) -> str:
    headline = re.sub(r"\s+[-–—]\s+[^-–—]+$", "", title or "")
    # U.S. and US must become the same token; otherwise dotted forms collapse to dropped letters.
    headline = _DOTTED_ABBREV_RE.sub(lambda match: match.group(0).replace(".", ""), headline)
    tokens = [
        t
        for t in _TOKEN_RE.findall(headline.lower())
        if t not in _STOP and (t.isdigit() or len(t) >= 2 or t in _NEGATION)
    ]
    return " ".join(tokens)


def _outlet_id(item: Release) -> str:
    publisher = str((item.metadata or {}).get("publisher") or "").strip().lower()
    if publisher:
        return publisher
    return (urlparse(item.url).hostname or "").lower()


def _claim_tokens(key: str) -> tuple[frozenset[str], frozenset[str]]:
    tokens = key.split()
    numbers = frozenset(token for token in tokens if token.isdigit())
    negations = frozenset(token for token in tokens if token in _NEGATION)
    return numbers, negations


def _similar(a: str, b: str) -> bool:
    """Syndicated copies share a headline. A changed content word is a different story."""
    if not a or not b:
        return False
    if _claim_tokens(a) != _claim_tokens(b):
        return False
    return a == b


def cluster_news(items: list[Release]) -> list[NewsCluster]:
    clusters: list[NewsCluster] = []
    keys: list[str] = []
    for item in items:
        key = headline_key(item.title)
        placed = False
        for index, existing in enumerate(keys):
            if _similar(key, existing):
                clusters[index].members.append(item)
                placed = True
                break
        if not placed:
            clusters.append(NewsCluster(representative=item, members=[item]))
            keys.append(key)
    for cluster in clusters:
        cluster.representative = _best_member(cluster.members)
    return clusters


def _best_member(members: list[Release]) -> Release:
    def score(item: Release) -> tuple:
        source = (item.metadata or {}).get("text_source")
        readable = 1 if source == "article_extract" else 0
        return (readable, _published_sort_value(item))

    return sorted(members, key=score, reverse=True)[0]


def _published_sort_value(item: Release) -> float:
    raw = (item.published_date or "").strip()
    if not raw:
        return 0.0
    try:
        parsed = parsedate_to_datetime(raw)
        if isinstance(parsed, datetime):
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
    except (TypeError, ValueError, IndexError):
        pass
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except ValueError:
        pass
    published = parse_published_date(raw)
    if not published:
        return 0.0
    return datetime(published.year, published.month, published.day, tzinfo=timezone.utc).timestamp()


def rank_clusters(clusters: list[NewsCluster]) -> list[NewsCluster]:
    def key(cluster: NewsCluster) -> tuple:
        item = cluster.representative
        readable = 0 if (item.metadata or {}).get("text_source") == "article_extract" else 1
        return (readable, -_published_sort_value(item), -len(cluster.members), item.title.lower())

    return sorted(clusters, key=key)
