"""Rebuild only a report overview from the per-document records already in the markdown."""

from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path

from uap_signal.analyzer import synthesize_report
from uap_signal.config import Settings
from uap_signal.models import AnalysisResult, Classification, ContentType, Release, SourceCoverage, SourceTrust
from uap_signal.overview_check import check_overview, coverage_sentence
from uap_signal.quality import QualityIssue, check_items
from uap_signal.report import compute_correction_run_id, extract_run_id
from uap_signal.report_records import load_report_records
from uap_signal.state import load_release_state, save_release_state

OVERVIEW_RE = re.compile(
    r"(## Executive Summary\n\n\*\*Computed from this run's records:\*\*.*?)(\n\n(?:Corrected on |\n)?(?:This |The |No executive|The remaining).*?)(\n\nCatalog records are listings)",
    re.S,
)
QUALITY_RE = re.compile(r"(## Quality Checks\n\n)(.*?)(\n---\n\n## News Cycle)", re.S)
RUN_ID_RE = re.compile(r"(\*\*Run ID:\*\* `)([0-9a-f]{12})(`)")
FOOTER_RUN_RE = re.compile(r"(_Run `)([0-9a-f]{12})(`)")
CORRECTION_NOTE_RE = re.compile(r"\n\nCorrected on [^\n]+")
QUALITY_BANNER_RE = re.compile(
    r"\n> \*\*Quality errors detected in this run:\*\* \d+ \(see Quality Checks\)\. "
    r"Treat affected summaries as unreliable\.\n"
)


def _coverage_enum(value: str) -> SourceCoverage:
    try:
        return SourceCoverage(value)
    except ValueError:
        return SourceCoverage.CATALOG_ONLY


def items_from_records(records) -> list[tuple[Release, AnalysisResult]]:
    items: list[tuple[Release, AnalysisResult]] = []
    for record in records:
        source_identity = record.source_url or record.document_id
        release = Release(
            url=record.source_url or f"report://{record.document_id}",
            title=record.document_id,
            source_name="warufo",
            source_trust=SourceTrust.OFFICIAL,
            content_type=ContentType.PDF,
            raw_text=record.summary,
            # The committed report keeps the summary, not the original source text. Hash the source identity
            # so identical summaries across different documents stay distinguishable.
            content_hash=hashlib.sha256(source_identity.encode("utf-8")).hexdigest(),
            metadata={
                "document_id": record.document_id,
                "incident_date": record.catalog_date,
                "location": record.location,
                "agency": record.publisher,
            },
        )
        analysis = AnalysisResult(
            release_url=release.url,
            classification=Classification.CONTEXT,
            summary=record.summary,
            coverage=_coverage_enum(record.coverage),
            document_id=record.document_id,
            claims=list(record.claims),
            limitations=[record.limitations] if record.limitations else [],
            examined_pages=list(record.pages_examined),
            flags=list(record.flags),
        )
        items.append((release, analysis))
    return items


def deterministic_overview(records, counts: dict[str, int], total: int) -> tuple[str, list[str], str]:
    findings: list[str] = []
    preferred = ("recorded_account", "finding", "assessment", "proposal", "literature_review")
    ranked = sorted(
        [r for r in records if r.was_read and r.claims],
        key=lambda r: (0 if r.coverage == "full_text" else 1, r.document_id),
    )
    for record in ranked:
        claim = next((c for c in record.claims if (c.get("type") or "") in preferred), record.claims[0])
        statement = str(claim.get("statement") or "").strip()
        if not statement:
            continue
        kind = str(claim.get("type") or "").strip()
        if kind == "recorded_account" and not statement.lower().startswith("recorded account"):
            statement = f"Recorded account: {statement}"
        elif kind == "assessment" and not statement.lower().startswith("assessment"):
            statement = f"Assessment: {statement}"
        finding = f"{statement} ({record.document_id})"
        issues = check_overview(
            executive_summary="",
            key_findings=[finding],
            records=records,
            counts=counts,
            total=total,
        )
        if any(i.severity == "error" for i in issues if i.code != "overview_unchecked"):
            continue
        findings.append(finding)
        if len(findings) == 3:
            break
    summary = _record_summary(counts, total, page_cited=True)
    character = "Corrected overview from examined records"
    return summary, findings, character


def _record_summary(counts: dict[str, int], total: int, *, page_cited: bool) -> str:
    summary = (
        coverage_sentence(counts, total)
        + "\n\nThis corrected overview keeps only statements that the cited document records support."
    )
    if page_cited:
        summary += " Each finding below is a page-cited claim from an examined document."
    return summary


def _sync_quality_banner(markdown: str, error_count: int) -> str:
    updated = QUALITY_BANNER_RE.sub("\n", markdown)
    if not error_count:
        return updated
    banner = (
        f"\n> **Quality errors detected in this run:** {error_count} (see Quality Checks). "
        "Treat affected summaries as unreliable.\n"
    )
    marker = "\n\nCorrected on "
    if marker in updated:
        return updated.replace(marker, banner + marker, 1)
    return updated


def _quality_block(issues: list[QualityIssue]) -> str:
    if not issues:
        return (
            "No duplicate-summary, mismatched-identity, analysis-flag, or overview issues were detected "
            "in this run's records. The overview was checked against the cited records.\n"
        )
    errors = [i for i in issues if i.severity == "error"]
    warnings = [i for i in issues if i.severity != "error"]
    lines = [f"{len(errors)} error(s), {len(warnings)} warning(s) from cross-document checks on this run:", ""]
    for issue in issues:
        lines.append(f"- **{issue.severity.upper()}** `{issue.code}` — {issue.message}")
    lines.append("")
    return "\n".join(lines) + "\n"


