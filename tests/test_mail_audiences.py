"""Operator mail stays on the operator address; syndicated headlines become one story."""

from __future__ import annotations

from pathlib import Path

from uap_signal import analyzer, pipeline
from uap_signal.digest_rank import cluster_news, rank_clusters
from uap_signal.mailer import send_failure_alert, send_markdown_email, send_reader_email
from uap_signal.models import ContentType, Release, SourceTrust
from uap_signal.pipeline import run_digest
from uap_signal.state import load_news_state

ROOT = Path(__file__).resolve().parents[1]


def _recent_rfc2822() -> str:
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime

    return format_datetime(datetime.now(timezone.utc) - timedelta(days=1))


def _item(url: str, title: str, publisher: str) -> Release:
    return Release(
        url=url,
        title=title,
        source_name="news_rss",
        source_trust=SourceTrust.MAJOR_NEWS,
        content_type=ContentType.RSS_ENTRY,
        published_date=_recent_rfc2822(),
        raw_text=title + " " + ("Pentagon released UAP files. " * 20),
        metadata={"publisher": publisher, "text_source": "article_extract"},
    )


def test_operator_send_ignores_reader_settings(settings, monkeypatch):
    settings.email_to = "owner@example.com"
    settings.operator_email_to = "operator@example.com"
    settings.alert_email_to = "alert@example.com"
    settings.reader_audience = "readers@example.com"
    seen: list[str] = []

    def fake_send(_settings, subject, html_body, text_body, to=None):
        seen.append(to or _settings.operator_recipient)
        return True

    monkeypatch.setattr("uap_signal.mailer.send_email", fake_send)
    assert send_markdown_email(settings, subject="Heartbeat", markdown_body="ok")
    assert seen == ["operator@example.com"]
    send_failure_alert(settings, "boom")
    assert seen[-1] == "alert@example.com"
    assert "readers@example.com" not in seen


def test_reader_send_fails_closed_when_audience_unset(settings):
    settings.reader_audience = ""
    assert send_reader_email(settings, subject="Issue", markdown_body="Hello") is False


def test_cluster_syndicated_headlines():
    items = [
        _item("https://kokh.example/story", "Pentagon releases new UAP files - KOKH", "KOKH"),
        _item("https://kfox.example/story", "Pentagon releases new UAP files - KFOX", "KFOX"),
        _item("https://wgxa.example/story", "Pentagon releases new UAP files - WGXA", "WGXA"),
    ]
    clusters = cluster_news(items)
    assert len(clusters) == 1
    assert clusters[0].extra_outlets == 2


def test_digest_rank_is_explainable():
    readable = _item("https://news.example/a", "Readable Pentagon UAP story", "A")
    headline = _item("https://news.google.com/rss/articles/xyz", "Headline only UAP story", "B")
    headline.metadata = {"publisher": "B", "text_source": "feed_snippet"}
    ranked = rank_clusters(cluster_news([headline, readable]))
    assert ranked[0].representative.url == readable.url


def test_digest_clusters_syndicated_trio(settings, monkeypatch):
    items = [
        _item("https://kokh.example/story", "Pentagon releases new UAP files - KOKH", "KOKH"),
        _item("https://kfox.example/story", "Pentagon releases new UAP files - KFOX", "KFOX"),
        _item("https://wgxa.example/story", "Pentagon releases new UAP files - WGXA", "WGXA"),
    ]
    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: items)
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)
    out = run_digest(settings)
    assert out["item_count"] == 1
    assert "also covered by 2 other outlets" in out["markdown"].lower()
    assert "readable article before headline-only" in out["markdown"]


def test_short_place_tokens_and_changed_words_do_not_cluster():
    us = _item("https://news.example/us", "US Navy releases UAP files", "A")
    uk = _item("https://news.example/uk", "UK Navy releases UAP files", "B")
    begins = _item("https://news.example/begin", "Senate hearing on Pentagon UAP files begins Monday", "C")
    ends = _item("https://news.example/end", "Senate hearing on Pentagon UAP files ends Monday", "D")
    assert len(cluster_news([us, uk])) == 2
    assert len(cluster_news([begins, ends])) == 2
    dotted_us = _item("https://news.example/us-dotted", "U.S. Navy releases UAP files", "A")
    dotted_uk = _item("https://news.example/uk-dotted", "U.K. Navy releases UAP files", "B")
    assert len(cluster_news([us, dotted_us])) == 1
    assert len(cluster_news([dotted_us, dotted_uk])) == 2


