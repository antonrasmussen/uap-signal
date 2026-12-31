"""Digest safety: Google pages are never articles, failed sends do not consume state, and bad URLs can be repaired."""

from __future__ import annotations

import json
from datetime import date, timedelta
from email.utils import format_datetime
from pathlib import Path

from typer.testing import CliRunner

from uap_signal import analyzer, cli, pipeline
from uap_signal.documents import derive_access
from uap_signal.models import ContentType, Release, SourceCoverage, SourceTrust
from uap_signal.news_quality import (
    article_text_is_usable,
    decode_feed_text,
    is_google_host,
    published_in_window,
    repair_seen_news_urls,
)
from uap_signal.pipeline import run_digest
from uap_signal.sources import news_rss
from uap_signal.state import NewsState, load_news_state, save_news_state

INTERSTITIAL = (Path(__file__).parent / "fixtures" / "news" / "google_interstitial.html").read_text(encoding="utf-8")
ARTICLE = (
    "Pentagon officials released a new batch of UAP files describing radar tracks and witness reports. "
    * 12
)
GOOGLE_SEARCH = "https://www.google.com/search?q=site:example.com+Pentagon+releases+UAP+files&btnI"
GOOGLE_NEWS = (
    "https://news.google.com/rss/articles/CBMiTESTARTICLE?oc=5"
)
PUBLISHER = "https://www.example.com/pentagon-releases-uap-files"


def _recent_rfc2822(days_ago: int = 1) -> str:
    from datetime import datetime, timezone

    stamp = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return format_datetime(stamp)


def _news(url: str, title: str = "Pentagon releases UAP files", text: str = ARTICLE, *, days_ago: int = 1) -> Release:
    return Release(
        url=url,
        title=title,
        source_name="news_rss",
        source_trust=SourceTrust.MAJOR_NEWS,
        content_type=ContentType.RSS_ENTRY,
        published_date=_recent_rfc2822(days_ago),
        raw_text=f"{title}. {text}",
        metadata={"publisher": "Example News", "google_rss_url": GOOGLE_NEWS, "text_source": "article_extract"},
    )


def test_decode_feed_text_turns_nbsp_into_spaces():
    assert decode_feed_text("New UFO files&nbsp;&nbsp;CBS News") == "New UFO files  CBS News"
    assert "&nbsp;" not in decode_feed_text("headline&nbsp;&nbsp;Publisher")


def test_google_hosts_are_rejected():
    assert is_google_host(GOOGLE_SEARCH)
    assert is_google_host(GOOGLE_NEWS)
    assert is_google_host("https://www.google.com/url?q=https://example.com")
    assert not is_google_host(PUBLISHER)


def test_interstitial_text_is_not_an_article():
    assert not article_text_is_usable(INTERSTITIAL, "Pentagon releases UAP files")
    assert not article_text_is_usable(
        "Our systems have detected unusual traffic from your computer network. Please enable JavaScript.",
        "Pentagon releases UAP files",
    )
    assert article_text_is_usable(ARTICLE, "Pentagon releases UAP files")


def test_resolve_rejects_google_host(monkeypatch):
    class FakeResponse:
        status_code = 200
        url = GOOGLE_SEARCH
        text = INTERSTITIAL
        headers = {"content-type": "text/html"}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            return FakeResponse()

    monkeypatch.setattr(news_rss.httpx, "Client", FakeClient)
    assert news_rss._resolve_publisher_url(GOOGLE_NEWS) is None


def test_http_200_that_stays_on_google_search_is_rejected(monkeypatch):
    class FakeResponse:
        status_code = 200
        url = "https://www.google.com/search?q=site:example.com+Pentagon+releases+UAP+files"
        text = INTERSTITIAL
        headers = {"content-type": "text/html"}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            return FakeResponse()

    monkeypatch.setattr(news_rss.httpx, "Client", FakeClient)
    assert news_rss._resolve_publisher_url(GOOGLE_SEARCH) is None


def test_google_url_is_never_full_text():
    release = Release(
        url=GOOGLE_SEARCH,
        title="Pentagon releases UAP files",
        source_name="news_rss",
        source_trust=SourceTrust.MAJOR_NEWS,
        content_type=ContentType.RSS_ENTRY,
        raw_text=ARTICLE,
        metadata={"text_source": "article_extract"},
    )
    access = derive_access(release)
    assert access.coverage != SourceCoverage.FULL_TEXT


