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