def test_release_numbers_and_negation_do_not_cluster():
    five = _item("https://news.example/05", "Pentagon will release 05 UAP files", "A")
    six = _item("https://news.example/06", "Pentagon will release 06 UAP files", "B")
    denied = _item("https://news.example/no", "Pentagon will not release 05 UAP files", "C")
    assert len(cluster_news([five, six])) == 2
    assert len(cluster_news([five, denied])) == 2


def test_same_publisher_copies_are_not_extra_outlets():
    items = [
        _item("https://news.example/a", "Pentagon releases new UAP files - Example", "Example"),
        _item("https://news.example/b", "Pentagon releases new UAP files - Example", "Example"),
    ]
    clusters = cluster_news(items)
    assert len(clusters) == 1
    assert clusters[0].extra_outlets == 0


def test_iso_and_rfc_dates_compare_as_timestamps():
    from uap_signal.digest_rank import _published_sort_value

    older = _item("https://news.example/old", "Older story", "A")
    older.published_date = "Mon, 28 Dec 2026 12:00:00 +0000"
    newer = _item("https://news.example/new", "Newer story", "B")
    newer.published_date = "2026-12-29T12:00:00+00:00"
    assert _published_sort_value(newer) > _published_sort_value(older)


def test_reader_guard_compares_parsed_mailboxes(settings, monkeypatch):
    settings.operator_email_to = "Operator <readers@example.com>"
    settings.reader_audience = "readers@example.com"
    monkeypatch.setattr("uap_signal.mailer.send_email", lambda *a, **k: True)
    assert send_reader_email(settings, subject="Issue", markdown_body="Hello") is False


def test_digest_marks_syndicated_copies_outside_the_story_limit(settings, monkeypatch):
    copies = [
        _item("https://kokh.example/story", "Pentagon releases new UAP files - KOKH", "KOKH"),
        _item("https://kfox.example/story", "Pentagon releases new UAP files - KFOX", "KFOX"),
        _item("https://wgxa.example/story", "Pentagon releases new UAP files - WGXA", "WGXA"),
    ]
    other = _item("https://news.example/other", "Navy pilots report unusual lights", "Navy Times")
    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [*copies, other])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)
    settings.max_items = 2

    out = run_digest(settings)
    assert out["item_count"] == 2
    state = load_news_state(settings.state_dir)
    assert all(state.has(item.url) for item in copies)


def test_unusable_items_after_a_full_digest_do_not_block_send(settings, monkeypatch):
    good = [
        _item("https://news.example/one", "Navy pilots report unusual lights", "A"),
        _item("https://news.example/two", "Senate schedules a UAP hearing", "B"),
    ]
    bad = [
        _item("https://www.google.com/search?q=uap&btnI", "Google interstitial one", "C"),
        _item("https://www.google.com/search?q=uap2&btnI", "Google interstitial two", "D"),
    ]
    for item in bad:
        item.raw_text = "Our systems have detected unusual traffic"
        item.metadata = {"publisher": item.metadata["publisher"], "text_source": "feed_snippet"}
    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [*good, *bad])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)
    settings.max_items = 2

    out = run_digest(settings)
    assert out["emailed"] is True
    assert out.get("blocked") is False
    assert out["item_count"] == 2


def test_monday_workflows_share_concurrency_and_rebase():
    daily = (ROOT / ".github/workflows/daily.yml").read_text(encoding="utf-8")
    weekly = (ROOT / ".github/workflows/weekly-digest.yml").read_text(encoding="utf-8")
    friday = (ROOT / ".github/workflows/friday-reader-issue.yml").read_text(encoding="utf-8")
    missed = (ROOT / ".github/workflows/missed-issue.yml").read_text(encoding="utf-8")
    for text in (daily, weekly, friday):
        assert "uap-signal-main-push" in text
        assert "git pull --rebase origin main" in text
        assert "ref: main" in text
        assert "fetch-depth: 0" in text
    assert "0 12 * * 1" in weekly
    assert "issue draft" not in weekly
    assert "0 12 * * 5" in friday
    assert "issue draft --date" in friday
    assert "issue send" not in friday
    assert "0 12 * * 6" in missed
    assert "weekday() - 4" in friday
    assert "weekday() - 4" in missed
