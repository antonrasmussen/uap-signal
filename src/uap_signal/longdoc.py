"""Long-document handling: page-aware selection, key passages, and claim-type cues.

A prefix cut (first N pages or characters) cannot see a strategic plan on page 484 of a 538-page file. Selection
here is stratified over the whole document, every supplied excerpt carries its PDF page tag (and printed page
when known), and omitted page ranges are reported so partial coverage is visible to the reader.

Passage extraction is deterministic and runs over every page, independent of what the model sees, so consequential
passages stay traceable to a page even when the model summary is generic.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from uap_signal.documents import PageText, ranges_label

# Weighted terms that make a passage relevant to UAP / anomalous-phenomena research programs. This list measures
# topical relevance of a passage only; it says nothing about whether a claim is true.
SIGNAL_TERMS: dict[str, int] = {
    "remote viewing": 3,
    "remote viewer": 3,
    "psychic": 3,
    "sensitives": 2,
    "consciousness": 3,
    "inter-dimensional": 3,
    "interdimensional": 3,
    "paranormal": 2,
    "poltergeist": 2,
    "non-human": 3,
    "nonhuman": 3,
    "extraterrestrial": 2,
    "anomalous": 1,
    "unidentified": 1,
    "uap": 1,
    "ufo": 1,
    "craft": 1,
    "debris": 2,
    "retrieval": 2,
    "radiation": 2,
    "nuclear": 2,
    "special access program": 2,
    "strategic plan": 3,
    "unusual occurrence": 2,
    "anomalous event": 2,
    "living laboratory": 3,
}

_HEADING_RE = re.compile(
    r"^\s*(SECTION|PART|CHAPTER|APPENDIX|ANNEX|EXECUTIVE SUMMARY|SUMMARY|CONCLUSIONS?|RECOMMENDATIONS?|"
    r"STRATEGIC PLAN|ABSTRACT)\b",
    re.IGNORECASE | re.MULTILINE,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"“•-])")

_CUES = (
    (
        "proposal_or_plan",
        re.compile(
            r"\b(recommend\w*|propos\w*|plan(?:s|ned)?\b|will be|should|would|pending|decided to|intend\w*|"
            r"anticipat\w*|it is important to|is considered to be|possible)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "recorded_account",
        re.compile(
            r"\b(reported|witness\w*|observer\w*|experienced|observed|stated|according to|recorded|noticed|"
            r"anecdotal)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "literature_review",
        re.compile(r"\b(literature|review of|survey of|state of the art|status and prospects)\b", re.IGNORECASE),
    ),
)


def claim_cue(text: str) -> str:
    """Heuristic language cue for how a statement is framed. This labels wording; it is not a finding of fact."""
    for label, pattern in _CUES:
        if pattern.search(text):
            return label
    return "unclassified_statement"


def term_hits(text: str) -> dict[str, int]:
    lowered = text.lower()
    return {term: weight for term, weight in SIGNAL_TERMS.items() if term in lowered}


def page_score(page: PageText) -> int:
    score = sum(term_hits(page.text).values())
    if _HEADING_RE.search(page.text[:400]):
        score += 2
    return score


def extract_passages(
    pages: list[PageText], *, limit: int = 12, per_page: int = 3, min_score: int = 3, max_chars: int = 420
) -> list[dict]:
    """Highest-relevance sentences across ALL pages, with page references and a claim-framing cue."""
    candidates: list[tuple[int, int, dict]] = []
    seen: set[str] = set()
    for page in pages:
        if not page.has_text:
            continue
        flat = re.sub(r"\s+", " ", page.text)
        taken = 0
        sentences = [s.strip() for s in _SENTENCE_SPLIT.split(flat) if s.strip()]
        scored = sorted(
            ((sum(term_hits(s).values()), s) for s in sentences), key=lambda pair: (-pair[0], pair[1])
        )
        for score, sentence in scored:
            if score < min_score or taken >= per_page:
                break
            key = sentence[:80].lower()
            if key in seen:
                continue
            seen.add(key)
            taken += 1
            excerpt = sentence if len(sentence) <= max_chars else sentence[: max_chars - 1].rstrip() + "…"
            candidates.append(
                (
                    score,
                    page.pdf_page,
                    {
                        "pdf_page": page.pdf_page,
                        "printed_page": page.printed_page,
                        "excerpt": excerpt,
                        "terms": sorted(term_hits(sentence)),
                        "language_cue": claim_cue(sentence),
                    },
                )
            )
    top = sorted(candidates, key=lambda c: (-c[0], c[1]))[:limit]
    return [entry for _, _, entry in sorted(top, key=lambda c: c[1])]


@dataclass
class PreparedInput:
    content: str
    examined_pages: list[int] = field(default_factory=list)
    omitted_pages: list[int] = field(default_factory=list)
    truncated_pages: list[int] = field(default_factory=list)
    complete: bool = True

    @property
    def omitted_ranges(self) -> str:
        return ranges_label(self.omitted_pages)


def select_pages(
    pages: list[PageText], *, budget_chars: int = 60_000, per_page_cap: int = 4_000, head: int = 3, tail: int = 3
) -> PreparedInput:
    """Pick pages for one model call. Whole document when it fits; otherwise stratified, never prefix-only."""
    text_pages = [p for p in pages if p.has_text]
    total = sum(len(p.text) for p in text_pages)

    def render(selection: list[PageText], truncated: set[int]) -> str:
        parts = []
        for page in selection:
            printed = f" | printed p.{page.printed_page}" if page.printed_page else ""
            body = page.text if page.pdf_page not in truncated else page.text[:per_page_cap] + "\n[... page text truncated ...]"
            parts.append(f"[[PDF p.{page.pdf_page}{printed}]]\n{body}")
        return "\n".join(parts)

    if total <= budget_chars:
        return PreparedInput(
            content=render(text_pages, set()),
            examined_pages=[p.pdf_page for p in text_pages],
            omitted_pages=[],
            complete=True,
        )

    chosen: dict[int, PageText] = {}
    used = 0

    def add(page: PageText) -> bool:
        nonlocal used
        cost = min(len(page.text), per_page_cap)
        if page.pdf_page in chosen or used + cost > budget_chars:
            return False
        chosen[page.pdf_page] = page
        used += cost
        return True

    for page in text_pages[:head] + text_pages[-tail:]:
        add(page)
    for page in sorted(text_pages, key=lambda p: (-page_score(p), p.pdf_page)):
        if page_score(page) <= 0:
            break
        add(page)

    selection = [chosen[n] for n in sorted(chosen)]
    truncated = {p.pdf_page for p in selection if len(p.text) > per_page_cap}
    examined = [p.pdf_page for p in selection]
    omitted = [p.pdf_page for p in text_pages if p.pdf_page not in chosen]  # pages without text are listed by access
    return PreparedInput(
        content=render(selection, truncated),
        examined_pages=examined,
        omitted_pages=omitted,
        truncated_pages=sorted(truncated),
        complete=False,
    )
