"""Email sending via SMTP or Resend."""

from __future__ import annotations

import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import parseaddr
from html import escape
from pathlib import Path

import httpx
import markdown
from bs4 import BeautifulSoup, NavigableString
from jinja2 import Environment, FileSystemLoader, select_autoescape

from uap_signal.config import Settings

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

# Tags python-markdown emits for our report templates; everything else is unwrapped to text.
_ALLOWED_EMAIL_TAGS = frozenset(
    {
        "p",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "li",
        "a",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "code",
        "pre",
        "strong",
        "em",
        "blockquote",
        "hr",
        "br",
    }
)
_ALLOWED_EMAIL_ATTRS = {
    "a": frozenset({"href", "title"}),
    "th": frozenset({"align"}),
    "td": frozenset({"align"}),
    "code": frozenset({"class"}),
}


def _sanitize_email_html(body_html: str) -> str:
    """Keep only markdown-produced tags; unwrap the rest. No wrapper div (avoids ``</div>`` breakout)."""
    soup = BeautifulSoup(body_html, "html.parser")
    # An explicit <body> in a fragment would otherwise hide siblings outside it.
    for body in list(soup.find_all("body")):
        body.unwrap()
    root = soup
    for tag in list(root.find_all(True)):
        name = (tag.name or "").lower()
        if name not in _ALLOWED_EMAIL_TAGS:
            tag.unwrap()
            continue
        allowed_attrs = _ALLOWED_EMAIL_ATTRS.get(name, frozenset())
        for attr in list(tag.attrs):
            key = str(attr).lower()
            if key not in allowed_attrs or key.startswith("on"):
                del tag.attrs[attr]
        if name == "a":
            href = str(tag.get("href") or "")
            if not href.startswith(("http://", "https://", "mailto:")):
                tag.attrs.pop("href", None)
    # Top-level text must be escaped: str(NavigableString) re-emits decoded markup as live HTML.
    return "".join(
        escape(str(child), quote=False)
        if isinstance(child, NavigableString)
        else str(child)
        for child in root.children
        if getattr(child, "name", None) != "[document]"
    )


def markdown_to_email_html(md_text: str, title: str | None = None) -> str:
    body_html = _sanitize_email_html(
        markdown.markdown(
            md_text,
            extensions=["tables", "fenced_code", "sane_lists"],
        )
    )
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("email_wrapper.html.j2")
    return template.render(title=title or "UAP Signal", body_html=body_html)


def send_email(
    settings: Settings,
    subject: str,
    html_body: str,
    text_body: str,
    to: str | None = None,
) -> bool:
    recipient = to or settings.operator_recipient
    if not recipient:
        logger.error("OPERATOR_EMAIL_TO/EMAIL_TO is not configured")
        return False
    if (
        to is None
        and mailbox_identity(settings.reader_audience)
        and mailbox_identity(recipient) == mailbox_identity(settings.reader_audience)
    ):
        logger.error("refusing to send operator mail to the reader audience")
        return False

    provider = (settings.email_provider or "smtp").lower()
    if provider == "resend":
        return _send_resend(settings, subject, html_body, text_body, recipient)
    return _send_smtp(settings, subject, html_body, text_body, recipient)


def send_markdown_email(
    settings: Settings,
    subject: str,
    markdown_body: str,
    to: str | None = None,
) -> bool:
    html_body = markdown_to_email_html(markdown_body, title=subject)
    return send_email(settings, subject, html_body, markdown_body, to=to)


def _send_smtp(
    settings: Settings,
    subject: str,
    html_body: str,
    text_body: str,
    recipient: str,
) -> bool:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = settings.email_from
    msg["To"] = recipient
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port) as server:
            server.starttls()
            if settings.smtp_user and settings.smtp_password:
                server.login(settings.smtp_user, settings.smtp_password)
            server.sendmail(settings.email_from, [recipient], msg.as_string())
        logger.info("Email sent via SMTP to %s", recipient)
        return True
    except Exception as exc:
        logger.error("SMTP send failed: %s", exc)
        return False


def _send_resend(
    settings: Settings,
    subject: str,
    html_body: str,
    text_body: str,
    recipient: str,
) -> bool:
    if not settings.resend_api_key:
        logger.error("RESEND_API_KEY not configured")
        return False

    try:
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {settings.resend_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": settings.email_from,
                "to": [recipient],
                "subject": subject,
                "html": html_body,
                "text": text_body,
            },
            timeout=30,
        )
        response.raise_for_status()
        logger.info("Email sent via Resend to %s", recipient)
        return True
    except Exception as exc:
        logger.error("Resend send failed: %s", exc)
        return False


def mailbox_identity(value: str | None) -> str:
    """Return a normalized mailbox, or empty when the value is missing or ambiguous."""
    raw = (value or "").strip()
    if not raw or "," in raw or raw.count("@") != 1:
        return ""
    _name, addr = parseaddr(raw)
    if not addr or addr.count("@") != 1 or " " in addr:
        return ""
    local, domain = addr.rsplit("@", 1)
    if not local or not domain or "." not in domain:
        return ""
    return f"{local.lower()}@{domain.lower()}"


def send_reader_email(settings: Settings, subject: str, markdown_body: str) -> bool:
    """Reader delivery fails closed when the reader audience is unset."""
    reader = mailbox_identity(settings.reader_audience)
    if not reader:
        logger.error("READER_AUDIENCE is not configured")
        return False
    blocked = {
        mailbox_identity(settings.operator_recipient),
        mailbox_identity(settings.alert_email_to),
        mailbox_identity(settings.email_to),
    }
    if reader in blocked:
        logger.error("READER_AUDIENCE must not reuse an operator address")
        return False
    html_body = markdown_to_email_html(markdown_body, title=subject)
    return send_email(settings, subject, html_body, markdown_body, to=settings.reader_audience)


def send_failure_alert(settings: Settings, error_message: str) -> None:
    alert_to = settings.alert_email_to or settings.operator_recipient
    if mailbox_identity(settings.reader_audience) and mailbox_identity(alert_to) == mailbox_identity(settings.reader_audience):
        logger.error("alert recipient must not be the reader audience")
        return
    subject = "[ALERT] UAP Signal Pipeline FAILED"
    body = f"The uap-signal pipeline failed.\n\nError:\n{error_message}"
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    html_body = env.get_template("email_wrapper.html.j2").render(
        title=subject,
        body_html=f"<pre>{escape(body)}</pre>",
    )
    send_email(settings, subject, html_body, body, to=alert_to)
