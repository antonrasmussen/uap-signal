"""D172 (BAASS Ten-Month Report, July 2009, 538 PDF pages): the strategic plan sits at PDF pages 478-485.

Real page text (archive OCR, PDF pages 1-4, 470-491, 537-538) is overlaid on synthetic filler pages so the document
has its real length. PDF page 484 is printed page 478.
"""

from datetime import date

import pytest

from tests.conftest import pages_from_fixture
from uap_signal.analyzer import summarize_release
from uap_signal.documents import (
    PageText,
    SourceAccess,
    SourceDocument,
    apply_acquisition,
    printed_page_number,
)
from uap_signal.longdoc import claim_cue, extract_passages, select_pages
from uap_signal.models import Classification, SourceCoverage
from uap_signal.report import ReportItem, Synthesis, render_release_report
from uap_signal.state import ReleaseState
from uap_signal.store import Store

FILLER = "Synthetic filler page {n}. Routine administrative schedule and budget table for the reporting period. " * 14


@pytest.fixture
def d172_pages(archive) -> list[PageText]:
    real = pages_from_fixture(archive, "DOW-UAP-D172")
    return [
        PageText(n, real.get(n, FILLER.format(n=n)), printed_page_number(real.get(n, "")))
        for n in range(1, archive["pages"]["DOW-UAP-D172"]["total_pages"] + 1)
    ]


def test_pdf_page_484_is_printed_page_478(d172_pages):
    assert d172_pages[483].pdf_page == 484 and d172_pages[483].printed_page == 478
    assert d172_pages[477].printed_page == 472  # PDF 478 is printed 472; offsets are not constant guesses


def test_a_prefix_cut_cannot_see_the_strategic_plan(d172_pages):
    """Baseline: the old extractor kept only the first 25 pages and the analyzer the first 12,000 characters."""
    prefix = " ".join(p.text for p in d172_pages[:25])[:12000].lower()
    assert "psychic" not in prefix and "remote viewing" not in prefix and "consciousness research" not in prefix


def test_selection_surfaces_late_pages_and_reports_what_was_omitted(d172_pages):
    selection = select_pages(d172_pages)
    assert {478, 484, 485}.issubset(selection.examined_pages)
    assert selection.complete is False
    assert selection.omitted_pages and selection.omitted_ranges
    assert 484 not in selection.omitted_pages
    assert "[[PDF p.484 | printed p.478]]" in selection.content  # page references survive into the prompt
    assert len(selection.content) < 70_000  # bounded


def test_passages_found_across_the_whole_document_with_page_references(d172_pages):
    passages = extract_passages(d172_pages)
    by_page = {p["pdf_page"]: p for p in passages}
    assert 478 in by_page and 484 in by_page
    text_484 = " ".join(p["excerpt"].lower() for p in passages if p["pdf_page"] == 484)
    assert "psychic" in text_484
    assert all(p["printed_page"] == 478 for p in passages if p["pdf_page"] == 484)
    # The RV-program and psychics material is recommendation/plan language, not completed activity.
    assert all(p["language_cue"] == "proposal_or_plan" for p in passages if p["pdf_page"] == 484)
    assert any("strategic plan" in p["terms"] or "consciousness" in p["terms"] for p in passages if p["pdf_page"] == 478)


def test_claim_cue_keeps_proposals_distinct_from_accounts_and_reviews():
    assert claim_cue("It is recommended that negotiation toward the establishment of such a program be pursued.") == "proposal_or_plan"
    assert claim_cue("Three observers reported a drop in temperature.") == "recorded_account"
    assert claim_cue("Metallic Glasses: Status and Prospects for Aerospace Applications") == "literature_review"


def _d172_release(make_release, d172_pages):
    release = make_release("DOW-UAP-D172", truncated=False)
    access = SourceAccess(coverage=SourceCoverage.FULL_TEXT, method="archive_mirror_ocr", status="text_extracted",
                          total_pages=len(d172_pages), pages_with_text=len(d172_pages))
    apply_acquisition(release, SourceDocument(pages=d172_pages, access=access, catalog_text=release.raw_text))
    return release


def test_pipeline_gives_the_model_late_pages_and_labels_coverage_partial(make_release, d172_pages, settings, fake_model):
    release = _d172_release(make_release, d172_pages)
    with Store(settings.database_path) as store:
        store.save_releases([release])
        result = summarize_release(release, Classification.GENUINELY_NEW, settings, store)

    prompt = fake_model.calls[0]["user"]
    assert "[[PDF p.484 | printed p.478]]" in prompt and "psychics" in prompt
    assert "Coverage: partial_text" in prompt and "PDF pages with text NOT supplied" in prompt
    assert result.coverage == SourceCoverage.PARTIAL_TEXT
    assert 484 in result.examined_pages and result.omitted_ranges
    assert any("not examined by the model" in lim for lim in result.limitations)
    claim_types = {c["type"] for c in result.claims}
    assert "proposal" in claim_types  # the psychics claim keeps its proposal status
    assert any(c["pages"] == [484] for c in result.claims if c["type"] == "proposal")


def test_claims_citing_pages_never_supplied_are_dropped_and_flagged(make_release, d172_pages, settings, fake_model):
    fake_model.extra_claims = {
        "DOW-UAP-D172": [{"statement": "The ranch produced a verified result.", "type": "finding", "pages": [400]}]
    }
    release = _d172_release(make_release, d172_pages)
    with Store(settings.database_path) as store:
        store.save_releases([release])
        result = summarize_release(release, Classification.GENUINELY_NEW, settings, store)
    assert all("verified result" not in c["statement"] for c in result.claims)
    assert any("not supplied" in f for f in result.flags)


def test_rendered_report_shows_late_findings_with_pdf_and_printed_pages(make_release, d172_pages, settings, fake_model):
    release = _d172_release(make_release, d172_pages)
    with Store(settings.database_path) as store:
        store.save_releases([release])
        result = summarize_release(release, Classification.GENUINELY_NEW, settings, store)
    markdown = render_release_report(
        release_id="08", report_date=date(2026, 11, 21), release_date=date(2026, 11, 20),
        primary=[ReportItem(release, result)], news=[], synthesis=Synthesis(executive_summary="x"), state=ReleaseState(),
    )
    assert "PDF p.484 (printed p.478)" in markdown
    assert "[proposal or plan]" in markdown
    assert "Pages examined" in markdown and "text pages not examined" in markdown
    assert "partial text" in markdown
    assert "Primary Document Analysis" not in markdown  # only one item and it is partial
    assert "novelty" not in markdown.lower()
