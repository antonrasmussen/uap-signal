"""Markdown report generation for PURSUE releases and news digests."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from uap_signal.documents import ranges_label
from uap_signal.models import COVERAGE_LABELS, AnalysisResult, Release, SourceCoverage
from uap_signal.quality import QualityIssue, check_items, count_independent_documents, coverage_counts, expand_agency
from uap_signal.state import ReleaseState

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def plain_text(value: object) -> str:
    """Untrusted model/OCR text for markdown reports.

    Neutralize angle brackets without HTML-parsing the string, so tokens like ``<REDACTED>``
    stay visible, apostrophes/ampersands stay literal, and entities are not decoded into live tags.
    """
    text = "" if value is None else str(value)
    return text.replace("<", "‹").replace(">", "›")

KNOWN_RELEASE_META = {
    "01": {"date": "2026-05-08", "files": 158, "character": "Broad multi-agency opener"},
    "02": {"date": "2026-05-22", "files": 64, "character": "Engagement / transmedium / intel testimony"},
    "03": {"date": "2026-06-12", "files": 72, "character": "FBI domestic + CIA Cold War"},
    "04": {"date": "2026-07-10", "files": 40, "character": "Unresolved IR mass + nuclear thread"},
    "05": {"date": "2026-08-07", "files": 41, "character": "Unresolved sensor + FBI triangles / 2026 cases"},
}


@dataclass
class Synthesis:
    executive_summary: str
    key_findings: list[str] = field(default_factory=list)
    character: str = ""
    next_steps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ReportItem:
    release: Release
    analysis: AnalysisResult
    other_releases: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Association guard: a result may only be attached to the release it was produced for.
        if self.analysis.release_url and self.analysis.release_url != self.release.url:
            raise ValueError(
                f"analysis for {self.analysis.release_url!r} attached to release {self.release.url!r}"
            )
        own, theirs = self.release.document_id, self.analysis.document_id
        if own and theirs and own != theirs:
            raise ValueError(f"analysis for document {theirs} attached to document {own}")

    @property
    def agency(self) -> str:
        return str((self.release.metadata or {}).get("agency") or self.release.source_name)

    @property
    def publisher(self) -> str:
        return expand_agency((self.release.metadata or {}).get("agency")) if (self.release.metadata or {}).get("agency") else self.release.source_name

    @property
    def document_id(self) -> str:
        return self.release.document_id or self.release.title

    @property
    def short_title(self) -> str:
        """Catalog title without its leading document id."""
        title = self.release.title.strip()
        doc_id = self.release.document_id
        if doc_id and title.upper().startswith(doc_id):
            title = title[len(doc_id) :].lstrip(" ,-–—:")
        return title or self.release.title

    @property
    def newness_label(self) -> str:
        """Catalog newness by document id, relative to releases this database has recorded (not a significance score)."""
        if self.other_releases:
            return f"document id already listed in release(s) {', '.join(self.other_releases)}"
        return "first listing among releases recorded in this database"

    @property
    def coverage(self) -> SourceCoverage:
        return self.analysis.coverage

    @property
    def coverage_label(self) -> str:
        return COVERAGE_LABELS[self.analysis.coverage]

    @property
    def catalog_date(self) -> str:
        meta = self.release.metadata or {}
        return str(meta.get("incident_date") or self.release.published_date or "not stated")

    @property
    def location(self) -> str:
        return str((self.release.metadata or {}).get("location") or "not stated")

    @property
    def pages_line(self) -> str:
        pages = self.analysis.examined_pages
        if not pages:
            return ""
        line = f"{len(pages)} page(s) with text supplied to the analysis ({ranges_label(pages)})"
        if self.analysis.omitted_ranges:
            line += f"; text pages not examined: {self.analysis.omitted_ranges}"
        return line

    @property
    def access(self) -> dict[str, Any]:
        return (self.release.metadata or {}).get("source_access") or {}

    @property
    def access_line(self) -> str:
        access = self.access
        if not access:
            return ""
        parts = [f"{access.get('method', 'unknown').replace('_', ' ')}", f"status {access.get('status', 'unknown').replace('_', ' ')}"]
        current = access.get("latest_fetch_attempts") or []
        failed = [a for a in current if a.get("kind") == "origin_pdf" and a.get("outcome") != "pdf_ok"]
        if not failed:
            failed = [a for a in access.get("attempts", []) if a.get("kind") == "origin_pdf" and a.get("outcome") != "pdf_ok"]
        if failed:
            f0 = failed[0]
            parts.append(f"original file: {f0.get('outcome', '').replace('_', ' ')} (HTTP {f0.get('http_status')})")
        if any("reused from a prior acquisition" in str(note) for note in (access.get("notes") or [])):
            parts.append("text reused from a prior acquisition")
        return "; ".join(parts)


def _env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(enabled_extensions=()),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["plain"] = plain_text
    return env


def composition_stats(items: list[ReportItem]) -> dict[str, Any]:
    agencies = Counter(item.agency for item in items)
    types = Counter(item.release.content_type.value for item in items)
    coverage = coverage_counts([(i.release, i.analysis) for i in items])
    return {
        "agencies": dict(agencies.most_common()),
        "types": dict(types.most_common()),
        "coverage": coverage,
        "count": len(items),
        "agency_summary": ", ".join(f"{name} ({count})" for name, count in agencies.most_common()),
        "type_summary": ", ".join(f"{name} ({count})" for name, count in types.most_common()),
        "independent_documents": count_independent_documents([(i.release, i.analysis) for i in items]),
    }


def group_by_coverage(items: list[ReportItem]) -> dict[str, list[ReportItem]]:
    def key(item: ReportItem) -> tuple[str, str]:
        return (item.document_id.lower(), item.release.url)

    return {
        "text": sorted([i for i in items if i.coverage in (SourceCoverage.FULL_TEXT, SourceCoverage.PARTIAL_TEXT)], key=key),
        "catalog": sorted([i for i in items if i.coverage == SourceCoverage.CATALOG_ONLY], key=key),
        "unavailable": sorted([i for i in items if i.coverage == SourceCoverage.UNAVAILABLE], key=key),
    }


def section_heading(release_id: str, counts: dict[str, int]) -> str:
    """Heading that tells the truth about what was read."""
    total = sum(counts.values())
    full = counts.get(SourceCoverage.FULL_TEXT.value, 0)
    partial = counts.get(SourceCoverage.PARTIAL_TEXT.value, 0)
    if total and full == total:
        return f"Release {release_id}: Primary Document Analysis"
    if full + partial == 0:
        return f"Release {release_id}: Catalog Review (document text not examined)"
    return f"Release {release_id}: Primary Item Review ({full + partial} of {total} with document text)"


def cross_release_rows(
    state: ReleaseState,
    current_id: str,
    current_date: str,
    current_count: int,
    character: str,
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen_ids = set(state.releases) | {current_id}

    def _id_key(release_id: str) -> tuple:
        return (0, int(release_id)) if release_id.isdigit() else (1, release_id)

    # "After this release" counts this release and earlier ones, not later batches already in state.
    ceiling = _id_key(current_id)
    for release_id in sorted((rid for rid in seen_ids if _id_key(rid) <= ceiling), key=_id_key):
        known = KNOWN_RELEASE_META.get(release_id, {})
        saved_for_character = state.releases.get(release_id)
        if release_id == current_id:
            rows.append(
                {
                    "id": release_id,
                    "date": current_date,
                    "files": str(current_count),
                    "character": character or known.get("character", "New PURSUE batch"),
                }
            )
            continue
        saved = state.releases.get(release_id)
        rows.append(
            {
                "id": release_id,
                "date": (saved.release_date if saved and saved.release_date else None)
                or known.get("date", "—"),
                "files": str(
                    (saved.file_count if saved else None) or known.get("files") or "—"
                ),
                "character": (saved_for_character.character if saved_for_character and saved_for_character.character else None)
                or known.get("character", "Prior PURSUE batch"),
            }
        )
    return rows


def report_filename(release_id: str, report_date: date) -> str:
    rid = release_id.zfill(2) if release_id.isdigit() else release_id
    return f"{report_date.isoformat()}-pursue-release-{rid}-report.md"


def compute_correction_run_id(previous_run_id: str, overview_text: str) -> str:
    """Overview-only corrections must not reuse compute_run_id, which ignores the overview text."""
    payload = f"{previous_run_id}\n{overview_text}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:12]


def compute_run_id(release_id: str, report_date: date, items: list[ReportItem]) -> str:
    """Deterministic id of this run's content: release, date, and every item's identity and input fingerprint."""
    payload = {
        "release": release_id,
        "date": report_date.isoformat(),
        "items": sorted(
            (i.release.identity, i.analysis.input_fingerprint or i.analysis.summary[:40]) for i in items
        ),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def render_release_report(
    *,
    release_id: str,
    report_date: date,
    release_date: date | None,
    primary: list[ReportItem],
    news: list[ReportItem],
    synthesis: Synthesis,
    state: ReleaseState,
    run_id: str | None = None,
    news_status: dict[str, Any] | None = None,
    quality_issues: list[QualityIssue] | None = None,
    generation_note: str = "",
) -> str:
    rid = release_id.zfill(2) if release_id.isdigit() else release_id
    stats = composition_stats(primary)
    groups = group_by_coverage(primary)
    release_date_str = (release_date or report_date).isoformat()
    rows = cross_release_rows(
        state,
        current_id=rid,
        current_date=release_date_str,
        current_count=len(primary),
        character=synthesis.character,
    )
    cumulative = sum(int(r["files"]) for r in rows if str(r["files"]).isdigit())
    issues = quality_issues if quality_issues is not None else check_items([(i.release, i.analysis) for i in primary])
    template = _env().get_template("report.md.j2")
    return template.render(
        release_id=rid,
        report_date=report_date.isoformat(),
        release_date=release_date_str,
        file_count=len(primary),
        cumulative=cumulative,
        synthesis=synthesis,
        stats=stats,
        groups=groups,
        heading=section_heading(rid, stats["coverage"]),
        news=news,
        news_status=news_status or {},
        issues=issues,
        errors=[i for i in issues if i.severity == "error"],
        warnings=[i for i in issues if i.severity != "error"],
        cross_release_rows=rows,
        run_id=run_id or compute_run_id(rid, report_date, primary),
        generation_note=generation_note,
        coverage_labels={k.value: v for k, v in COVERAGE_LABELS.items()},
    )


def render_heartbeat(*, report_date: date, seen_releases: list[str], latest_release: str | None) -> str:
    template = _env().get_template("heartbeat.md.j2")
    return template.render(
        report_date=report_date.isoformat(),
        seen_releases=seen_releases,
        latest_release=latest_release,
    )


def render_digest(*, report_date: date, items: list[ReportItem]) -> str:
    from uap_signal.digest_rank import RANKING_RULE

    template = _env().get_template("digest.md.j2")
    return template.render(
        report_date=report_date.isoformat(),
        items=items,
        count=len(items),
        ranking_rule=RANKING_RULE,
        site_url="https://antonrasmussen.com/uap-signal/",
    )


def write_report(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def subject_for_release(release_id: str, report_date: date) -> str:
    rid = release_id.zfill(2) if release_id.isdigit() else release_id
    return f"PURSUE Release {rid} — UAP Signal Report ({report_date.isoformat()})"


def subject_from_markdown_path(path: Path) -> str:
    name = path.stem
    # e.g. 2026-08-07-pursue-release-05-report
    parts = name.split("-")
    date_str = "-".join(parts[:3]) if len(parts) >= 3 else date.today().isoformat()
    release_id = "??"
    if "release" in parts:
        idx = parts.index("release")
        if idx + 1 < len(parts):
            release_id = parts[idx + 1]
    return f"PURSUE Release {release_id} — UAP Signal Report ({date_str})"


@dataclass
class DeliveryPayload:
    """Exactly what will be sent for one run. Built from the same string that is written to disk."""

    subject: str
    markdown: str
    run_id: str
    sha256: str


def build_delivery_payload(markdown: str, *, release_id: str, report_date: date, run_id: str) -> DeliveryPayload:
    return DeliveryPayload(
        subject=subject_for_release(release_id, report_date),
        markdown=markdown,
        run_id=run_id,
        sha256=hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
    )


_RUN_ID_RE = re.compile(r"\*\*Run ID:\*\*\s*`([0-9a-f]{12})`")
_TITLE_RE = re.compile(r"^# PURSUE Release (\S+) ", re.MULTILINE)
_REPORT_DATE_RE = re.compile(r"\*\*Report date:\*\*\s*(\d{4}-\d{2}-\d{2})")


def extract_run_id(markdown: str) -> str | None:
    match = _RUN_ID_RE.search(markdown)
    return match.group(1) if match else None


def validate_report_file(path: Path, markdown: str, state: ReleaseState | None = None) -> tuple[list[str], list[str]]:
    """(errors, warnings) for a report file about to be delivered. Errors mean it may be stale or foreign."""
    errors: list[str] = []
    warnings: list[str] = []
    title = _TITLE_RE.search(markdown)
    subject = subject_from_markdown_path(path)
    file_rid = subject.split("Release ")[1].split(" ")[0]
    if not title:
        errors.append("report has no 'PURSUE Release NN' title line")
    elif title.group(1) != file_rid:
        errors.append(f"file name says release {file_rid} but the report title says release {title.group(1)}")
    body_date = _REPORT_DATE_RE.search(markdown)
    try:
        file_date = subject.rsplit("(", 1)[1].rstrip(")")
    except IndexError:
        file_date = ""
    if body_date and file_date and body_date.group(1) != file_date:
        errors.append(
            f"file name date {file_date} differs from report date {body_date.group(1)} in the body; "
            "rename keeps the wrong delivery subject"
        )
    embedded = _RUN_ID_RE.search(markdown)
    if not embedded:
        warnings.append("report carries no run id (generated before run ids existed); regenerate to verify provenance")
    elif state is not None:
        recorded = state.releases.get(file_rid)
        if recorded and recorded.run_id and recorded.run_id != embedded.group(1):
            errors.append(
                f"report run id {embedded.group(1)} differs from the run id {recorded.run_id} recorded for release "
                f"{file_rid}; the file on disk is not the recorded run"
            )
    recorded = state.releases.get(file_rid) if state is not None else None
    if recorded and recorded.report_sha256:
        actual = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
        if actual != recorded.report_sha256:
            errors.append(
                f"report content digest {actual[:12]} differs from the digest {recorded.report_sha256[:12]} recorded "
                f"when release {file_rid} was generated; the file was changed after generation"
            )
    return errors, warnings
