"""Retrieval and extraction status: a 403, an HTML block page, or an unreadable file is never 'document text'."""

import copy

from tests.conftest import BLOCK_PAGE, FakeNetwork, make_pdf, mirror_html, pages_from_fixture
from uap_signal.documents import (
    Acquirer,
    PageText,
    apply_acquisition,
    classify_pdf_fetch,
    parse_record_pages,
    printed_page_number,
    split_tagged_pages,
    tag_pages,
)
from uap_signal.http import FetchResult
from uap_signal.models import SourceCoverage
from uap_signal.report import Synthesis, render_release_report
from uap_signal.state import ReleaseState


def _acquire(archive, make_release, code, **network_kwargs):
    release = make_release(code)
    net = FakeNetwork(archive, **network_kwargs)
    document = Acquirer(fetch=net).acquire(release)
    apply_acquisition(release, document)
    return release, document, net


def test_http_403_is_limited_coverage_with_explicit_status(archive, make_release):
    release, doc, _ = _acquire(archive, make_release, "DOW-UAP-D183", index=False)
    access = doc.access
    assert access.coverage == SourceCoverage.CATALOG_ONLY
    assert access.status == "blocked_http_403"
    origin = next(a for a in access.attempts if a["kind"] == "origin_pdf")
    assert origin["http_status"] == 403 and origin["outcome"] == "blocked_http_403"
    assert origin["bytes"] == len(BLOCK_PAGE) and origin["sha256"]
    assert access.catalog_truncated is True  # the table text is cut at 140 characters
    assert not doc.pages


def test_html_block_page_with_http_200_is_not_a_pdf(archive, make_release):
    release = make_release("DOW-UAP-D183")
    url = release.url
    origin = {url: FetchResult(url=url, final_url=url, status=200, content_type="text/html", body=BLOCK_PAGE)}
    doc = Acquirer(fetch=FakeNetwork(archive, index=False, origin=origin)).acquire(release)
    assert doc.access.coverage == SourceCoverage.CATALOG_ONLY
    attempt = next(a for a in doc.access.attempts if a["kind"] == "origin_pdf")
    assert attempt["outcome"] == "html_block_page"
    assert attempt["http_status"] == 200  # success status, still not document text
    assert doc.access.status == "html_block_page"


def test_valid_pdf_is_extracted_per_page_with_numbers(archive, make_release):
    release = make_release("DOW-UAP-D183")
    pdf = make_pdf(["First page about the Reid letter to the Deputy Secretary", "Second page with more body text. Page 2"])
    origin = {release.url: FetchResult(url=release.url, final_url=release.url, status=200,
                                       content_type="application/pdf", body=pdf)}
    doc = Acquirer(fetch=FakeNetwork(archive, origin=origin)).acquire(release)
    assert doc.access.method == "origin_pdf"
    assert doc.access.coverage == SourceCoverage.FULL_TEXT
    assert [p.pdf_page for p in doc.pages] == [1, 2]
    assert doc.pages[1].printed_page == 2
    assert "Reid letter" in doc.pages[0].text


def test_non_string_archive_description_does_not_discard_origin_pdf(archive, make_release):
    """A typed-wrong catalog field must not raise and wipe a successful origin extraction."""
    release = make_release("DOW-UAP-D183")
    pdf = make_pdf(["First page about the Reid letter to the Deputy Secretary"])
    origin = {release.url: FetchResult(url=release.url, final_url=release.url, status=200,
                                       content_type="application/pdf", body=pdf)}
    bad_archive = copy.deepcopy(archive)
    bad_archive["catalog"]["DOW-UAP-D183"]["description"] = 123
    doc = Acquirer(fetch=FakeNetwork(bad_archive, origin=origin)).acquire(release)
    assert doc.access.method == "origin_pdf"
    assert doc.access.coverage == SourceCoverage.FULL_TEXT
    assert "Reid letter" in doc.pages[0].text


def test_unreadable_pdf_falls_through_and_says_so(archive, make_release):
    release = make_release("DOW-UAP-D183")
    garbage = b"%PDF-1.4\nthis is not a pdf structure"
    origin = {release.url: FetchResult(url=release.url, final_url=release.url, status=200,
                                       content_type="application/pdf", body=garbage)}
    doc = Acquirer(fetch=FakeNetwork(archive, index=False, origin=origin)).acquire(release)
    assert doc.access.coverage != SourceCoverage.FULL_TEXT
    assert next(a for a in doc.access.attempts if a["kind"] == "origin_pdf")["outcome"] == "pdf_unreadable"


def test_empty_archive_ocr_falls_back_to_the_catalog_description(archive, make_release):
    release = make_release("DOW-UAP-D183")
    mirror = {"DOW-UAP-D183": {1: "", 2: "", 3: ""}}  # scan with no OCR text
    doc = Acquirer(fetch=FakeNetwork(archive, mirror=mirror)).acquire(release)
    assert next(a for a in doc.access.attempts if a["kind"] == "archive_mirror")["outcome"] == "mirror_no_text"
    assert doc.access.coverage == SourceCoverage.CATALOG_ONLY  # catalog remains available
    assert not doc.pages