def test_fetch_falls_back_to_headline_only_when_article_cannot_be_read(monkeypatch):
    entry = {
        "title": "Pentagon releases UAP files - Example News",
        "summary": "Pentagon releases UAP files&nbsp;&nbsp;Example News",
        "link": GOOGLE_NEWS,
        "published": _recent_rfc2822(),
        "source": {"title": "Example News", "href": "https://www.example.com"},
    }

    class Parsed:
        entries = [entry]

    monkeypatch.setattr(news_rss.feedparser, "parse", lambda _url: Parsed())
    monkeypatch.setattr(news_rss, "_resolve_publisher_url", lambda _url: GOOGLE_SEARCH)
    monkeypatch.setattr(news_rss, "_extract_article_text", lambda _url: INTERSTITIAL)
    monkeypatch.setattr(news_rss.time, "sleep", lambda _s: None)

    items = news_rss.fetch(date.today(), extract_content=True)
    assert len(items) == 1
    item = items[0]
    assert item.url == GOOGLE_NEWS
    assert item.metadata["text_source"] == "feed_snippet"
    assert "&nbsp;" not in (item.raw_text or "")
    assert "<" not in (item.raw_text or "")
    assert derive_access(item).coverage == SourceCoverage.CATALOG_ONLY


def test_digest_date_window_drops_old_and_undated_items(settings, monkeypatch):
    recent = _news("https://news.example/recent", "Recent Pentagon UAP story", days_ago=2)
    old = _news("https://news.example/old", "September release coverage", days_ago=40)
    undated = _news("https://news.example/undated", "Undated story")
    undated.published_date = None

    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [recent, old, undated])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)

    out = run_digest(settings)
    assert out["item_count"] == 1
    assert "Recent Pentagon UAP story" in out["markdown"]
    assert "September release coverage" not in out["markdown"]
    assert published_in_window(recent.published_date, date.today())
    assert not published_in_window(old.published_date, date.today())
    assert not published_in_window(None, date.today())


def test_all_items_fail_alerts_owner_and_sends_no_digest(settings, monkeypatch):
    bad = [
        _news(GOOGLE_SEARCH, "Google page one", INTERSTITIAL),
        _news(GOOGLE_SEARCH + "&x=2", "Google page two", INTERSTITIAL),
    ]
    sent: list[str] = []
    alerts: list[str] = []

    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: bad)
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: sent.append("digest") or True)
    monkeypatch.setattr(pipeline, "send_failure_alert", lambda _settings, message: alerts.append(message))

    out = run_digest(settings)
    assert out["emailed"] is False
    assert out.get("blocked") is True
    assert sent == []
    assert alerts
    state = load_news_state(settings.state_dir)
    assert not state.has(bad[0].url)


def test_mixed_digest_keeps_only_honest_items(settings, monkeypatch):
    honest = _news(PUBLISHER, "Pentagon releases UAP files")
    bad = _news(GOOGLE_SEARCH, "Google interstitial item", INTERSTITIAL)
    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [honest, bad])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)

    out = run_digest(settings)
    assert out["item_count"] == 1
    assert PUBLISHER in out["markdown"]
    assert GOOGLE_SEARCH not in out["markdown"]
    assert "Google interstitial item" not in out["markdown"]


def test_failed_send_leaves_seen_news_unchanged(settings, monkeypatch):
    item = _news(PUBLISHER, "Pentagon releases UAP files")
    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [item])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: False)

    out = run_digest(settings)
    assert out["emailed"] is False
    state = load_news_state(settings.state_dir)
    assert not state.has(item.url)
    assert not state.is_failed(item.url)


def test_week_receipt_prevents_second_send(settings, monkeypatch):
    item = _news(PUBLISHER, "Pentagon releases UAP files")
    sends = {"n": 0}

    def send(*_a, **_k):
        sends["n"] += 1
        return True

    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [item])
    monkeypatch.setattr(pipeline, "send_markdown_email", send)

    first = run_digest(settings)
    assert first["emailed"] is True
    # Simulate a crash after send: receipt exists, but seen-news was not updated.
    save_news_state(settings.state_dir, NewsState())
    second = run_digest(settings)
    assert sends["n"] == 1
    assert second["emailed"] is True
    assert load_news_state(settings.state_dir).has(item.url)


