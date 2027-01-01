import json
from pathlib import Path

from dashboard.build import main
from dashboard.check import check_site

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"


def test_research_pages_and_library():
    main()
    home = (DASH / "index.html").read_text(encoding="utf-8")
    assert "Reading Room" in home
    assert home.index("Latest issue") < home.index("reading-room-home")
    library = (DASH / "library.html").read_text(encoding="utf-8")
    assert library.count('class="book-card"') == 24
    assert "Planned" in library
    book = (DASH / "book" / "the-report-on-unidentified-flying-objects.html").read_text(encoding="utf-8")
    assert "Edition not confirmed" in book
    assert "Exploratory research" in book
    assert "../library.html" in book
    methodology = (DASH / "research-methodology.html").read_text(encoding="utf-8")
    assert "Not yet reviewed" in methodology
    matrix = (DASH / "phenomenology.html").read_text(encoding="utf-8")
    assert "Not yet reviewed" in matrix
    assert "Fear" in matrix and "Paralysis" in matrix
    hypotheses = (DASH / "hypotheses.html").read_text(encoding="utf-8")
    assert "No probability or confidence score is assigned" in hypotheses
    assert "confidence:" not in hypotheses.lower()
    assert "score:" not in hypotheses.lower()
    connections = (DASH / "connections.html").read_text(encoding="utf-8")
    assert "washington-1952" in connections
    washington = (DASH / "case" / "washington-1952.html").read_text(encoding="utf-8")
    assert "Still open" in washington
    assert "Related research" in washington
    assert "Reading Room" in washington
    case_json = json.loads((ROOT / "cases" / "washington-1952.json").read_text(encoding="utf-8"))
    assert case_json["status"] == "still_open"
    search = json.loads((DASH / "data" / "search.json").read_text(encoding="utf-8"))
    assert search and "id" in search[0]
    research_search = json.loads((DASH / "data" / "research-search.json").read_text(encoding="utf-8"))
    assert any(row["type"] == "book" for row in research_search)
    graph = json.loads((DASH / "data" / "graph.json").read_text(encoding="utf-8"))
    assert graph["edges"]
    draft = "Was It Responding"
    for path in DASH.rglob("*"):
        if path.suffix in {".html", ".json"}:
            assert draft not in path.read_text(encoding="utf-8")
    assert check_site(DASH) == []


def test_build_twice_is_stable():
    main()
    first = (DASH / "data" / "graph.json").read_text(encoding="utf-8")
    library = (DASH / "library.html").read_text(encoding="utf-8")
    main()
    assert (DASH / "data" / "graph.json").read_text(encoding="utf-8") == first
    assert (DASH / "library.html").read_text(encoding="utf-8") == library


def test_search_cap_keeps_radar_research_hit():
    main()
    search = json.loads((DASH / "data" / "search.json").read_text(encoding="utf-8"))
    research = json.loads((DASH / "data" / "research-search.json").read_text(encoding="utf-8"))
    query = "radar"
    documents = []
    for row in search:
        hay = " ".join(
            [row.get("id", ""), row.get("title", ""), row.get("place", ""), row.get("date", ""), row.get("summary", "")]
            + list(row.get("claims") or [])
        ).lower()
        if query in hay:
            documents.append(row)
    extra = []
    for row in research:
        hay = " ".join([row.get("id", ""), row.get("title", ""), row.get("summary", ""), row.get("type", "")]).lower()
        if query in hay:
            extra.append(row)
    assert len(documents) > 40
    assert any(row["id"] == "hypothesis:conventional-physical-explanations" for row in extra)
    app_js = (DASH / "assets" / "app.js").read_text(encoding="utf-8")
    assert "function capSearchHits(documents, extra, selected)" in app_js
    assert "documents.concat(extra).slice(0, 40)" in app_js
    assert "const research = extra.slice(0, 39);" in app_js
    research_slots = extra[:39]
    room = max(1, 40 - len(research_slots))
    hits = documents[:room] + research_slots
    assert len(hits) == 40
    assert any(row["id"] == "hypothesis:conventional-physical-explanations" for row in hits)
    broad = research[:44]
    mixed = documents[: max(1, 40 - min(len(broad), 39))] + broad[:39]
    assert any(row in documents for row in mixed)
    assert any(row in research for row in mixed)
    document_only = (documents + extra)[:40]
    assert len(document_only) == 40
    assert all("type" not in row or row.get("type") == "document" for row in document_only[: len(documents[:40])])


