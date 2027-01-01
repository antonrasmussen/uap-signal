"""Load and validate Reading Room research content. Standard library only."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from dashboard.cases import contains_street_address
from dashboard.display import PRIVATE_NAMES

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ID_RE = re.compile(r"^[a-z]+:[A-Za-z0-9._:-]+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISBN_RE = re.compile(r"^(?:\d{9}[\dXx]|\d{13})$")
PDF_PAGE_RE = re.compile(r"PDF p\.(\d+)")
COVERAGE_RANK = {"full_text": 4, "partial_text": 3, "catalog_only": 2, "unavailable": 1}

BOOK_REQUIRED = (
    "id",
    "slug",
    "title",
    "authors",
    "phase",
    "reading_order",
    "topics",
    "source_category",
    "reading_status",
    "updated",
)
PAPER_REQUIRED = ("id", "slug", "title", "authors", "year", "journal", "review_status", "updated")
REVIEW_STATUSES = {"abstract_only", "full_text_read"}
NOTE_REQUIRED = (
    "id",
    "slug",
    "title",
    "published",
    "status",
    "approved_by",
    "approved_on",
    "author",
    "abstract",
    "updated",
)
HYPOTHESIS_REQUIRED = ("id", "slug", "title", "kind", "status", "description", "updated")
OBSERVATION_REQUIRED = (
    "id",
    "slug",
    "statement",
    "reported",
    "source_id",
    "locator",
    "evidence_type",
    "lineage",
    "updated",
)
CELL_STATUSES = {
    "documented_presence",
    "documented_absence",
    "mixed_findings",
    "insufficient_evidence",
    "not_applicable",
}
POPULATED_CELL_STATUSES = {"documented_presence", "documented_absence", "mixed_findings"}
REASON_CELL_STATUSES = {"insufficient_evidence", "not_applicable"}


class ResearchError(ValueError):
    """Research content failed validation."""


def slugify(value: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip()).strip("-").lower()
    return base or "item"


def author_id(name: str) -> str:
    return f"author:{slugify(name)}"


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ResearchError(f"{path.name}: invalid JSON ({exc})") from exc


def _load_records(folder: Path) -> list[dict[str, Any]]:
    if not folder.is_dir():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        record = _read_json(path)
        if not isinstance(record, dict):
            raise ResearchError(f"{path.name}: expected an object")
        record["_path"] = path
        records.append(record)
    return records


def load_research(research_dir: Path) -> dict[str, Any]:
    if not research_dir.is_dir():
        raise ResearchError(f"missing research directory: {research_dir}")
    notes = []
    notes_dir = research_dir / "notes"
    if notes_dir.is_dir():
        for path in sorted(notes_dir.glob("*.json")):
            record = _read_json(path)
            if not isinstance(record, dict):
                raise ResearchError(f"{path.name}: expected an object")
            body_path = notes_dir / f"{path.stem}.md"
            if not body_path.is_file():
                raise ResearchError(f"{path.name}: missing Markdown body {body_path.name}")
            record["_path"] = path
            record["_body"] = body_path.read_text(encoding="utf-8")
            notes.append(record)
        markdown_stems = {path.stem for path in notes_dir.glob("*.md")}
        json_stems = {path.stem for path in notes_dir.glob("*.json")}
        extra = sorted(markdown_stems - json_stems)
        if extra:
            raise ResearchError(f"Markdown notes without metadata: {', '.join(extra)}")
    locations_path = research_dir / "locations.json"
    locations = _read_json(locations_path) if locations_path.is_file() else []
    return {
        "taxonomy": _read_json(research_dir / "taxonomy.json"),
        "questions": _read_json(research_dir / "questions.json"),
        "connections": _read_json(research_dir / "connections.json"),
        "lineages": _read_json(research_dir / "lineages.json"),
        "locations": locations,
        "books": _load_records(research_dir / "books"),
        "papers": _load_records(research_dir / "papers"),
        "notes": notes,
        "observations": _load_records(research_dir / "observations"),
        "cells": _load_records(research_dir / "cells"),
        "hypotheses": _load_records(research_dir / "hypotheses"),
    }


def _require(record: dict[str, Any], fields: tuple[str, ...], label: str) -> None:
    for field in fields:
        if field not in record or record[field] in (None, "", []):
            raise ResearchError(f"{label}: missing {field}")


def _check_slug(record: dict[str, Any], label: str) -> None:
    slug = str(record.get("slug") or "")
    if not SLUG_RE.match(slug):
        raise ResearchError(f"{label}: bad slug {slug!r}")
    path = record.get("_path")
    if path and path.stem != slug:
        raise ResearchError(f"{label}: filename does not match slug {slug}")


def _check_id(record: dict[str, Any], prefix: str, label: str) -> None:
    ident = str(record.get("id") or "")
    if not ident.startswith(prefix) or not ID_RE.match(ident):
        raise ResearchError(f"{label}: bad id {ident!r}")
    if ident.split(":", 1)[1] != record.get("slug"):
        raise ResearchError(f"{label}: id must end with the slug")


def _check_date(value: Any, label: str) -> None:
    if not DATE_RE.match(str(value or "")):
        raise ResearchError(f"{label}: bad date {value!r}")


def _isbn_ok(value: str) -> bool:
    compact = re.sub(r"[^0-9Xx]", "", value)
    return bool(ISBN_RE.match(compact))


def _flatten_published(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        parts: list[str] = []
        for key, item in value.items():
            if str(key).startswith("_"):
                continue
            parts.extend(_flatten_published(item))
        return parts
    if isinstance(value, list):
        parts = []
        for item in value:
            parts.extend(_flatten_published(item))
        return parts
    return []


def _published_text(record: dict[str, Any], *, nested: bool = False) -> str:
    if nested:
        parts = _flatten_published(record)
    else:
        parts = []
        for key, value in record.items():
            if key.startswith("_"):
                continue
            if isinstance(value, str):
                parts.append(value)
            elif isinstance(value, list):
                parts.extend(str(item) for item in value if not isinstance(item, dict))
    if record.get("_body"):
        parts.append(str(record["_body"]))
    return " ".join(parts)


def _withheld_needles() -> list[str]:
    needles = []
    for pairs in PRIVATE_NAMES.values():
        for needle, _replacement in pairs:
            if needle:
                needles.append(needle)
    return needles


def _check_privacy(record: dict[str, Any], label: str, *, all_names: bool = False) -> None:
    text = _published_text(record, nested=all_names)
    if contains_street_address(text):
        raise ResearchError(f"{label}: street address is not allowed")
    if all_names:
        for needle in _withheld_needles():
            if needle in text:
                raise ResearchError(f"{label}: withheld name is not allowed")
        return
    linked = []
    for key in ("related_documents", "source_id"):
        value = record.get(key)
        if isinstance(value, str) and value.startswith("doc:"):
            linked.append(value.split(":", 1)[1])
        elif isinstance(value, list):
            linked.extend(str(item).split(":", 1)[-1] for item in value)
    for document_id in linked:
        for needle, _replacement in PRIVATE_NAMES.get(document_id, []):
            if needle and needle in text:
                raise ResearchError(f"{label}: withheld name from {document_id}")


def locator_names_document(locator: str, label: str) -> bool:
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(label)}(?![A-Za-z0-9])", locator or ""))


def _named_documents(locator: str, known: dict[str, dict[str, Any]]) -> list[str]:
    labels = []
    for ident, record in known.items():
        if record.get("kind") != "document":
            continue
        document_label = ident.split(":", 1)[1]
        if locator_names_document(locator, document_label):
            labels.append(document_label)
    return labels


def _check_locator_pages(
    locator: str,
    target_ident: str,
    known: dict[str, dict[str, Any]],
    label: str,
) -> None:
    match = PDF_PAGE_RE.search(locator or "")
    if not match:
        return
    page = int(match.group(1))
    target = known.get(target_ident) or {}
    if target.get("kind") == "document":
        pages = set(target.get("pages") or [])
        if page not in pages:
            raise ResearchError(f"{label}: PDF p.{page} was not examined in {target_ident}")
        return
    named = _named_documents(locator, known)
    if not named:
        raise ResearchError(f"{label}: PDF page cite must name the document")
    for document_label in named:
        document = known.get(f"doc:{document_label}") or {}
        pages = set(document.get("pages") or [])
        if page not in pages:
            raise ResearchError(f"{label}: PDF p.{page} was not examined in doc:{document_label}")


def _index_ids(records: list[dict[str, Any]], label: str) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    slugs: set[str] = set()
    for record in records:
        ident = record["id"]
        if ident in found:
            raise ResearchError(f"duplicate id {ident}")
        if record["slug"] in slugs:
            raise ResearchError(f"duplicate {label} slug {record['slug']}")
        found[ident] = record
        slugs.add(record["slug"])
    return found


def archive_ids(
    cases: list[dict[str, Any]],
    documents: list[dict[str, Any]],
    plates: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for case in cases:
        found[f"case:{case['slug']}"] = {
            "id": f"case:{case['slug']}",
            "title": case["title"],
            "href": f"case/{case['slug']}.html",
            "kind": "case",
        }
    chosen: dict[str, dict[str, Any]] = {}
    for doc in documents:
        label = doc["listing_label"]
        current = chosen.get(label)
        if current and COVERAGE_RANK.get(current.get("coverage"), 0) >= COVERAGE_RANK.get(doc.get("coverage"), 0):
            continue
        chosen[label] = doc
    for doc in chosen.values():
        label = doc["listing_label"]
        href = doc.get("document_href") or f"document/{slugify(label)}.html"
        found[f"doc:{label}"] = {
            "id": f"doc:{label}",
            "title": doc.get("title") or label,
            "href": href,
            "kind": "document",
            "pages": set(doc.get("pages_examined_pages") or []),
        }
    for plate in plates:
        found[f"plate:{plate['id']}"] = {
            "id": f"plate:{plate['id']}",
            "title": plate.get("title") or plate["id"],
            "href": f"reconstructions.html#{plate['id']}",
            "kind": "plate",
        }
    return found


def reverse_links(connections: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    reverse: dict[str, list[dict[str, Any]]] = {}
    for row in connections:
        reverse.setdefault(row["to"], []).append(
            {
                "from": row["from"],
                "type": row["type"],
                "to": row["to"],
                "rationale": row.get("rationale") or "",
                "locator": row.get("locator") or "",
                "reverse": True,
            }
        )
        reverse.setdefault(row["from"], []).append({**row, "reverse": False})
    for ident in reverse:
        reverse[ident] = sorted(
            reverse[ident],
            key=lambda item: (item["type"], item["to"] if not item.get("reverse") else item["from"], item.get("locator") or ""),
        )
    return reverse


def validate_research(
    corpus: dict[str, Any],
    archive: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    taxonomy = corpus["taxonomy"]
    questions = corpus["questions"]
    if not isinstance(taxonomy, dict) or not isinstance(questions, dict):
        raise ResearchError("taxonomy.json and questions.json must be objects")
    phases = {int(item["id"]): item for item in taxonomy.get("phases") or []}
    if sorted(phases) != list(range(1, 8)):
        raise ResearchError("taxonomy must define phases 1 through 7")
    source_categories = {item["id"] for item in taxonomy.get("source_categories") or []}
    topics = {item["id"] for item in taxonomy.get("topics") or []}
    statuses = {item["id"] for item in taxonomy.get("reading_statuses") or []}
    evidence_types = {item["id"] for item in taxonomy.get("evidence_types") or []}
    relationship_types = {item["id"] for item in taxonomy.get("relationship_types") or []}
    hypothesis_kinds = {item["id"] for item in taxonomy.get("hypothesis_kinds") or []}
    experiences = {item["id"] for item in taxonomy.get("experiences") or []}
    characteristics = {item["id"] for item in taxonomy.get("characteristics") or []}
    if "planned" not in statuses:
        raise ResearchError("reading statuses must include planned")

    books = corpus["books"]
    if len(books) != 24:
        raise ResearchError(f"expected 24 books, found {len(books)}")
    orders = []
    for book in books:
        label = book.get("_path").name if book.get("_path") else book.get("slug")
        _require(book, BOOK_REQUIRED, str(label))
        _check_slug(book, str(label))
        _check_id(book, "book:", str(label))
        _check_date(book["updated"], str(label))
        if int(book["phase"]) not in phases:
            raise ResearchError(f"{label}: unknown phase {book['phase']}")
        if book["source_category"] not in source_categories:
            raise ResearchError(f"{label}: unknown source category")
        if book["reading_status"] not in statuses:
            raise ResearchError(f"{label}: unknown reading status")
        if book["reading_status"] != "planned":
            raise ResearchError(f"{label}: public reading status must stay planned until published otherwise")
        for topic in book["topics"]:
            if topic not in topics:
                raise ResearchError(f"{label}: unknown topic {topic}")
        edition = book.get("edition") or {}
        if edition.get("isbn") and not _isbn_ok(str(edition["isbn"])):
            raise ResearchError(f"{label}: bad ISBN")
        if edition.get("isbn") and not edition.get("confirmed_by_owner"):
            # Catalog ISBNs may be recorded, but the page must not treat them as the owner's copy.
            pass
        cover = book.get("cover")
        if cover and not (cover.get("image") and cover.get("rights")):
            raise ResearchError(f"{label}: cover requires an image and a rights statement")
        sources = book.get("bibliographic_sources") or {}
        if not isinstance(sources, dict):
            raise ResearchError(f"{label}: bibliographic_sources must be an object")
        for field in ("title", "authors", "first_published"):
            if book.get(field) not in (None, "", []) and not str(sources.get(field) or "").startswith(("http://", "https://")):
                raise ResearchError(f"{label}: {field} needs a bibliographic source URL")
        _check_privacy(book, str(label))
        orders.append(int(book["reading_order"]))
    if sorted(orders) != list(range(1, 25)):
        raise ResearchError("reading order must be 1 through 24 with no gaps or duplicates")
    phase_orders: dict[int, list[int]] = {}
    for book in books:
        phase_orders.setdefault(int(book["phase"]), []).append(int(book["reading_order"]))
    expected_phase_counts = {1: 4, 2: 4, 3: 3, 4: 5, 5: 4, 6: 2, 7: 2}
    for phase, count in expected_phase_counts.items():
        if len(phase_orders.get(phase, [])) != count:
            raise ResearchError(f"phase {phase} must contain {count} books")

    papers = corpus["papers"]
    for paper in papers:
        label = paper.get("_path").name if paper.get("_path") else paper.get("slug")
        _require(paper, PAPER_REQUIRED, str(label))
        _check_slug(paper, str(label))
        _check_id(paper, "paper:", str(label))
        _check_date(paper["updated"], str(label))
        if paper["review_status"] not in REVIEW_STATUSES:
            raise ResearchError(f"{label}: review_status must be abstract_only or full_text_read")
        if not (paper.get("doi") or paper.get("pubmed") or paper.get("url")):
            raise ResearchError(f"{label}: paper needs a DOI, PubMed ID, or publisher URL")
        _check_privacy(paper, str(label))

    notes = corpus["notes"]
    for note in notes:
        label = note.get("_path").name if note.get("_path") else note.get("slug")
        if note.get("status") != "published" or not note.get("published"):
            raise ResearchError(f"{label}: unpublished notes cannot enter research/")
        _require(note, NOTE_REQUIRED, str(label))
        _check_slug(note, str(label))
        _check_id(note, "note:", str(label))
        _check_date(note["approved_on"], str(label))
        _check_date(note["published"], str(label))
        _check_date(note["updated"], str(label))
        _check_privacy(note, str(label))

    hypotheses = corpus["hypotheses"]
    for hypothesis in hypotheses:
        label = hypothesis.get("_path").name if hypothesis.get("_path") else hypothesis.get("slug")
        _require(hypothesis, HYPOTHESIS_REQUIRED, str(label))
        _check_slug(hypothesis, str(label))
        _check_id(hypothesis, "hypothesis:", str(label))
        if hypothesis["kind"] not in hypothesis_kinds:
            raise ResearchError(f"{label}: unknown hypothesis kind")
        if "probability" in hypothesis or "confidence" in hypothesis or "score" in hypothesis:
            raise ResearchError(f"{label}: hypotheses cannot carry scores")
        _check_date(hypothesis["updated"], str(label))
        _check_privacy(hypothesis, str(label))

    observations = corpus["observations"]
    lineages = {item["id"]: item for item in corpus.get("lineages") or []}
    for lineage in corpus.get("lineages") or []:
        if not str(lineage.get("id") or "").startswith("lineage:"):
            raise ResearchError(f"bad lineage id {lineage.get('id')}")
    for observation in observations:
        label = observation.get("_path").name if observation.get("_path") else observation.get("slug")
        _require(observation, OBSERVATION_REQUIRED, str(label))
        _check_slug(observation, str(label))
        _check_id(observation, "observation:", str(label))
        if observation["evidence_type"] not in evidence_types:
            raise ResearchError(f"{label}: unknown evidence type")
        if observation["lineage"] not in lineages:
            raise ResearchError(f"{label}: unknown lineage {observation['lineage']}")
        _check_date(observation["updated"], str(label))
        _check_privacy(observation, str(label))

    cells = corpus["cells"]
    seen_cells: set[tuple[str, str]] = set()
    observation_ids = {item["id"] for item in observations}
    for cell in cells:
        label = cell.get("_path").name if cell.get("_path") else cell.get("slug")
        _require(cell, ("id", "slug", "experience", "characteristic", "status"), str(label))
        _check_slug(cell, str(label))
        if cell["experience"] not in experiences:
            raise ResearchError(f"{label}: unknown experience")
        if cell["characteristic"] not in characteristics:
            raise ResearchError(f"{label}: unknown characteristic")
        if cell["status"] not in CELL_STATUSES:
            raise ResearchError(f"{label}: unknown cell status")
        key = (cell["experience"], cell["characteristic"])
        if key in seen_cells:
            raise ResearchError(f"{label}: duplicate matrix cell")
        seen_cells.add(key)
        observation_refs = list(cell.get("observations") or [])
        if cell["status"] in POPULATED_CELL_STATUSES and not observation_refs:
            raise ResearchError(f"{label}: populated cell needs an observation")
        if cell["status"] in REASON_CELL_STATUSES and not str(cell.get("reason") or "").strip():
            raise ResearchError(f"{label}: {cell['status']} needs a reason")
        for ref in observation_refs:
            if ref not in observation_ids:
                raise ResearchError(f"{label}: unknown observation {ref}")
        _check_privacy(cell, str(label), all_names=True)

    book_ids = _index_ids(books, "book")
    paper_ids = _index_ids(papers, "paper")
    note_ids = _index_ids(notes, "note")
    hypothesis_ids = _index_ids(hypotheses, "hypothesis")
    observation_map = _index_ids(observations, "observation")
    _index_ids(cells, "cell")

    known = {}
    known.update(book_ids)
    known.update(paper_ids)
    known.update(note_ids)
    known.update(hypothesis_ids)
    known.update(observation_map)
    for book in books:
        for name in book["authors"]:
            known[author_id(name)] = {"id": author_id(name), "title": name, "kind": "author"}
    for paper in papers:
        for name in paper["authors"]:
            known[author_id(name)] = {"id": author_id(name), "title": name, "kind": "author"}
    for experience in taxonomy.get("experiences") or []:
        known[f"experience:{experience['id']}"] = {
            "id": f"experience:{experience['id']}",
            "title": experience["label"],
            "kind": "experience",
        }
    for characteristic in taxonomy.get("characteristics") or []:
        known[f"characteristic:{characteristic['id']}"] = {
            "id": f"characteristic:{characteristic['id']}",
            "title": characteristic["label"],
            "kind": "characteristic",
        }
    for lineage in corpus.get("lineages") or []:
        known[lineage["id"]] = {"id": lineage["id"], "title": lineage.get("label") or lineage["id"], "kind": "lineage"}
    for location in corpus.get("locations") or []:
        ident = location.get("id") or ""
        if not ident.startswith("location:"):
            raise ResearchError(f"bad location id {ident}")
        known[ident] = {"id": ident, "title": location.get("name") or ident, "kind": "location"}
    if archive:
        known.update(archive)
    for location in corpus.get("locations") or []:
        ident = location.get("id") or ""
        for ref in location.get("related") or []:
            if ref not in known:
                raise ResearchError(f"{ident}: unknown related id {ref}")

    connections = corpus.get("connections") or []
    if not isinstance(connections, list):
        raise ResearchError("connections.json must be a list")
    seen_edges: set[tuple[str, str, str]] = set()
    for index, row in enumerate(connections, start=1):
        label = f"connection {index}"
        for field in ("from", "type", "to", "rationale"):
            if not str(row.get(field) or "").strip():
                raise ResearchError(f"{label}: missing {field}")
        if row["type"] not in relationship_types:
            raise ResearchError(f"{label}: unknown relationship {row['type']}")
        if row["from"] not in known:
            raise ResearchError(f"{label}: unknown source {row['from']}")
        if row["to"] not in known:
            raise ResearchError(f"{label}: unknown target {row['to']}")
        edge = (row["from"], row["type"], row["to"])
        if edge in seen_edges:
            raise ResearchError(f"{label}: duplicate connection")
        seen_edges.add(edge)
        locator = str(row.get("locator") or "")
        _check_locator_pages(locator, row["to"], known, label)
        _check_privacy(row, label, all_names=True)

    for observation in observations:
        source = observation["source_id"]
        if source not in known:
            raise ResearchError(f"{observation['slug']}: unknown source {source}")
        locator = str(observation.get("locator") or "")
        _check_locator_pages(locator, source, known, str(observation["slug"]))

    related_fields = (
        "related_books",
        "related_papers",
        "related_documents",
        "related_cases",
        "related_hypotheses",
        "related_notes",
    )
    for record in books + papers + notes + hypotheses:
        label = record.get("slug")
        for field in related_fields:
            for ref in record.get(field) or []:
                if ref not in known:
                    raise ResearchError(f"{label}: unknown related id {ref}")

    featured = questions.get("featured") or {}
    if not featured.get("text"):
        raise ResearchError("questions.json needs a featured question")
    _check_privacy(taxonomy, "taxonomy.json", all_names=True)
    _check_privacy(questions, "questions.json", all_names=True)
    for location in corpus.get("locations") or []:
        _check_privacy(location, str(location.get("id") or "location"), all_names=True)
    for lineage in corpus.get("lineages") or []:
        _check_privacy(lineage, str(lineage.get("id") or "lineage"), all_names=True)

    return {
        "known": known,
        "reverse": reverse_links(connections),
        "phases": phases,
        "books_by_order": sorted(books, key=lambda item: int(item["reading_order"])),
    }
