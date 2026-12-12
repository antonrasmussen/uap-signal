"""Orchestration for daily watch, report generation, and weekly digests."""

from __future__ import annotations

import hashlib
import logging
from datetime import date
from pathlib import Path

from uap_signal.analyzer import (
    GENERATION_SETTINGS,
    PROMPT_VERSION,
    AnalysisConfigurationError,
    failed_result,
    summarize_release,
    synthesize_report,
)
from uap_signal.classifier import classify_release
from uap_signal.config import Settings
from uap_signal.documents import Acquirer, apply_acquisition
from uap_signal.mailer import send_markdown_email
from uap_signal.models import Release
from uap_signal.quality import check_items
from uap_signal.release_watch import ReleaseBatch, detect_new_releases, format_release_label, iso_now
from uap_signal.report import (
    ReportItem,
    Synthesis,
    build_delivery_payload,
    compute_run_id,
    extract_run_id,
    render_digest,
    render_heartbeat,
    render_release_report,
    report_filename,
    subject_from_markdown_path,
    validate_report_file,
    write_report,
)
from uap_signal.sources import fetch_all, warufo
from uap_signal.state import (
    load_news_state,
    load_release_state,
    save_news_state,
    save_release_state,
)
from uap_signal.store import Store

logger = logging.getLogger(__name__)


def acquire_release(release: Release, acquirer: Acquirer) -> None:
    """Obtain source text for a warufo item in place; a failure degrades this item to catalog-only and never raises."""
    if release.source_name != "warufo":
        return
    try:
        apply_acquisition(release, acquirer.acquire(release))
    except Exception as exc:  # noqa: BLE001 - acquisition problems degrade this item only
        logger.warning("acquisition failed for %s: %s", release.document_id or release.url, exc)
        release.metadata = {
            **(release.metadata or {}),
            "source_access": {
                "coverage": "catalog_only",
                "method": "catalog_text",
                "status": f"acquisition_error_{type(exc).__name__}",
                "notes": [f"acquisition raised {type(exc).__name__}"],
            },
        }


def _analyze_items(
    releases: list[Release],
    settings: Settings,
    *,
    provider: str | None = None,
    model: str | None = None,
    acquirer: Acquirer | None = None,
    release_id: str | None = None,
) -> list[ReportItem]:
    """Analyze each release independently and join results by object, never by position or text.

    ``summarize_release`` decides reuse from (release URL, input fingerprint); there is no URL-only or text-only
    shortcut here. One failing item yields a visible failed record for that item and cannot affect its neighbours.
    """
    rows: list[ReportItem] = []
    with Store(settings.database_path) as store:
        for release in releases:
            if acquirer is not None:
                acquire_release(release, acquirer)
            store.save_releases([release])
            classification = classify_release(release, store=store)
            try:
                analysis = summarize_release(
                    release=release,
                    classification=classification,
                    settings=settings,
                    store=store,
                    provider_override=provider,
                    model_override=model,
                )
            except AnalysisConfigurationError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate per-item provider failures
                logger.warning("analysis failed for %s: %s", release.document_id or release.url, exc)
                analysis = failed_result(release, classification, exc)
            other = store.other_releases_for_document(release.document_id, release_id) if release_id else []
            rows.append(ReportItem(release=release, analysis=analysis, other_releases=other))
        if release_id:
            store.record_membership(release_id, releases)
    return rows


analyze_items = _analyze_items  # public entry point for the CLI


def _report_date_from_path(report_path: str | None) -> date | None:
    """Parse ``YYYY-MM-DD`` from a stored ``reports/<date>-pursue-release-NN-report.md`` path."""
    if not report_path:
        return None
    name = Path(report_path).name
    if len(name) < 10:
        return None
    try:
        return date.fromisoformat(name[:10])
    except ValueError:
        return None


