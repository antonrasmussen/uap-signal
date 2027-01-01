"""Load, validate, and pre-render reviewed case files. Standard library only."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

from dashboard.display import canonical_url, document_slug
from dashboard.nav import site_nav

STATUSES = {
    "explained_by_investigators": "Explained by investigators",
    "explanation_proposed": "Explanation proposed",
    "still_open": "Still open",
    "not_enough_information": "Not enough information",
}
EXPLAINED_STATUSES = {"explained_by_investigators", "explanation_proposed"}
STORY_FIELDS = (
    "hook",
    "what_was_reported",
    "what_investigators_concluded",
    "what_is_still_open",
    "where_accounts_disagree",
)
REQUIRED = (
    "slug",
    "title",
    "hook",
    "date_of_event",
    "place",
    "release_ids",
    "status",
    "status_citation",
    "what_was_reported",
    "what_investigators_concluded",
    "what_is_still_open",
    "where_accounts_disagree",
    "evidence",
    "privacy_notes",
)
ACRONYM_EXPANSIONS = {
    "CIA": "Central Intelligence Agency",
    "NASA": "National Aeronautics and Space Administration",
    "NORAD": "North American Aerospace Defense Command",
    "UFO": "unidentified flying object",
    "MST": "Mountain Standard Time",
    "AFB": "Air Force Base",
    "ARTC": "Air Route Traffic Control",
}
DOCUMENT_ID_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2,5}-UAP-(?:[A-Z]{1,2})?\d{1,4})(?![A-Z0-9])")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
COVERAGE_RANK = {
    "full_text": 4,
    "partial_text": 3,
    "catalog_only": 2,
    "unavailable": 1,
}
STREET_RE = re.compile(
    r"\b\d{1,6}\s+[A-Za-z][A-Za-z0-9.'-]*(?:\s+[A-Za-z][A-Za-z0-9.'-]*){0,4}\s+"
    r"(?:[Ss]treet|[Ss]t\.|[Aa]venue|[Aa]ve\.|[Rr]oad|[Rr]d\.|[Dd]rive|[Dd]r\.|[Ll]ane|[Ll]n\.|[Bb]oulevard|[Bb]lvd\.|[Pp]enn\.?)"
    r"(?![A-Za-z0-9])"
)
DISTANCE_OR_DURATION_RE = re.compile(
    r"\b(?:miles?|minutes?|kilometers?|kilometres?|km)\b",
    re.I,
)


class CaseError(ValueError):
    """A reviewed case failed validation."""


def story_text(case: dict[str, Any]) -> str:
    return " ".join(str(case.get(field) or "") for field in STORY_FIELDS)


def published_text(case: dict[str, Any]) -> str:
    parts = [
        story_text(case),
        str(case.get("title") or ""),
        str(case.get("place") or ""),
        str(case.get("privacy_notes") or ""),
    ]
    parts.extend(str(row.get("statement") or "") for row in case.get("evidence") or [])
    return " ".join(parts)


def contains_street_address(text: str) -> bool:
    for match in STREET_RE.finditer(text):
        if DISTANCE_OR_DURATION_RE.search(match.group(0)):
            continue
        return True
    return False


def safe_source_url(url: str) -> str:
    text = str(url or "").strip()
    lowered = text.lower()
    if lowered.startswith("https://") or lowered.startswith("http://"):
        return text
    return ""


def story_word_count(case: dict[str, Any]) -> int:
    return len(story_text(case).split())


def is_reviewed(case: dict[str, Any]) -> bool:
    return bool(str(case.get("reviewed_by") or "").strip() and str(case.get("reviewed_on") or "").strip())


def load_case_files(cases_dir: Path) -> list[tuple[Path, dict[str, Any]]]:
    if not cases_dir.is_dir():
        return []
    loaded = []
    for path in sorted(cases_dir.glob("*.json")):
        loaded.append((path, json.loads(path.read_text(encoding="utf-8"))))
    return loaded


def _release_key(value: Any) -> str:
    text = str(value or "").strip()
    return text.zfill(2) if text.isdigit() else text


def _pick_document(group: list[dict[str, Any]], release_ids: list[Any] | None) -> dict[str, Any]:
    preferred = {_release_key(item) for item in release_ids or []}

    def rank(doc: dict[str, Any]) -> tuple[int, int, int]:
        release = _release_key(doc.get("release_id"))
        return (
            COVERAGE_RANK.get(str(doc.get("coverage") or ""), 0),
            1 if release in preferred else 0,
            int(release) if release.isdigit() else 0,
        )

    return max(group, key=rank)


def _documents_by_id(
    documents: list[dict[str, Any]],
    release_ids: list[Any] | None = None,
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for doc in documents:
        groups.setdefault(doc["listing_label"], []).append(doc)
    return {label: _pick_document(group, release_ids) for label, group in groups.items()}


def _check_pages(document: dict[str, Any], pages: list[Any], where: str) -> None:
    examined = set(document.get("pages_examined_pages") or [])
    if not pages:
        raise CaseError(f"{where}: missing PDF pages")
    for page in pages:
        if isinstance(page, bool) or not isinstance(page, int):
            raise CaseError(f"{where}: page {page!r} is not an integer")
        if page not in examined:
            raise CaseError(
                f"{where}: PDF p.{page} was not examined in {document['listing_label']}"
            )


def _check_acronyms(case: dict[str, Any]) -> None:
    text = " ".join(
        [
            story_text(case),
            str(case.get("title") or ""),
            str(case.get("place") or ""),
            " ".join(row.get("statement") or "" for row in case.get("evidence") or []),
        ]
    )
    stripped = DOCUMENT_ID_RE.sub(" ", text)
    for acronym, expansion in ACRONYM_EXPANSIONS.items():
        if re.search(rf"\b{acronym}\b", stripped) and expansion.lower() not in stripped.lower():
            raise CaseError(f"{case.get('slug')}: acronym {acronym} is used without its expansion")


def validate_case(case: dict[str, Any], documents: list[dict[str, Any]], path: Path | None = None) -> None:
    slug = str(case.get("slug") or "")
    label = path.name if path else slug or "case"
    for field in REQUIRED:
        if field not in case or case[field] in (None, "", []):
            raise CaseError(f"{label}: missing {field}")
    if not SLUG_RE.match(slug):
        raise CaseError(f"{label}: bad slug {slug!r}")
    if path and path.stem != slug:
        raise CaseError(f"{label}: filename does not match slug {slug}")
    if case["status"] not in STATUSES:
        raise CaseError(f"{label}: unknown status {case['status']!r}")
    words = story_word_count(case)
    if words < 150 or words > 300:
        raise CaseError(f"{label}: story is {words} words; expected 150 to 300")
    if contains_street_address(published_text(case)):
        raise CaseError(f"{label}: street address is not allowed on a case page")
    _check_acronyms(case)

    by_id = _documents_by_id(documents, list(case.get("release_ids") or []))
    citation = case["status_citation"]
    doc_id = citation.get("document_id")
    document = by_id.get(doc_id)
    if not document:
        raise CaseError(f"{label}: status citation document {doc_id} was not found")
    _check_pages(document, list(citation.get("pages") or []), f"{label} status")

    evidence = case.get("evidence") or []
    if not evidence:
        raise CaseError(f"{label}: evidence is empty")
    for index, row in enumerate(evidence, start=1):
        row_id = row.get("document_id")
        row_doc = by_id.get(row_id)
        if not row_doc:
            raise CaseError(f"{label} evidence {index}: document {row_id} was not found")
        if not str(row.get("statement") or "").strip():
            raise CaseError(f"{label} evidence {index}: missing statement")
        if not str(row.get("claim_type") or "").strip():
            raise CaseError(f"{label} evidence {index}: missing claim type")
        _check_pages(row_doc, list(row.get("pages") or []), f"{label} evidence {index}")


def reviewed_cases(cases_dir: Path, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    published = []
    for path, case in load_case_files(cases_dir):
        if not is_reviewed(case):
            continue
        validate_case(case, documents, path)
        published.append(case)
    published_slugs = {case["slug"] for case in published}
    for case in published:
        for related in case.get("related_cases") or []:
            if related not in published_slugs:
                raise CaseError(f"{case['slug']}: related case {related!r} is not published")
    explained = sum(1 for case in published if case["status"] in EXPLAINED_STATUSES)
    if published and explained * 3 < len(published):
        raise CaseError("fewer than one third of published cases are explained or likely explained")
    return published


def how_much_we_read(case: dict[str, Any], documents: list[dict[str, Any]]) -> list[str]:
    by_id = _documents_by_id(documents, list(case.get("release_ids") or []))
    ids = []
    for row in case.get("evidence") or []:
        if row["document_id"] not in ids:
            ids.append(row["document_id"])
    citation_id = case["status_citation"]["document_id"]
    if citation_id not in ids:
        ids.append(citation_id)
    lines = []
    for doc_id in ids:
        doc = by_id[doc_id]
        count = doc.get("pages_examined")
        coverage = doc.get("coverage")
        if coverage == "full_text" and count:
            lines.append(f"{doc_id}: read in full, {count} pages.")
        elif count:
            lines.append(f"{doc_id}: read {count} pages. Some pages were not examined.")
        else:
            lines.append(f"{doc_id}: document text was not examined.")
    return lines


def _page_links(document: dict[str, Any], pages: list[int], href_prefix: str) -> str:
    bits = []
    source = safe_source_url(document.get("source_url") or "")
    for page in pages:
        if not source:
            bits.append(f"PDF p.{page}")
            continue
        pdf = f"{source}#page={page}" if source.lower().endswith(".pdf") else source
        bits.append(
            f'<a href="{html.escape(pdf, quote=True)}">PDF p.{page}</a>'
        )
    slug = document.get("document_slug") or document_slug(document["listing_label"])
    doc_href = f"{href_prefix}document/{slug}.html"
    return (
        f'<a href="{html.escape(doc_href, quote=True)}">{html.escape(document["listing_label"])}</a>'
        + (" · " + " · ".join(bits) if bits else "")
    )


def render_case_html(
    case: dict[str, Any],
    documents: list[dict[str, Any]],
    *,
    href_prefix: str = "../",
    related_research_html: str = "",
) -> str:
    by_id = _documents_by_id(documents, list(case.get("release_ids") or []))
    status_doc = by_id[case["status_citation"]["document_id"]]
    status_pages = ", ".join(str(p) for p in case["status_citation"]["pages"])
    evidence_rows = []
    for row in case["evidence"]:
        document = by_id[row["document_id"]]
        evidence_rows.append(
            "<li>"
            f"<p>{html.escape(row['statement'])}</p>"
            f"<p class=\"cite\">{_page_links(document, list(row['pages']), href_prefix)}</p>"
            "</li>"
        )
    read_lines = "".join(f"<li>{html.escape(line)}</li>" for line in how_much_we_read(case, documents))
    related = case.get("related_cases") or []
    related_html = ""
    if related:
        links = ", ".join(
            f'<a href="{html.escape(slug, quote=True)}.html">{html.escape(slug)}</a>' for slug in related
        )
        related_html = f"<p>Related cases: {links}</p>"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(case["title"])} — UAP Signal</title>
  <meta name="description" content="{html.escape(case["hook"], quote=True)}" />
  <link rel="canonical" href="{html.escape(canonical_url('case/' + case['slug'] + '.html'), quote=True)}" />
  <meta property="og:title" content="{html.escape(case["title"], quote=True)} — UAP Signal" />
  <meta property="og:description" content="{html.escape(case["hook"], quote=True)}" />
  <meta property="og:url" content="{html.escape(canonical_url('case/' + case['slug'] + '.html'), quote=True)}" />
  <meta property="og:type" content="website" />
  <link rel="icon" href="{href_prefix}assets/favicon.svg" type="image/svg+xml" />
  <link rel="stylesheet" href="{href_prefix}assets/theme.css" />
</head>
<body class="page-case" data-page="case" data-prerendered="true">
  <a class="skip-link" href="#content">Skip to content</a>
  <header class="site-header compact">
    <nav class="site-nav" aria-label="Site">
      {site_nav(href_prefix)}
    </nav>
    <p class="back"><a href="{href_prefix}index.html">← UAP Signal</a></p>
    <p class="eyebrow">{html.escape(case["place"])} · {html.escape(str(case["date_of_event"]))}</p>
    <h1>{html.escape(case["title"])}</h1>
    <p class="lede">{html.escape(case["hook"])}</p>
    <p class="status"><strong>Status:</strong> {html.escape(STATUSES[case["status"]])}</p>
    <p class="cite">The file's conclusion: {_page_links(status_doc, list(case["status_citation"]["pages"]), href_prefix)} (PDF p.{html.escape(status_pages)})</p>
  </header>
  <main id="content" class="layout case-story">
    <section class="prose panel">
      <h2>What was reported</h2>
      <p>{html.escape(case["what_was_reported"])}</p>
      <h2>What investigators concluded</h2>
      <p>{html.escape(case["what_investigators_concluded"])}</p>
      <h2>What is still open</h2>
      <p>{html.escape(case["what_is_still_open"])}</p>
      <h2>Where accounts disagree</h2>
      <p>{html.escape(case["where_accounts_disagree"])}</p>
    </section>
    <section class="panel" id="evidence">
      <h2>Evidence</h2>
      <ol class="evidence-list">
        {''.join(evidence_rows)}
      </ol>
      <h3>How much we read</h3>
      <ul>{read_lines}</ul>
      <p class="caption">{html.escape(case["privacy_notes"])}</p>
      {related_html}
    </section>{f"{chr(10)}    {related_research_html}" if related_research_html else ""}
  </main>
  <footer class="site-footer"><p>These pages say what the released file contains. Unidentified is not a finding of extraterrestrial origin.</p></footer>
</body>
</html>
"""


def publish_cases(
    cases_dir: Path,
    dash: Path,
    documents: list[dict[str, Any]],
    related_research: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    published = reviewed_cases(cases_dir, documents)
    out_dir = dash / "case"
    if out_dir.exists():
        for old in out_dir.glob("*.html"):
            old.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    related_research = related_research or {}
    for case in published:
        (out_dir / f"{case['slug']}.html").write_text(
            render_case_html(
                case,
                documents,
                related_research_html=related_research.get(case["slug"], ""),
            ),
            encoding="utf-8",
        )
    payload = [
        {
            "slug": case["slug"],
            "title": case["title"],
            "hook": case["hook"],
            "status": case["status"],
            "status_label": STATUSES[case["status"]],
            "href": f"case/{case['slug']}.html",
        }
        for case in published
    ]
    (dash / "data").mkdir(parents=True, exist_ok=True)
    (dash / "data" / "cases.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return published