def replace_overview(markdown: str, *, summary: str, findings: list[str], correction_note: str, run_id: str) -> str:
    finding_block = ""
    if findings:
        lines = ["**Key findings (overview; each names the documents it rests on):**", ""]
        for index, finding in enumerate(findings, start=1):
            lines.append(f"{index}. {finding}")
        finding_block = "\n".join(lines) + "\n\n"
    replacement_body = f"\n\n{correction_note}\n\n{summary}\n\n{finding_block}"
    match = OVERVIEW_RE.search(markdown)
    if not match:
        raise ValueError("could not locate the executive overview to replace")
    # Keep the computed coverage paragraph and any coverage-limit blockquote that already precede the model prose.
    head = match.group(1)
    # Drop old model prose that was included in group 1 after the computed line.
    computed_end = head.find("\n\nThis ")
    if computed_end == -1:
        computed_end = head.find("\n\nThe ")
    if computed_end != -1:
        head = head[:computed_end]
    head = CORRECTION_NOTE_RE.sub("", head)
    head = QUALITY_BANNER_RE.sub("\n", head)
    updated = markdown[: match.start()] + head + replacement_body + match.group(3) + markdown[match.end() :]
    updated = RUN_ID_RE.sub(rf"\g<1>{run_id}\g<3>", updated)
    updated = FOOTER_RUN_RE.sub(rf"\g<1>{run_id}\g<3>", updated)
    return updated


def correct_overview_file(
    path: Path,
    settings: Settings,
    *,
    correction_date: date | None = None,
    provider: str | None = None,
    model: str | None = None,
    use_model: bool = True,
) -> dict:
    loaded = load_report_records(path)
    parsed = loaded["parsed"]
    records = loaded["records"]
    markdown = loaded["text"]
    counts = parsed["coverage"]
    total = counts["total"]
    items = items_from_records(records)
    previous_run_id = extract_run_id(markdown) or parsed.get("run_id") or "unknown"
    release_id = parsed["release_id"]
    correction_date = correction_date or date.today()

    summary = ""
    findings: list[str] = []
    character = ""
    warnings: list[str] = []
    if use_model:
        try:
            synthesis = synthesize_report(
                release_id=release_id,
                release_date=parsed.get("release_date") or correction_date.isoformat(),
                items=items,
                settings=settings,
                provider_override=provider,
                model_override=model,
            )
            summary = synthesis.executive_summary
            findings = list(synthesis.key_findings)
            character = synthesis.character
            warnings.extend(synthesis.warnings)
        except Exception as exc:  # noqa: BLE001 - fall back to a record-only overview
            warnings.append(f"model overview unavailable: {type(exc).__name__}")

    issues = check_overview(
        executive_summary=summary,
        key_findings=findings,
        records=records,
        counts=counts,
        total=total,
    )
    if (not summary) or any(i.severity == "error" for i in issues) or not findings:
        kept_findings = []
        for finding in findings:
            finding_issues = check_overview(
                executive_summary="",
                key_findings=[finding],
                records=records,
                counts=counts,
                total=total,
            )
            if not any(i.severity == "error" for i in finding_issues):
                kept_findings.append(finding)
        summary_issues = check_overview(
            executive_summary=summary,
            key_findings=[],
            records=records,
            counts=counts,
            total=total,
        )
        if kept_findings and not any(i.severity == "error" for i in summary_issues):
            findings = kept_findings[:3]
        else:
            det_summary, det_findings, det_character = deterministic_overview(records, counts, total)
            if kept_findings:
                findings = kept_findings[:3]
                summary = _record_summary(counts, total, page_cited=False)
            else:
                summary, findings, character = det_summary, det_findings, det_character
            if not character:
                character = det_character
        issues = check_overview(
            executive_summary=summary,
            key_findings=findings,
            records=records,
            counts=counts,
            total=total,
        )
        warnings.append("repaired the overview after record checks rejected part of the model text")

    if any(i.severity == "error" for i in issues):
        raise ValueError("corrected overview still fails checks: " + "; ".join(i.message for i in issues if i.severity == "error"))

    note = (
        f"Corrected on {correction_date.isoformat()}: the overview was rebuilt from the per-document records "
        "already in this report. Per-document sections and the news section were not changed."
    )
    overview_text = summary + "\n" + "\n".join(findings)
    run_id = compute_correction_run_id(previous_run_id, overview_text)
    updated = replace_overview(markdown, summary=summary, findings=findings, correction_note=note, run_id=run_id)

    item_issues = check_items(items)
    overview_issues = check_overview(
        executive_summary=summary,
        key_findings=findings,
        records=records,
        counts=counts,
        total=total,
    )
    quality = item_issues + overview_issues
    if QUALITY_RE.search(updated):
        block = _quality_block(quality)
        updated = QUALITY_RE.sub(lambda m: m.group(1) + block + m.group(3), updated, count=1)
    updated = _sync_quality_banner(updated, sum(1 for issue in quality if issue.severity == "error"))

    path.write_text(updated, encoding="utf-8")
    state = load_release_state(settings.state_dir)
    existing = state.releases.get(release_id)
    state.mark(
        release_id,
        file_count=(existing.file_count if existing else total),
        release_date=existing.release_date if existing else parsed.get("release_date"),
        report_path=str(path),
        first_seen_at=existing.first_seen_at if existing else None,
        run_id=run_id,
        report_sha256=hashlib.sha256(updated.encode("utf-8")).hexdigest(),
        character=character,
    )
    save_release_state(settings.state_dir, state)
    return {
        "path": str(path),
        "run_id": run_id,
        "findings": findings,
        "warnings": warnings,
        "character": character,
    }
