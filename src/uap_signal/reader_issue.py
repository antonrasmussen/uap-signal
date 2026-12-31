"""Build, approve, and send the reader issue. Subscriber addresses stay out of this repo."""

from __future__ import annotations

import hashlib
import html
import json
import logging
import re
from datetime import date
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

import httpx

from uap_signal.config import Settings
from uap_signal.mailer import _sanitize_email_html, mailbox_identity

logger = logging.getLogger(__name__)

SITE_URL = "https://antonrasmussen.com/uap-signal/"
EXPLAINED = {"explained_by_investigators", "explanation_proposed"}


class IssueError(RuntimeError):
    """The reader issue cannot be drafted, approved, or sent."""


def load_reviewed_cases(cases_dir: Path) -> list[dict[str, Any]]:
    cases = []
    if not cases_dir.is_dir():
        return cases
    for path in sorted(cases_dir.glob("*.json")):
        case = json.loads(path.read_text(encoding="utf-8"))
        if str(case.get("reviewed_by") or "").strip() and str(case.get("reviewed_on") or "").strip():
            cases.append(case)
    return cases


def pick_lead_and_explained(cases: list[dict[str, Any]], issue_day: date) -> tuple[dict[str, Any], dict[str, Any]]:
    if not cases:
        raise IssueError("no reviewed cases are available for a reader issue")
    ordered = sorted(cases, key=lambda case: case["slug"])
    lead = ordered[issue_day.toordinal() % len(ordered)]
    explained_cases = [case for case in ordered if case["status"] in EXPLAINED and case["slug"] != lead["slug"]]
    if not explained_cases:
        explained_cases = [case for case in ordered if case["status"] in EXPLAINED] or [lead]
    explained = explained_cases[issue_day.toordinal() % len(explained_cases)]
    return lead, explained


def issue_subject(lead: dict[str, Any]) -> str:
    if lead["slug"] == "kearney-1957":
        return "Kearney, 1957: the file says there was no factual basis"
    return f"{lead['title']}: {lead.get('status', '').replace('_', ' ')}"


def _plain(text: str) -> str:
    return html.escape(str(text or ""), quote=False)


def _safe_http_url(url: str) -> str:
    text = str(url or "").strip()
    if text.startswith(("https://", "http://")) and not re.search(r"[\s<>]", text):
        return text.replace(")", "%29").replace("(", "%28")
    return SITE_URL


def content_sha256(markdown_body: str) -> str:
    return hashlib.sha256(markdown_body.encode("utf-8")).hexdigest()


def approval_fingerprint(subject: str, markdown_body: str) -> str:
    return content_sha256(f"{subject}\n{markdown_body}")


def render_issue_markdown(
    *,
    issue_day: date,
    lead: dict[str, Any],
    explained: dict[str, Any],
    news_clusters: list[dict[str, Any]],
    corrections_contact: str,
    postal_address: str,
    unsubscribe_url: str,
) -> str:
    lines = [
        f"# {issue_subject(lead)}",
        "",
        lead["hook"],
        "",
        f"Status: {lead['status'].replace('_', ' ')}.",
        "",
        f"[Read the case]({SITE_URL}case/{lead['slug']}.html)",
        "",
    ]
    if news_clusters:
        lines.append("## In the news")
        lines.append("")
        for cluster in news_clusters[:3]:
            title = _plain(cluster.get("title") or "News report")
            summary = _plain(cluster.get("summary") or "A news report from this week.")
            url = _safe_http_url(cluster.get("url") or SITE_URL)
            lines.append(f"### {title}")
            lines.append("")
            lines.append(summary)
            lines.append("")
            lines.append(
                "What the files say: this news report is not a released file. "
                f"The case pages say what the files contain. [Open the report]({url})"
            )
            lines.append("")
    lines.extend(
        [
            "## Explained",
            "",
            explained["hook"],
            "",
            f"[Read {explained['title']}]({SITE_URL}case/{explained['slug']}.html)",
            "",
            "## How this is made",
            "",
            f"UAP Signal reads the released files and says what they contain. [How this works]({SITE_URL}how-this-works.html)",
            "",
            f"Site: {SITE_URL}",
            "",
            f"Corrections: {corrections_contact or 'the site owner'}",
            "",
            f"Postal address: {postal_address or 'required before the first reader send'}",
            "",
            f"Unsubscribe: {unsubscribe_url}",
            "",
        ]
    )
    return "\n".join(lines)


