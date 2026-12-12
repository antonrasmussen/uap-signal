"""Report quality checks that make failures visible instead of hiding them behind fluent prose."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from uap_signal.models import AnalysisResult, Release, SourceCoverage

# Fixed expansions. Generated prose must not invent these; the catalog "agency" column is the PUBLISHING bucket
# (war.gov files everything released by the Department of War under DoW), not the authoring agency.
AGENCY_GLOSSARY: dict[str, str] = {
    "DoW": "Department of War",
    "DoD": "Department of Defense",
    "DoS": "Department of State",
    "DOE": "Department of Energy",
    "EOP": "Executive Office of the President",
    "ODNI": "Office of the Director of National Intelligence",
    "FBI": "Federal Bureau of Investigation",
    "CIA": "Central Intelligence Agency",
    "NASA": "National Aeronautics and Space Administration",
    "DIA": "Defense Intelligence Agency",
    "AARO": "All-domain Anomaly Resolution Office",
    "AAWSAP": "Advanced Aerospace Weapon System Applications Program",
    "BAASS": "Bigelow Aerospace Advanced Space Studies",
}

GLOSSARY_PROMPT = "; ".join(f"{k} = {v}" for k, v in AGENCY_GLOSSARY.items())


def expand_agency(code: str | None) -> str:
    if not code:
        return "not stated"
    return AGENCY_GLOSSARY.get(code, code)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def find_bad_expansions(text: str) -> list[tuple[str, str]]:
    """(acronym, wrong_expansion) pairs where prose expands a glossary acronym differently than the glossary."""
    problems: list[tuple[str, str]] = []
    for acronym, expansion in AGENCY_GLOSSARY.items():
        after = re.compile(rf"{re.escape(acronym)}\s*\(([^)]{{4,90}})\)")
        for match in after.finditer(text):
            inner = match.group(1).strip()
            if _norm(inner) != _norm(expansion) and ("depart" in inner.lower() or "office" in inner.lower()):
                problems.append((acronym, inner))
        before = re.compile(rf"((?:[A-Z][\w&-]*\s+(?:of\s+(?:the\s+)?)?){{1,6}}[A-Z][\w&-]*)\s*\(\s*{re.escape(acronym)}\s*\)")
        for match in before.finditer(text):
            phrase = match.group(1).strip()
            if not _norm(phrase).endswith(_norm(expansion)) and phrase.lower().startswith(("the department", "department")):
                problems.append((acronym, phrase))
    return problems


def scrub_agency_expansions(text: str) -> tuple[str, list[str]]:
    """Replace wrong expansions of glossary acronyms with the glossary expansion. Returns (text, corrections)."""
    corrections: list[str] = []
    for acronym, wrong in find_bad_expansions(text):
        right = AGENCY_GLOSSARY[acronym]
        text = text.replace(f"{wrong} ({acronym})", f"{right} ({acronym})").replace(
            f"{acronym} ({wrong})", f"{acronym} ({right})"
        )
        corrections.append(f"'{wrong}' -> '{right}' for {acronym}")
    return text, corrections


@dataclass
class QualityIssue:
    severity: str  # error | warning | info
    code: str
    ids: list[str] = field(default_factory=list)
    message: str = ""


def _doc_label(release: Release) -> str:
    return release.document_id or release.url


def _summary_key(summary: str) -> str:
    stripped = re.sub(r"\b[A-Z]{2,5}-UAP-[A-Z]{1,2}\d{1,4}\b", "", summary, flags=re.IGNORECASE)
    return _norm(stripped)


def check_items(items: list[tuple[Release, AnalysisResult]], *, near_duplicate_ratio: float = 0.92) -> list[QualityIssue]:
    """Cross-document checks over one run's actual records."""
    issues: list[QualityIssue] = []

    # 1. A summary that names other documents but not its own is a substitution signature.
    for release, analysis in items:
        own = (release.document_id or "").upper()
        mentioned = {m.upper() for m in re.findall(r"\b[A-Z]{2,5}-UAP-[A-Z]{1,2}\d{1,4}\b", analysis.summary, flags=re.IGNORECASE)}
        if own and mentioned and own not in mentioned:
            issues.append(
                QualityIssue(
                    "warning",
                    "summary_names_other_document",
                    [own],
                    f"{own}: summary names {', '.join(sorted(mentioned))} but not this document.",
                )
            )

    # 2. Identical summaries across different documents.
    groups: dict[str, list[tuple[Release, AnalysisResult]]] = defaultdict(list)
    for release, analysis in items:
        groups[_summary_key(analysis.summary)].append((release, analysis))
    for key, members in groups.items():
        distinct_docs = {_doc_label(r) for r, _ in members}
        if not key or len(distinct_docs) < 2:
            continue
        source_hashes = {r.content_hash for r, _ in members}
        ids = sorted(distinct_docs)
        examined = [
            a for _, a in members if a.coverage in (SourceCoverage.FULL_TEXT, SourceCoverage.PARTIAL_TEXT)
        ]
        if len(source_hashes) > 1 and examined:
            # Shared model-written summaries across different source text are the cross-document reuse failure.
            issues.append(
                QualityIssue(
                    "error",
                    "identical_summary_different_sources",
                    ids,
                    f"{len(ids)} documents with different source text share one summary: {', '.join(ids[:6])}"
                    + ("…" if len(ids) > 6 else ""),
                )
            )
        elif len(source_hashes) > 1:
            # Catalog-only / unavailable items often share truncated boilerplate; disclose, do not hold the run.
            issues.append(
                QualityIssue(
                    "warning",
                    "identical_catalog_summary_across_documents",
                    ids,
                    f"{len(ids)} catalog-only or unavailable items share one summary from similar catalog text: "
                    f"{', '.join(ids[:6])}"
                    + ("…" if len(ids) > 6 else ""),
                )
            )
        else:
            issues.append(
                QualityIssue(
                    "warning",
                    "identical_source_text_across_documents",
                    ids,
                    f"{len(ids)} documents share identical source text and therefore an identical summary; "
                    f"they are not distinguishable from what was examined: {', '.join(ids[:6])}"
                    + ("…" if len(ids) > 6 else ""),
                )
            )

    # 3. Near-duplicate summaries for items that did have distinct text.
    textual = [
        (r, a) for r, a in items if a.coverage in (SourceCoverage.FULL_TEXT, SourceCoverage.PARTIAL_TEXT)
    ]
    reported: set[frozenset[str]] = set()
    for i in range(len(textual)):
        for j in range(i + 1, len(textual)):
            (r1, a1), (r2, a2) = textual[i], textual[j]
            if r1.content_hash == r2.content_hash or _doc_label(r1) == _doc_label(r2):
                continue
            k1, k2 = _summary_key(a1.summary), _summary_key(a2.summary)
            if not k1 or k1 == k2:
                continue
            if SequenceMatcher(None, k1, k2).quick_ratio() >= near_duplicate_ratio and (
                SequenceMatcher(None, k1, k2).ratio() >= near_duplicate_ratio
            ):
                pair = frozenset({_doc_label(r1), _doc_label(r2)})
                if pair not in reported:
                    reported.add(pair)
                    issues.append(
                        QualityIssue(
                            "warning",
                            "near_duplicate_summary",
                            sorted(pair),
                            f"{' and '.join(sorted(pair))}: summaries are near-identical despite different text.",
                        )
                    )

    # 4. Flags raised while analysing individual items.
    for release, analysis in items:
        for flag in analysis.flags:
            issues.append(QualityIssue("warning", "analysis_flag", [_doc_label(release)], f"{_doc_label(release)}: {flag}"))
    return issues


def coverage_counts(items: list[tuple[Release, AnalysisResult]]) -> dict[str, int]:
    counts = {c.value: 0 for c in SourceCoverage}
    for _, analysis in items:
        counts[analysis.coverage.value] += 1
    return counts


def count_independent_documents(items: list[tuple[Release, AnalysisResult]]) -> int:
    """Distinct document identities. Re-listings and duplicates of one document count once."""
    return len({r.identity for r, _ in items})
