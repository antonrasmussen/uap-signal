"""Operator mail stays on the operator address; syndicated headlines become one story."""

from __future__ import annotations

from pathlib import Path

from uap_signal import analyzer, pipeline
from uap_signal.digest_rank import cluster_news, rank_clusters
from uap_signal.mailer import send_failure_alert, send_markdown_email, send_reader_email
from uap_signal.models import ContentType, Release, SourceTrust
from uap_signal.pipeline import run_digest

ROOT = Path(__file__).resolve().parents[1]


def _item(url: str, title: str, publisher: str) -> Release:
    return Release(
        url=url,
        title=title,
        source_name="news_rss",
        source_trust=SourceTrust.MAJOR_NEWS,
        content_type=ContentType.RSS_ENTRY,
        published_date="Mon, 28 Dec 2026 12:00:00 +0000",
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


def test_monday_workflows_share_concurrency_and_rebase():
    daily = (ROOT / ".github/workflows/daily.yml").read_text(encoding="utf-8")
    weekly = (ROOT / ".github/workflows/weekly-digest.yml").read_text(encoding="utf-8")
    for text in (daily, weekly):
        assert "uap-signal-main-push" in text
        assert "git pull --rebase origin main" in text
