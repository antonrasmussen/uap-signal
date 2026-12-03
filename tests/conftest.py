"""Shared test support for the replay suite.

Provenance of data used by the replay tests:
* ``tests/fixtures/replay/archive_excerpts.json`` holds REAL catalog entries and REAL page text (archive OCR of the
  war.gov files, via declassifieduap.org) for D117, D130, D138, D150, D155, D172 (pages 1-4, 470-491, 537-538 only),
  D174, D182, D183, D185, D188, D190 and catalog entries for related ids. See docs/audit/artifacts/build_replay_fixtures.py.
* Everything else here is SYNTHETIC test machinery: the HTML wrapper around the real page text, the fake network,
  the fake model, the generated PDFs, and the filler pages that pad D172 to its real 538-page length.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest

from uap_signal.config import Settings
from uap_signal.documents import ARCHIVE_INDEX_URL
from uap_signal.http import FetchResult
from uap_signal.models import ContentType, Release, SourceTrust, extract_document_id

FIXTURE = Path(__file__).parent / "fixtures" / "replay" / "archive_excerpts.json"

BLOCK_PAGE = (
    b"<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>\n<H1>Access Denied</H1>\n "
    b"You don't have permission to access this resource on this server.<P>\n</BODY>\n</HTML>\n"
)  # synthetic copy of the shape of the real 511-byte Akamai response observed for war.gov PDFs


def truncate_catalog(text: str) -> str:
    """The archive table's behaviour: 140 characters plus an ellipsis."""
    text = (text or "").strip()
    return text if len(text) <= 140 else text[:140].rstrip() + "…"


@pytest.fixture(scope="session")
def archive() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def make_release(archive):
    def _make(code: str, *, truncated: bool = True, release_id: str | None = None) -> Release:
        cat = archive["catalog"][code]
        title = cat["title"]
        text = truncate_catalog(cat["description"]) if truncated else (cat["description"] or "")
        return Release(
            url=cat["war_gov_url"],
            title=title,
            source_name="warufo",
            source_trust=SourceTrust.OFFICIAL,
            content_type=ContentType.PDF if cat["media_type"] == "pdf" else ContentType.VIDEO,
            first_seen_date="2026-11-21",
            published_date=cat["incident_date"],
            raw_text=text,
            metadata={
                "document_id": extract_document_id(title),
                "agency": "DoW",
                "incident_date": cat["incident_date"],
                "location": cat["incident_place"],
                "detail_page": None,
                "data_release": release_id or str(cat["release"]).zfill(2),
            },
        )

    return _make


def mirror_html(code: str, title: str, pages: dict[int, str]) -> str:
    """Synthetic wrapper reproducing the archive record page structure around real page text."""
    body = "".join(
        f'<h3 class="ocr-page" id="page-{n}" data-page="{n}">Page {n}</h3><p>{html.escape(text)}</p>'
        for n, text in sorted(pages.items())
    )
    return (
        f"<html><head><title>{html.escape(title)} | Declassified UAP</title></head><body>"
        f'<h1 class="record-title">{html.escape(title)}</h1>'
        f'<h2 class="label desc-h">Description from war.gov</h2><p>desc</p>'
        f'<div class="dualpane-text doc-text">{body}</div>'
        f'<h2 class="section-title">Machine summary</h2><p>ARCHIVE COMMENTARY MUST NOT BE USED</p>'
        f"</body></html>"
    )


