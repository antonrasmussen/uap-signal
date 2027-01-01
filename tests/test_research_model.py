import json
from pathlib import Path

import pytest

from dashboard.build import attach_anchors, report_paths
from dashboard.parser import parse_report
from dashboard.render import assign_document_pages
from dashboard.research_model import ResearchError, archive_ids, load_research, reverse_links, validate_research

ROOT = Path(__file__).resolve().parents[1]


def _archive():
    documents = []
    for path in report_paths():
        release_id = path.name.split("release-")[1][:2]
        report = parse_report(path, release_id)
        used: set[str] = set()
        attach_anchors(report["documents"], used)
        documents.extend(report["documents"])
    assign_document_pages(documents)
    cases = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((ROOT / "cases").glob("*.json"))]
    plates = json.loads((ROOT / "reconstructions" / "plates.json").read_text(encoding="utf-8"))
    return archive_ids(cases, documents, plates)


def test_twenty_four_books_once_in_phase_and_order():
    corpus = load_research(ROOT / "research")
    validate_research(corpus, _archive())
    books = corpus["books"]
    assert len(books) == 24
    assert sorted(book["reading_order"] for book in books) == list(range(1, 25))
    assert all(book["reading_status"] == "planned" for book in books)
    counts = {}
    for book in books:
        counts[book["phase"]] = counts.get(book["phase"], 0) + 1
    assert counts == {1: 4, 2: 4, 3: 3, 4: 5, 5: 4, 6: 2, 7: 2}


def test_duplicate_book_id_fails(tmp_path):
    corpus = load_research(ROOT / "research")
    clone = dict(corpus["books"][0])
    clone["_path"] = ROOT / "research" / "books" / "clone.json"
    corpus["books"].append(clone)
    with pytest.raises(ResearchError):
        validate_research(corpus, _archive())


def test_connections_resolve_and_reverse():
    corpus = load_research(ROOT / "research")
    validated = validate_research(corpus, _archive())
    reverse = validated["reverse"]
    for row in corpus["connections"]:
        assert any(item["to"] == row["to"] and not item.get("reverse") for item in reverse[row["from"]])
        assert any(item["from"] == row["from"] and item.get("reverse") for item in reverse[row["to"]])
    generated = reverse_links(corpus["connections"])
    assert generated["case:washington-1952"]


def test_unpublished_note_cannot_enter_research(tmp_path):
    corpus = load_research(ROOT / "research")
    corpus["notes"].append(
        {
            "id": "note:secret-draft",
            "slug": "secret-draft",
            "title": "Secret",
            "published": None,
            "status": "draft",
            "approved_by": "",
            "approved_on": "",
            "author": "Owner",
            "abstract": "No",
            "updated": "2027-01-01",
            "_body": "PRIVATE-MARKER-NOTE",
            "_path": tmp_path / "secret-draft.json",
        }
    )
    with pytest.raises(ResearchError, match="unpublished"):
        validate_research(corpus, _archive())
