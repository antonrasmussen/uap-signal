"""Orchestration for daily watch, report generation, and weekly digests."""

from __future__ import annotations

import hashlib
import json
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
from uap_signal.digest_rank import cluster_news, rank_clusters
from uap_signal.documents import Acquirer, apply_acquisition
from uap_signal.mailer import send_failure_alert, send_markdown_email
from uap_signal.models import Release
from uap_signal.news_quality import (
    digest_item_is_usable,
    iso_week_id,
    published_in_window,
    send_gate_blocks,
)
from uap_signal.overview_check import check_overview, records_from_items
from uap_signal.quality import check_items, coverage_counts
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
    load_digest_runs,
    load_news_state,
    load_release_state,
    save_digest_runs,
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


def _existing_report_file(settings: Settings, release_id: str, report_path: str | None = None) -> Path | None:
    """Find the canonical report already written for a release, including an unsent retry."""
    candidates: list[Path] = []
    if report_path:
        stored = Path(report_path)
        candidates.extend([stored, Path(settings.reports_dir) / stored.name])
    candidates.extend(sorted(Path(settings.reports_dir).glob(f"*-pursue-release-{release_id}-report.md")))
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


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
    # Regenerating an already-seen release, or retrying an unsent one, overwrites the canonical file.
    if report_date is None and existing is not None:
        report_date = _report_date_from_path(existing.report_path)
    if report_date is None:
        prior_file = _existing_report_file(settings, rid, existing.report_path if existing else None)
        report_date = _report_date_from_path(str(prior_file) if prior_file else None)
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
        clustered = rank_clusters(cluster_news(news_releases))[: settings.max_items]
        news_releases = []
        for cluster in clustered:
            representative = cluster.representative
            representative.metadata = {
                **(representative.metadata or {}),
                "extra_outlets": cluster.extra_outlets,
                "cluster_urls": cluster.urls,
            }
            news_releases.append(representative)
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
    primary_pairs = [(i.release, i.analysis) for i in primary_items]
    issues = check_items(primary_pairs)
    issues.extend(
        check_overview(
            executive_summary=synthesis.executive_summary,
            key_findings=list(synthesis.key_findings),
            records=records_from_items(primary_pairs),
            counts=coverage_counts(primary_pairs),
            total=len(primary_pairs),
        )
    )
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
            character=synthesis.character,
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
    send_failed = False
    prior_releases = dict(load_release_state(settings.state_dir).releases)
    prior_reports: dict[str, tuple[Path, bytes]] = {}
    for rid, entry in prior_releases.items():
        prior_file = _existing_report_file(settings, rid, entry.report_path)
        if prior_file is not None:
            prior_reports[rid] = (prior_file, prior_file.read_bytes())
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
        else:
            send_failed = True
            # Generation marks the release seen. Restore the prior entry so a failed send stays eligible for retry.
            rid = format_release_label(batch.release_id)
            state = load_release_state(settings.state_dir)
            if rid in prior_releases:
                state.releases[rid] = prior_releases[rid]
                saved = prior_reports.get(rid)
                if saved is not None:
                    restore_path, previous = saved
                    restore_path.write_bytes(previous)
                    if path.exists() and path.resolve() != restore_path.resolve():
                        path.unlink()
            else:
                state.releases.pop(rid, None)
            save_release_state(settings.state_dir, state)

    return {
        "status": "reported",
        "new_releases": [format_release_label(b.release_id) for b in batches],
        "emailed": emailed_any and not send_failed,
        "report_paths": report_paths,
    }


def _digest_release_usable(release: Release) -> bool:
    meta = release.metadata or {}
    return digest_item_is_usable(
        release.url,
        release.title,
        release.raw_text,
        meta.get("text_source"),
    )


def _digest_identity_urls(release: Release) -> list[str]:
    """Publisher URL and the Google News link both identify the same feed story."""
    urls: list[str] = []
    for url in (release.url, (release.metadata or {}).get("google_rss_url")):
        if url and url not in urls:
            urls.append(url)
    return urls


def _digest_urls_for(releases: list[Release]) -> list[str]:
    urls: list[str] = []
    for release in releases:
        for url in _digest_identity_urls(release):
            if url not in urls:
                urls.append(url)
    return urls


def _cluster_identity_urls(cluster) -> list[str]:
    urls: list[str] = []
    for member in cluster.members:
        for url in _digest_identity_urls(member):
            if url not in urls:
                urls.append(url)
    return urls


def _digest_cluster_urls(releases: list[Release]) -> list[str]:
    """Seen and failed state cover every syndicated copy and both identity aliases."""
    urls: list[str] = []
    for release in releases:
        members = list((release.metadata or {}).get("cluster_urls") or [])
        for url in [*_digest_identity_urls(release), *members]:
            if url and url not in urls:
                urls.append(url)
    return urls


def _digest_release_seen(news_state, release: Release) -> bool:
    return any(news_state.has(url) for url in _digest_identity_urls(release))


def _digest_release_failed(news_state, release: Release) -> bool:
    return any(news_state.is_failed(url) for url in _digest_identity_urls(release))