def test_gallery_and_locator_named_document_reverse_links():
    main()
    gallery = (DASH / "reconstructions.html").read_text(encoding="utf-8")
    assert "Related research" in gallery
    assert "washington-1952" in gallery
    assert "Hypothetical reconstruction of a reported description." in gallery
    d192 = (DASH / "document" / "dow-uap-d192.html").read_text(encoding="utf-8")
    assert "Related research" in d192
    assert "kearney-1957" in d192 or "Kearney" in d192
    cia = (DASH / "document" / "cia-uap-d022.html").read_text(encoding="utf-8")
    assert "Related research" in cia
    assert "puerto-rico-1964" in cia or "Puerto Rico" in cia
    nasa = (DASH / "document" / "nasa-uap-d022.html").read_text(encoding="utf-8")
    assert "CIA-UAP-D022 PDF p.4" not in nasa
    washington = (DASH / "case" / "washington-1952.html").read_text(encoding="utf-8")
    assert "Still open" in washington
    for label in ("DOW-UAP-D215", "DOW-UAP-D216", "DOW-UAP-D225", "DOW-UAP-D267"):
        assert label in washington
    matrix = (DASH / "phenomenology.html").read_text(encoding="utf-8")
    assert "Insufficient evidence" in matrix
    assert "does not tie fear to the near-death subgroup" in matrix
    assert "does not record a military observer" in matrix
    assert "does not record a military radar source" in matrix
    luminous = matrix.split('id="military-observations-luminous-objects"', 1)[1].split("</section>", 1)[0]
    radar = matrix.split('id="military-observations-instrumental-evidence"', 1)[1].split("</section>", 1)[0]
    assert "Status: Insufficient evidence" in luminous
    assert "Status: Insufficient evidence" in radar
    assert "Status: Documented presence" not in luminous
    assert "Status: Documented presence" not in radar
    room = (DASH / "reading-room.html").read_text(encoding="utf-8")
    assert "Recent additions" in room
    recent = room.split("Recent additions", 1)[1].split("</section>", 1)[0]
    assert "· Paper</li>" in recent
    assert "· Book</li>" in recent
    assert recent.count("<li>") == 8
    research_js = (DASH / "assets" / "research.js").read_text(encoding="utf-8")
    assert "if (rel && item.dataset.type !== rel) return;" in research_js


def test_recent_additions_keep_same_day_papers_and_newer_dates():
    from dashboard.research_render import recent_addition_items

    books = [
        {"slug": f"book-{index}", "title": f"Book {index}", "reading_order": index, "updated": "2027-01-01"}
        for index in range(1, 10)
    ]
    papers = [
        {"slug": f"paper-{index}", "title": f"Paper {index}", "updated": "2027-01-01"}
        for index in range(1, 5)
    ]
    same_day = recent_addition_items(books, papers, [])
    assert len(same_day) == 8
    assert any("· Paper</li>" in item for item in same_day)
    assert any("· Book</li>" in item for item in same_day)
    assert "Book 1" not in "".join(same_day)

    newer_book = recent_addition_items(
        [{"slug": "new-book", "title": "New Book", "reading_order": 1, "updated": "2027-01-02"}],
        papers,
        [],
    )
    assert "New Book" in newer_book[0]
    assert "· Paper</li>" in "".join(newer_book[1:])