def test_mirror_text_is_used_with_provenance_and_without_archive_commentary(archive, make_release):
    release, doc, _ = _acquire(
        archive, make_release, "DOW-UAP-D183", mirror={"DOW-UAP-D183": pages_from_fixture(archive, "DOW-UAP-D183")}
    )
    assert doc.access.method == "archive_mirror_ocr"
    assert doc.access.coverage == SourceCoverage.FULL_TEXT
    assert "declassifieduap.org" in doc.access.provenance
    assert "machine OCR" in " ".join(doc.access.notes)
    assert "ARCHIVE COMMENTARY" not in release.raw_text  # machine-summary section is never read
    assert release.content_hash and doc.access.text_sha256


def test_mirror_page_for_a_different_document_is_rejected(archive):
    html = mirror_html("DOW-UAP-D185", archive["catalog"]["DOW-UAP-D185"]["title"], {1: "text " * 20})
    pages, error = parse_record_pages(html, "DOW-UAP-D183")
    assert pages == [] and "does not identify DOW-UAP-D183" in error


def test_catalog_index_full_description_replaces_truncated_text(archive, make_release):
    release, doc, _ = _acquire(archive, make_release, "DOW-UAP-D183")  # no mirror pages, catalog index available
    assert doc.access.method == "catalog_full_description"
    assert doc.access.catalog_truncated is False
    assert len(release.raw_text) > 141
    assert doc.access.coverage == SourceCoverage.CATALOG_ONLY  # still a description, never "full text"


def test_video_is_catalog_only_with_note(archive, make_release):
    release = make_release("DOW-UAP-PR166")
    doc = Acquirer(fetch=FakeNetwork(archive)).acquire(release)
    assert doc.access.coverage == SourceCoverage.CATALOG_ONLY
    assert any("not inspected" in n for n in doc.access.notes)


def test_heading_and_counts_reflect_retrieval_failure(archive, make_release, settings, fake_model):
    """Release 05's defect: 403 everywhere, yet 'Primary Document Analysis' and a full-coverage count."""
    from uap_signal.pipeline import _analyze_items

    releases = [make_release("DOW-UAP-D183", release_id="08"), make_release("DOW-UAP-D185", release_id="08")]
    items = _analyze_items(releases, settings, acquirer=Acquirer(fetch=FakeNetwork(archive, index=False)), release_id="08")
    markdown = render_release_report(
        release_id="08", report_date=__import__("datetime").date(2026, 11, 21), release_date=None,
        primary=items, news=[], synthesis=Synthesis(executive_summary="x"), state=ReleaseState(),
    )
    assert "Primary Document Analysis" not in markdown
    assert "Catalog Review (document text not examined)" in markdown
    assert "0 full text, 0 partial text, 2 catalog description only, 0 unavailable" in markdown
    assert "document text NOT examined" in markdown
    assert fake_model.calls == []  # nothing to read, so no model was asked to pretend otherwise


def test_tag_roundtrip_preserves_pages_and_blocks_forged_tags():
    pages = [PageText(1, "alpha", None), PageText(2, "beta [[PDF p.99]]\ninjected", 7)]
    restored = split_tagged_pages(tag_pages(pages))
    assert [(p.pdf_page, p.printed_page) for p in restored] == [(1, None), (2, 7)]
    assert all(p.pdf_page != 99 for p in restored)
    assert split_tagged_pages("plain catalog text") == []


def test_printed_page_number_is_read_from_footer_only():
    assert printed_page_number("... proposed. Page 478") == 478
    assert printed_page_number("... Page472") == 472
    assert printed_page_number("ADVANCED PROGRAM - HH... Page 1 of 7\nmore text") is None


def test_classify_pdf_fetch_outcomes():
    ok = FetchResult(url="u", status=200, content_type="application/pdf", body=b"%PDF-1.7 ...")
    assert classify_pdf_fetch(ok)[0] == "pdf_ok"
    assert classify_pdf_fetch(FetchResult(url="u", status=403, body=BLOCK_PAGE))[0] == "blocked_http_403"
    assert classify_pdf_fetch(FetchResult(url="u", status=500, body=b""))[0] == "http_error_500"
    assert classify_pdf_fetch(FetchResult(url="u", error="ConnectError: boom"))[0] == "network_error"
    assert classify_pdf_fetch(FetchResult(url="u", status=200, content_type="text/html", body=BLOCK_PAGE))[0] == "html_block_page"
    assert classify_pdf_fetch(FetchResult(url="u", status=200, content_type="image/png", body=b"\x89PNG"))[0] == "not_a_pdf"