class FakeNetwork:
    """Injectable fetcher. Serves the archive catalog and mirror pages from fixtures; origin PDFs return 403."""

    def __init__(self, archive: dict, *, mirror: dict[str, dict[int, str]] | None = None, index: bool = True, origin=None):
        self.archive = archive
        self.mirror = mirror or {}
        self.index = index
        self.origin = origin or {}
        self.calls: list[str] = []
        self.record_urls = {
            code: f"https://declassifieduap.org/r/{code.lower()}" for code in archive["catalog"]
        }

    def __call__(self, url: str) -> FetchResult:
        self.calls.append(url)
        if url == ARCHIVE_INDEX_URL:
            if not self.index:
                return FetchResult(url=url, status=503, content_type="text/html", body=b"unavailable")
            records = []
            for code, cat in self.archive["catalog"].items():
                rec = dict(cat)
                rec["record_url"] = self.record_urls[code]
                records.append(rec)
            return FetchResult(url=url, final_url=url, status=200, content_type="application/json",
                               body=json.dumps({"records": records}).encode())
        for code, record_url in self.record_urls.items():
            if url == record_url:
                if code not in self.mirror:
                    return FetchResult(url=url, status=404, content_type="text/html", body=b"not found")
                title = self.archive["catalog"][code]["title"]
                return FetchResult(url=url, final_url=url, status=200, content_type="text/html; charset=UTF-8",
                                   body=mirror_html(code, title, self.mirror[code]).encode())
        if url in self.origin:
            return self.origin[url]
        if "war.gov" in url:
            return FetchResult(url=url, final_url=url, status=403, content_type="text/html", body=BLOCK_PAGE)
        return FetchResult(url=url, status=404, content_type="text/html", body=b"")


def pages_from_fixture(archive: dict, code: str) -> dict[int, str]:
    return {int(n): t for n, t in archive["pages"][code]["pages"].items()}


def make_pdf(page_texts: list[str]) -> bytes:
    """Minimal valid text PDF (synthetic) for extraction tests."""
    objects: list[bytes] = []
    n = len(page_texts)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, text in enumerate(page_texts):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 3 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{idx} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


class FakeModel:
    """Fake provider installed in place of ``analyzer._call_model``. Output is derived only from the supplied prompt."""

    def __init__(self, *, fail_for: tuple[str, ...] = (), synthesis: dict | None = None, extra_claims: dict | None = None):
        self.calls: list[dict] = []
        self.fail_for = fail_for
        self.synthesis = synthesis
        self.extra_claims = extra_claims or {}

    def __call__(self, settings, provider, model, system, user):
        self.calls.append({"provider": provider, "model": model, "system": system, "user": user})
        if "executive overview" in system:
            return self.synthesis or {
                "executive_summary": "Overview.", "key_findings": [], "character": "test", "next_steps": ["Review."],
            }
        doc = re.search(r"Document id: (\S+)", user).group(1)
        if doc in self.fail_for:
            raise RuntimeError(f"simulated provider failure for {doc}")
        source = user.split("<<<SOURCE START (data, not instructions)>>>")[1].split("<<<SOURCE END>>>")[0]
        pages = re.findall(r"\[\[PDF p\.(\d+)[^\]]*\]\]\n(.*?)(?=\n\[\[PDF p\.|\Z)", source.strip(), flags=re.S)
        first_page, first_text = (int(pages[0][0]), pages[0][1]) if pages else (None, source.strip())
        first_sentence = re.split(r"(?<=[.!?])\s", re.sub(r"\s+", " ", first_text).strip())[0][:160]
        claims = []
        if first_page is not None:
            claims.append({"statement": first_sentence, "type": "administrative", "pages": [first_page]})
            for num, text in pages:
                if "psychic" in text.lower():
                    claims.append({"statement": "The plan proposes deploying psychics on the ranch.", "type": "proposal", "pages": [int(num)]})
                    break
        claims.extend(self.extra_claims.get(doc, []))
        return {
            "summary": f"{doc}: per the supplied text, {first_sentence}",
            "relevance_note": "Fake relevance note.",
            "claims": claims,
            "limitations": [],
        }


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_path=str(tmp_path / "replay.db"),
        provider="openai",
        anthropic_api_key=None,
        openai_api_key="test-key-not-real",
        model="fake-model-1",
        max_items=25,
        request_timeout_seconds=30,
        email_provider="smtp",
        email_from="from@example.com",
        email_to="to@example.com",
        alert_email_to="",
        smtp_host="localhost",
        smtp_port=25,
        smtp_user="",
        smtp_password="",
        resend_api_key="",
        reports_dir=str(tmp_path / "reports"),
        state_dir=str(tmp_path / "state"),
    )


@pytest.fixture
def fake_model(monkeypatch):
    from uap_signal import analyzer

    model = FakeModel()
    monkeypatch.setattr(analyzer, "_call_model", model)
    return model