def generate_release_report(
    batch: ReleaseBatch,
    settings: Settings,
    *,
    report_date: date | None = None,
    include_news: bool = True,
    dry_run: bool = False,
    provider: str | None = None,
    model: str | None = None,
) -> tuple[str, Path]:
    rid = format_release_label(batch.release_id)
    state = load_release_state(settings.state_dir)
    existing = state.releases.get(rid)
    # Prefer the batch date, then the stored publisher date. infer_release_date misses many archive URL shapes,
    # so falling through to today would wipe e.g. 2026-05-08 from state on regeneration.
    release_day = batch.release_date
    if release_day is None and existing and existing.release_date:
        try:
            release_day = date.fromisoformat(existing.release_date)
        except ValueError:
            release_day = None
    release_day = release_day or date.today()
    # Regenerating an already-seen release overwrites the canonical file instead of adding a second dated copy.
    if report_date is None and existing is not None:
        report_date = _report_date_from_path(existing.report_path)
    report_day = report_date or date.today()

    primary_releases = warufo.fetch(report_day, extract_content=not dry_run, release_filter=rid)
    if not primary_releases:
        primary_releases = batch.items

    acquirer = Acquirer() if not dry_run else None
    primary_items = _analyze_items(
        primary_releases, settings, provider=provider, model=model, acquirer=acquirer, release_id=rid
    )

    news_items: list[ReportItem] = []
    news_status: dict | None = None
    if include_news:
        errors: list[str] = []
        news_releases = fetch_all(
            report_day,
            selected_sources=["news_rss"],
            errors=errors,
            extract_content=not dry_run,
        )
        for err in errors:
            logger.warning("news source warning: %s", err)
        fetched_news = len(news_releases)
        news_releases = news_releases[: settings.max_items]
        news_items = _analyze_items(news_releases, settings, provider=provider, model=model)
        from uap_signal.sources.news_rss import QUERY as NEWS_QUERY

        news_status = {"fetched": fetched_news, "analyzed": len(news_items), "errors": errors, "query": NEWS_QUERY}

    if dry_run:
        synthesis = Synthesis(
            executive_summary=(
                f"Dry-run synthesis for PURSUE Release {rid} "
                f"({len(primary_items)} primary items, {len(news_items)} news items). "
                "Source text was not retrieved in dry-run mode, so every primary item shows its catalog description only."
            ),
            key_findings=[],
            character=f"PURSUE Release {rid}",
            next_steps=["Re-run without --dry-run to generate the full report."],
        )
    else:
        synthesis = synthesize_report(
            release_id=rid,
            release_date=release_day.isoformat(),
            items=[(item.release, item.analysis) for item in primary_items],
            settings=settings,
            provider_override=provider,
            model_override=model,
        )

    run_id = compute_run_id(rid, report_day, primary_items)
    issues = check_items([(i.release, i.analysis) for i in primary_items])
    markdown = render_release_report(
        release_id=rid,
        report_date=report_day,
        release_date=release_day,
        primary=primary_items,
        news=news_items,
        synthesis=synthesis,
        state=state,
        run_id=run_id,
        news_status=news_status,
        quality_issues=issues,
        generation_note=f"Prompt version {PROMPT_VERSION}; model settings {GENERATION_SETTINGS}.",
    )
    path = Path(settings.reports_dir) / report_filename(rid, report_day)
    if not dry_run:
        write_report(path, markdown)
        # Preserve first_seen_at on regeneration: mark() keeps the stored value when the new one is omitted.
        state.mark(
            rid,
            file_count=len(primary_items),
            release_date=release_day.isoformat(),
            report_path=str(path),
            first_seen_at=None if existing and existing.first_seen_at else iso_now(),
            run_id=run_id,
            report_sha256=hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        )
        save_release_state(settings.state_dir, state)
    return markdown, path


