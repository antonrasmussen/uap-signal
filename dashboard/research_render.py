"""Pre-render Reading Room pages. Standard library only."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from dashboard.nav import research_nav
from dashboard.render import esc, page_shell
from dashboard.research_markdown import render_markdown
from dashboard.research_model import locator_names_document

EXPLORATORY = (
    '<p class="research-kicker">Exploratory research</p>'
    '<p class="caption">This section does not alter case findings, coverage labels, or source citations.</p>'
)
EMPTY = {
    "notes": "No published reading notes yet.",
    "claims": "No sourced claims have been published yet.",
    "evidence": "No supporting or contradictory evidence has been published yet.",
    "questions": "No research questions have been published for this record yet.",
    "papers": "No papers have been published yet.",
    "field_notes": "No field notes have been published yet.",
    "connections": "No verified connections have been published yet.",
}


def _research_shell(
    *,
    title: str,
    description: str,
    canonical_path: str,
    body: str,
    current: str,
    prefix: str = "",
    page: str = "research",
) -> str:
    extra = (
        f'<link rel="stylesheet" href="{prefix}assets/research.css" />'
        f'<script src="{prefix}assets/research.js" defer></script>'
    )
    wrapped = f"{research_nav(prefix, current)}{EXPLORATORY}{body}"
    return page_shell(
        title=title,
        description=description,
        canonical_path=canonical_path,
        body=wrapped,
        prefix=prefix,
        page=page,
        extra_head=extra,
    )


def _label_map(items: list[dict[str, Any]]) -> dict[str, str]:
    return {item["id"]: item["label"] for item in items}


def _empty_or_list(items: list[Any], empty: str) -> str:
    if not items:
        return f'<p class="empty-state">{esc(empty)}</p>'
    if all(isinstance(item, str) for item in items):
        return "<ul>" + "".join(f"<li>{esc(item)}</li>" for item in items) + "</ul>"
    return "<ul>" + "".join(f"<li>{esc(item.get('text') or item.get('title') or item)}</li>" for item in items) + "</ul>"


def known_href(ident: str, known: dict[str, dict[str, Any]], prefix: str) -> str | None:
    item = known.get(ident) or {}
    href = item.get("href")
    if href:
        return prefix + href
    kind = ident.split(":", 1)[0]
    slug = ident.split(":", 1)[1] if ":" in ident else ident
    routes = {
        "book": f"book/{slug}.html",
        "paper": f"paper/{slug}.html",
        "note": f"note/{slug}.html",
        "hypothesis": f"hypothesis/{slug}.html",
        "case": f"case/{slug}.html",
        "doc": f"document/{slug.lower()}.html",
        "plate": f"reconstructions.html#{slug}",
    }
    if kind in routes:
        return prefix + routes[kind]
    if kind == "observation":
        return prefix + f"phenomenology.html#{slug}"
    if kind in {"experience", "characteristic", "lineage", "author", "location"}:
        return prefix + f"connections.html?entity={html.escape(ident, quote=True)}"
    return None


def _related_link(ident: str, known: dict[str, Any], prefix: str) -> str:
    href = known_href(ident, known, prefix)
    title = (known.get(ident) or {}).get("title") or ident
    return f'<a href="{esc(href)}">{esc(title)}</a>' if href else esc(title)


def _related_section(items: list[str], section_id: str = "related-research") -> str:
    if not items:
        return ""
    return (
        f'<section class="panel related-research" id="{esc(section_id)}">'
        "<h2>Related research</h2>"
        "<p class=\"caption\">Exploratory connections. They do not change the archive finding on this page.</p>"
        f"<ul class=\"related-list\">{''.join(items)}</ul></section>"
    )


def related_block(ident: str, corpus: dict[str, Any], prefix: str) -> str:
    reverse = corpus.get("_reverse") or {}
    known = corpus.get("_known") or {}
    rows = reverse.get(ident) or []
    items = []
    for row in rows:
        other = row["from"] if row.get("reverse") else row["to"]
        locator = f" · {esc(row.get('locator'))}" if row.get("locator") else ""
        items.append(
            f"<li><span class=\"rel-type\">{esc(row['type'].replace('_', ' '))}</span> {_related_link(other, known, prefix)}"
            f"{locator}<p class=\"caption\">{esc(row.get('rationale') or '')}</p></li>"
        )
    return _related_section(items)


def document_related_block(label: str, corpus: dict[str, Any], prefix: str) -> str:
    reverse = corpus.get("_reverse") or {}
    known = corpus.get("_known") or {}
    rows = list(reverse.get(f"doc:{label}") or [])
    seen = {(row["from"], row["type"], row["to"], row.get("locator") or "") for row in rows}
    items = []
    for row in rows:
        other = row["from"] if row.get("reverse") else row["to"]
        locator = f" · {esc(row.get('locator'))}" if row.get("locator") else ""
        items.append(
            f"<li><span class=\"rel-type\">{esc(row['type'].replace('_', ' '))}</span> {_related_link(other, known, prefix)}"
            f"{locator}<p class=\"caption\">{esc(row.get('rationale') or '')}</p></li>"
        )
    for row in corpus.get("connections") or []:
        locator_text = str(row.get("locator") or "")
        if not locator_names_document(locator_text, label):
            continue
        key = (row["from"], row["type"], row["to"], locator_text)
        if key in seen:
            continue
        seen.add(key)
        locator = f" · {esc(locator_text)}" if locator_text else ""
        items.append(
            f"<li><span class=\"rel-type\">{esc(row['type'].replace('_', ' '))}</span> "
            f"{_related_link(row['from'], known, prefix)} → {_related_link(row['to'], known, prefix)}"
            f"{locator}<p class=\"caption\">{esc(row.get('rationale') or '')}</p></li>"
        )
    return _related_section(items)


def plate_related_block(plates: list[dict[str, Any]], corpus: dict[str, Any], prefix: str) -> str:
    reverse = corpus.get("_reverse") or {}
    known = corpus.get("_known") or {}
    items = []
    for plate in plates:
        ident = f"plate:{plate['id']}"
        for row in reverse.get(ident) or []:
            other = row["from"] if row.get("reverse") else row["to"]
            locator = f" · {esc(row.get('locator'))}" if row.get("locator") else ""
            items.append(
                f"<li><span class=\"rel-type\">{esc(row['type'].replace('_', ' '))}</span> {_related_link(other, known, prefix)}"
                f"{locator}<p class=\"caption\">{esc(row.get('rationale') or '')}</p></li>"
            )
    return _related_section(items)


def home_panel(corpus: dict[str, Any]) -> str:
    questions = corpus["questions"]
    books = corpus["books"]
    phases = corpus["taxonomy"]["phases"]
    return f"""
    <section class="panel" id="reading-room-home">
      <p class="eyebrow">Exploratory research</p>
      <h2>Reading Room</h2>
      <p>{esc(questions.get("mission") or "")}</p>
      <p><strong>Featured question.</strong> {esc((questions.get("featured") or {}).get("text") or "")}</p>
      <p>{esc(questions.get("principle") or "")}</p>
      <p class="caption">{esc(len(books))} books · {esc(len(phases))} phases. These counts come from the seeded library records. This panel does not alter case findings.</p>
      <p><a href="reading-room.html">Open the Reading Room</a></p>
    </section>
    """


def recent_addition_items(
    books: list[dict[str, Any]],
    papers: list[dict[str, Any]],
    notes: list[dict[str, Any]],
    limit: int = 8,
) -> list[str]:
    """Newest dates first. Same-day records round-robin by type so one type cannot fill the list."""
    groups: dict[str, dict[str, list[str]]] = {}

    def add(date: str, kind: str, item_html: str) -> None:
        groups.setdefault(date, {"note": [], "paper": [], "book": []})[kind].append(item_html)

    for note in notes:
        add(
            str(note.get("published") or note.get("updated") or ""),
            "note",
            f'<li><a href="note/{esc(note["slug"])}.html">{esc(note["title"])}</a> · Field note</li>',
        )
    for paper in papers:
        add(
            str(paper.get("updated") or ""),
            "paper",
            f'<li><a href="paper/{esc(paper["slug"])}.html">{esc(paper["title"])}</a> · Paper</li>',
        )
    for book in sorted(books, key=lambda item: int(item["reading_order"]), reverse=True):
        add(
            str(book.get("updated") or ""),
            "book",
            f'<li><a href="book/{esc(book["slug"])}.html">{esc(book["title"])}</a> · Book</li>',
        )

    recent: list[str] = []
    for date in sorted(groups, reverse=True):
        buckets = groups[date]
        while len(recent) < limit and any(buckets.values()):
            for kind in ("note", "paper", "book"):
                if buckets[kind] and len(recent) < limit:
                    recent.append(buckets[kind].pop(0))
    return recent


def render_reading_room(corpus: dict[str, Any]) -> str:
    questions = corpus["questions"]
    books = sorted(corpus["books"], key=lambda item: int(item["reading_order"]))
    papers = corpus["papers"]
    notes = corpus["notes"]
    phases = corpus["taxonomy"]["phases"]
    phase_html = []
    for phase in phases:
        members = [book for book in books if int(book["phase"]) == int(phase["id"])]
        links = "".join(
            f'<li><a href="book/{esc(book["slug"])}.html">{esc(book["title"])}</a></li>' for book in members
        )
        phase_html.append(
            f'<section class="panel" id="phase-{esc(phase["id"])}">'
            f'<p class="eyebrow">Phase {esc(phase["id"])}</p>'
            f'<h2>{esc(phase["title"])}</h2>'
            f'<p>{esc(phase["focus"])}</p>'
            f'<ol class="roadmap-books">{links}</ol></section>'
        )
    recent = recent_addition_items(books, papers, notes)
    later = []
    if not papers:
        later.append('<p class="empty-state">Papers: not started.</p>')
    if not notes:
        later.append('<p class="empty-state">Field notes: not started.</p>')
    if not corpus["hypotheses"]:
        later.append('<p class="empty-state">Hypotheses: not started.</p>')
    body = f"""
    <h1>Reading Room</h1>
    <p class="lede">{esc(questions.get("mission") or "")}</p>
    <section class="panel">
      <h2>Featured question</h2>
      <p>{esc((questions.get("featured") or {}).get("text") or "")}</p>
      <p>{esc(questions.get("principle") or "")}</p>
    </section>
    <section class="panel">
      <h2>Library</h2>
      <p>{esc(len(books))} books across {esc(len(phases))} phases. Every public reading status is Planned until a later status is published.</p>
      <p><a href="library.html">Open the library</a> · <a href="research-methodology.html">Research methodology</a></p>
    </section>
    {''.join(phase_html)}
    <section class="panel">
      <h2>Comparative themes</h2>
      <p>The phenomenology matrix compares reported characteristics across experience categories. Empty cells stay marked not yet reviewed.</p>
      <p><a href="phenomenology.html">Open the matrix</a></p>
    </section>
    <section class="panel">
      <h2>Recent additions</h2>
      {f'<ul>{"".join(recent)}</ul>' if recent else '<p class="empty-state">No research records yet.</p>'}
      {''.join(later)}
    </section>
    """
    return _research_shell(
        title="Reading Room — UAP Signal",
        description="Exploratory research on anomalous encounters, consciousness, and intelligence.",
        canonical_path="reading-room.html",
        body=body,
        current="reading-room.html",
    )


def render_library(corpus: dict[str, Any]) -> str:
    taxonomy = corpus["taxonomy"]
    books = sorted(corpus["books"], key=lambda item: int(item["reading_order"]))
    phases = {int(item["id"]): item["title"] for item in taxonomy["phases"]}
    topics = _label_map(taxonomy["topics"])
    categories = _label_map(taxonomy["source_categories"])
    statuses = _label_map(taxonomy["reading_statuses"])
    authors = sorted({name for book in books for name in book["authors"]})
    phase_opts = "".join(f'<option value="{esc(phase["id"])}">{esc(phase["title"])}</option>' for phase in taxonomy["phases"])
    topic_opts = "".join(f'<option value="{esc(item["id"])}">{esc(item["label"])}</option>' for item in taxonomy["topics"])
    author_opts = "".join(f'<option value="{esc(name)}">{esc(name)}</option>' for name in authors)
    status_opts = "".join(f'<option value="{esc(item["id"])}">{esc(item["label"])}</option>' for item in taxonomy["reading_statuses"])
    cat_opts = "".join(f'<option value="{esc(item["id"])}">{esc(item["label"])}</option>' for item in taxonomy["source_categories"])
    cards = []
    for book in books:
        topic_attr = " ".join(book["topics"])
        author_attr = "|".join(book["authors"])
        cards.append(
            f'<article class="book-card" data-phase="{esc(book["phase"])}" data-topic="{esc(topic_attr)}" '
            f'data-author="{esc(author_attr)}" data-status="{esc(book["reading_status"])}" '
            f'data-category="{esc(book["source_category"])}">'
            f'<div class="book-cover" aria-hidden="true"><span>{esc(book["title"][:1])}</span></div>'
            f'<div class="book-card-body">'
            f'<p class="eyebrow">Phase {esc(book["phase"])} · {esc(phases[int(book["phase"])])}</p>'
            f'<h2><a href="book/{esc(book["slug"])}.html">{esc(book["title"])}</a></h2>'
            f'<p class="meta">{esc(", ".join(book["authors"]))} · {esc(statuses[book["reading_status"]])}</p>'
            f'<p class="caption">{esc(categories[book["source_category"]])} · {esc(", ".join(topics[t] for t in book["topics"]))}</p>'
            f"</div></article>"
        )
    body = f"""
    <h1>Library</h1>
    <p class="lede">The owner's research library, in recommended reading order. Filters hide books; every record remains in the page.</p>
    <form class="research-filters" id="library-filters">
      <label>Phase <select name="phase"><option value="">All phases</option>{phase_opts}</select></label>
      <label>Topic <select name="topic"><option value="">All topics</option>{topic_opts}</select></label>
      <label>Author <select name="author"><option value="">All authors</option>{author_opts}</select></label>
      <label>Status <select name="status"><option value="">All statuses</option>{status_opts}</select></label>
      <label>Source category <select name="category"><option value="">All categories</option>{cat_opts}</select></label>
      <div class="view-switch" role="group" aria-label="Library view">
        <button type="button" data-view="shelf" aria-pressed="true">Shelf</button>
        <button type="button" data-view="list" aria-pressed="false">List</button>
      </div>
    </form>
    <noscript><p>Filters and the shelf/list switch need JavaScript. Every book is listed below.</p></noscript>
    <div id="library-grid" class="library-grid view-shelf">{''.join(cards)}</div>
    """
    return _research_shell(
        title="Library — UAP Signal",
        description="Twenty-four research books in seven phases.",
        canonical_path="library.html",
        body=body,
        current="library.html",
        page="library",
    )


def _edition_line(book: dict[str, Any]) -> str:
    edition = book.get("edition") or {}
    if edition.get("confirmed_by_owner"):
        bits = [edition.get("publisher"), edition.get("year"), edition.get("isbn")]
        return "Owner's edition: " + ", ".join(str(bit) for bit in bits if bit)
    catalog = book.get("catalog_edition") or {}
    note = catalog.get("note") or "A catalog edition may be listed for identification."
    return f"Edition not confirmed. {note}"


def render_book(book: dict[str, Any], corpus: dict[str, Any]) -> str:
    taxonomy = corpus["taxonomy"]
    topics = _label_map(taxonomy["topics"])
    categories = _label_map(taxonomy["source_categories"])
    statuses = _label_map(taxonomy["reading_statuses"])
    phases = {int(item["id"]): item["title"] for item in taxonomy["phases"]}
    known = corpus.get("_known") or {}
    related_bits = []
    for field, heading in (
        ("related_books", "Related books"),
        ("related_papers", "Related papers"),
        ("related_documents", "Related documents"),
        ("related_cases", "Related cases"),
        ("related_hypotheses", "Related hypotheses"),
        ("related_notes", "Related field notes"),
    ):
        refs = book.get(field) or []
        if not refs:
            related_bits.append(f"<h3>{heading}</h3><p class=\"empty-state\">None recorded yet.</p>")
            continue
        links = []
        for ref in refs:
            href = known_href(ref, known, "../")
            title = (known.get(ref) or {}).get("title") or ref
            links.append(f'<li><a href="{esc(href)}">{esc(title)}</a></li>' if href else f"<li>{esc(title)}</li>")
        related_bits.append(f"<h3>{heading}</h3><ul>{''.join(links)}</ul>")
    sources = book.get("bibliographic_sources") or {}
    source_items = "".join(
        f'<li>{esc(field)}: <a href="{esc(url)}">{esc(url)}</a></li>' for field, url in sorted(sources.items())
    )
    body = f"""
    <p class="back"><a href="../library.html">← Library</a></p>
    <div class="book-hero">
      <div class="book-cover large" aria-hidden="true"><span>{esc(book["title"])}</span></div>
      <div>
        <p class="eyebrow">Phase {esc(book["phase"])} · {esc(phases[int(book["phase"])])} · Reading order {esc(book["reading_order"])}</p>
        <h1>{esc(book["title"])}</h1>
        {f'<p class="lede">{esc(book["subtitle"])}</p>' if book.get("subtitle") else ""}
        <p>{esc(", ".join(book["authors"]))}</p>
        <p>First published: {esc(book.get("first_published") or "not recorded")}</p>
        <p>{esc(_edition_line(book))}</p>
        <p>Reading status: {esc(statuses[book["reading_status"]])}</p>
        <p>Source category: {esc(categories[book["source_category"]])}</p>
        <p>Topics: {esc(", ".join(topics[t] for t in book["topics"]))}</p>
      </div>
    </div>
    <section class="panel">
      <h2>Bibliographic sources</h2>
      <ul>{source_items}</ul>
    </section>
    <section class="panel">
      <h2>Research questions</h2>
      {_empty_or_list(book.get("research_questions") or [], EMPTY["questions"])}
      <h2>Reading notes</h2>
      {_empty_or_list(book.get("reading_notes") or [], EMPTY["notes"])}
      <h2>Key claims</h2>
      {_empty_or_list(book.get("key_claims") or [], EMPTY["claims"])}
      <h2>Supporting evidence</h2>
      {_empty_or_list(book.get("supporting_evidence") or [], EMPTY["evidence"])}
      <h2>Contradictory evidence</h2>
      {_empty_or_list(book.get("contradictory_evidence") or [], EMPTY["evidence"])}
    </section>
    <section class="panel">
      <h2>Connections</h2>
      {''.join(related_bits)}
    </section>
    {related_block(book["id"], corpus, "../")}
    <p class="caption">Last updated {esc(book["updated"])}. Cover: typographic placeholder. No cover image is published without a rights statement.</p>
    """
    return _research_shell(
        title=f"{book['title']} — UAP Signal",
        description=f"{book['title']} in the Reading Room library.",
        canonical_path=f"book/{book['slug']}.html",
        body=body,
        current="library.html",
        prefix="../",
        page="book",
    )


def render_methodology(corpus: dict[str, Any]) -> str:
    taxonomy = corpus["taxonomy"]
    categories = "".join(f"<li>{esc(item['label'])}</li>" for item in taxonomy["source_categories"])
    evidence = "".join(f"<li>{esc(item['label'])}</li>" for item in taxonomy["evidence_types"])
    body = f"""
    <h1>Research methodology</h1>
    <p class="lede">The Reading Room keeps source types separate. A single credibility score is not used.</p>
    <section class="prose panel">
      <h2>What a record can establish</h2>
      <p>A government document recording a claim establishes that the claim was recorded. It does not automatically establish that the reported event occurred as described.</p>
      <p>A person reporting a profound experience establishes the existence of their account. The cause and the external interpretation remain separate research questions.</p>
      <p>Multiple books recounting the same original testimony are one lineage. They are not counted as independent corroboration.</p>
      <p>Missing information is not treated as absence. An empty matrix cell reads “Not yet reviewed”.</p>
      <h2>Source categories</h2>
      <ul>{categories}</ul>
      <h2>Evidence types</h2>
      <ul>{evidence}</ul>
      <h2>Provenance fields</h2>
      <p>Where a claim is published, the record can separately note source provenance, independence of corroboration, documentation quality, degree of inference, alternative explanations, and unresolved uncertainty.</p>
      <h2>Privacy</h2>
      <p>Street addresses are not published. Private names withheld on linked archive records stay withheld. Drafts and private reading notes never enter the public site.</p>
    </section>
    """
    return _research_shell(
        title="Research methodology — UAP Signal",
        description="Evidence types and rules for the Reading Room.",
        canonical_path="research-methodology.html",
        body=body,
        current="research-methodology.html",
    )


def render_papers(corpus: dict[str, Any]) -> str:
    papers = sorted(corpus["papers"], key=lambda item: (int(item["year"]), item["title"]))
    if not papers:
        listing = f'<p class="empty-state">{esc(EMPTY["papers"])}</p>'
    else:
        listing = "<ul class=\"paper-list\">" + "".join(
            f'<li><a href="paper/{esc(paper["slug"])}.html">{esc(paper["title"])}</a>'
            f' · {esc(", ".join(paper["authors"]))} · {esc(paper["year"])}'
            f' · {esc(paper["review_status"].replace("_", " "))}</li>'
            for paper in papers
        ) + "</ul>"
    body = f"<h1>Papers</h1><p class=\"lede\">Scholarly publications opened at the PubMed or DOI record. Review status says whether the abstract or the full text was read.</p>{listing}"
    return _research_shell(
        title="Papers — UAP Signal",
        description="Scholarly publications in the Reading Room.",
        canonical_path="papers.html",
        body=body,
        current="papers.html",
    )


def render_paper(paper: dict[str, Any], corpus: dict[str, Any]) -> str:
    def field(label: str, value: Any) -> str:
        if value in (None, "", []):
            return f"<p><strong>{esc(label)}:</strong> not recorded</p>"
        if isinstance(value, list):
            value = ", ".join(str(item) for item in value)
        return f"<p><strong>{esc(label)}:</strong> {esc(value)}</p>"

    links = []
    if paper.get("pubmed"):
        links.append(f'<a href="https://pubmed.ncbi.nlm.nih.gov/{esc(paper["pubmed"])}/">PubMed {esc(paper["pubmed"])}</a>')
    if paper.get("doi"):
        links.append(f'<a href="https://doi.org/{esc(paper["doi"])}">DOI {esc(paper["doi"])}</a>')
    body = f"""
    <p class="back"><a href="../papers.html">← Papers</a></p>
    <h1>{esc(paper["title"])}</h1>
    <p>{esc(", ".join(paper["authors"]))} · {esc(paper["year"])} · {esc(paper["journal"])}</p>
    <p>Review status: {esc(paper["review_status"].replace("_", " "))}</p>
    <p>{" · ".join(links)}</p>
    <section class="panel">
      {field("Study design", paper.get("study_design"))}
      {field("Sample size", paper.get("sample_size"))}
      {field("Recruitment", paper.get("recruitment"))}
      {field("Findings", paper.get("findings"))}
      {field("Limitations", paper.get("limitations"))}
      {field("Confounding factors", paper.get("confounders"))}
    </section>
    {related_block(paper["id"], corpus, "../")}
    """
    return _research_shell(
        title=f"{paper['title']} — UAP Signal",
        description=paper.get("abstract") or paper["title"],
        canonical_path=f"paper/{paper['slug']}.html",
        body=body,
        current="papers.html",
        prefix="../",
        page="paper",
    )


def render_field_notes(corpus: dict[str, Any]) -> str:
    notes = corpus["notes"]
    future = corpus["questions"].get("future_notes") or []
    if notes:
        published = "<ul>" + "".join(
            f'<li><a href="note/{esc(note["slug"])}.html">{esc(note["title"])}</a> · {esc(note["published"])}</li>'
            for note in notes
        ) + "</ul>"
    else:
        published = f'<p class="empty-state">{esc(EMPTY["field_notes"])}</p>'
    future_html = "<ul>" + "".join(
        f'<li>{esc(item["title"])} · Not started</li>' for item in future
    ) + "</ul>"
    body = f"""
    <h1>Field notes</h1>
    <p class="lede">Only notes marked published, with an approver and approval date, appear here.</p>
    <section class="panel"><h2>Published notes</h2>{published}</section>
    <section class="panel"><h2>Future questions</h2><p>These titles are research questions, not findings.</p>{future_html}</section>
    """
    return _research_shell(
        title="Field notes — UAP Signal",
        description="Published research notes and future questions.",
        canonical_path="field-notes.html",
        body=body,
        current="field-notes.html",
    )


def render_note(note: dict[str, Any], corpus: dict[str, Any]) -> str:
    body_html = render_markdown(note.get("_body") or "")
    body = f"""
    <p class="back"><a href="../field-notes.html">← Field notes</a></p>
    <h1>{esc(note["title"])}</h1>
    <p class="meta-line">{esc(note["author"])} · Published {esc(note["published"])} · Revised {esc(note["updated"])}</p>
    <p>{esc(note["abstract"])}</p>
    <p><strong>Research question.</strong> {esc(note.get("research_question") or "Not recorded")}</p>
    <section class="prose panel">{body_html}</section>
    {related_block(note["id"], corpus, "../")}
    """
    return _research_shell(
        title=f"{note['title']} — UAP Signal",
        description=note["abstract"],
        canonical_path=f"note/{note['slug']}.html",
        body=body,
        current="field-notes.html",
        prefix="../",
        page="note",
    )


def _cell_lookup(corpus: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(cell["experience"], cell["characteristic"]): cell for cell in corpus["cells"]}


def render_phenomenology(corpus: dict[str, Any]) -> str:
    taxonomy = corpus["taxonomy"]
    lookup = _cell_lookup(corpus)
    status_labels = _label_map(taxonomy["cell_statuses"])
    observations = {item["id"]: item for item in corpus["observations"]}
    header = "".join(f"<th scope=\"col\">{esc(item['label'])}</th>" for item in taxonomy["characteristics"])
    rows = []
    details = []
    mobile = []
    for experience in taxonomy["experiences"]:
        cells = []
        mobile_items = []
        for characteristic in taxonomy["characteristics"]:
            cell = lookup.get((experience["id"], characteristic["id"]))
            if not cell:
                label = "Not yet reviewed"
                cell_html = f"<td>{esc(label)}</td>"
                mobile_items.append(f"<li>{esc(characteristic['label'])}: {esc(label)}</li>")
            else:
                label = status_labels[cell["status"]]
                anchor = cell["slug"]
                cell_html = f'<td><a href="#{esc(anchor)}">{esc(label)}</a></td>'
                mobile_items.append(
                    f'<li><a href="#{esc(anchor)}">{esc(characteristic["label"])}</a>: {esc(label)}</li>'
                )
                obs_html = []
                for ref in cell.get("observations") or []:
                    obs = observations[ref]
                    obs_html.append(
                        f'<p><a href="#{esc(obs["slug"])}">{esc(obs["statement"])}</a></p>'
                    )
                reason = f'<p>{esc(cell.get("reason"))}</p>' if cell.get("reason") else ""
                details.append(
                    f'<section class="panel" id="{esc(anchor)}"><h2>{esc(experience["label"])} · {esc(characteristic["label"])}</h2>'
                    f'<p>Status: {esc(label)}</p>{reason}{"".join(obs_html)}</section>'
                )
            cells.append(cell_html)
        rows.append(f'<tr><th scope="row">{esc(experience["label"])}</th>{"".join(cells)}</tr>')
        mobile.append(
            f'<section class="panel matrix-mobile"><h2>{esc(experience["label"])}</h2><ul>{"".join(mobile_items)}</ul></section>'
        )
    observation_index = "".join(
        (
            f'<article class="panel" id="{esc(obs["slug"])}">'
            f'<h3>{esc(obs["statement"])}</h3>'
            f'<p><strong>What was reported.</strong> {esc(obs["reported"])}</p>'
            f'<p>Source: {esc(obs["source_id"])} · {esc(obs["locator"])}</p>'
            f'<p>Evidence type: {esc(obs["evidence_type"].replace("_", " "))}</p>'
            f'<p>Lineage: {esc(obs["lineage"])}</p>'
            f'<p>Documentation quality: {esc(obs.get("documentation_quality") or "not recorded")}</p>'
            f'<p>Degree of inference: {esc(obs.get("inference") or "not recorded")}</p>'
            f'<p>Alternatives: {esc(obs.get("alternatives") or "not recorded")}</p>'
            f'<p>Open uncertainty: {esc(obs.get("uncertainty") or "not recorded")}</p>'
            "</article>"
        )
        for obs in corpus["observations"]
    ) or '<p class="empty-state">No observations have been published yet.</p>'
    body = f"""
    <h1>Phenomenology</h1>
    <p class="lede">A comparison of reported characteristics. A missing cell is not evidence of absence.</p>
    <div class="table-wrap matrix-desktop">
      <table class="doc-table matrix-table">
        <thead><tr><th>Experience</th>{header}</tr></thead>
        <tbody>{''.join(rows)}</tbody>
      </table>
    </div>
    <div class="matrix-stack">{''.join(mobile)}</div>
    <section class="panel">
      <h2>Observations</h2>
      {observation_index}
    </section>
    {''.join(details)}
    """
    return _research_shell(
        title="Phenomenology — UAP Signal",
        description="Comparison matrix of reported characteristics.",
        canonical_path="phenomenology.html",
        body=body,
        current="phenomenology.html",
        page="phenomenology",
    )


def render_hypotheses(corpus: dict[str, Any]) -> str:
    kinds = _label_map(corpus["taxonomy"]["hypothesis_kinds"])
    hypotheses = corpus["hypotheses"]
    observations = corpus["observations"]
    if not hypotheses:
        listing = '<p class="empty-state">Hypotheses: not started.</p>'
    else:
        listing = "<ul class=\"hypothesis-list\">" + "".join(
            f'<li><a href="hypothesis/{esc(item["slug"])}.html">{esc(item["title"])}</a>'
            f' · {esc(kinds[item["kind"]])}</li>'
            for item in hypotheses
        ) + "</ul>"
    start = next((obs for obs in observations if obs["slug"] == "washington-radar-returns"), observations[0] if observations else None)
    obs_opts = "".join(
        (
            f'<option value="{esc(obs["slug"])}"'
            f'{" selected" if start and obs["slug"] == start["slug"] else ""}>'
            f'{esc(obs["statement"])}</option>'
        )
        for obs in observations
    )
    comparison = ""
    if start and hypotheses:
        comparison = _comparison_html(start, hypotheses, kinds)
    body = f"""
    <h1>Hypotheses</h1>
    <p class="lede">Competing explanations, labeled by kind. No probability or confidence score is assigned.</p>
    {listing}
    <section class="panel" id="compare">
      <h2>Compare against one observation</h2>
      <form id="hypothesis-compare">
        <label for="observation-select">Observation</label>
        <select id="observation-select" name="observation">{obs_opts}</select>
      </form>
      <noscript><p>The comparison below starts with the Washington radar returns. Each reading is labeled as sourced or as interpretation.</p></noscript>
      <div id="comparison-root">{comparison}</div>
    </section>
    """
    return _research_shell(
        title="Hypotheses — UAP Signal",
        description="Competing explanations without scores.",
        canonical_path="hypotheses.html",
        body=body,
        current="hypotheses.html",
        page="hypotheses",
    )


def _comparison_html(observation: dict[str, Any], hypotheses: list[dict[str, Any]], kinds: dict[str, str]) -> str:
    rows = []
    for hypothesis in hypotheses:
        readings = hypothesis.get("observation_readings") or {}
        reading = readings.get(observation["id"]) or {}
        text = reading.get("text") or "No sourced reading has been published for this pair yet."
        label = reading.get("label") or "interpretation"
        rows.append(
            f'<article class="panel"><h3>{esc(hypothesis["title"])}</h3>'
            f'<p class="caption">{esc(kinds[hypothesis["kind"]])} · {esc(label)}</p>'
            f"<p>{esc(text)}</p></article>"
        )
    return (
        f'<p><strong>Observation.</strong> {esc(observation["statement"])} '
        f'({esc(observation["source_id"])} · {esc(observation["locator"])})</p>'
        + "".join(rows)
    )


def render_hypothesis(hypothesis: dict[str, Any], corpus: dict[str, Any]) -> str:
    kinds = _label_map(corpus["taxonomy"]["hypothesis_kinds"])
    def block(title: str, value: Any) -> str:
        if value in (None, "", []):
            return f'<h2>{esc(title)}</h2><p class="empty-state">Not recorded yet.</p>'
        if isinstance(value, list):
            return f"<h2>{esc(title)}</h2>" + _empty_or_list(value, "Not recorded yet.")
        return f"<h2>{esc(title)}</h2><p>{esc(value)}</p>"

    body = f"""
    <p class="back"><a href="../hypotheses.html">← Hypotheses</a></p>
    <p class="eyebrow">{esc(kinds[hypothesis["kind"]])}</p>
    <h1>{esc(hypothesis["title"])}</h1>
    <p>Research status: {esc(hypothesis.get("status") or "open")}</p>
    <section class="prose panel">
      {block("Description", hypothesis.get("description"))}
      {block("Historical context", hypothesis.get("historical_context"))}
      {block("Proposed mechanism", hypothesis.get("mechanism"))}
      {block("Supporting observations", hypothesis.get("supporting_observations"))}
      {block("Contradictory observations", hypothesis.get("contradictory_observations"))}
      {block("Alternative explanations", hypothesis.get("alternatives"))}
      {block("Testable predictions", hypothesis.get("predictions"))}
      {block("Potential falsifiers", hypothesis.get("falsifiers"))}
      {block("Known limitations", hypothesis.get("limitations"))}
    </section>
    {related_block(hypothesis["id"], corpus, "../")}
    """
    return _research_shell(
        title=f"{hypothesis['title']} — UAP Signal",
        description=hypothesis["description"],
        canonical_path=f"hypothesis/{hypothesis['slug']}.html",
        body=body,
        current="hypotheses.html",
        prefix="../",
        page="hypothesis",
    )


def render_connections(corpus: dict[str, Any]) -> str:
    connections = corpus.get("connections") or []
    known = corpus.get("_known") or {}
    locations = corpus.get("locations") or []
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in connections:
        grouped.setdefault(row["type"], []).append(row)
    rel_labels = _label_map(corpus["taxonomy"]["relationship_types"])
    sections = []
    for rel_type, rows in grouped.items():
        items = []
        for row in rows:
            src = known.get(row["from"]) or {}
            dst = known.get(row["to"]) or {}
            src_href = known_href(row["from"], known, "")
            dst_href = known_href(row["to"], known, "")
            src_link = f'<a href="{esc(src_href)}">{esc(src.get("title") or row["from"])}</a>' if src_href else esc(row["from"])
            dst_link = f'<a href="{esc(dst_href)}">{esc(dst.get("title") or row["to"])}</a>' if dst_href else esc(row["to"])
            locator = f" · {esc(row.get('locator'))}" if row.get("locator") else ""
            items.append(
                f'<li data-from="{esc(row["from"])}" data-to="{esc(row["to"])}" data-type="{esc(row["type"])}">'
                f"{src_link} → {dst_link}{locator}<p class=\"caption\">{esc(row.get('rationale') or '')}</p></li>"
            )
        sections.append(f'<section class="panel"><h2>{esc(rel_labels.get(rel_type) or rel_type)}</h2><ul class="connection-list">{"".join(items)}</ul></section>')
    if not sections:
        sections.append(f'<p class="empty-state">{esc(EMPTY["connections"])}</p>')
    entity_opts = "".join(
        f'<option value="{esc(ident)}">{esc((known.get(ident) or {}).get("title") or ident)}</option>'
        for ident in sorted({row["from"] for row in connections} | {row["to"] for row in connections})
    )
    type_opts = "".join(f'<option value="{esc(item["id"])}">{esc(item["label"])}</option>' for item in corpus["taxonomy"]["relationship_types"])
    location_html = ""
    if locations:
        items = "".join(
            f'<li id="{esc(loc["id"].split(":",1)[1])}">{esc(loc["name"])}: {esc(", ".join(loc.get("related") or []))}</li>'
            for loc in locations
        )
        location_html = (
            '<section class="panel" id="locations"><h2>Locations</h2>'
            "<p>Archive counts reflect release coverage, not where events happen. No map is published yet.</p>"
            f"<ul>{items}</ul></section>"
        )
    body = f"""
    <h1>Connections</h1>
    <p class="lede">Every published relationship is listed as text. The diagram, when JavaScript is available, shows one selected entity and its direct neighbors.</p>
    <form class="research-filters" id="connection-filters">
      <label>Entity <select name="entity"><option value="">All entities</option>{entity_opts}</select></label>
      <label>Relationship <select name="type"><option value="">All relationships</option>{type_opts}</select></label>
    </form>
    <div id="connection-explorer" class="connection-explorer" hidden>
      <h2>Neighborhood</h2>
      <svg id="connection-svg" viewBox="0 0 640 360" role="img" aria-label="Direct connections for the selected entity"></svg>
      <div id="connection-neighbors"></div>
      <p class="caption">At most 12 neighbors are drawn. The full list remains below.</p>
    </div>
    <noscript><p>The text list below contains every connection without JavaScript.</p></noscript>
    <div id="connection-text">{''.join(sections)}</div>
    {location_html}
    """
    return _research_shell(
        title="Connections — UAP Signal",
        description="Verified research relationships with a text alternative.",
        canonical_path="connections.html",
        body=body,
        current="connections.html",
        page="connections",
    )


def graph_payload(corpus: dict[str, Any]) -> dict[str, Any]:
    known = corpus.get("_known") or {}
    nodes = []
    seen = set()
    for row in corpus.get("connections") or []:
        for ident in (row["from"], row["to"]):
            if ident in seen:
                continue
            seen.add(ident)
            item = known.get(ident) or {}
            nodes.append({"id": ident, "title": item.get("title") or ident, "kind": item.get("kind") or ident.split(":")[0]})
    nodes.sort(key=lambda item: item["id"])
    edges = [
        {
            "from": row["from"],
            "type": row["type"],
            "to": row["to"],
            "rationale": row.get("rationale") or "",
            "locator": row.get("locator") or "",
        }
        for row in sorted(corpus.get("connections") or [], key=lambda item: (item["from"], item["type"], item["to"]))
    ]
    return {"nodes": nodes, "edges": edges}


def search_rows(corpus: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for book in corpus["books"]:
        rows.append({
            "id": book["id"],
            "type": "book",
            "title": book["title"],
            "href": f"book/{book['slug']}.html",
            "summary": ", ".join(book["authors"]),
        })
    for paper in corpus["papers"]:
        rows.append({
            "id": paper["id"],
            "type": "paper",
            "title": paper["title"],
            "href": f"paper/{paper['slug']}.html",
            "summary": paper.get("abstract") or paper["journal"],
        })
    for note in corpus["notes"]:
        rows.append({
            "id": note["id"],
            "type": "note",
            "title": note["title"],
            "href": f"note/{note['slug']}.html",
            "summary": note["abstract"],
        })
    for hypothesis in corpus["hypotheses"]:
        rows.append({
            "id": hypothesis["id"],
            "type": "hypothesis",
            "title": hypothesis["title"],
            "href": f"hypothesis/{hypothesis['slug']}.html",
            "summary": hypothesis["description"],
        })
    rows.sort(key=lambda item: (item["type"], item["title"]))
    return rows


def write_research_site(dash: Path, corpus: dict[str, Any]) -> None:
    (dash / "reading-room.html").write_text(render_reading_room(corpus), encoding="utf-8")
    (dash / "library.html").write_text(render_library(corpus), encoding="utf-8")
    (dash / "research-methodology.html").write_text(render_methodology(corpus), encoding="utf-8")
    (dash / "papers.html").write_text(render_papers(corpus), encoding="utf-8")
    (dash / "field-notes.html").write_text(render_field_notes(corpus), encoding="utf-8")
    (dash / "phenomenology.html").write_text(render_phenomenology(corpus), encoding="utf-8")
    (dash / "hypotheses.html").write_text(render_hypotheses(corpus), encoding="utf-8")
    (dash / "connections.html").write_text(render_connections(corpus), encoding="utf-8")
    for folder, writer, records in (
        ("book", render_book, corpus["books"]),
        ("paper", render_paper, corpus["papers"]),
        ("note", render_note, corpus["notes"]),
        ("hypothesis", render_hypothesis, corpus["hypotheses"]),
    ):
        out = dash / folder
        if out.exists():
            for old in out.glob("*.html"):
                old.unlink()
        out.mkdir(parents=True, exist_ok=True)
        for record in records:
            (out / f"{record['slug']}.html").write_text(writer(record, corpus), encoding="utf-8")
    data = dash / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "graph.json").write_text(json.dumps(graph_payload(corpus), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (data / "research-search.json").write_text(json.dumps(search_rows(corpus), ensure_ascii=False), encoding="utf-8")
    (data / "research-compare.json").write_text(
        json.dumps(
            {
                "observations": [
                    {"id": obs["id"], "slug": obs["slug"], "statement": obs["statement"], "source_id": obs["source_id"], "locator": obs["locator"]}
                    for obs in corpus["observations"]
                ],
                "hypotheses": [
                    {
                        "id": item["id"],
                        "title": item["title"],
                        "kind": item["kind"],
                        "kind_label": _label_map(corpus["taxonomy"]["hypothesis_kinds"]).get(item["kind"], item["kind"]),
                        "readings": item.get("observation_readings") or {},
                    }
                    for item in corpus["hypotheses"]
                ],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


def attach_archive_hrefs(corpus: dict[str, Any]) -> None:
    known = corpus.get("_known") or {}
    for book in corpus["books"]:
        known[book["id"]] = {"id": book["id"], "title": book["title"], "href": f"book/{book['slug']}.html", "kind": "book"}
    for paper in corpus["papers"]:
        known[paper["id"]] = {"id": paper["id"], "title": paper["title"], "href": f"paper/{paper['slug']}.html", "kind": "paper"}
    for note in corpus["notes"]:
        known[note["id"]] = {"id": note["id"], "title": note["title"], "href": f"note/{note['slug']}.html", "kind": "note"}
    for hypothesis in corpus["hypotheses"]:
        known[hypothesis["id"]] = {
            "id": hypothesis["id"],
            "title": hypothesis["title"],
            "href": f"hypothesis/{hypothesis['slug']}.html",
            "kind": "hypothesis",
        }
    for observation in corpus["observations"]:
        known[observation["id"]] = {
            "id": observation["id"],
            "title": observation["statement"],
            "href": f"phenomenology.html#{observation['slug']}",
            "kind": "observation",
        }
    corpus["_known"] = known
