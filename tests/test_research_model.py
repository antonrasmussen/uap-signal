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


def test_repeated_document_uses_published_examined_pages():
    archive = _archive()
    pages = archive["doc:FBI-UAP-D014"]["pages"]
    assert pages == {1, 2, 3, 4, 5}
    corpus = load_research(ROOT / "research")
    corpus["connections"].append(
        {
            "from": "case:washington-1952",
            "type": "references",
            "to": "doc:FBI-UAP-D014",
            "rationale": "Page-check fixture.",
            "locator": "PDF p.5",
        }
    )
    validate_research(corpus, archive)
    corpus["connections"][-1]["locator"] = "PDF p.99"
    with pytest.raises(ResearchError, match="was not examined"):
        validate_research(corpus, archive)


def test_empty_page_set_does_not_skip_pdf_cite():
    archive = _archive()
    archive["doc:CATALOG-ONLY"] = {
        "id": "doc:CATALOG-ONLY",
        "title": "Catalog only",
        "href": "document/catalog-only.html",
        "kind": "document",
        "pages": set(),
    }
    corpus = load_research(ROOT / "research")
    corpus["connections"].append(
        {
            "from": "case:washington-1952",
            "type": "references",
            "to": "doc:CATALOG-ONLY",
            "rationale": "Empty page fixture.",
            "locator": "PDF p.1",
        }
    )
    with pytest.raises(ResearchError, match="was not examined"):
        validate_research(corpus, archive)


def test_non_document_pdf_locator_must_name_document():
    corpus = load_research(ROOT / "research")
    locators = {(row["from"], row["to"]): row["locator"] for row in corpus["connections"]}
    assert locators[("hypothesis:conventional-physical-explanations", "observation:washington-radar-returns")] == (
        "DOW-UAP-D265 PDF p.39"
    )
    assert locators[("observation:d265-ftd-mirage", "observation:washington-radar-returns")] == "DOW-UAP-D265 PDF p.117"
    assert locators[("case:washington-1952", "plate:d216-orange-disk")] == "DOW-UAP-D216 PDF p.2"
    validate_research(corpus, _archive())
    corpus["connections"][-1]["locator"] = "PDF p.39"
    with pytest.raises(ResearchError, match="must name the document"):
        validate_research(corpus, _archive())


def test_nested_book_and_hypothesis_text_is_privacy_checked():
    corpus = load_research(ROOT / "research")
    corpus["books"][0]["catalog_edition"] = dict(corpus["books"][0].get("catalog_edition") or {})
    corpus["books"][0]["catalog_edition"]["note"] = "Meet at 10 Main Street."
    with pytest.raises(ResearchError, match="street address"):
        validate_research(corpus, _archive())
    corpus = load_research(ROOT / "research")
    hypothesis = corpus["hypotheses"][0]
    readings = dict(hypothesis.get("observation_readings") or {})
    readings["observation:washington-radar-returns"] = {"label": "sourced", "text": "Meet at 10 Main Street."}
    hypothesis["observation_readings"] = readings
    with pytest.raises(ResearchError, match="street address"):
        validate_research(corpus, _archive())


def test_locator_checks_every_cited_pdf_page():
    corpus = load_research(ROOT / "research")
    corpus["connections"].append(
        {
            "from": "case:washington-1952",
            "type": "references",
            "to": "doc:FBI-UAP-D014",
            "rationale": "Multi-page fixture.",
            "locator": "PDF p.5 and PDF p.99",
        }
    )
    with pytest.raises(ResearchError, match="PDF p.99 was not examined"):
        validate_research(corpus, _archive())


def test_privacy_scans_nested_connection_and_cell_text():
    corpus = load_research(ROOT / "research")
    corpus["connections"][0]["rationale"] = "Meet at 10 Main Street after the reading."
    with pytest.raises(ResearchError, match="street address"):
        validate_research(corpus, _archive())
    corpus = load_research(ROOT / "research")
    corpus["cells"][0]["reason"] = "Wilmot is named here."
    corpus["cells"][0]["status"] = "insufficient_evidence"
    with pytest.raises(ResearchError, match="withheld name"):
        validate_research(corpus, _archive())
    corpus = load_research(ROOT / "research")
    corpus["locations"][0]["name"] = "Schmidt reading room"
    with pytest.raises(ResearchError, match="withheld name"):
        validate_research(corpus, _archive())
    corpus = load_research(ROOT / "research")
    corpus["questions"]["featured"]["text"] = "Did Mrs. Wilmot see the lights?"
    with pytest.raises(ResearchError, match="withheld name"):
        validate_research(corpus, _archive())


def test_matrix_cells_do_not_overclaim_opened_sources():
    corpus = load_research(ROOT / "research")
    cells = {cell["slug"]: cell for cell in corpus["cells"]}
    expected = {
        "near-death-experiences-fear": "does not tie fear to the near-death subgroup",
        "close-encounters-independent-witness": "not documented absence for the close-encounters category",
        "dmt-experiences-telepathic-communication": "does not establish telepathic communication",
        "dmt-experiences-transfer-of-knowledge": "reported message is not verified knowledge transfer",
        "military-observations-luminous-objects": "does not record a military observer",
        "military-observations-instrumental-evidence": "does not record a military radar source",
    }
    for slug, fragment in expected.items():
        assert cells[slug]["status"] == "insufficient_evidence"
        assert fragment in cells[slug]["reason"]
