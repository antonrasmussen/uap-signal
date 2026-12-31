import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from uap_signal.config import Settings
from uap_signal.reader_issue import (
    IssueError,
    approve_issue,
    claim_reader_send,
    draft_issue,
    release_reader_send,
    send_reader_issue,
)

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
        reader_audience="readers@example.com",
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
    later = draft_issue(root=root, issue_day=date(2027, 1, 11), news_clusters=[])
    assert issue["quiet_week"] is True
    assert issue["lead_case"] != later["lead_case"]
    assert issue["explained_case"] != issue["lead_case"]
    markdown = (root / "issues" / "2027-01-04.md").read_text(encoding="utf-8")
    assert "Unsubscribe:" in markdown
    assert "In the news" not in markdown
    page = (root / "dashboard" / "issue" / "2027-01-04.html").read_text(encoding="utf-8")
    assert issue["subject"] in page
    archive = (root / "dashboard" / "issues.html").read_text(encoding="utf-8")
    assert "2027-01-04" not in archive
    assert "{{ unsubscribe_url }}" not in page
    assert "unsubscribe link in the email" in page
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
    poisoned = draft_issue(
        root=root,
        issue_day=date(2027, 1, 12),
        news_clusters=[{"title": "<script>alert(1)</script>", "summary": "See [x](https://example.com/a)b)", "url": "javascript:alert(1)"}],
    )
    poisoned_page = (root / "dashboard" / "issue" / "2027-01-12.html").read_text(encoding="utf-8")
    assert "<script>" not in poisoned_page
    assert "javascript:" not in poisoned_page
    assert poisoned["status"] == "draft"


def test_send_requires_approval_and_live_page(tmp_path, monkeypatch):
    root = _root(tmp_path)
    draft_issue(
        root=root,
        issue_day=date(2027, 1, 18),
        news_clusters=[],
        postal_address="1 Example Street",
    )
    settings = _settings()
    with pytest.raises(IssueError, match="not approved"):
        send_reader_issue(settings, root, date(2027, 1, 18), require_live=False)
    approve_issue(root, date(2027, 1, 18), "owner")
    claim_reader_send(root, date(2027, 1, 18))
    with pytest.raises(IssueError, match="already claimed"):
        claim_reader_send(root, date(2027, 1, 18))
    with pytest.raises(IssueError, match="did not return 200"):
        send_reader_issue(settings, root, date(2027, 1, 18), require_live=True, live_checker=lambda url: "")
    with pytest.raises(IssueError, match="POSTAL_ADDRESS"):
        send_reader_issue(_settings(postal_address=""), root, date(2027, 1, 18), require_live=False)
    with pytest.raises(IssueError, match="READER_AUDIENCE"):
        send_reader_issue(_settings(reader_audience=""), root, date(2027, 1, 18), require_live=False)
    with pytest.raises(IssueError, match="READER_AUDIENCE"):
        send_reader_issue(_settings(reader_audience="operator@example.com"), root, date(2027, 1, 18), require_live=False)
    with pytest.raises(IssueError, match="BUTTONDOWN_API_KEY"):
        send_reader_issue(_settings(buttondown_api_key=""), root, date(2027, 1, 18), require_live=False)
    released = release_reader_send(root, date(2027, 1, 18))
    assert released["status"] == "approved"
    claim_reader_send(root, date(2027, 1, 18))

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
    (root / "issues" / "2027-01-18.html").write_text("<html>stale unchecked body</html>", encoding="utf-8")
    page = (root / "dashboard" / "issue" / "2027-01-18.html").read_text(encoding="utf-8")
    sent = send_reader_issue(settings, root, date(2027, 1, 18), require_live=True, live_checker=lambda url: page)
    assert sent["status"] == "sent"
    assert posted["json"]["status"] == "draft"
    assert "<html" in posted["json"]["body"]
    assert "stale unchecked body" not in posted["json"]["body"]
    assert "1 Example Street" in posted["json"]["body"]
    assert "subscribers" not in posted["json"]
    archive = (root / "dashboard" / "issues.html").read_text(encoding="utf-8")
    assert "2027-01-18" in archive
    with pytest.raises(IssueError, match="already sent"):
        approve_issue(root, date(2027, 1, 18), "owner")
    again = draft_issue(root=root, issue_day=date(2027, 1, 18), news_clusters=[])
    assert again["status"] == "sent"


def test_provider_attempt_keeps_send_claim(tmp_path, monkeypatch):
    root = _root(tmp_path)
    draft_issue(root=root, issue_day=date(2027, 1, 25), news_clusters=[], postal_address="1 Example Street")
    approve_issue(root, date(2027, 1, 25), "owner")
    claim_reader_send(root, date(2027, 1, 25))

    def fail_post(url, headers, json, timeout):
        raise RuntimeError("buttondown unavailable")

    monkeypatch.setattr("uap_signal.reader_issue.httpx.post", fail_post)
    with pytest.raises(RuntimeError, match="buttondown unavailable"):
        send_reader_issue(_settings(), root, date(2027, 1, 25), require_live=False)
    with pytest.raises(IssueError, match="already attempted"):
        release_reader_send(root, date(2027, 1, 25))
    with pytest.raises(IssueError, match="already attempted"):
        send_reader_issue(_settings(), root, date(2027, 1, 25), require_live=False)


def test_approval_binds_subject_and_regenerates_page(tmp_path):
    root = _root(tmp_path)
    draft_issue(root=root, issue_day=date(2027, 2, 1), news_clusters=[], postal_address="1 Example Street")
    markdown_path = root / "issues" / "2027-02-01.md"
    markdown_path.write_text(markdown_path.read_text(encoding="utf-8") + "\nCorrected note.\n", encoding="utf-8")
    approve_issue(root, date(2027, 2, 1), "owner")
    page = (root / "dashboard" / "issue" / "2027-02-01.html").read_text(encoding="utf-8")
    assert "Corrected note." in page
    assert "issue-approval:" in page
    issue_path = root / "issues" / "2027-02-01.json"
    issue = json.loads(issue_path.read_text(encoding="utf-8"))
    issue["subject"] = "Changed after approval"
    issue_path.write_text(json.dumps(issue), encoding="utf-8")
    with pytest.raises(IssueError, match="changed after approval"):
        send_reader_issue(_settings(), root, date(2027, 2, 1), require_live=False)
