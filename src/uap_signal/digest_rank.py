"""Cluster syndicated headlines and rank digest stories with an explainable rule."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime

from uap_signal.models import Release
from uap_signal.news_quality import parse_published_date

RANKING_RULE = (
    "Stories are ranked by readable article before headline-only, then newer published time, then cluster size."
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOP = frozenset({"the", "and", "for", "with", "from", "that", "this", "news", "ufo", "uap"})


@dataclass
class NewsCluster:
    representative: Release
    members: list[Release] = field(default_factory=list)

    @property
    def extra_outlets(self) -> int:
        return max(0, len(self.members) - 1)

    @property
    def urls(self) -> list[str]:
        return [item.url for item in self.members]


def headline_key(title: str) -> str:
    headline = re.sub(r"\s+[-–—]\s+[^-–—]+$", "", title or "")
    tokens = [t for t in _TOKEN_RE.findall(headline.lower()) if t not in _STOP and len(t) > 2]
    return " ".join(tokens)


def _similar(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    sa, sb = set(a.split()), set(b.split())
    if not sa or not sb:
        return False
    overlap = len(sa & sb) / len(sa | sb)
    return overlap >= 0.7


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
        published = parse_published_date(item.published_date)
        stamp = published.toordinal() if published else 0
        return (readable, stamp)

    return sorted(members, key=score, reverse=True)[0]


def _published_sort_value(item: Release) -> float:
    raw = item.published_date or ""
    try:
        parsed = parsedate_to_datetime(raw)
        if isinstance(parsed, datetime):
            return parsed.timestamp()
    except (TypeError, ValueError, IndexError):
        pass
    published = parse_published_date(raw)
    return float(published.toordinal()) if published else 0.0


def rank_clusters(clusters: list[NewsCluster]) -> list[NewsCluster]:
    def key(cluster: NewsCluster) -> tuple:
        item = cluster.representative
        readable = 0 if (item.metadata or {}).get("text_source") == "article_extract" else 1
        return (readable, -_published_sort_value(item), -len(cluster.members), item.title.lower())

    return sorted(clusters, key=key)