def run_watch(
    settings: Settings,
    *,
    dry_run: bool = False,
    force_release: str | None = None,
    no_heartbeat: bool = False,
    provider: str | None = None,
    model: str | None = None,
) -> dict:
    """Daily entry point: detect new releases, report + email, or heartbeat."""
    report_day = date.today()
    state = load_release_state(settings.state_dir)
    batches = detect_new_releases(state, target_date=report_day, force_release=force_release)

    if not batches:
        heartbeat = render_heartbeat(
            report_date=report_day,
            seen_releases=sorted(state.releases),
            latest_release=max(state.releases) if state.releases else None,
        )
        emailed = False
        if not dry_run and not no_heartbeat:
            emailed = send_markdown_email(
                settings,
                subject=f"UAP Signal Heartbeat — {report_day.isoformat()}",
                markdown_body=heartbeat,
            )
        return {
            "status": "heartbeat",
            "new_releases": [],
            "emailed": emailed,
            "report_paths": [],
        }

    report_paths: list[str] = []
    emailed_any = False
    for batch in batches:
        # Omit report_date so an already-seen release overwrites its canonical file instead of writing
        # reports/<today>-pursue-release-NN-report.md beside the original (and backfill mailing both).
        markdown, path = generate_release_report(
            batch,
            settings,
            dry_run=dry_run,
            provider=provider,
            model=model,
        )
        report_paths.append(str(path))
        if dry_run:
            continue
        delivery_day = _report_date_from_path(str(path)) or report_day
        # The payload is built from the exact string just rendered and written for this run; nothing is re-read from disk.
        payload = build_delivery_payload(
            markdown,
            release_id=format_release_label(batch.release_id),
            report_date=delivery_day,
            run_id=extract_run_id(markdown) or "unknown",
        )
        if send_markdown_email(settings, subject=payload.subject, markdown_body=payload.markdown):
            emailed_any = True

    return {
        "status": "reported",
        "new_releases": [format_release_label(b.release_id) for b in batches],
        "emailed": emailed_any,
        "report_paths": report_paths,
    }


def run_digest(
    settings: Settings,
    *,
    dry_run: bool = False,
    provider: str | None = None,
    model: str | None = None,
) -> dict:
    report_day = date.today()
    news_state = load_news_state(settings.state_dir)
    errors: list[str] = []
    releases = fetch_all(
        report_day,
        selected_sources=["news_rss"],
        errors=errors,
        extract_content=not dry_run,
    )
    for err in errors:
        logger.warning("news source warning: %s", err)

    unseen = [r for r in releases if not news_state.has(r.url)]
    # Prefer items never attempted over ones that previously failed, so a stuck failure cannot block the rest of the feed.
    never_tried = [r for r in unseen if not news_state.is_failed(r.url)]
    previously_failed = [r for r in unseen if news_state.is_failed(r.url)]
    fresh = (never_tried + previously_failed)[: settings.max_items]
    items = _analyze_items(fresh, settings, provider=provider, model=model) if fresh else []
    markdown = render_digest(report_date=report_day, items=items)
    emailed = False
    if not dry_run:
        # Only completed analyses count as seen; provider and parse failures stay eligible for the next digest.
        news_state.mark_many([item.release.url for item in items if not item.analysis.failed])
        news_state.mark_failed([item.release.url for item in items if item.analysis.failed])
        save_news_state(settings.state_dir, news_state)
        emailed = send_markdown_email(
            settings,
            subject=f"UAP Signal Weekly News Digest — {report_day.isoformat()}",
            markdown_body=markdown,
        )
    return {
        "status": "digest",
        "item_count": len(items),
        "emailed": emailed,
        "markdown": markdown,
    }


class ReportDeliveryError(ValueError):
    """The report file failed an identity check and must not be sent."""


def prepare_existing_report(settings: Settings, path: Path):
    """Build the delivery payload for a saved report after verifying it belongs to the release it claims."""
    markdown = path.read_text(encoding="utf-8")
    errors, warnings = validate_report_file(path, markdown, load_release_state(settings.state_dir))
    for warning in warnings:
        logger.warning("%s: %s", path, warning)
    if errors:
        raise ReportDeliveryError(f"{path}: " + "; ".join(errors))
    subject = subject_from_markdown_path(path)
    return build_delivery_payload(
        markdown,
        release_id=subject.split("Release ")[1].split(" ")[0],
        report_date=date.fromisoformat(subject.rsplit("(", 1)[1].rstrip(")")),
        run_id=extract_run_id(markdown) or "legacy",
    )


def send_existing_report(settings: Settings, path: Path) -> bool:
    payload = prepare_existing_report(settings, path)
    return send_markdown_email(settings, subject=subject_from_markdown_path(path), markdown_body=payload.markdown)


def backfill_existing_reports(settings: Settings, reports_dir: str | Path | None = None) -> list[str]:
    directory = Path(reports_dir or settings.reports_dir)
    paths = sorted(directory.glob("*-pursue-release-*-report.md"))
    sent: list[str] = []
    for path in paths:
        try:
            delivered = send_existing_report(settings, path)
        except ReportDeliveryError as exc:
            logger.error("backfill skipped: %s", exc)
            continue
        if delivered:
            sent.append(str(path))
    return sent