def run_digest(
    settings: Settings,
    *,
    dry_run: bool = False,
    provider: str | None = None,
    model: str | None = None,
) -> dict:
    report_day = date.today()
    news_state = load_news_state(settings.state_dir)
    week_id = iso_week_id(report_day)
    runs = load_digest_runs(settings.state_dir)
    prior = (runs.get("weeks") or {}).get(week_id) if not dry_run else None
    if prior and prior.get("sent_at"):
        # A receipt means this week's digest already went out. Finish the seen-news write and do not send again.
        news_state.mark_many(list(prior.get("urls") or []))
        news_state.mark_failed(list(prior.get("failed_urls") or []))
        save_news_state(settings.state_dir, news_state)
        return {
            "status": "digest",
            "item_count": int(prior.get("item_count") or 0),
            "emailed": True,
            "markdown": "",
            "duplicate_prevented": True,
        }

    errors: list[str] = []
    releases = fetch_all(
        report_day,
        selected_sources=["news_rss"],
        errors=errors,
        extract_content=not dry_run,
    )
    for err in errors:
        logger.warning("news source warning: %s", err)
    if errors:
        # A swallowed source failure is not a quiet week. Do not send or record a receipt.
        if dry_run:
            return {
                "status": "digest",
                "item_count": 0,
                "emailed": False,
                "markdown": "",
                "blocked": True,
            }
        send_failure_alert(
            settings,
            "Weekly digest was not sent: the news source failed. " + "; ".join(errors),
        )
        return {
            "status": "digest",
            "item_count": 0,
            "emailed": False,
            "markdown": "",
            "blocked": True,
        }

    dated = [r for r in releases if published_in_window(r.published_date, report_day)]
    dropped_undated = sum(1 for r in releases if not published_in_window(r.published_date, report_day))
    if dropped_undated:
        logger.info("digest dropped %s items outside the %s-day window or without a parseable date", dropped_undated, 10)

    unseen = [r for r in dated if not _digest_release_seen(news_state, r)]
    # Prefer items never attempted over ones that previously failed, so a stuck failure cannot block the rest of the feed.
    never_tried = [r for r in unseen if not _digest_release_failed(news_state, r)]
    previously_failed = [r for r in unseen if _digest_release_failed(news_state, r)]
    ordered = never_tried + previously_failed
    usable_ordered = [r for r in ordered if _digest_release_usable(r)]
    # Judge only the prefix needed to fill the digest. Later unusable items must not block a sendable issue.
    considered: list[Release] = []
    usable_considered: list[Release] = []
    for release in ordered:
        considered.append(release)
        if _digest_release_usable(release):
            usable_considered.append(release)
            if len(cluster_news(usable_considered)) >= settings.max_items:
                break
    blocked = send_gate_blocks(considered, usable_considered)
    # Cluster the full usable pool before the story limit so syndicated copies cannot survive the cutoff.
    usable_never = [r for r in never_tried if _digest_release_usable(r)]
    never_ids = {id(release) for release in usable_never}
    fresh_clusters = []
    retry_clusters = []
    for cluster in cluster_news(usable_ordered):
        if any(id(member) in never_ids for member in cluster.members):
            fresh_clusters.append(cluster)
        else:
            retry_clusters.append(cluster)
    clusters = (rank_clusters(fresh_clusters) + rank_clusters(retry_clusters))[: settings.max_items]
    usable = []
    for cluster in clusters:
        representative = cluster.representative
        representative.metadata = {
            **(representative.metadata or {}),
            "extra_outlets": cluster.extra_outlets,
            "cluster_urls": _cluster_identity_urls(cluster),
        }
        usable.append(representative)
    items = _analyze_items(usable, settings, provider=provider, model=model) if usable and not blocked else []
    delivered = [item for item in items if not item.analysis.failed]
    if items and not delivered:
        # Readable stories whose analyses all failed are not a digest. Leave them eligible and do not record a receipt.
        blocked = True
    markdown = render_digest(report_date=report_day, items=delivered if items else items)
    emailed = False
    if dry_run:
        return {
            "status": "digest",
            "item_count": len(delivered) if items else len(items),
            "emailed": False,
            "markdown": markdown,
            "blocked": blocked,
        }
    if blocked:
        if items:
            news_state.mark_failed(_digest_cluster_urls([item.release for item in items]))
            save_news_state(settings.state_dir, news_state)
            alert = "Weekly digest was not sent: every readable story failed analysis."
        else:
            alert = "Weekly digest was not sent: too many items were empty, unreadable, or still on a Google host."
        send_failure_alert(settings, alert)
        return {
            "status": "digest",
            "item_count": 0,
            "emailed": False,
            "markdown": markdown,
            "blocked": True,
        }

    emailed = send_markdown_email(
        settings,
        subject=f"UAP Signal Weekly News Digest — {report_day.isoformat()}",
        markdown_body=markdown,
    )
    if not emailed:
        return {
            "status": "digest",
            "item_count": len(delivered),
            "emailed": False,
            "markdown": markdown,
            "blocked": False,
        }

    # Only completed analyses count as seen; provider and parse failures stay eligible for the next digest.
    seen_urls = _digest_cluster_urls([item.release for item in delivered])
    failed_urls = _digest_cluster_urls([item.release for item in items if item.analysis.failed])
    runs.setdefault("weeks", {})[week_id] = {
        "sent_at": report_day.isoformat(),
        "item_count": len(delivered),
        "urls": seen_urls,
        "failed_urls": failed_urls,
    }
    save_digest_runs(settings.state_dir, runs)
    news_state.mark_many(seen_urls)
    news_state.mark_failed(failed_urls)
    save_news_state(settings.state_dir, news_state)
    _save_last_digest(settings, items)
    return {
        "status": "digest",
        "item_count": len(delivered),
        "emailed": True,
        "markdown": markdown,
        "blocked": False,
    }


def _save_last_digest(settings: Settings, items: list) -> None:
    clusters = []
    for item in items:
        if item.analysis.failed:
            continue
        clusters.append(
            {
                "title": item.release.title,
                "summary": item.analysis.summary,
                "url": item.release.url,
                "published": item.release.published_date,
            }
        )
    state_dir = Path(settings.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "last_digest.json"
    path.write_text(
        json.dumps({"week": iso_week_id(date.today()), "clusters": clusters}, indent=2),
        encoding="utf-8",
    )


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
