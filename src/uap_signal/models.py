"""Data models for UAP Signal."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Optional


class Classification(str, Enum):
    GENUINELY_NEW = "GENUINELY_NEW"
    CONTEXT = "CONTEXT"
    REHASH = "REHASH"
    SPECULATION = "SPECULATION"
    META = "META"


class SourceTrust(str, Enum):
    OFFICIAL = "official"
    MAJOR_NEWS = "major_news"
    INDEPENDENT = "independent"
    UNKNOWN = "unknown"


class ContentType(str, Enum):
    PDF = "pdf"
    HTML = "html"
    VIDEO = "video"
    IMAGE = "image"
    RSS_ENTRY = "rss_entry"
    API_ENTRY = "api_entry"


class SourceCoverage(str, Enum):
    """How much of the underlying source an analysis actually examined."""

    FULL_TEXT = "full_text"
    PARTIAL_TEXT = "partial_text"
    CATALOG_ONLY = "catalog_only"
    UNAVAILABLE = "unavailable"


COVERAGE_LABELS = {
    SourceCoverage.FULL_TEXT: "full text",
    SourceCoverage.PARTIAL_TEXT: "partial text",
    SourceCoverage.CATALOG_ONLY: "catalog description only",
    SourceCoverage.UNAVAILABLE: "unavailable",
}

# Letter prefix is optional (CIA-UAP-002). Underscore is a title separator, not part of the id (DOW-UAP-D085_...).
DOCUMENT_ID_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2,5}-UAP-(?:[A-Z]{1,2})?\d{1,4})(?![A-Z0-9])")


def extract_document_id(*candidates: str | None) -> str | None:
    """Return the canonical PURSUE document id (e.g. ``DOW-UAP-D183``) found in the first matching candidate."""
    for candidate in candidates:
        if not candidate:
            continue
        match = DOCUMENT_ID_RE.search(candidate.upper())
        if match:
            return match.group(1)
    return None


@dataclass
class Release:
    """A single item fetched from a source."""

    url: str
    title: str
    source_name: str
    source_trust: SourceTrust
    content_type: ContentType
    fetched_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    first_seen_date: str = field(default_factory=lambda: datetime.now(UTC).date().isoformat())
    published_date: Optional[str] = None
    raw_text: Optional[str] = None
    content_hash: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.raw_text and not self.content_hash:
            self.content_hash = hashlib.sha256(self.raw_text.encode("utf-8", errors="ignore")).hexdigest()

    @property
    def document_id(self) -> str | None:
        """Canonical document id: structured metadata first, then the catalog title."""
        stored = (self.metadata or {}).get("document_id")
        return stored or extract_document_id(self.title)

    @property
    def identity(self) -> str:
        """Stable identity used for cache keys and result association (never position or text alone)."""
        return self.document_id or self.url

    def set_text(self, text: str | None) -> None:
        """Replace ``raw_text`` and keep ``content_hash`` consistent with it."""
        self.raw_text = text
        self.content_hash = (
            hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest() if text else None
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["source_trust"] = self.source_trust.value
        payload["content_type"] = self.content_type.value
        payload["fetched_at"] = self.fetched_at.isoformat()
        return payload


@dataclass
class AnalysisResult:
    """Analysis output for a release.

    ``novelty_score`` is retained only so rows written by earlier versions still load; it is no longer produced
    or rendered, because a single integer conflated novelty, relevance, and evidence strength.
    """

    release_url: str
    classification: Classification
    summary: str
    why_it_matters: Optional[str] = None
    novelty_score: int = 0
    source_credibility: SourceTrust = SourceTrust.UNKNOWN
    analyzed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    model_used: Optional[str] = None
    content_hash: Optional[str] = None
    reasoning: Optional[str] = None
    # Identity / provenance
    document_id: Optional[str] = None
    coverage: SourceCoverage = SourceCoverage.CATALOG_ONLY
    input_fingerprint: Optional[str] = None
    prompt_version: Optional[str] = None
    provider: Optional[str] = None
    generation_settings: dict[str, Any] = field(default_factory=dict)
    # Evidence handling (all page numbers are PDF page numbers unless labelled printed)
    examined_pages: list[int] = field(default_factory=list)
    omitted_ranges: str = ""
    claims: list[dict[str, Any]] = field(default_factory=list)
    passages: list[dict[str, Any]] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    from_cache: bool = False
    # True when no usable analysis came back (provider error, unparseable or empty output). Such results are never
    # cached, never counted as examined text, and stay eligible for retry.
    failed: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["classification"] = self.classification.value
        payload["source_credibility"] = self.source_credibility.value
        payload["coverage"] = self.coverage.value
        payload["analyzed_at"] = self.analyzed_at.isoformat()
        return payload