def render_issue_html(markdown_body: str, subject: str) -> str:
    # Keep the reader email on the existing sanitizer, then wrap it with inline-friendly styles.
    import markdown as md

    body = _sanitize_email_html(md.markdown(markdown_body, extensions=["sane_lists"]))
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(subject)}</title>
  <style>
    body {{ font-family: Georgia, serif; line-height: 1.5; color: #111; background: #fff; max-width: 640px; margin: 0 auto; padding: 24px; }}
    a {{ color: #0969da; }}
    @media (prefers-color-scheme: dark) {{
      body {{ color: #e8eef5; background: #0b0f14; }}
      a {{ color: #7eb6ff; }}
    }}
  </style>
</head>
<body>
{body}
</body>
</html>
"""
    if len(page.encode("utf-8")) > 100_000:
        raise IssueError("reader issue HTML is over 100 KB")
    return page


def render_issue_page(issue: dict[str, Any], markdown_body: str) -> str:
    import markdown as md

    public_body = markdown_body.replace(
        "{{ unsubscribe_url }}",
        "Use the unsubscribe link in the email you received.",
    )
    body = _sanitize_email_html(md.markdown(public_body, extensions=["sane_lists"]))
    marker = content_sha256(markdown_body)
    approval = approval_fingerprint(issue["subject"], markdown_body)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(issue["subject"])} — UAP Signal</title>
  <meta name="description" content="{html.escape(issue["subject"], quote=True)}" />
  <link rel="canonical" href="{html.escape(issue["site_url"], quote=True)}" />
  <link rel="stylesheet" href="../assets/theme.css" />
</head>
<body class="page-issue" data-page="issue" data-prerendered="true">
  <header class="site-header compact">
    <p class="back"><a href="../index.html">← UAP Signal</a></p>
    <h1>{html.escape(issue["subject"])}</h1>
  </header>
  <main class="layout prose panel">
    <!-- issue-sha256: {marker} -->
    <!-- issue-approval: {approval} -->
    {body}
  </main>
  <footer class="site-footer"><p>Unidentified is not a finding of extraterrestrial origin.</p></footer>
</body>
</html>
"""


def draft_issue(
    *,
    root: Path,
    issue_day: date,
    news_clusters: list[dict[str, Any]] | None = None,
    corrections_contact: str = "",
    postal_address: str = "",
    unsubscribe_url: str = "{{ unsubscribe_url }}",
) -> dict[str, Any]:
    existing_path = root / "issues" / f"{issue_day.isoformat()}.json"
    if existing_path.is_file():
        existing = json.loads(existing_path.read_text(encoding="utf-8"))
        if existing.get("status") in {"approved", "sending", "sent"}:
            return existing
    cases = load_reviewed_cases(root / "cases")
    lead, explained = pick_lead_and_explained(cases, issue_day)
    clusters = list(news_clusters or [])[:3]
    subject = issue_subject(lead)
    site_url = f"{SITE_URL}issue/{issue_day.isoformat()}.html"
    markdown_body = render_issue_markdown(
        issue_day=issue_day,
        lead=lead,
        explained=explained,
        news_clusters=clusters,
        corrections_contact=corrections_contact,
        postal_address=postal_address,
        unsubscribe_url=unsubscribe_url,
    )
    html_email = render_issue_html(markdown_body, subject)
    issue = {
        "subject": subject,
        "lead_case": lead["slug"],
        "news_clusters": clusters,
        "explained_case": explained["slug"],
        "site_url": site_url,
        "status": "draft",
        "issue_date": issue_day.isoformat(),
        "quiet_week": not clusters,
        "content_sha256": content_sha256(markdown_body),
    }
    issues_dir = root / "issues"
    issues_dir.mkdir(parents=True, exist_ok=True)
    (issues_dir / f"{issue_day.isoformat()}.json").write_text(json.dumps(issue, indent=2), encoding="utf-8")
    (issues_dir / f"{issue_day.isoformat()}.md").write_text(markdown_body, encoding="utf-8")
    page_dir = root / "dashboard" / "issue"
    page_dir.mkdir(parents=True, exist_ok=True)
    (page_dir / f"{issue_day.isoformat()}.html").write_text(render_issue_page(issue, markdown_body), encoding="utf-8")
    (issues_dir / f"{issue_day.isoformat()}.html").write_text(html_email, encoding="utf-8")
    _write_archive(root)
    return issue


def write_issue_archive(root: Path) -> None:
    _write_archive(root)


def _write_archive(root: Path) -> None:
    items = []
    for path in sorted((root / "issues").glob("*.json"), reverse=True):
        issue = json.loads(path.read_text(encoding="utf-8"))
        if issue.get("status") != "sent":
            continue
        items.append(
            f'<li><a href="issue/{html.escape(path.stem)}.html">{html.escape(path.stem)}</a></li>'
        )
    archive = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Issues — UAP Signal</title>
  <link rel="stylesheet" href="assets/theme.css" />
</head>
<body class="page-issues" data-page="issues" data-prerendered="true">
  <header class="site-header compact">
    <p class="back"><a href="index.html">← UAP Signal</a></p>
    <h1>Issues</h1>
  </header>
  <main class="layout panel">
    <ul>{''.join(items) or '<li>No issue has been published yet.</li>'}</ul>
  </main>
</body>
</html>
"""
    (root / "dashboard" / "issues.html").write_text(archive, encoding="utf-8")


def load_issue(root: Path, issue_day: date) -> dict[str, Any]:
    path = root / "issues" / f"{issue_day.isoformat()}.json"
    if not path.is_file():
        raise IssueError(f"no issue draft for {issue_day.isoformat()}")
    return json.loads(path.read_text(encoding="utf-8"))


def approve_issue(root: Path, issue_day: date, approved_by: str) -> dict[str, Any]:
    issue = load_issue(root, issue_day)
    if issue.get("status") in {"sending", "sent"}:
        raise IssueError("reader issue was already sent")
    if not approved_by.strip():
        raise IssueError("approval needs a name")
    markdown_body = (root / "issues" / f"{issue_day.isoformat()}.md").read_text(encoding="utf-8")
    issue["content_sha256"] = approval_fingerprint(issue["subject"], markdown_body)
    issue["status"] = "approved"
    issue["approved_by"] = approved_by.strip()
    issue["approved_on"] = date.today().isoformat()
    (root / "issues" / f"{issue_day.isoformat()}.json").write_text(json.dumps(issue, indent=2), encoding="utf-8")
    page_dir = root / "dashboard" / "issue"
    page_dir.mkdir(parents=True, exist_ok=True)
    (page_dir / f"{issue_day.isoformat()}.html").write_text(render_issue_page(issue, markdown_body), encoding="utf-8")
    return issue


def issue_page_is_live(url: str, timeout: int = 20) -> str:
    request = Request(url, method="GET", headers={"User-Agent": "uap-signal-issue-check"})
    try:
        with urlopen(request, timeout=timeout) as response:
            if not 200 <= int(response.status) < 300:
                return ""
            return response.read().decode("utf-8", errors="replace")
    except (URLError, TimeoutError, ValueError):
        return ""


def claim_reader_send(root: Path, issue_day: date) -> dict[str, Any]:
    issue = load_issue(root, issue_day)
    if issue.get("status") in {"sending", "sent"}:
        raise IssueError("reader issue send was already claimed")
    if issue.get("status") != "approved":
        raise IssueError("reader issue is not approved")
    issue["status"] = "sending"
    (root / "issues" / f"{issue_day.isoformat()}.json").write_text(json.dumps(issue, indent=2), encoding="utf-8")
    return issue


def preflight_reader_send(
    settings: Settings,
    root: Path,
    issue_day: date,
    *,
    require_live: bool = True,
    live_checker=issue_page_is_live,
) -> tuple[dict[str, Any], str]:
    issue = load_issue(root, issue_day)
    if issue.get("status") == "sent":
        raise IssueError("reader issue was already sent")
    if issue.get("provider_attempted"):
        raise IssueError("reader issue delivery was already attempted")
    if issue.get("status") not in {"approved", "sending"}:
        raise IssueError("reader issue is not approved")
    page = root / "dashboard" / "issue" / f"{issue_day.isoformat()}.html"
    if not page.is_file():
        raise IssueError("issue page is missing; publish before send")
    body = (root / "issues" / f"{issue_day.isoformat()}.md").read_text(encoding="utf-8")
    digest = content_sha256(body)
    if issue.get("content_sha256") != approval_fingerprint(issue["subject"], body):
        raise IssueError("issue text changed after approval; not sending")
    if require_live:
        live_html = live_checker(issue["site_url"])
        if not live_html:
            raise IssueError("issue URL did not return 200; not sending")
        if f"issue-sha256: {digest}" not in str(live_html):
            raise IssueError("live issue page does not match the approved issue")
        if f"issue-approval: {issue['content_sha256']}" not in str(live_html):
            raise IssueError("live issue page does not match the approved subject")
    reader = mailbox_identity(settings.reader_audience)
    if not reader:
        raise IssueError("READER_AUDIENCE is not configured")
    blocked = {
        mailbox_identity(settings.operator_recipient),
        mailbox_identity(settings.alert_email_to),
        mailbox_identity(settings.email_to),
    }
    if reader in blocked:
        raise IssueError("READER_AUDIENCE must not reuse an operator address")
    if not settings.postal_address:
        raise IssueError("POSTAL_ADDRESS is required before a reader send")
    if settings.postal_address not in body:
        raise IssueError("drafted issue does not include the current postal address")
    if not settings.buttondown_api_key:
        raise IssueError("BUTTONDOWN_API_KEY is required for reader delivery")
    return issue, body


def release_reader_send(root: Path, issue_day: date) -> dict[str, Any]:
    issue = load_issue(root, issue_day)
    if issue.get("status") == "sent":
        return issue
    if issue.get("status") != "sending":
        return issue
    if issue.get("provider_attempted"):
        raise IssueError("reader issue delivery was already attempted")
    issue["status"] = "approved"
    (root / "issues" / f"{issue_day.isoformat()}.json").write_text(json.dumps(issue, indent=2), encoding="utf-8")
    return issue


def send_reader_issue(
    settings: Settings,
    root: Path,
    issue_day: date,
    *,
    require_live: bool = True,
    live_checker=issue_page_is_live,
) -> dict[str, Any]:
    issue, body = preflight_reader_send(
        settings,
        root,
        issue_day,
        require_live=require_live,
        live_checker=live_checker,
    )
    html_body = render_issue_html(body, issue["subject"])
    (root / "issues" / f"{issue_day.isoformat()}.html").write_text(html_body, encoding="utf-8")
    issue["provider_attempted"] = True
    (root / "issues" / f"{issue_day.isoformat()}.json").write_text(json.dumps(issue, indent=2), encoding="utf-8")
    response = httpx.post(
        "https://api.buttondown.com/v1/emails",
        headers={"Authorization": f"Token {settings.buttondown_api_key}"},
        json={"subject": issue["subject"], "body": html_body, "status": "draft"},
        timeout=30,
    )
    response.raise_for_status()
    email_id = response.json().get("id")
    if not email_id:
        raise IssueError("Buttondown did not return a draft id")
    send = httpx.patch(
        f"https://api.buttondown.com/v1/emails/{email_id}",
        headers={"Authorization": f"Token {settings.buttondown_api_key}"},
        json={"status": "about_to_send"},
        timeout=30,
    )
    send.raise_for_status()
    issue["status"] = "sent"
    issue["sent_at"] = date.today().isoformat()
    (root / "issues" / f"{issue_day.isoformat()}.json").write_text(json.dumps(issue, indent=2), encoding="utf-8")
    _write_archive(root)
    return issue
