from datetime import date
from pathlib import Path

from uap_signal.models import AnalysisResult, Classification, ContentType, Release, SourceCoverage, SourceTrust
from uap_signal.report import (
    ReportItem,
    Synthesis,
    composition_stats,
    group_by_coverage,
    render_digest,
    render_heartbeat,
    render_release_report,
    subject_from_markdown_path,
)
from uap_signal.state import ReleaseState


def _item(title: str, coverage: SourceCoverage = SourceCoverage.CATALOG_ONLY, agency: str = "DoW") -> ReportItem:
    release = Release(
        url=f"https://example.gov/{title}",
        title=title,
        source_name="warufo",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        metadata={"agency": agency, "data_release": "05"},
    )
    analysis = AnalysisResult(
        release_url=release.url,
        classification=Classification.GENUINELY_NEW,
        summary=f"Summary for {title}",
        why_it_matters="Why it matters",
        coverage=coverage,
    )
    return ReportItem(release=release, analysis=analysis)


def test_composition_and_coverage_grouping():
    items = [
        _item("Top A", SourceCoverage.FULL_TEXT, "FBI"),
        _item("High B", SourceCoverage.PARTIAL_TEXT, "DoW"),
        _item("Mid C", SourceCoverage.CATALOG_ONLY, "CIA"),
        _item("Gone D", SourceCoverage.UNAVAILABLE, "CIA"),
    ]
    stats = composition_stats(items)
    assert stats["count"] == 4
    assert stats["agencies"]["FBI"] == 1
    assert stats["coverage"] == {"full_text": 1, "partial_text": 1, "catalog_only": 1, "unavailable": 1}
    groups = group_by_coverage(items)
    assert [i.release.title for i in groups["text"]] == ["High B", "Top A"]
    assert [i.release.title for i in groups["catalog"]] == ["Mid C"]
    assert [i.release.title for i in groups["unavailable"]] == ["Gone D"]


def test_render_release_report_contains_sections():
    state = ReleaseState()
    state.mark("04", file_count=40, release_date="2026-07-10")
    markdown = render_release_report(
        release_id="05",
        report_date=date(2026, 8, 7),
        release_date=date(2026, 8, 7),
        primary=[_item("FBI-UAP-D032", SourceCoverage.FULL_TEXT, "FBI"), _item("DOW-UAP-PR117", SourceCoverage.FULL_TEXT)],
        news=[_item("CBS covers release", SourceCoverage.CATALOG_ONLY, "news_rss")],
        synthesis=Synthesis(
            executive_summary="Release 05 dropped today with FBI and DoW items.",
            key_findings=["Finding one", "Finding two", "Finding three"],
            character="Unresolved sensor + FBI triangles",
            next_steps=["Watch Gulf of Oman videos"],
        ),
        state=state,
    )
    assert "# PURSUE Release 05 — UAP Signal Intelligence Report" in markdown
    assert "## Executive Summary" in markdown
    assert "## Methodology" in markdown
    assert "## Release 05: Primary Document Analysis" in markdown  # every item had full text
    assert "## News Cycle" in markdown
    assert "## Cross-Release Comparison" in markdown
    assert "## Quality Checks" in markdown
    assert "**Run ID:**" in markdown
    assert "FBI-UAP-D032" in markdown
    assert "Finding one" in markdown


def test_render_heartbeat_and_digest():
    heartbeat = render_heartbeat(
        report_date=date(2026, 8, 8),
        seen_releases=["01", "02", "05"],
        latest_release="05",
    )
    assert "No new PURSUE release detected today" in heartbeat
    digest = render_digest(report_date=date(2026, 8, 11), items=[_item("News item")])
    assert "Weekly News Digest" in digest
    assert "News item" in digest


def test_subject_from_markdown_path():
    path = Path("reports/2026-08-07-pursue-release-05-report.md")
    assert subject_from_markdown_path(path) == "PURSUE Release 05 — UAP Signal Report (2026-08-07)"
