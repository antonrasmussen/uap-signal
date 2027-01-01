"""Pre-render reader HTML. Standard library only."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from dashboard.display import (
    canonical_url,
    coverage_label,
    document_slug,
    pages_line,
    redact_display,
    split_paragraphs,
)
from dashboard.nav import site_nav


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def assign_document_pages(documents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Pick one page per listing label, preferring the fullest coverage."""
    rank = {"full_text": 4, "partial_text": 3, "catalog_only": 2, "unavailable": 1}
    chosen: dict[str, dict[str, Any]] = {}
    used_slugs: set[str] = set()
    for doc in documents:
        label = doc["listing_label"]
        current = chosen.get(label)
        if current and rank.get(current["coverage"], 0) >= rank.get(doc["coverage"], 0):
            continue
        chosen[label] = doc
    for doc in chosen.values():
        slug = document_slug(doc["listing_label"])
        candidate = slug
        n = 2
        while candidate in used_slugs:
            candidate = f"{slug}-{n}"
            n += 1
        used_slugs.add(candidate)
        doc["document_slug"] = candidate
        doc["document_href"] = f"document/{candidate}.html"
    for doc in documents:
        page = chosen[doc["listing_label"]]
        doc["document_slug"] = page["document_slug"]
        doc["document_href"] = page["document_href"]
    return chosen


def page_shell(
    *,
    title: str,
    description: str,
    canonical_path: str,
    body: str,
    prefix: str = "",
    page: str = "reader",
    extra_head: str = "",
) -> str:
    nav = site_nav(prefix)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}" />
  <link rel="canonical" href="{esc(canonical_url(canonical_path))}" />
  <meta property="og:title" content="{esc(title)}" />
  <meta property="og:description" content="{esc(description)}" />
  <meta property="og:url" content="{esc(canonical_url(canonical_path))}" />
  <meta property="og:type" content="website" />
  <link rel="icon" href="{prefix}assets/favicon.svg" type="image/svg+xml" />
  <link rel="stylesheet" href="{prefix}assets/theme.css" />
  {extra_head}
</head>
<body class="page-{esc(page)}" data-page="{esc(page)}" data-prerendered="true">
  <a class="skip-link" href="#content">Skip to content</a>
  <header class="site-header compact">
    <p class="eyebrow">UAP Signal</p>
    <nav class="site-nav" aria-label="Site">{nav}</nav>
  </header>
  <main id="content" class="layout">
    {body}
  </main>
  <footer class="site-footer"><p>These pages say what the released files contain. Unidentified is not a finding of extraterrestrial origin.</p></footer>
