"""CLI entry point for UAP Signal."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import typer

from uap_signal.analyzer import AnalysisConfigurationError, cached_analysis, summarize_release
from uap_signal.classifier import classify_release
from uap_signal.config import get_settings
from uap_signal.display import (
    print_cost_estimate,
    print_fetched_table,
    print_report,
    print_source_errors,
    print_sources,
)
from uap_signal.documents import Acquirer
from uap_signal.mailer import send_failure_alert, send_markdown_email
from uap_signal.models import AnalysisResult, Classification, ContentType, Release, SourceCoverage, SourceTrust
from uap_signal.pipeline import (
    ReportDeliveryError,
    acquire_release,
    analyze_items,
    backfill_existing_reports,
    generate_release_report,
    run_digest,
    run_watch,
    send_existing_report,
)
from uap_signal.release_watch import ReleaseBatch, detect_new_releases, format_release_label
from uap_signal.sources import SOURCE_REGISTRY, fetch_all, warufo
from uap_signal.state import load_release_state
from uap_signal.store import Store

app = typer.Typer(help="UAP Signal: cut through UAP/UFO release noise.")

from uap_signal.research_cli import research_app  # noqa: E402

app.add_typer(research_app, name="research")


def _parse_date(value: str | None) -> date:
    return date.fromisoformat(value) if value else date.today()


@app.command("check")
def check(
    date_str: str | None = typer.Option(None, "--date", help="Date in YYYY-MM-DD format."),
    source: str | None = typer.Option(None, "--source", help="Single source name."),
    max_items: int | None = typer.Option(None, "--max-items", help="Max items sent to LLM."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Fetch and show items without LLM analysis or DB writes."),
    new_only: bool = typer.Option(False, "--new-only", help="Skip items whose exact input already has a valid stored analysis."),
    model_provider: str | None = typer.Option(None, "--provider", help="anthropic or openai."),
    model: str | None = typer.Option(None, "--model", help="Override LLM model."),
) -> None:
    """Fetch, classify, summarize and show what's new."""
    settings = get_settings()
    target_date = _parse_date(date_str)
    selected = [source] if source else None
    source_errors: list[str] = []
    try:
        # Dry-run alone skips extraction. Dry-run with --new-only still extracts so the cache probe hashes the
        # same text a real run would (network reads only; no model calls, no analysis writes).
        releases = fetch_all(
            target_date,
            selected_sources=selected,
            errors=source_errors,
            extract_content=(not dry_run) or new_only,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    releases = releases[: max(1, max_items or settings.max_items)]
    print_source_errors(source_errors)

    if new_only and dry_run:
        # Read-only probe: skip only items whose exact input already has a valid stored analysis. A URL that was
        # analyzed under another model, prompt, text or schema version is still "new". The probe acquires source
        # text exactly as a real run does (network reads only), because stored analyses are keyed on that text.
        # No model calls, no analysis writes.
        fresh: list[Release] = []
        model_bound = 0
        acquirer = Acquirer()
        with Store(settings.database_path, readonly=True) as store:
            for release in releases:
                acquire_release(release, acquirer)
                try:
                    hit = cached_analysis(
                        release,
                        classify_release(release, store=store),
                        settings,
                        store,
                        provider_override=model_provider,
                        model_override=model,
                    )
                except AnalysisConfigurationError as exc:
                    raise typer.BadParameter(str(exc)) from exc
                if hit is None:
                    fresh.append(release)
                    from uap_signal.documents import derive_access
                    from uap_signal.models import SourceCoverage as _SC

                    if derive_access(release).coverage in (_SC.FULL_TEXT, _SC.PARTIAL_TEXT):
                        model_bound += 1
        releases = fresh
        if not releases:
            typer.echo("All items already analyzed.")
            return
        print_fetched_table(releases)
        print_cost_estimate(model_bound)
        return

    if dry_run:
        print_fetched_table(releases)
        print_cost_estimate(len(releases))
        return

    # Same path as the release report: acquire source text (origin PDF, archive OCR, catalog), then analyze each
    # item on its own. Reuse is decided by input fingerprint only.
    try:
        items = analyze_items(releases, settings, provider=model_provider, model=model, acquirer=Acquirer())
    except AnalysisConfigurationError as exc:
        raise typer.BadParameter(str(exc)) from exc
    rows = [(item.release, item.analysis) for item in items]
    cached_count = sum(1 for _, analysis in rows if analysis.from_cache)
    new_count = len(rows) - cached_count
    if new_only:
        rows = [(release, analysis) for release, analysis in rows if not analysis.from_cache]
        if not rows:
            typer.echo("All items already analyzed.")
            return

    print_report(target_date.isoformat(), rows)
    if new_count or cached_count:
        from rich.console import Console

        Console().print(f"{new_count} new, {cached_count} cached", style="dim")


@app.command("analyze")
def analyze(
    url: str,
    provider: str | None = typer.Option(None, "--provider", help="anthropic or openai"),
    model: str | None = typer.Option(None, "--model", help="Override LLM model."),
) -> None:
    """Analyze a single URL."""
    settings = get_settings()
    with Store(settings.database_path) as store:
        release = Release(
            url=url,
            title=f"Ad-hoc analysis: {url}",
            source_name="ad_hoc",
            source_trust=SourceTrust.UNKNOWN,
            content_type=ContentType.HTML,
            raw_text=url,
        )
        store.save_releases([release])
        classification = classify_release(release, store=store)
        try:
            result = summarize_release(
                release, classification, settings, store, provider_override=provider, model_override=model
            )
        except AnalysisConfigurationError as exc:
            raise typer.BadParameter(str(exc)) from exc
    print_report(date.today().isoformat(), [(release, result)])


@app.command("sources")
def sources() -> None:
    """Show configured source stats."""
    settings = get_settings()
    with Store(settings.database_path) as store:
        stats = list(store.get_source_stats())
    if not stats:
        stats = [{"source_name": name, "item_count": 0, "last_seen": "-"} for name in SOURCE_REGISTRY]
    print_sources(stats)


@app.command("history")
def history(days: int = typer.Option(7, "--days")) -> None:
    """Show previously seen items from local DB."""
    settings = get_settings()
    with Store(settings.database_path) as store:
        rows = store.get_recent_releases(days=days)
    payload = []
    for row in rows:
        release = Release(
            url=row["url"],
            title=row["title"],
            source_name=row["source_name"],
            source_trust=SourceTrust(row["source_trust"]),
            content_type=ContentType(row["content_type"]),
            first_seen_date=row["first_seen_date"],
            raw_text=row["raw_text"],
        )
        # Missing coverage is unavailable (not analyzed / legacy), never catalog_only by default.
        coverage = SourceCoverage(row["coverage"]) if row["coverage"] else SourceCoverage.UNAVAILABLE
        analysis = AnalysisResult(
            release_url=row["url"],
            classification=Classification(row["classification"] or "CONTEXT"),
            summary=row["summary"] or "(not analyzed)",
            coverage=coverage,
        )
        payload.append((release, analysis))
    print_report(f"last {days} days", payload)


@app.command("config")
def config() -> None:
    """Print active runtime config."""
    settings = get_settings()
    masked_anthropic = "set" if settings.anthropic_api_key else "missing"
    masked_openai = "set" if settings.openai_api_key else "missing"
    typer.echo(f"db={settings.database_path}")
    typer.echo(f"provider={settings.provider}")
    typer.echo(f"model={settings.model}")
    typer.echo(f"anthropic_api_key={masked_anthropic}")
    typer.echo(f"openai_api_key={masked_openai}")
    typer.echo(f"email_provider={settings.email_provider}")
    typer.echo(f"email_to={'set' if settings.email_to else 'missing'}")
    typer.echo(f"reports_dir={settings.reports_dir}")
    typer.echo(f"state_dir={settings.state_dir}")


@app.command("watch")
def watch(
    dry_run: bool = typer.Option(False, "--dry-run", help="Skip email and state/report writes."),
    force_release: str | None = typer.Option(None, "--force-release", help="Process a specific release ID."),
    no_heartbeat: bool = typer.Option(False, "--no-heartbeat", help="Skip heartbeat email when nothing is new."),
    provider: str | None = typer.Option(None, "--provider", help="anthropic or openai."),
    model: str | None = typer.Option(None, "--model", help="Override LLM model."),
) -> None:
    """Daily watcher: detect new PURSUE releases, report + email, or heartbeat."""
    settings = get_settings()
    try:
        result = run_watch(
            settings,
            dry_run=dry_run,
            force_release=force_release,
            no_heartbeat=no_heartbeat,
            provider=provider,
            model=model,
        )
    except AnalysisConfigurationError as exc:
        raise typer.BadParameter(str(exc)) from exc
    except Exception as exc:
        if not dry_run:
            send_failure_alert(settings, str(exc))
        raise

    typer.echo(f"status={result['status']}")
    typer.echo(f"new_releases={','.join(result['new_releases']) or '-'}")
    typer.echo(f"emailed={result['emailed']}")
    if result["report_paths"]:
        typer.echo("reports=" + ", ".join(result["report_paths"]))
    if not dry_run and not no_heartbeat and not result["emailed"]:
        raise typer.Exit(code=1)
    if not dry_run and no_heartbeat and result["status"] == "reported" and not result["emailed"]:
        raise typer.Exit(code=1)


@app.command("report")
def report_cmd(
    release_id: str = typer.Argument(..., help="Release ID such as 05 or 5."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Analyze/render without writing state."),
    no_news: bool = typer.Option(
        False,
        "--no-news",
        help="Skip the Google News sweep (use when regenerating an older release).",
    ),
    provider: str | None = typer.Option(None, "--provider", help="anthropic or openai."),
    model: str | None = typer.Option(None, "--model", help="Override LLM model."),
) -> None:
    """Generate a markdown report for a specific PURSUE release (no email)."""
    settings = get_settings()
    rid = format_release_label(release_id)
    batches = detect_new_releases(load_release_state(settings.state_dir), force_release=rid)
    if not batches:
        items = warufo.fetch(date.today(), extract_content=False, release_filter=rid)
        if not items:
            raise typer.BadParameter(f"Release {rid} not found in warufo archive.")
        batches = [ReleaseBatch(release_id=rid, items=items)]
    try:
        markdown, path = generate_release_report(
            batches[0],
            settings,
            dry_run=dry_run,
            include_news=not no_news,
            provider=provider,
            model=model,
        )
    except AnalysisConfigurationError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"wrote={path}")
    typer.echo(f"chars={len(markdown)}")


@app.command("correct-overview")
def correct_overview_cmd(
    release_id: str = typer.Argument(..., help="Release ID such as 05 or 5."),
    no_model: bool = typer.Option(False, "--no-model", help="Rebuild the overview from document records only."),
    provider: str | None = typer.Option(None, "--provider", help="anthropic or openai."),
    model: str | None = typer.Option(None, "--model", help="Override LLM model."),
) -> None:
    """Rewrite only the overview of a committed report and record a new run id."""
    from uap_signal.correct_overview import correct_overview_file
    from uap_signal.release_watch import format_release_label

    settings = get_settings()
    rid = format_release_label(release_id)
    state = load_release_state(settings.state_dir)
    recorded = state.releases.get(rid)
    if not recorded or not recorded.report_path:
        raise typer.BadParameter(f"No recorded report for release {rid}.")
    path = Path(recorded.report_path)
    if not path.is_file():
        raise typer.BadParameter(f"Report not found: {path}")
    result = correct_overview_file(
        path,
        settings,
        provider=provider,
        model=model,
        use_model=not no_model,
    )
    typer.echo(f"wrote={result['path']}")
    typer.echo(f"run_id={result['run_id']}")
    typer.echo(f"findings={len(result['findings'])}")


@app.command("send-report")
def send_report(
    path: Path,
) -> None:
    """Email an existing markdown report file."""
    if not path.exists() or not path.is_file():
        raise typer.BadParameter(f"Report not found: {path}")
    settings = get_settings()
    try:
        ok = send_existing_report(settings, path)
    except ReportDeliveryError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if not ok:
        raise typer.Exit(code=1)
    typer.echo(f"sent={path}")


@app.command("digest")
def digest(
    dry_run: bool = typer.Option(False, "--dry-run", help="Skip email and news-state writes."),
    provider: str | None = typer.Option(None, "--provider", help="anthropic or openai."),
    model: str | None = typer.Option(None, "--model", help="Override LLM model."),
) -> None:
    """Weekly news digest: analyze new RSS items and email a digest."""
    settings = get_settings()
    try:
        result = run_digest(settings, dry_run=dry_run, provider=provider, model=model)
    except AnalysisConfigurationError as exc:
        raise typer.BadParameter(str(exc)) from exc
    except Exception as exc:
        if not dry_run:
            send_failure_alert(settings, str(exc))
        raise
    typer.echo(f"status={result['status']}")
    typer.echo(f"item_count={result['item_count']}")
    typer.echo(f"emailed={result['emailed']}")
    if not dry_run and not result["emailed"]:
        raise typer.Exit(code=1)


@app.command("issue")
def issue_cmd(
    action: str = typer.Argument(..., help="draft, approve, preflight, claim-send, release-send, or send"),
    issue_date: str | None = typer.Option(None, "--date", help="Issue date in YYYY-MM-DD format."),
    approved_by: str = typer.Option("", "--approved-by", help="Name recorded on approval."),
) -> None:
    """Draft, approve, claim, or send the reader issue. Unattended runs only draft."""
    from uap_signal.reader_issue import (
        IssueError,
        approve_issue,
        claim_reader_send,
        draft_issue,
        preflight_reader_send,
        release_reader_send,
        send_reader_issue,
    )

    settings = get_settings()
    day = _parse_date(issue_date)
    root = Path.cwd()
    news_path = Path(settings.state_dir) / "last_digest.json"
    news_clusters = []
    if news_path.is_file():
        payload = json.loads(news_path.read_text(encoding="utf-8"))
        from uap_signal.news_quality import iso_week_id

        if payload.get("week") == iso_week_id(day):
            news_clusters = payload.get("clusters") or []
    try:
        if action == "draft":
            issue = draft_issue(
                root=root,
                issue_day=day,
                news_clusters=news_clusters,
                corrections_contact=settings.corrections_contact,
                postal_address=settings.postal_address,
            )
        elif action == "approve":
            issue = approve_issue(root, day, approved_by)
        elif action == "send":
            issue = send_reader_issue(settings, root, day, require_live=True)
        elif action == "preflight":
            issue, _body = preflight_reader_send(settings, root, day, require_live=True)
        elif action == "claim-send":
            issue = claim_reader_send(root, day)
        elif action == "release-send":
            issue = release_reader_send(root, day)
        else:
            raise typer.BadParameter("action must be draft, approve, preflight, claim-send, release-send, or send")
    except IssueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"status={issue['status']}")
    typer.echo(f"subject={issue['subject']}")
    typer.echo(f"site_url={issue['site_url']}")


@app.command("send-test")
def send_test() -> None:
    """Send a short SMTP/Resend connectivity test email."""
    settings = get_settings()
    body = (
        f"# UAP Signal test email\n\n"
        f"Provider: `{settings.email_provider}`\n\n"
        f"If you received this, email delivery is working."
    )
    ok = send_markdown_email(settings, subject="UAP Signal test email", markdown_body=body)
    if not ok:
        raise typer.Exit(code=1)
    typer.echo("sent=test")


@app.command("backfill-email")
def backfill_email() -> None:
    """Email all existing reports in reports/ as separate messages (oldest first)."""
    settings = get_settings()
    sent = backfill_existing_reports(settings)
    if not sent:
        typer.echo("sent=0")
        raise typer.Exit(code=1)
    for path in sent:
        typer.echo(f"sent={path}")


if __name__ == "__main__":
    app()
