"""Source acquisition with explicit access status.

The report must never imply a document was read when only a catalog blurb was available. Every item therefore
leaves this module with a :class:`SourceAccess` record that states what was fetched, what came back (HTTP status,
content type, byte length, hash), which pages carry text, and which :class:`SourceCoverage` class applies.

Acquisition order for PDF records (first success wins, every attempt is recorded):

1. The original file (allow-listed official domains only). A 403, an HTML block page served with HTTP 200, or a
   body that is not a PDF is a failed attempt, never "document text".
2. The public archive mirror's OCR of the same file, located through the archive catalog by document code and
   accepted only when the record page names that code. Archive commentary (machine summaries, corrections) is not
   read; only the per-page OCR is used.
3. The full catalog description (the archive table truncates descriptions at 140 characters).
4. The truncated catalog text, labelled as such.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from bs4 import BeautifulSoup

from uap_signal.http import FetchResult, fetch_response
from uap_signal.models import ContentType, Release, SourceCoverage
from uap_signal.news_quality import is_google_host
from uap_signal.security import MAX_PDF_PAGES, analyze_pdf_security, is_allowed_source_url


def _fetch_allowlisted(url: str) -> FetchResult:
    """Document acquisition only: every redirect hop must stay on an allow-listed host."""
    return fetch_response(url, allow_url=is_allowed_source_url)

ARCHIVE_INDEX_URL = "https://declassifieduap.org/downloads/declassifieduap-records.json"
ARCHIVE_NAME = "declassifieduap.org (archive OCR of the released file)"
MIN_PAGE_CHARS = 20  # pages with fewer characters are treated as having no extractable text
BLANK_PAGE_PARTIAL_RATIO = 0.5
CATALOG_TRUNCATION_CHARS = 141  # warufo's table cell: 140 characters plus an ellipsis

Fetcher = Callable[[str], FetchResult]


# --------------------------------------------------------------------------------------------------------------
# Page-tagged text
# --------------------------------------------------------------------------------------------------------------

_TAG_RE = re.compile(r"^\[\[PDF p\.(\d+)(?: \| printed p\.(\d+))?\]\]\n", re.MULTILINE)
_PRINTED_RE = re.compile(r"\bPage\s*(\d{1,4})\s*$", re.IGNORECASE)


@dataclass
class PageText:
    pdf_page: int
    text: str
    printed_page: int | None = None

    @property
    def has_text(self) -> bool:
        return len(self.text.strip()) >= MIN_PAGE_CHARS

    @property
    def label(self) -> str:
        if self.printed_page and self.printed_page != self.pdf_page:
            return f"PDF p.{self.pdf_page} (printed p.{self.printed_page})"
        return f"PDF p.{self.pdf_page}"


def printed_page_number(text: str) -> int | None:
    """Printed page number from a trailing 'Page N' footer (heuristic; PDF and printed numbering differ)."""
    match = _PRINTED_RE.search(text.strip())
    return int(match.group(1)) if match else None


def tag_pages(pages: list[PageText]) -> str:
    """Serialize pages with explicit PDF/printed page tags so page references survive storage and chunking."""
    chunks = []
    for page in pages:
        printed = f" | printed p.{page.printed_page}" if page.printed_page else ""
        body = page.text.replace("[[PDF p.", "[ [PDF p.")  # source text cannot forge page tags
        chunks.append(f"[[PDF p.{page.pdf_page}{printed}]]\n{body}")
    return "\n".join(chunks)


def split_tagged_pages(text: str | None) -> list[PageText]:
    """Inverse of :func:`tag_pages`; returns ``[]`` for untagged text such as catalog descriptions."""
    if not text:
        return []
    matches = list(_TAG_RE.finditer(text))
    pages: list[PageText] = []
    for idx, match in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[match.end() : end].rstrip("\n")
        printed = int(match.group(2)) if match.group(2) else None
        pages.append(PageText(pdf_page=int(match.group(1)), text=body, printed_page=printed))
    return pages


# --------------------------------------------------------------------------------------------------------------
# Access record
# --------------------------------------------------------------------------------------------------------------


@dataclass
class SourceAccess:
    """What was actually obtained for one item. Stored under ``Release.metadata['source_access']``."""

    coverage: SourceCoverage = SourceCoverage.CATALOG_ONLY
    method: str = "catalog_text"  # origin_pdf | archive_mirror_ocr | catalog_full_description | catalog_text | none
    status: str = "not_attempted"
    attempts: list[dict[str, Any]] = field(default_factory=list)
    # Replaced on each weaker refetch. Not appended onto ``attempts``, which stays the trail that produced the text.
    latest_fetch_attempts: list[dict[str, Any]] = field(default_factory=list)
    total_pages: int = 0
    pages_with_text: int = 0
    empty_pages: list[int] = field(default_factory=list)
    catalog_truncated: bool = False
    text_sha256: str | None = None
    provenance: str = ""
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["coverage"] = self.coverage.value
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> SourceAccess | None:
        if not payload:
            return None
        data = dict(payload)
        data["coverage"] = SourceCoverage(data.get("coverage", SourceCoverage.CATALOG_ONLY.value))
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class SourceDocument:
    pages: list[PageText]
    access: SourceAccess
    catalog_text: str | None = None


# --------------------------------------------------------------------------------------------------------------
# Fetch validation and PDF extraction
# --------------------------------------------------------------------------------------------------------------


def classify_pdf_fetch(result: FetchResult) -> tuple[str, str]:
    """Return (outcome, note). Only ``pdf_ok`` means the bytes may be parsed as the document."""
    if result.error:
        return "network_error", result.error
    status = result.status or 0
    if status in (401, 403, 429):
        return f"blocked_http_{status}", "access denied by origin or CDN"
    if status >= 400:
        return f"http_error_{status}", "origin returned an error status"
    head = result.body[:1024].lstrip()
    if not head.startswith(b"%PDF-"):
        ctype = (result.content_type or "").lower()
        if "html" in ctype or head[:15].lower().startswith((b"<html", b"<!doctype", b"<head")):
            return "html_block_page", "HTTP success status but the body is HTML, not a PDF"
        return "not_a_pdf", f"body is not a PDF (content-type {result.content_type or 'unknown'})"
    return "pdf_ok", ""


def extract_pdf_pages(pdf_bytes: bytes) -> tuple[list[PageText], list[str], int]:
    """Extract pages with page numbers. Returns (pages, notes, total_pages_in_file).

    Files larger than ``MAX_PDF_PAGES`` yield only the prefix; ``total_pages_in_file`` keeps the real count so
    callers can label coverage partial and list the unread tail. Security-rejected files yield no pages.
    """
    import pdfplumber

    with tempfile.NamedTemporaryFile(suffix=".pdf") as temp:
        temp.write(pdf_bytes)
        temp.flush()
        report = analyze_pdf_security(temp.name)
        if not report.passed:
            return [], [f"pdf_rejected_by_security_checks: {', '.join(report.flags) or report.risk_level}"], 0
        notes: list[str] = []
        pages: list[PageText] = []
        total = 0
        with pdfplumber.open(temp.name) as doc:
            total = len(doc.pages)
            if total > MAX_PDF_PAGES:
                notes.append(f"pdf has {total} pages; only the first {MAX_PDF_PAGES} were read")
            for index, page in enumerate(doc.pages[:MAX_PDF_PAGES], start=1):
                text = page.extract_text() or ""
                pages.append(PageText(pdf_page=index, text=text, printed_page=printed_page_number(text)))
    return pages, notes, total


# --------------------------------------------------------------------------------------------------------------
# Archive catalog and mirror
# --------------------------------------------------------------------------------------------------------------


@dataclass
class ArchiveRecord:
    code: str
    title: str
    record_url: str | None
    war_gov_url: str | None
    description: str | None
    incident_date: str | None = None
    incident_place: str | None = None
    release: Any = None
    release_date: str | None = None
    text_units: int | None = None


class ArchiveIndex:
    """Lookup of archive catalog records by document code (the archive's slugs are truncated, so never guess them)."""

    def __init__(self, records: list[Any]) -> None:
        self._by_code: dict[str, dict[str, Any]] = {}
        for raw in records:
            if not isinstance(raw, dict):
                continue
            code = raw.get("code")
            if isinstance(code, str) and code.strip():
                self._by_code[code.upper()] = raw

    @classmethod
    def from_json_bytes(cls, body: bytes) -> ArchiveIndex:
        payload = json.loads(body.decode("utf-8"))
        records = payload["records"] if isinstance(payload, dict) else payload
        return cls(records)

    def lookup(self, code: str | None) -> ArchiveRecord | None:
        raw = self._by_code.get((code or "").upper())
        if not raw:
            return None
        description = raw.get("description")
        if not isinstance(description, str):
            description = None
        record_url = raw.get("record_url")
        war_gov_url = raw.get("war_gov_url")
        return ArchiveRecord(
            code=raw["code"] if isinstance(raw.get("code"), str) else (code or ""),
            title=raw["title"] if isinstance(raw.get("title"), str) else "",
            record_url=record_url if isinstance(record_url, str) else None,
            war_gov_url=war_gov_url if isinstance(war_gov_url, str) else None,
            description=description,
            incident_date=raw.get("incident_date") if isinstance(raw.get("incident_date"), str) else None,
            incident_place=raw.get("incident_place") if isinstance(raw.get("incident_place"), str) else None,
            release=raw.get("release"),
            release_date=raw.get("release_date") if isinstance(raw.get("release_date"), str) else None,
            text_units=raw.get("text_units") if isinstance(raw.get("text_units"), int) and raw.get("text_units") > 0 else None,
        )


def parse_record_pages(html: str, code: str) -> tuple[list[PageText], str | None]:
    """Per-page OCR from an archive record page. Rejects pages that do not name ``code`` (identity check)."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    heading = soup.select_one("h1")
    identity_text = f"{title} {heading.get_text(' ', strip=True) if heading else ''}".upper()
    # Match the complete document code as a token. A trailing title hyphen (DOW-UAP-D183-Correspondence) is fine;
    # an alphanumeric continuation (DOW-UAP-D1830) is not.
    if not re.search(rf"(?<![A-Z0-9]){re.escape(code.upper())}(?![A-Z0-9])", identity_text):
        return [], f"record page does not identify {code} (title: {title[:80]!r})"
    doc = soup.select_one("div.doc-text")
    if doc is None:
        return [], "record page has no per-page text block"
    pages: list[PageText] = []
    for heading_tag in doc.find_all("h3", class_="ocr-page"):
        try:
            number = int(heading_tag.get("data-page"))
        except (TypeError, ValueError):
            continue
        parts: list[str] = []
        for sibling in heading_tag.next_siblings:
            if getattr(sibling, "name", None) == "h3":
                break
            parts.append(sibling.get_text(" ", strip=True) if hasattr(sibling, "get_text") else str(sibling).strip())
        text = " ".join(p for p in parts if p)
        pages.append(PageText(pdf_page=number, text=text, printed_page=printed_page_number(text)))
    if not pages:
        return [], "record page contains no page text"
    return pages, None


def parse_detail_description(html: str) -> str | None:
    """Full description from a warufo detail page: the first long paragraph after the title."""
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h1")
    if heading is None:
        return None
    for node in heading.find_all_next(["p", "div"], limit=12):
        text = node.get_text(" ", strip=True)
        if len(text) > 60 and not text.lower().startswith(("released", "view / download")):
            return text
    return None


# --------------------------------------------------------------------------------------------------------------
# Acquirer
# --------------------------------------------------------------------------------------------------------------


def _attempt(kind: str, target: str, result: FetchResult | None, outcome: str, note: str = "") -> dict[str, Any]:
    entry: dict[str, Any] = {"kind": kind, "target": target, "outcome": outcome}
    if result is not None:
        entry.update(
            http_status=result.status,
            content_type=result.content_type,
            bytes=result.byte_length,
            sha256=result.sha256,
            final_url=result.final_url,
        )
    if note:
        entry["note"] = note
    return entry


def _coverage_for_pages(pages: list[PageText]) -> tuple[SourceCoverage, list[int], list[str]]:
    empty = [p.pdf_page for p in pages if not p.has_text]
    notes: list[str] = []
    if len(empty) == len(pages):
        return SourceCoverage.UNAVAILABLE, empty, ["no page has extractable text (scan without OCR)"]
    if len(empty) / len(pages) >= BLANK_PAGE_PARTIAL_RATIO:
        notes.append(f"{len(empty)} of {len(pages)} pages have no extractable text")
        return SourceCoverage.PARTIAL_TEXT, empty, notes
    if empty:
        notes.append(f"{len(empty)} of {len(pages)} pages have no extractable text: {_ranges(empty)}")
    return SourceCoverage.FULL_TEXT, empty, notes


def _ranges(numbers: list[int]) -> str:
    if not numbers:
        return ""
    numbers = sorted(set(numbers))
    spans: list[tuple[int, int]] = []
    start = prev = numbers[0]
    for n in numbers[1:]:
        if n == prev + 1:
            prev = n
            continue
        spans.append((start, prev))
        start = prev = n
    spans.append((start, prev))
    return ", ".join(f"{a}" if a == b else f"{a}-{b}" for a, b in spans)


ranges_label = _ranges


class Acquirer:
    """Fetches source text for releases. ``fetch`` is injectable so replays and tests never touch the network."""

    def __init__(self, fetch: Fetcher | None = None, use_mirror: bool = True) -> None:
        # Default walker re-checks each redirect hop; injected fetchers (tests/replays) keep their own behaviour.
        self._fetch: Fetcher = fetch or _fetch_allowlisted
        self._use_mirror = use_mirror
        self._index: ArchiveIndex | None = None
        self._index_fetch: FetchResult | None = None
        self._index_error: str | None = None
        self._index_loaded = False

    def _archive_index(self) -> ArchiveIndex | None:
        if not self._index_loaded:
            self._index_loaded = True
            result = self._fetch(ARCHIVE_INDEX_URL)
            self._index_fetch = result
            if result.error or (result.status or 0) >= 400:
                self._index_error = result.error or f"HTTP {result.status}"
            else:
                try:
                    self._index = ArchiveIndex.from_json_bytes(result.body)
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    self._index_error = f"unparseable archive catalog: {exc}"
        return self._index

    def acquire(self, release: Release) -> SourceDocument:
        access = SourceAccess()
        catalog_text = release.raw_text
        pages: list[PageText] = []
        is_pdf = release.content_type == ContentType.PDF
        code = release.document_id

        # 1. Original file
        if is_pdf and release.url:
            if not is_allowed_source_url(release.url):
                access.attempts.append(_attempt("origin_pdf", release.url, None, "skipped_not_allowlisted"))
            else:
                result = self._fetch(release.url)
                outcome, note = classify_pdf_fetch(result)
                access.attempts.append(_attempt("origin_pdf", release.url, result, outcome, note))
                if outcome == "pdf_ok":
                    total_in_file = 0
                    try:
                        pages, notes, total_in_file = extract_pdf_pages(result.body)
                    except Exception as exc:  # noqa: BLE001 - extraction failure must degrade, not abort the run
                        pages, notes, total_in_file = [], [f"pdf_extraction_error: {type(exc).__name__}: {exc}"], 0
                    access.notes.extend(notes)
                    if pages and any(p.has_text for p in pages):
                        access.method = "origin_pdf"
                        access.provenance = f"original file {release.url}"
                        if total_in_file > len(pages):
                            access.notes.append(
                                f"pages {len(pages) + 1}-{total_in_file} were not read (prefix cap {MAX_PDF_PAGES})"
                            )
                            # Stash the real total so coverage is labelled partial below.
                            access.total_pages = total_in_file
                    elif pages:
                        # Valid PDF, but no page has a text layer (scan): keep going so archive OCR can be tried.
                        access.attempts[-1]["outcome"] = "pdf_no_text_layer"
                        access.notes.append("original PDF has no extractable text layer")
                        pages = []
                    else:
                        access.attempts[-1]["outcome"] = "pdf_unreadable"

        # 2. Archive mirror (PDF page text) and full catalog description
        record: ArchiveRecord | None = None
        if self._use_mirror and code and (is_pdf or release.content_type != ContentType.PDF):
            index = self._archive_index()
            if index is None:
                access.attempts.append(
                    _attempt("archive_catalog", ARCHIVE_INDEX_URL, self._index_fetch, "unavailable", self._index_error or "")
                )
            else:
                record = index.lookup(code)
                outcome = "code_found" if record is not None else "code_not_found"
                access.attempts.append(
                    _attempt("archive_catalog", ARCHIVE_INDEX_URL, self._index_fetch, outcome, "" if record else (code or ""))
                )
        if not pages and is_pdf and record is not None and record.record_url:
            if not is_allowed_source_url(record.record_url):
                access.attempts.append(_attempt("archive_mirror", record.record_url, None, "skipped_not_allowlisted"))
            else:
                result = self._fetch(record.record_url)
                if result.error or (result.status or 0) >= 400:
                    note = result.error or "mirror returned an error status"
                    access.attempts.append(_attempt("archive_mirror", record.record_url, result, "mirror_unavailable", note))
                else:
                    mirror_pages, error = parse_record_pages(result.body.decode("utf-8", errors="replace"), code or "")
                    if error:
                        access.attempts.append(
                            _attempt("archive_mirror", record.record_url, result, "identity_mismatch", error)
                        )
                    elif mirror_pages and any(p.has_text for p in mirror_pages):
                        access.attempts.append(_attempt("archive_mirror", record.record_url, result, "mirror_pages_ok"))
                        pages = mirror_pages
                        access.method = "archive_mirror_ocr"
                        access.provenance = f"{ARCHIVE_NAME}: {record.record_url}"
                        access.notes.append("text is machine OCR from the archive; the scan is the record")
                    else:
                        access.attempts.append(
                            _attempt("archive_mirror", record.record_url, result, "mirror_no_text", "OCR pages empty")
                        )

        full_description = (
            record.description.strip()
            if record and isinstance(record.description, str) and record.description.strip()
            else None
        )
        if full_description:
            catalog_text = full_description
        elif not pages and release.metadata.get("detail_page"):
            detail_url = str(release.metadata["detail_page"])
            if not is_allowed_source_url(detail_url):
                access.attempts.append(_attempt("detail_page", detail_url, None, "skipped_not_allowlisted"))
            else:
                detail = self._fetch(detail_url)
                if not detail.error and (detail.status or 0) < 400:
                    description = parse_detail_description(detail.body.decode("utf-8", errors="replace"))
                    access.attempts.append(
                        _attempt("detail_page", detail_url, detail, "ok" if description else "no_description")
                    )
                    if description:
                        catalog_text = description
                        full_description = description  # so method is labelled catalog_full_description below
                else:
                    access.attempts.append(
                        _attempt("detail_page", detail_url, detail, "unavailable", detail.error or "")
                    )

        # 3. Decide coverage
        if pages:
            coverage, empty, notes = _coverage_for_pages(pages)
            page_nums = sorted({p.pdf_page for p in pages if isinstance(p.pdf_page, int) and p.pdf_page > 0})
            max_page = page_nums[-1] if page_nums else 0
            # Prefer a known PDF page count; otherwise use the highest OCR page number (not len(pages)),
            # so a sparse mirror like pages 1+3 is not treated as a 2-page full-text document.
            real_total = max(access.total_pages, max_page, len(pages))
            # Archive text_units is the catalog's declared length. A short OCR excerpt must not count as the whole file.
            if access.method == "archive_mirror_ocr" and record is not None and record.text_units:
                real_total = max(real_total, record.text_units)
            present = {p.pdf_page for p in pages}
            missing = [n for n in range(1, real_total + 1) if n not in present]
            if missing:
                if coverage == SourceCoverage.FULL_TEXT:
                    coverage = SourceCoverage.PARTIAL_TEXT
                notes.append(f"page(s) missing from obtained text: {_ranges(missing)}")
            access.coverage = coverage
            access.total_pages = real_total
            access.pages_with_text = len(pages) - len(empty)
            access.empty_pages = empty
            access.notes.extend(notes)
            access.status = "text_extracted" if coverage != SourceCoverage.UNAVAILABLE else "no_extractable_text"
            text = tag_pages(pages)
            access.text_sha256 = hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()
        else:
            text = catalog_text
            truncated = bool(catalog_text and catalog_text.rstrip().endswith("…") and len(catalog_text) <= CATALOG_TRUNCATION_CHARS + 1)
            access.catalog_truncated = truncated
            if catalog_text:
                access.coverage = SourceCoverage.CATALOG_ONLY
                access.method = "catalog_full_description" if full_description else "catalog_text"
                access.provenance = "catalog description (not the document text)"
                access.text_sha256 = hashlib.sha256(catalog_text.encode("utf-8", errors="ignore")).hexdigest()
                if release.content_type != ContentType.PDF:
                    access.notes.append(f"{release.content_type.value} file was not inspected; only its catalog description exists")
            else:
                access.coverage = SourceCoverage.UNAVAILABLE
                access.method = "none"
            if truncated:
                access.notes.append("catalog description is truncated by the archive table (140 characters)")
            blocked = [a["outcome"] for a in access.attempts if a["kind"] == "origin_pdf" and a["outcome"] != "pdf_ok"]
            access.status = blocked[0] if blocked else ("catalog_only" if catalog_text else "no_content")

        return SourceDocument(pages=pages, access=access, catalog_text=catalog_text)


def apply_acquisition(release: Release, document: SourceDocument) -> None:
    """Write the acquired text and access record onto the release (text hash stays consistent with the text)."""
    access = document.access
    if document.pages:
        release.set_text(tag_pages(document.pages))
    elif document.catalog_text:
        release.set_text(document.catalog_text)
    release.metadata = {**(release.metadata or {}), "source_access": access.to_dict()}
    if document.catalog_text:
        release.metadata["catalog_description"] = document.catalog_text


def derive_access(release: Release) -> SourceAccess:
    """Access record for items that were not run through :class:`Acquirer` (news items, ad-hoc analysis, tests)."""
    stored = SourceAccess.from_dict((release.metadata or {}).get("source_access"))
    if stored is not None:
        return stored
    text = release.raw_text or ""
    pages = split_tagged_pages(text)
    access = SourceAccess(status="not_attempted")
    if pages:
        coverage, empty, notes = _coverage_for_pages(pages)
        access.coverage, access.empty_pages, access.notes = coverage, empty, notes
        access.method, access.total_pages = "unknown_tagged_text", len(pages)
        access.pages_with_text = len(pages) - len(empty)
        access.status = "text_supplied"
    elif not text.strip():
        access.coverage, access.method, access.status = SourceCoverage.UNAVAILABLE, "none", "no_content"
    elif release.content_type == ContentType.RSS_ENTRY:
        source = (release.metadata or {}).get("text_source")
        google_page = is_google_host(release.url)
        if (not google_page) and (source == "article_extract" or (source is None and len(text) >= 600)):
            access.coverage, access.method, access.status = SourceCoverage.FULL_TEXT, "article_extract", "text_supplied"
            access.provenance = "news article text extracted from the publisher page"
        else:
            access.coverage, access.method, access.status = SourceCoverage.CATALOG_ONLY, "feed_snippet", "snippet_only"
            access.provenance = "RSS headline/snippet only; the article text was not retrieved"
    elif release.source_name == "ad_hoc":
        access.coverage, access.method, access.status = SourceCoverage.UNAVAILABLE, "none", "url_not_fetched"
    else:
        access.coverage, access.method, access.status = SourceCoverage.CATALOG_ONLY, "catalog_text", "catalog_only"
        access.provenance = "catalog description (not the document text)"
    access.text_sha256 = release.content_hash
    return access
