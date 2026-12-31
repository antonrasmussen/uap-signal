"""Deterministic checks for report overviews. Findings and the executive summary may not outrun the cited records."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from uap_signal.models import DOCUMENT_ID_RE, AnalysisResult, Release, SourceCoverage
from uap_signal.quality import QualityIssue, coverage_counts

RANGE_RE = re.compile(
    r"(?:[A-Z]{2,5}-UAP-(?:[A-Z]{1,2})?\d{1,4}|D\d{1,4})\s*(?:to|through|–|-)\s*"
    r"(?:[A-Z]{2,5}-UAP-(?:[A-Z]{1,2})?\d{1,4}|D\d{1,4})",
    re.IGNORECASE,
)
QUANTIFIER_RE = re.compile(r"\b(often|most|numerous|majority|significant portion)\b", re.IGNORECASE)
COUNT_RE = re.compile(
    r"\b\d+\s+of\s+\d+\b|\b\d+\s+(?:documents?|records?|reports?|items|accounts|sightings|cases)\b",
    re.IGNORECASE,
)
N_OF_M_RE = re.compile(r"\b(\d+)\s+of\s+(\d+)\b")
SUBSET_RE = re.compile(r"\bsubset of\s+(\d+)\b", re.IGNORECASE)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_ABBREVIATIONS = ("U.S.", "D.C.", "U.K.", "e.g.", "i.e.", "U.S.A.")
MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}
TERM_PATTERNS = {
    "radar": re.compile(r"\bradar\b", re.IGNORECASE),
    "corroborated": re.compile(r"\bcorroborat", re.IGNORECASE),
    "confirmed": re.compile(r"\bconfirm", re.IGNORECASE),
    "multiple_witnesses": re.compile(
        r"\b(multiple|several|numerous)\s+(eyewitness|witness|observer)s?\b|\beyewitness accounts\b",
        re.IGNORECASE,
    ),
    "video": re.compile(r"\b(video|film footage|photographic evidence)\b", re.IGNORECASE),
    "physical_evidence": re.compile(r"\bphysical evidence\b", re.IGNORECASE),
}
NEGATIVE_SUPPORT = {
    "radar": re.compile(
        r"no radar|any radar|radar.{0,50}(missing|negative|not |absent|none|unavailable)|"
        r"without radar|radar or instrumental|radar data missing",
        re.IGNORECASE,
    ),
    "corroborated": re.compile(
        r"no .{0,40}corroborat|not corroborated|without corroborat|absence of corroborat|lack(?:s|ing)? corroborat",
        re.IGNORECASE,
    ),
    "confirmed": re.compile(
        r"not confirmed|unconfirmed|no confirmation|no .{0,24}confirmation",
        re.IGNORECASE,
    ),
    "multiple_witnesses": re.compile(r"no (other |corroborating )?witness|single witness", re.IGNORECASE),
    "video": re.compile(r"no (video|film|photograph)", re.IGNORECASE),
    "physical_evidence": re.compile(r"no physical evidence", re.IGNORECASE),
}
POSITIVE_SUPPORT = {
    "radar": re.compile(r"\bradar\b", re.IGNORECASE),
    "corroborated": re.compile(r"\bcorroborat", re.IGNORECASE),
    "confirmed": re.compile(r"\bconfirm", re.IGNORECASE),
    "multiple_witnesses": re.compile(
        r"\b(multiple|several|two|three|four|five|\d+)\s+(eyewitness|witness|observer|personnel|people|civilians)",
        re.IGNORECASE,
    ),
    "video": re.compile(r"\b(video|film|photograph)", re.IGNORECASE),
    "physical_evidence": re.compile(r"\bphysical evidence\b", re.IGNORECASE),
}
READ_COVERAGES = {SourceCoverage.FULL_TEXT.value, SourceCoverage.PARTIAL_TEXT.value, "full_text", "partial_text"}


@dataclass
class DocRecord:
    document_id: str
    coverage: str
    catalog_date: str = ""
    catalog_year: int | None = None
    location: str = ""
    publisher: str = ""
    source_url: str = ""
    summary: str = ""
    claims: list[dict[str, Any]] = field(default_factory=list)
    limitations: str = ""
    pages_examined: list[int] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    @property
    def was_read(self) -> bool:
        return self.coverage in READ_COVERAGES

    def evidence_text(self) -> str:
        claims = " ".join(str(c.get("statement") or "") for c in self.claims)
        return " ".join(part for part in (self.summary, claims) if part)

    def full_text(self) -> str:
        return " ".join(part for part in (self.evidence_text(), self.limitations, self.catalog_date, self.location) if part)


def records_from_items(items: Iterable[tuple[Release, AnalysisResult]]) -> list[DocRecord]:
    records: list[DocRecord] = []
    for release, analysis in items:
        meta = release.metadata or {}
        limits = analysis.limitations
        records.append(
            DocRecord(
                document_id=(release.document_id or analysis.document_id or release.title or "").upper(),
                coverage=analysis.coverage.value,
                catalog_date=str(meta.get("incident_date") or release.published_date or ""),
                catalog_year=_year_from_text(str(meta.get("incident_date") or release.published_date or "")),
                location=str(meta.get("location") or ""),
                publisher=str(meta.get("agency") or meta.get("publisher") or ""),
                source_url=release.url or "",
                summary=analysis.summary or "",
                claims=list(analysis.claims or []),
                limitations="; ".join(limits) if isinstance(limits, list) else str(limits or ""),
                pages_examined=list(analysis.examined_pages or []),
                flags=list(analysis.flags or []),
            )
        )
    return records


def records_from_report_documents(documents: list[dict[str, Any]]) -> list[DocRecord]:
    records: list[DocRecord] = []
    for doc in documents:
        pages = doc.get("pages_examined_list") or []
        if not pages and isinstance(doc.get("pages_examined"), int):
            pages = []
        records.append(
            DocRecord(
                document_id=str(doc.get("listing_label") or doc.get("document_id") or "").upper(),
                coverage=str(doc.get("coverage") or ""),
                catalog_date=str(doc.get("catalog_date") or ""),
                catalog_year=doc.get("catalog_year"),
                location=str(doc.get("location") or ""),
                publisher=str(doc.get("publisher") or ""),
                source_url=str(doc.get("source_url") or ""),
                summary=str(doc.get("summary") or ""),
                claims=list(doc.get("claims") or []),
                limitations=str(doc.get("limitations") or ""),
                pages_examined=list(pages),
                flags=[part.strip() for part in str(doc.get("flags") or "").split(";") if part.strip()],
            )
        )
    return records


def cited_ids(text: str) -> list[str]:
    seen: list[str] = []
    for match in DOCUMENT_ID_RE.finditer((text or "").upper()):
        doc_id = match.group(1)
        if doc_id not in seen:
            seen.append(doc_id)
    return seen


def finding_statement(finding: str) -> str:
    text = DOCUMENT_ID_RE.sub(" ", finding or "")
    text = re.sub(r"[(),;:]", " ", text)
    return re.sub(r"\s+", " ", text).strip(" .")


def is_real_sentence(finding: str) -> bool:
    statement = finding_statement(finding)
    words = re.findall(r"[A-Za-z']+", statement)
    return len(words) >= 2


def _year_from_text(text: str) -> int | None:
    four = re.search(r"\b((?:19|20)\d{2})\b", text or "")
    if four:
        return int(four.group(1))
    short = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2})\b", text or "")
    if short:
        yy = int(short.group(3))
        return 1900 + yy if yy >= 30 else 2000 + yy
    return None


def _month_from_catalog_date(text: str) -> int | None:
    months = _months_in_text(text)
    if months:
        return min(months)
    short = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", text or "")
    if short:
        month = int(short.group(1))
        if 1 <= month <= 12:
            return month
    return None


def _months_in_text(text: str) -> set[int]:
    found: set[int] = set()
    source = text or ""
    for name, number in MONTHS.items():
        if name == "may":
            # "may" is also a modal verb. Treat it as the month only in a date context.
            if re.search(r"\bMay\b", source) or re.search(
                r"\b(?:\d{1,2}\s+may|may\s+\d{1,2}|may\s*,?\s*(?:19|20)\d{2})\b",
                source,
                re.IGNORECASE,
            ):
                found.add(number)
            continue
        if re.search(rf"\b{name}\b", source, re.IGNORECASE):
            found.add(number)
    return found


def split_sentences(text: str) -> list[str]:
    protected = text or ""
    for abbr in _ABBREVIATIONS:
        protected = protected.replace(abbr, abbr.replace(".", "\u2024"))
    parts = [p.replace("\u2024", ".").strip() for p in SENTENCE_SPLIT.split(protected) if p.strip()]
    return parts or ([text.strip()] if text and text.strip() else [])


def _sentences(text: str) -> list[str]:
    return split_sentences(text)


def _years_in_text(text: str) -> set[int]:
    return {int(year) for year in re.findall(r"\b((?:19|20)\d{2})\b", text or "")}


def _term_negated(sentence: str, term: str) -> bool:
    return bool(NEGATIVE_SUPPORT[term].search(sentence or ""))


def _term_negatively_supported(record: DocRecord, term: str) -> bool:
    blob = record.full_text()
    return bool(NEGATIVE_SUPPORT[term].search(blob))


def _term_supported(record: DocRecord, term: str) -> bool:
    evidence_sentences = _sentences(record.evidence_text())
    positive = POSITIVE_SUPPORT[term]
    negative = NEGATIVE_SUPPORT[term]
    supported = False
    for sentence in evidence_sentences:
        if negative.search(sentence):
            continue
        if positive.search(sentence):
            supported = True
            break
    if not supported:
        return False
    if negative.search(record.limitations or ""):
        return False
    if term == "radar" and re.search(r"radar.{0,40}negative|negative.{0,40}radar", record.full_text(), re.IGNORECASE):
        return False
    return True


def _allowed_counts(counts: dict[str, int], total: int) -> set[int]:
    read = counts.get("full_text", 0) + counts.get("partial_text", 0)
    unread = counts.get("catalog_only", 0) + counts.get("unavailable", 0)
    return {total, read, unread, counts.get("full_text", 0), counts.get("partial_text", 0), counts.get("catalog_only", 0), 0}


def check_overview_text(
    text: str,
    records: list[DocRecord],
    *,
    counts: dict[str, int] | None = None,
    total: int | None = None,
    require_ids: bool = False,
    label: str = "overview",
) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    by_id = {r.document_id: r for r in records if r.document_id}
    counts = counts or {}
    total = total if total is not None else len(records)
    allowed = _allowed_counts(counts, total) if counts else set()

    if RANGE_RE.search(text or ""):
        issues.append(
            QualityIssue("error", "overview_range_citation", cited_ids(text), f"{label}: cite each document ID; ranges are not accepted.")
        )

    ids = cited_ids(text)
    if require_ids and not ids:
        issues.append(QualityIssue("error", "overview_missing_ids", [], f"{label}: finding cites no document ID."))
    if require_ids and not is_real_sentence(text):
        issues.append(QualityIssue("error", "overview_not_a_sentence", ids, f"{label}: finding is not a sentence."))

    unknown = [doc_id for doc_id in ids if doc_id not in by_id]
    if unknown:
        issues.append(
            QualityIssue(
                "error" if require_ids else "warning",
                "overview_unknown_id",
                unknown,
                f"{label}: cites document ID(s) not in this release: {', '.join(unknown)}.",
            )
        )
    unread = [doc_id for doc_id in ids if doc_id in by_id and not by_id[doc_id].was_read]
    if unread:
        issues.append(
            QualityIssue(
                "error",
                "overview_unread_id",
                unread,
                f"{label}: cites document ID(s) whose text was not examined: {', '.join(unread)}.",
            )
        )

    for sentence in _sentences(text):
        if QUANTIFIER_RE.search(sentence) and not COUNT_RE.search(sentence):
            issues.append(
                QualityIssue(
                    "error",
                    "overview_quantifier_without_count",
                    cited_ids(sentence),
                    f"{label}: '{QUANTIFIER_RE.search(sentence).group(1)}' needs a computed count.",
                )
            )
        for n, m in N_OF_M_RE.findall(sentence):
            pair = (int(n), int(m))
            read = counts.get("full_text", 0) + counts.get("partial_text", 0)
            unread = counts.get("catalog_only", 0) + counts.get("unavailable", 0)
            allowed_pairs = {(read, total), (unread, total), (counts.get("full_text", 0), total), (counts.get("catalog_only", 0), total)}
            if counts and pair not in allowed_pairs:
                issues.append(
                    QualityIssue(
                        "error",
                        "overview_invented_count",
                        [],
                        f"{label}: '{n} of {m}' is not a computed coverage count.",
                    )
                )
        subset = SUBSET_RE.search(sentence)
        if subset and counts:
            n = int(subset.group(1))
            read = counts.get("full_text", 0) + counts.get("partial_text", 0)
            if n not in {read, total}:
                issues.append(
                    QualityIssue(
                        "error",
                        "overview_invented_count",
                        [],
                        f"{label}: subset of {n} does not match the documents that were read.",
                    )
                )
        if allowed:
            for raw in re.findall(
                r"\b(\d+)\s+(?:catalog\s+)?(?:documents?|records?|reports?|items)\b",
                sentence,
                flags=re.IGNORECASE,
            ):
                n = int(raw)
                if 1900 <= n <= 2100:
                    continue
                if n not in allowed:
                    issues.append(
                        QualityIssue(
                            "error",
                            "overview_invented_count",
                            [],
                            f"{label}: {n} is not a computed coverage count.",
                        )
                    )

        sentence_ids = [doc_id for doc_id in cited_ids(sentence) if doc_id in by_id and by_id[doc_id].was_read]
        target_ids = sentence_ids or [doc_id for doc_id in ids if doc_id in by_id and by_id[doc_id].was_read]
        read_ids = [record.document_id for record in records if record.was_read and record.document_id]
        months = _months_in_text(sentence)
        years = _years_in_text(sentence)
        places = _mentioned_places(sentence, records)
        for term, pattern in TERM_PATTERNS.items():
            if not pattern.search(sentence):
                continue
            negated = _term_negated(sentence, term)
            check_ids = target_ids or read_ids
            if not check_ids:
                issues.append(
                    QualityIssue(
                        "error",
                        "overview_unsupported_term",
                        [],
                        f"{label}: '{term.replace('_', ' ')}' has no examined record that can support it.",
                    )
                )
                continue
            if negated:
                if not any(_term_negatively_supported(by_id[doc_id], term) for doc_id in check_ids if doc_id in by_id):
                    issues.append(
                        QualityIssue(
                            "error",
                            "overview_unsupported_term",
                            check_ids[:1],
                            f"{label}: the negative '{term.replace('_', ' ')}' claim is not supported by the cited records.",
                        )
                    )
                continue
            if not target_ids:
                terms = [name for name, term_pattern in TERM_PATTERNS.items() if term_pattern.search(sentence) and not _term_negated(sentence, name)]
                if not any(
                    all(_term_supported(by_id[doc_id], name) for name in terms)
                    for doc_id in check_ids
                    if doc_id in by_id
                ):
                    issues.append(
                        QualityIssue(
                            "error",
                            "overview_unsupported_term",
                            [],
                            f"{label}: '{term.replace('_', ' ')}' is not supported by an examined record.",
                        )
                    )
                continue
            for doc_id in target_ids:
                if not _term_supported(by_id[doc_id], term):
                    issues.append(
                        QualityIssue(
                            "error",
                            "overview_unsupported_term",
                            [doc_id],
                            f"{label}: '{term.replace('_', ' ')}' is not supported by {doc_id}.",
                        )
                    )
        if require_ids and months and target_ids:
            supported_months: set[int] = set()
            mismatched: list[str] = []
            for doc_id in target_ids:
                record = by_id[doc_id]
                record_months = _months_in_text(record.full_text())
                doc_month = _month_from_catalog_date(record.catalog_date) or _month_from_catalog_date(record.summary)
                if doc_month:
                    record_months.add(doc_month)
                supported_months |= record_months
                # A cited record with a known month must share at least one month named in the finding.
                if record_months and months.isdisjoint(record_months):
                    mismatched.append(doc_id)
            extra_months = months - supported_months
            if extra_months or mismatched:
                doc_id = (mismatched or target_ids)[0]
                record = by_id[doc_id]
                issues.append(
                    QualityIssue(
                        "error",
                        "overview_date_mismatch",
                        [doc_id],
                        f"{label}: date in the overview does not match {doc_id} ({record.catalog_date or 'no catalog date'}).",
                    )
                )
        if require_ids and years and target_ids:
            for doc_id in target_ids:
                record = by_id[doc_id]
                doc_years = _years_in_text(record.full_text())
                if record.catalog_year:
                    doc_years.add(record.catalog_year)
                if doc_years and years.isdisjoint(doc_years):
                    issues.append(
                        QualityIssue(
                            "error",
                            "overview_date_mismatch",
                            [doc_id],
                            f"{label}: year in the overview does not match {doc_id} ({record.catalog_date or 'no catalog date'}).",
                        )
                    )
        if require_ids and places and target_ids:
            for doc_id in target_ids:
                record = by_id[doc_id]
                loc = (record.location or "").strip()
                if not loc or loc.upper() in {"N/A", "NOT STATED", "VARIOUS"}:
                    continue
                if not any(place.lower() in loc.lower() or loc.lower() in place.lower() or place.lower() in record.summary.lower() for place in places):
                    issues.append(
                        QualityIssue(
                            "error",
                            "overview_place_mismatch",
                            [doc_id],
                            f"{label}: place in the overview does not match {doc_id} ({loc}).",
                        )
                    )
    return issues


def _mentioned_places(text: str, records: list[DocRecord]) -> list[str]:
    found: list[str] = []
    lowered = (text or "").lower()
    places = sorted({(r.location or "").strip() for r in records if (r.location or "").strip()}, key=len, reverse=True)
    for place in places:
        if place.upper() in {"N/A", "NOT STATED", "VARIOUS"} or len(place) < 4:
            continue
        if place.lower() in lowered and place not in found:
            found.append(place)
    return found


def check_overview(
    *,
    executive_summary: str,
    key_findings: list[str],
    records: list[DocRecord],
    counts: dict[str, int] | None = None,
    total: int | None = None,
    overview_checked: bool = True,
) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    if not overview_checked:
        issues.append(
            QualityIssue(
                "error",
                "overview_unchecked",
                [],
                "The overview was not checked against the cited records.",
            )
        )
        return issues
    counts = counts or coverage_counts_from_records(records)
    total = total if total is not None else len(records)
    issues.extend(
        check_overview_text(
            executive_summary,
            records,
            counts=counts,
            total=total,
            require_ids=False,
            label="executive summary",
        )
    )
    for index, finding in enumerate(key_findings, start=1):
        issues.extend(
            check_overview_text(
                finding,
                records,
                counts=counts,
                total=total,
                require_ids=True,
                label=f"finding {index}",
            )
        )
    return issues


def coverage_counts_from_records(records: list[DocRecord]) -> dict[str, int]:
    counts = {"full_text": 0, "partial_text": 0, "catalog_only": 0, "unavailable": 0}
    for record in records:
        if record.coverage in counts:
            counts[record.coverage] += 1
    return counts


def coverage_sentence(counts: dict[str, int], total: int) -> str:
    read = counts.get("full_text", 0) + counts.get("partial_text", 0)
    unread = counts.get("catalog_only", 0) + counts.get("unavailable", 0)
    return (
        f"This overview uses the computed coverage for this release: {total} catalog records, "
        f"{counts.get('full_text', 0)} read in full, {counts.get('partial_text', 0)} read in part, "
        f"{unread} not read. Findings below rest only on the {read} documents whose text was examined."
    )


def items_coverage_counts(items: list[tuple[Release, AnalysisResult]]) -> dict[str, int]:
    return coverage_counts(items)
