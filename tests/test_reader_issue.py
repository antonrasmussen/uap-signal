import shutil
from datetime import date
from pathlib import Path

import pytest

from uap_signal.config import Settings
from uap_signal.reader_issue import IssueError, approve_issue, draft_issue, send_reader_issue

ROOT = Path(__file__).resolve().parents[1]


def _settings(**overrides) -> Settings:
    base = dict(
        database_path=":memory:",
        provider="openai",
        anthropic_api_key=None,
        openai_api_key=None,
        model="gpt-4.1-mini",
        max_items=25,
        request_timeout_seconds=30,
        email_provider="smtp",
        email_from="reports@example.com",
        email_to="owner@example.com",
        alert_email_to="alert@example.com",
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        smtp_user="",
        smtp_password="",
        resend_api_key="",
        reports_dir="reports",
        state_dir="state",
        operator_email_to="operator@example.com",
        reader_audience="buttondown",
        buttondown_api_key="test-key",
        corrections_contact="owner@example.com",
        postal_address="1 Example Street",
    )
    base.update(overrides)
    return Settings(**base)


def _root(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "cases", tmp_path / "cases")
    (tmp_path / "dashboard").mkdir()
    return tmp_path


def test_quiet_week_draft_is_case_led(tmp_path):
    root = _root(tmp_path)
    issue = draft_issue(root=root, issue_day=date(2027, 1, 4), news_clusters=[])
    assert issue["quiet_week"] is True
    assert issue["lead_case"] == "kearney-1957"
    assert issue["explained_case"] == "gemini-4"
    markdown = (root / "issues" / "2027-01-04.md").read_text(encoding="utf-8")
    assert "Unsubscribe:" in markdown
    assert "In the news" not in markdown
    page = (root / "dashboard" / "issue" / "2027-01-04.html").read_text(encoding="utf-8")
    assert "Kearney, 1957" in page
    email = (root / "issues" / "2027-01-04.html").read_text(encoding="utf-8")
    assert "prefers-color-scheme: dark" in email
    assert len(email.encode("utf-8")) < 100_000


def test_news_issue_includes_up_to_three_clusters(tmp_path):
    root = _root(tmp_path)
    clusters = [
        {"title": f"Story {n}", "summary": "A reported sighting.", "url": f"https://example.com/{n}"}
        for n in range(4)
    ]
    issue = draft_issue(root=root, issue_day=date(2027, 1, 11), news_clusters=clusters)
    markdown = (root / "issues" / "2027-01-11.md").read_text(encoding="utf-8")
    assert issue["quiet_week"] is False
    assert markdown.count("### Story") == 3
    assert "What the files say:" in markdown


def test_send_requires_approval_and_live_page(tmp_path, monkeypatch):
    root = _root(tmp_path)
    draft_issue(root=root, issue_day=date(2027, 1, 18), news_clusters=[])
    settings = _settings()
    with pytest.raises(IssueError, match="not approved"):
        send_reader_issue(settings, root, date(2027, 1, 18), require_live=False)
    approve_issue(root, date(2027, 1, 18), "owner")
    with pytest.raises(IssueError, match="did not return 200"):
        send_reader_issue(settings, root, date(2027, 1, 18), require_live=True, live_checker=lambda url: False)
    with pytest.raises(IssueError, match="POSTAL_ADDRESS"):
        send_reader_issue(_settings(postal_address=""), root, date(2027, 1, 18), require_live=False)
    with pytest.raises(IssueError, match="READER_AUDIENCE"):
        send_reader_issue(_settings(reader_audience=""), root, date(2027, 1, 18), require_live=False)

    posted = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"id": "em_123"}

    def fake_post(url, headers, json, timeout):
        posted["url"] = url
        posted["json"] = json
        return FakeResponse()

    def fake_patch(url, headers, json, timeout):
        posted["patch"] = json
        return FakeResponse()

    monkeypatch.setattr("uap_signal.reader_issue.httpx.post", fake_post)
    monkeypatch.setattr("uap_signal.reader_issue.httpx.patch", fake_patch)
    sent = send_reader_issue(settings, root, date(2027, 1, 18), require_live=True, live_checker=lambda url: True)
    assert sent["status"] == "sent"
    assert posted["json"]["status"] == "draft"
    assert "subscribers" not in posted["json"]