def test_migrate_seen_news_removes_google_search_urls_only():
    urls = [
        GOOGLE_SEARCH,
        "https://www.google.com/search?q=site:example.com+old+story",
        GOOGLE_NEWS,
        PUBLISHER,
    ]
    kept, removed = repair_seen_news_urls(urls)
    assert GOOGLE_SEARCH in removed
    assert "https://www.google.com/search?q=site:example.com+old+story" in removed
    assert kept == [GOOGLE_NEWS, PUBLISHER]


def test_cli_digest_exits_nonzero_when_send_fails(settings, monkeypatch):
    item = _news(PUBLISHER)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [item])
    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: False)

    result = CliRunner().invoke(cli.app, ["digest"])
    assert result.exit_code == 1
    assert "emailed=False" in result.stdout


def test_quiet_week_sends_empty_digest_without_alert(settings, monkeypatch):
    sent: list[str] = []
    alerts: list[str] = []
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: sent.append("digest") or True)
    monkeypatch.setattr(pipeline, "send_failure_alert", lambda _settings, message: alerts.append(message))

    out = run_digest(settings)
    assert out["emailed"] is True
    assert out.get("blocked") is False
    assert out["item_count"] == 0
    assert sent == ["digest"]
    assert alerts == []


def test_source_failure_does_not_send_or_lock_the_week(settings, monkeypatch):
    sent: list[str] = []
    alerts: list[str] = []

    def failed_fetch(*_a, **kwargs):
        errors = kwargs.get("errors")
        if errors is not None:
            errors.append("news_rss: RuntimeError: feed down")
        return []

    monkeypatch.setattr(pipeline, "fetch_all", failed_fetch)
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: sent.append("digest") or True)
    monkeypatch.setattr(pipeline, "send_failure_alert", lambda _settings, message: alerts.append(message))

    out = run_digest(settings)
    assert out["emailed"] is False
    assert out.get("blocked") is True
    assert sent == []
    assert alerts
    assert not (Path(settings.state_dir) / "digest_runs.json").exists()


def test_empty_bozo_feed_raises_instead_of_looking_quiet(monkeypatch):
    class Parsed:
        entries = []
        bozo = True
        bozo_exception = RuntimeError("timed out")
        status = 0

    monkeypatch.setattr(news_rss.feedparser, "parse", lambda _url: Parsed())
    try:
        news_rss.fetch(date.today(), extract_content=False)
    except RuntimeError as exc:
        assert "Google News RSS fetch failed" in str(exc)
    else:
        raise AssertionError("empty failed feed should not look like a quiet week")


def test_rejected_feed_entry_does_not_hide_later_story(settings, monkeypatch):
    bad = _news(GOOGLE_SEARCH, "Google interstitial item", INTERSTITIAL)
    good = _news(PUBLISHER, "Pentagon releases UAP files")
    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [bad, good])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)
    settings.max_items = 1

    out = run_digest(settings)
    assert out["emailed"] is True
    assert out["item_count"] == 1
    assert PUBLISHER in out["markdown"]
    assert "Google interstitial item" not in out["markdown"]


def test_all_analyses_fail_does_not_send_or_record_receipt(settings, monkeypatch):
    item = _news(PUBLISHER, "Pentagon releases UAP files")
    sent: list[str] = []
    alerts: list[str] = []
    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("provider outage")))
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [item])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: sent.append("digest") or True)
    monkeypatch.setattr(pipeline, "send_failure_alert", lambda _settings, message: alerts.append(message))

    out = run_digest(settings)
    assert out["emailed"] is False
    assert out.get("blocked") is True
    assert sent == []
    assert alerts
    assert not load_news_state(settings.state_dir).has(item.url)
    assert not (Path(settings.state_dir) / "digest_runs.json").exists()


