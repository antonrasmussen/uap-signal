"""Private reading workflow and research content commands."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import typer

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard.build import attach_anchors, report_paths  # noqa: E402
from dashboard.build import main as build_dashboard  # noqa: E402
from dashboard.cases import reviewed_cases  # noqa: E402
from dashboard.parser import parse_report  # noqa: E402
from dashboard.render import assign_document_pages  # noqa: E402
from dashboard.research_model import SLUG_RE, ResearchError, archive_ids, load_research, validate_research  # noqa: E402

research_app = typer.Typer(help="Reading Room research commands.")

TEMPLATES = Path(__file__).resolve().parents[2] / "research" / "templates"


def repo_root() -> Path:
    return ROOT


def private_root() -> Path:
    override = os.environ.get("UAP_RESEARCH_PRIVATE")
    return Path(override) if override else repo_root() / "private-research"


def _git_ignores(path: Path) -> bool:
    try:
        result = subprocess.run(
            ["git", "check-ignore", "-q", str(path)],
            cwd=repo_root(),
            check=False,
            capture_output=True,
        )
    except OSError:
        return False
    return result.returncode == 0


def ensure_private_path(path: Path) -> Path:
    resolved = path.resolve()
    dash = (repo_root() / "dashboard").resolve()
    if dash in resolved.parents or resolved == dash:
        raise typer.BadParameter("private research cannot be written under dashboard/")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    if not _git_ignores(resolved) and not _git_ignores(resolved.parent):
        raise typer.BadParameter(f"{resolved} is not ignored by git")
    return resolved


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _require_slug(value: str, name: str = "slug") -> None:
    if not SLUG_RE.match(value):
        raise typer.BadParameter(f"{name} must match {SLUG_RE.pattern}")


@research_app.command("add-book")
def add_book(
    slug: str = typer.Argument(...),
    title: str = typer.Option(..., "--title"),
    author: str = typer.Option(..., "--author", help="Comma-separated author names."),
    phase: int = typer.Option(..., "--phase"),
    order: int = typer.Option(..., "--order"),
) -> None:
    """Add a planned book record. Bibliographic fields stay empty until sourced."""
    _require_slug(slug)
    path = repo_root() / "research" / "books" / f"{slug}.json"
    if path.exists():
        raise typer.BadParameter(f"{path.name} already exists")
    record = {
        "id": f"book:{slug}",
        "slug": slug,
        "title": title,
        "subtitle": "",
        "authors": [part.strip() for part in author.split(",") if part.strip()],
        "first_published": None,
        "edition": {"publisher": None, "year": None, "isbn": None, "confirmed_by_owner": False},
        "catalog_edition": {"publisher": None, "year": None, "isbn": None, "note": ""},
        "bibliographic_sources": {},
        "cover": None,
        "phase": phase,
        "reading_order": order,
        "topics": [],
        "source_category": "secondary_historical_analysis",
        "reading_status": "planned",
        "research_questions": [],
        "reading_notes": [],
        "key_claims": [],
        "supporting_evidence": [],
        "contradictory_evidence": [],
        "related_books": [],
        "related_papers": [],
        "related_documents": [],
        "related_cases": [],
        "related_hypotheses": [],
        "related_notes": [],
        "updated": date.today().isoformat(),
    }
    _write_json(path, record)
    typer.echo(f"wrote={path}")


@research_app.command("reading-note")
def reading_note(
    book: str = typer.Option(..., "--book"),
    chapter: str = typer.Option("", "--chapter"),
    page: str = typer.Option("", "--page"),
) -> None:
    """Create a private reading note from the template."""
    _require_slug(book, "book")
    template = (TEMPLATES / "reading-note.md").read_text(encoding="utf-8")
    body = (
        template.replace("{{book}}", book)
        .replace("{{chapter}}", chapter)
        .replace("{{page}}", page)
        .replace("{{date}}", date.today().isoformat())
    )
    stamp = date.today().isoformat()
    folder = private_root() / "reading-notes"
    path = folder / f"{book}-{stamp}.md"
    suffix = 2
    while path.exists():
        path = folder / f"{book}-{stamp}-{suffix}.md"
        suffix += 1
    path = ensure_private_path(path)
    path.write_text(body, encoding="utf-8")
    typer.echo(f"wrote={path}")


@research_app.command("progress")
def progress(
    book: str = typer.Option(..., "--book"),
    status: str = typer.Option(..., "--status"),
) -> None:
    """Record private reading progress. Public book status stays planned."""
    if status not in {"planned", "reading", "paused", "finished"}:
        raise typer.BadParameter("status must be planned, reading, paused, or finished")
    path = ensure_private_path(private_root() / "progress.json")
    payload = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    payload[book] = {"status": status, "updated": date.today().isoformat()}
    _write_json(path, payload)
    typer.echo(f"progress={book}:{status}")


@research_app.command("validate")
def validate() -> None:
    """Validate public research content."""
    try:
        corpus = load_research(repo_root() / "research")
        documents = []
        for path in report_paths():
            release_id = path.name.split("release-")[1][:2]
            report = parse_report(path, release_id)
            used: set[str] = set()
            attach_anchors(report["documents"], used)
            documents.extend(report["documents"])
        assign_document_pages(documents)
        plates = []
        plates_path = repo_root() / "reconstructions" / "plates.json"
        if plates_path.is_file():
            plates = json.loads(plates_path.read_text(encoding="utf-8"))
        cases = reviewed_cases(repo_root() / "cases", documents)
        validate_research(corpus, archive_ids(cases, documents, plates))
    except ResearchError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo("research=ok")


@research_app.command("build")
def build() -> None:
    """Rebuild the static site, including the Reading Room."""
    build_dashboard()


@research_app.command("add-paper")
def add_paper(
    slug: str = typer.Argument(...),
    title: str = typer.Option(..., "--title"),
    year: int = typer.Option(..., "--year"),
    journal: str = typer.Option(..., "--journal"),
    pubmed: str = typer.Option("", "--pubmed"),
    doi: str = typer.Option("", "--doi"),
) -> None:
    """Add an abstract-only paper stub. Fill findings only after opening the record."""
    _require_slug(slug)
    path = repo_root() / "research" / "papers" / f"{slug}.json"
    if path.exists():
        raise typer.BadParameter(f"{path.name} already exists")
    _write_json(
        path,
        {
            "id": f"paper:{slug}",
            "slug": slug,
            "title": title,
            "authors": ["Unknown"],
            "year": year,
            "journal": journal,
            "doi": doi,
            "pubmed": pubmed,
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pubmed}/" if pubmed else "",
            "study_design": "",
            "sample_size": None,
            "recruitment": "",
            "findings": "",
            "limitations": "",
            "confounders": "",
            "related_concepts": [],
            "related_books": [],
            "related_hypotheses": [],
            "review_status": "abstract_only",
            "abstract": "",
            "updated": date.today().isoformat(),
        },
    )
    typer.echo(f"wrote={path}")


@research_app.command("connect")
def connect(
    source: str = typer.Option(..., "--from"),
    rel: str = typer.Option(..., "--type"),
    target: str = typer.Option(..., "--to"),
    rationale: str = typer.Option(..., "--rationale"),
    locator: str = typer.Option("", "--locator"),
) -> None:
    """Add a verified connection."""
    path = repo_root() / "research" / "connections.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows.append({"from": source, "type": rel, "to": target, "rationale": rationale, "locator": locator})
    path.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    typer.echo(f"connections={len(rows)}")


@research_app.command("field-note")
def field_note(slug: str = typer.Argument(...), title: str = typer.Option(..., "--title")) -> None:
    """Create a private field-note draft. It is not published."""
    _require_slug(slug)
    template = (TEMPLATES / "field-note.md").read_text(encoding="utf-8")
    body = template.replace("{{title}}", title).replace("{{slug}}", slug).replace("{{date}}", date.today().isoformat())
    path = ensure_private_path(private_root() / "drafts" / f"{slug}.md")
    path.write_text(body, encoding="utf-8")
    meta = ensure_private_path(private_root() / "drafts" / f"{slug}.json")
    _write_json(
        meta,
        {
            "id": f"note:{slug}",
            "slug": slug,
            "title": title,
            "status": "draft",
            "published": None,
            "approved_by": "",
            "approved_on": "",
            "author": "",
            "abstract": "",
            "updated": date.today().isoformat(),
            "assistant_prepared": False,
        },
    )
    typer.echo(f"wrote={path}")


@research_app.command("publish")
def publish(
    slug: str = typer.Argument(...),
    approved_by: str = typer.Option(..., "--approved-by"),
) -> None:
    """Publish an approved private field note into research/notes."""
    _require_slug(slug)
    draft_md = private_root() / "drafts" / f"{slug}.md"
    draft_json = private_root() / "drafts" / f"{slug}.json"
    if not draft_md.is_file() or not draft_json.is_file():
        raise typer.BadParameter("draft not found in the private workspace")
    meta = json.loads(draft_json.read_text(encoding="utf-8"))
    if meta.get("assistant_prepared") and not meta.get("owner_rewritten"):
        raise typer.BadParameter("assistant-prepared drafts cannot be published until rewritten and approved")
    today = date.today().isoformat()
    meta.update(
        {
            "status": "published",
            "published": today,
            "approved_by": approved_by,
            "approved_on": today,
            "updated": today,
            "author": meta.get("author") or approved_by,
            "abstract": meta.get("abstract") or meta.get("title"),
        }
    )
    notes = repo_root() / "research" / "notes"
    notes.mkdir(parents=True, exist_ok=True)
    _write_json(notes / f"{slug}.json", {k: v for k, v in meta.items() if k not in {"assistant_prepared", "owner_rewritten"}})
    (notes / f"{slug}.md").write_text(draft_md.read_text(encoding="utf-8"), encoding="utf-8")
    typer.echo(f"published={slug}")


@research_app.command("add-claim")
def add_claim(
    slug: str = typer.Argument(...),
    statement: str = typer.Option(..., "--statement"),
    reported: str = typer.Option(..., "--reported"),
    source: str = typer.Option(..., "--source"),
    locator: str = typer.Option(..., "--locator"),
    evidence_type: str = typer.Option(..., "--evidence-type"),
    lineage: str = typer.Option(..., "--lineage"),
) -> None:
    """Add a claim-level observation."""
    _require_slug(slug)
    path = repo_root() / "research" / "observations" / f"{slug}.json"
    if path.exists():
        raise typer.BadParameter(f"{path.name} already exists")
    _write_json(
        path,
        {
            "id": f"observation:{slug}",
            "slug": slug,
            "statement": statement,
            "reported": reported,
            "source_id": source,
            "locator": locator,
            "evidence_type": evidence_type,
            "lineage": lineage,
            "documentation_quality": "",
            "inference": "",
            "alternatives": "",
            "uncertainty": "",
            "updated": date.today().isoformat(),
        },
    )
    typer.echo(f"wrote={path}")