</body>
</html>
"""


def _paragraphs(text: str, document_id: str | None = None) -> str:
    return "".join(f"<p>{esc(redact_display(part, document_id))}</p>" for part in split_paragraphs(text))


def render_home(
    cases: list[dict[str, Any]],
    latest: dict[str, Any],
    latest_issue: str | None = None,
    reading_room_html: str = "",
) -> str:
    if latest_issue:
        latest_issue_html = f'<p><a href="issue/{esc(latest_issue)}.html">Read the {esc(latest_issue)} issue</a> · <a href="issues.html">Archive</a></p>'
    else:
        latest_issue_html = "<p>No reader issue has been published yet. The weekly issue will link here after it is approved.</p>"
    featured = next((case for case in cases if case["slug"] == "kearney-1957"), cases[0] if cases else None)
    start = "".join(
        f'<li><a href="{esc(case["href"])}">{esc(case["title"])}</a> — {esc(case["status_label"])}</li>'
        for case in cases
    )
    coverage = latest["coverage"]
    featured_html = ""
    if featured:
        featured_html = f"""
        <section class="panel">
          <p class="eyebrow">Featured</p>
          <h2><a href="{esc(featured["href"])}">{esc(featured["title"])}</a></h2>
          <p>{esc(featured["hook"])}</p>
        </section>
        """
    body = f"""
    <h1>UAP Signal</h1>
    <p class="lede">The Pentagon is releasing UAP files under a program called PURSUE. These pages say what each file actually contains.</p>
    {featured_html}
    <section class="panel">
      <h2>Start here</h2>
      <ul class="case-start">{start}</ul>
    </section>
    <section class="panel">
      <h2>Latest release</h2>
      <p>Release {esc(latest["release_id"])} listed {esc(coverage["total"])} records. {esc(coverage["full_text"])} were read in full, {esc(coverage["partial_text"])} in part, and {esc(coverage["catalog_only"])} were listed but not read.</p>
      <p><a href="release-{esc(latest["release_id"])}.html">Read the Release {esc(latest["release_id"])} summary</a></p>
    </section>
    <section class="panel">
      <h2>Latest issue</h2>
      {latest_issue_html}
    </section>
    {reading_room_html}
    """
    return page_shell(
        title="UAP Signal",
        description="What the released PURSUE files actually contain, starting with reviewed cases.",
        canonical_path="index.html",
        body=body,
        page="home",
    )


def render_release(report: dict[str, Any], cases: list[dict[str, Any]], related_html: str = "") -> str:
    rid = report["release_id"]
    coverage = report["coverage"]
    notable = [
        case for case in cases if rid in (case.get("release_ids") or [])
    ]
    # cases.json rows do not carry release_ids; callers pass published case dicts when available.
    findings = []
    for finding in report.get("key_findings") or []:
        chips = []
        for doc_id in finding.get("document_ids") or []:
            hit = next((d for d in report["documents"] if d["listing_label"] == doc_id), None)
            if hit:
                chips.append(f'<a href="#{esc(hit["anchor"])}">{esc(doc_id)}</a>')
            else:
                chips.append(esc(doc_id))
        findings.append(
            f'<div class="finding-block"><p>{esc(finding["text"])}</p><div class="finding-chips">{"".join(chips)}</div></div>'
        )
    docs = []
    for doc in report["documents"]:
        summary = redact_display(doc.get("summary") or "", doc["listing_label"])
        docs.append(
            f'<article class="doc-card" id="{esc(doc["anchor"])}">'
            f'<h3><a href="{esc(doc["document_href"])}">{esc(doc["listing_label"])}</a></h3>'
            f'<p class="meta">{esc(coverage_label(doc["coverage"]))} · {esc(doc.get("catalog_date") or "date not stated")} · {esc(doc.get("location") or "place not stated")}</p>'
            f"<p>{esc(summary)}</p>"
            f'<p><a href="{esc(doc["document_href"])}">Open the document page</a></p>'
            "</article>"
        )
    notable_html = ""
    if notable:
        items = "".join(
            f'<li><a href="case/{esc(case["slug"])}.html">{esc(case["title"])}</a></li>' for case in notable
        )
        notable_html = f"<section class=\"panel\"><h2>Notable cases</h2><ul>{items}</ul></section>"
    body = f"""
    <p class="back"><a href="index.html">← Home</a></p>
    <h1>Release {esc(rid)}</h1>
    <p class="meta-line">{esc(report.get("release_date") or "")}</p>
    <p>{esc(coverage["total"])} records. {esc(coverage["full_text"])} read in full, {esc(coverage["partial_text"])} read in part, {esc(coverage["catalog_only"])} listed but not read.</p>
    <section class="prose panel" id="exec-summary">
      <h2>Summary</h2>
      {_paragraphs(report.get("executive_summary") or "")}
    </section>
    <section class="panel" id="key-findings">
      <h2>Findings</h2>
      {''.join(findings) or "<p>No overview findings.</p>"}
    </section>
    {notable_html}
    <section class="list-section" id="release-list-section">
      <h2>Documents</h2>
      <div id="document-cards" class="doc-cards">{''.join(docs)}</div>
    </section>{f"{chr(10)}    {related_html}" if related_html else ""}
    """
    return page_shell(
        title=f"Release {rid} — UAP Signal",
        description=f"Release {rid}: what the files contain, with findings linked to documents.",
        canonical_path=f"release-{rid}.html",
        body=body,
        page="release",
    )


def render_document(doc: dict[str, Any], related_html: str = "") -> str:
    label = doc["listing_label"]
    claims = []
    for claim in doc.get("claims") or []:
        pages = " · ".join(
            f'<a href="{esc((doc.get("source_url") or "") + "#page=" + str(page))}">{esc("PDF p." + str(page))}</a>'
            for page in claim.get("pages") or []
        )
        claims.append(
            f"<li><span class=\"claim-type\">{esc((claim.get('type') or '').replace('_', ' '))}</span> "
            f"{esc(redact_display(claim.get('statement') or '', label))} {pages}</li>"
        )
    passages = []
    for passage in doc.get("passages") or []:
        passages.append(
            f"<li>PDF p.{esc(passage.get('pdf_page'))}: {esc(redact_display(passage.get('excerpt') or '', label))}</li>"
        )
    source = doc.get("source_url") or ""
    source_html = (
        f'<p><a href="{esc(source)}">Open the source file</a></p>' if source else "<p>No source link is recorded.</p>"
    )
    body = f"""
    <p class="back"><a href="../release-{esc(doc["release_id"])}.html#{esc(doc["anchor"])}">← Release {esc(doc["release_id"])}</a></p>
    <h1>{esc(label)}</h1>
    <p class="lede">{esc(doc.get("title") or label)}</p>
    <p class="meta-line">{esc(coverage_label(doc["coverage"]))} · {esc(doc.get("catalog_date") or "date not stated")} · {esc(doc.get("location") or "place not stated")}</p>
    <p>{esc(pages_line(doc))}</p>
    <section class="prose panel">
      <h2>Summary</h2>
      {_paragraphs(doc.get("summary") or "", label)}
    </section>
    <section class="panel">
      <h2>Claims</h2>
      {f'<ul class="claims">{"".join(claims)}</ul>' if claims else "<p>No page-cited claims.</p>"}
    </section>
    <section class="panel">
      <h2>Passages</h2>
      {f'<ul>{"".join(passages)}</ul>' if passages else "<p>No passages were extracted.</p>"}
    </section>
    <section class="panel">
      <h2>Limits</h2>
      <p>{esc(redact_display(doc.get("limitations") or "No limits recorded.", label))}</p>
      {f'<p><strong>Flags:</strong> {esc(doc.get("flags"))}</p>' if doc.get("flags") else ""}
    </section>
    {source_html}{f"{chr(10)}    {related_html}" if related_html else ""}
    """
    return page_shell(
        title=f"{label} — UAP Signal",
        description=redact_display(doc.get("summary") or doc.get("title") or label, label)[:240],
        canonical_path=f"document/{doc['document_slug']}.html",
        body=body,
        prefix="../",
        page="document",
    )


def render_how_this_works() -> str:
    body = """
    <h1>How this works</h1>
    <div class="prose panel">
      <p>UAP Signal reads the Pentagon PURSUE releases and says what each file actually contains. A file can be read in full, read in part, listed without being read, or unavailable.</p>
      <p>Overview findings are checked against the cited document records. Case pages use only reviewed write-ups, and every evidence sentence names a document and the PDF pages that were examined.</p>
      <p>Unidentified means the file does not identify the object. It is not a finding that the object was extraterrestrial. Hypothetical reconstructions are drawings of reported descriptions. They are not recovered photographs.</p>
      <p>The site display withholds street addresses and private names. The source link still opens the released file.</p>
      <p>The Reading Room is a separate exploratory section. Its <a href="research-methodology.html">research methodology</a> does not change case findings.</p>
    </div>
    """
    return page_shell(
        title="How this works — UAP Signal",
        description="How UAP Signal reads the released files and what the site will not claim.",
        canonical_path="how-this-works.html",
        body=body,
        page="how",
    )


def render_data(index: dict[str, Any]) -> str:
    rows = []
    for release in index.get("releases") or []:
        cov = release["coverage"]
        rows.append(
            "<tr>"
            f"<td><a href=\"release-{esc(release['release_id'])}.html\">Release {esc(release['release_id'])}</a></td>"
            f"<td>{esc(release.get('release_date'))}</td>"
            f"<td>{esc(cov.get('total'))}</td>"
            f"<td>{esc(cov.get('full_text'))}</td>"
            f"<td>{esc(cov.get('partial_text'))}</td>"
            f"<td>{esc(cov.get('catalog_only'))}</td>"
            "</tr>"
        )
    stats = index.get("stats") or {}
    body = f"""
    <h1>Data</h1>
    <p class="lede">Counts from the committed reports. Charts are optional; the tables stay readable without JavaScript.</p>
    <p>{esc(stats.get("listings"))} listings, {esc(stats.get("distinct_labels"))} distinct labels.</p>
    <div class="table-wrap">
      <table class="doc-table">
        <thead><tr><th>Release</th><th>Date</th><th>Listings</th><th>Read in full</th><th>Read in part</th><th>Listed, not read</th></tr></thead>
        <tbody>{''.join(rows)}</tbody>
      </table>
    </div>
    <section class="chart-grid" id="home-charts" aria-label="Corpus charts"></section>
    """
    return page_shell(
        title="Data — UAP Signal",
        description="Coverage counts for the PURSUE releases.",
        canonical_path="data.html",
        body=body,
        page="data",
        extra_head='<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script><script src="assets/app.js"></script>',
    )


def render_search() -> str:
    body = """
    <h1>Search</h1>
    <p class="lede">Search titles, summaries, places, dates, and claims. The index loads only on this page.</p>
    <form id="search-form" role="search">
      <label for="search-q">Search the files</label>
      <input id="search-q" name="q" type="search" />
      <label for="search-type">Content type</label>
      <select id="search-type" name="type">
        <option value="">All types</option>
        <option value="document">Documents</option>
        <option value="book">Books</option>
        <option value="paper">Papers</option>
        <option value="note">Field notes</option>
        <option value="hypothesis">Hypotheses</option>
      </select>
      <button type="submit">Search</button>
    </form>
    <noscript><p>Search needs JavaScript. Release pages list every document without it.</p></noscript>
    <ol id="search-results"></ol>
    """
    return page_shell(
        title="Search — UAP Signal",
        description="Search document titles, summaries, places, dates, and claims.",
        canonical_path="search.html",
        body=body,
        page="search",
        extra_head='<script src="assets/app.js"></script>',
    )


def render_gallery(payload: dict[str, Any], related_html: str = "") -> str:
    sections = []
    plates = payload.get("plates") or []
    for family in payload.get("families") or []:
        cards = []
        for plate in plates:
            if plate.get("family") != family["id"]:
                continue
            links = " · ".join(
                f'<a href="{esc(link["href"])}">{esc(link["label"])}</a>' if link.get("href") else esc(link["label"])
                for link in plate.get("links") or []
            )
            cards.append(
                f'<article class="plate-card" id="{esc(plate["id"])}">'
                f'<a class="plate-image" href="{esc(plate["image"])}">'
                f'<img src="{esc(plate["image"])}" alt="{esc((plate.get("label") or "") + " " + plate.get("title", ""))}" width="1024" height="1024" loading="lazy" decoding="async" />'
                f"</a><div class=\"plate-body\">"
                f"<h3>{esc(plate['title'])}</h3>"
                f'<p class="plate-docs">{links}</p>'
                f"<blockquote>{esc(plate.get('quote') or '')}</blockquote>"
                f"<p><strong>Assessment:</strong> {esc(plate.get('assessment') or '')}</p>"
                f'<p class="caption">{esc(plate.get("inferred") or "")}</p>'
                f'<p class="plate-label">{esc(plate.get("label") or "Hypothetical reconstruction of a reported description.")}</p>'
                f"</div></article>"
            )
        if cards:
            sections.append(
                f'<section class="plate-section" id="{esc(family["id"])}"><h2>{esc(family["label"])}</h2>'
                f'<div class="plate-grid">{"".join(cards)}</div></section>'
            )
    body = f"""
    <p class="eyebrow">Not evidence imagery</p>
    <h1>Hypothetical reconstructions</h1>
    <p class="lede" id="recon-notice">{esc(payload.get("notice") or "")}</p>
    <section class="panel">
      <h2>How to read these plates</h2>
      <p>Each image uses only attributes stated in a cited claim or a recovered source page. These plates are hypothetical reconstructions. They are not recovered photographs.</p>
    </section>
    <div id="recon-gallery">{''.join(sections)}</div>
    {related_html}
    """
    return page_shell(
        title="Hypothetical reconstructions — UAP Signal",
        description="Hypothetical reconstructions of reported descriptions. Not recovered photographs.",
        canonical_path="reconstructions.html",
        body=body,
        page="reconstructions",
    )


def write_search_index(path: Path, documents: list[dict[str, Any]]) -> None:
    rank = {"full_text": 4, "partial_text": 3, "catalog_only": 2, "unavailable": 1}
    chosen: dict[str, dict[str, Any]] = {}
    for doc in documents:
        label = doc["listing_label"]
        current = chosen.get(label)
        if current and rank.get(current.get("coverage"), 0) >= rank.get(doc.get("coverage"), 0):
            continue
        chosen[label] = doc
    rows = []
    for doc in chosen.values():
        label = doc["listing_label"]
        rows.append(
            {
                "id": label,
                "title": doc.get("title") or label,
                "href": doc.get("document_href"),
                "place": doc.get("location") or "",
                "date": doc.get("catalog_date") or "",
                "summary": redact_display(doc.get("summary") or "", label),
                "claims": [redact_display(claim.get("statement") or "", label) for claim in doc.get("claims") or []],
            }
        )
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