def test_google_news_alias_prevents_resend_when_extraction_later_succeeds(settings, monkeypatch):
    first = _news(GOOGLE_NEWS, "Pentagon releases UAP files", text="Pentagon releases UAP files. Example News")
    first.metadata = {"publisher": "Example News", "google_rss_url": GOOGLE_NEWS, "text_source": "feed_snippet"}
    first.raw_text = "Pentagon releases UAP files Example News"
    later = _news(PUBLISHER, "Pentagon releases UAP files")
    later.metadata = {"publisher": "Example News", "google_rss_url": GOOGLE_NEWS, "text_source": "article_extract"}
    sends = {"n": 0}

    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: sends.__setitem__("n", sends["n"] + 1) or True)

    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [first])
    assert run_digest(settings)["item_count"] == 1
    Path(settings.state_dir, "digest_runs.json").unlink()
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [later])
    second = run_digest(settings)
    assert sends["n"] == 2  # quiet second week still sends; the story itself must not return
    assert second["item_count"] == 0
    assert PUBLISHER not in second["markdown"]
    assert load_news_state(settings.state_dir).has(GOOGLE_NEWS)


def test_html_feed_summary_is_stripped_on_headline_fallback(monkeypatch):
    entry = {
        "title": "Pentagon releases UAP files - Example News",
        "summary": '<a href="https://news.google.com/articles/x">Pentagon releases UAP files</a>&nbsp;<font>Example News</font>',
        "link": GOOGLE_NEWS,
        "published": _recent_rfc2822(),
        "source": {"title": "Example News", "href": "https://www.example.com"},
    }

    class Parsed:
        entries = [entry]

    monkeypatch.setattr(news_rss.feedparser, "parse", lambda _url: Parsed())
    monkeypatch.setattr(news_rss, "_resolve_publisher_url", lambda _url: None)
    monkeypatch.setattr(news_rss.time, "sleep", lambda _s: None)

    item = news_rss.fetch(date.today(), extract_content=True)[0]
    assert item.url == GOOGLE_NEWS
    assert "<" not in (item.raw_text or "")
    assert "href" not in (item.raw_text or "")
    assert "Pentagon releases UAP files" in (item.raw_text or "")
    assert "Example News" in (item.raw_text or "")


def test_empty_feed_summary_falls_back_to_title(monkeypatch):
    entry = {
        "title": "Pentagon releases UAP files - Example News",
        "summary": "",
        "link": GOOGLE_NEWS,
        "published": _recent_rfc2822(),
        "source": {"title": "Example News", "href": "https://www.example.com"},
    }

    class Parsed:
        entries = [entry]

    monkeypatch.setattr(news_rss.feedparser, "parse", lambda _url: Parsed())
    monkeypatch.setattr(news_rss, "_resolve_publisher_url", lambda _url: None)

    item = news_rss.fetch(date.today(), extract_content=True)[0]
    assert item.raw_text == "Pentagon releases UAP files - Example News"
    assert item.metadata["text_source"] == "feed_snippet"


def test_receipt_is_saved_before_seen_news(settings, monkeypatch):
    item = _news(PUBLISHER, "Pentagon releases UAP files")
    sends = {"n": 0}

    def boom(*_a, **_k):
        raise OSError("seen-news write failed")

    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: {"summary": "Fine.", "claims": []})
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [item])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: sends.__setitem__("n", sends["n"] + 1) or True)
    monkeypatch.setattr(pipeline, "save_news_state", boom)

    try:
        run_digest(settings)
    except OSError:
        pass
    assert sends["n"] == 1
    assert (Path(settings.state_dir) / "digest_runs.json").exists()

    monkeypatch.setattr(pipeline, "save_news_state", save_news_state)
    second = run_digest(settings)
    assert sends["n"] == 1
    assert second.get("duplicate_prevented") is True
    assert load_news_state(settings.state_dir).has(item.url)


def test_repair_seen_news_file_round_trip(tmp_path):
    path = tmp_path / "seen_news.json"
    path.write_text(json.dumps({"urls": [GOOGLE_SEARCH, GOOGLE_NEWS, PUBLISHER], "failed_urls": []}), encoding="utf-8")
    payload = json.loads(path.read_text(encoding="utf-8"))
    kept, removed = repair_seen_news_urls(payload["urls"])
    assert removed == [GOOGLE_SEARCH]
    assert kept == [GOOGLE_NEWS, PUBLISHER]
