"""Regression tests for PR review findings: acquisition fallthrough, stored-analysis protection, failure handling,
fingerprint scope, synthesis eligibility, digest retry, `check` behavior, and delivery digest verification."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

from typer.testing import CliRunner

from tests.conftest import FakeNetwork, make_pdf, pages_from_fixture
from uap_signal import analyzer, cli, pipeline
from uap_signal.analyzer import cached_analysis, failed_result, summarize_release, synthesize_report
from uap_signal.documents import Acquirer, apply_acquisition
from uap_signal.http import FetchResult
from uap_signal.models import (
    AnalysisResult,
    Classification,
    ContentType,
    Release,
    SourceCoverage,
    SourceTrust,
)
from uap_signal.pipeline import _analyze_items, run_digest
from uap_signal.report import validate_report_file
from uap_signal.state import ReleaseState, load_news_state
from uap_signal.store import Store

ARTICLE = "A long enough news article body about a documented sighting report. " * 12


def _news(url: str, title: str = "Pentagon posts files", text: str = ARTICLE) -> Release:
    published = format_datetime(datetime.now(timezone.utc) - timedelta(days=1))
    return Release(url=url, title=title, source_name="news_rss", source_trust=SourceTrust.MAJOR_NEWS,
                   content_type=ContentType.RSS_ENTRY, published_date=published, raw_text=f"{title}. {text}",
                   metadata={"text_source": "article_extract", "publisher": "Example News"})


# --------------------------------------------------------------------------------------------------------------
# Origin PDF without a text layer must not block archive OCR
# --------------------------------------------------------------------------------------------------------------


def test_scanned_origin_pdf_falls_through_to_archive_ocr(archive, make_release):
    release = make_release("DOW-UAP-D183")
    scan = make_pdf([" ", " "])  # valid PDF, pages without any text layer
    origin = {release.url: FetchResult(url=release.url, final_url=release.url, status=200,
                                       content_type="application/pdf", body=scan)}
    net = FakeNetwork(archive, mirror={"DOW-UAP-D183": pages_from_fixture(archive, "DOW-UAP-D183")}, origin=origin)
    document = Acquirer(fetch=net).acquire(release)
    assert document.access.method == "archive_mirror_ocr"
    assert document.access.coverage in (SourceCoverage.FULL_TEXT, SourceCoverage.PARTIAL_TEXT)
    outcomes = {a["kind"]: a["outcome"] for a in document.access.attempts}
    assert outcomes["origin_pdf"] == "pdf_no_text_layer" and outcomes["archive_mirror"] == "mirror_pages_ok"


def test_scanned_origin_pdf_without_any_ocr_is_not_called_text(archive, make_release):
    release = make_release("DOW-UAP-D183")
    scan = make_pdf([" ", " "])
    origin = {release.url: FetchResult(url=release.url, final_url=release.url, status=200,
                                       content_type="application/pdf", body=scan)}
    document = Acquirer(fetch=FakeNetwork(archive, index=False, origin=origin)).acquire(release)
    assert document.access.coverage in (SourceCoverage.CATALOG_ONLY, SourceCoverage.UNAVAILABLE)
    assert not document.pages


# --------------------------------------------------------------------------------------------------------------
# A model-free result never replaces a stored document-text analysis
# --------------------------------------------------------------------------------------------------------------


def _result(url: str, coverage: SourceCoverage, summary: str, **kw) -> AnalysisResult:
    return AnalysisResult(release_url=url, classification=Classification.GENUINELY_NEW, summary=summary,
                          coverage=coverage, input_fingerprint=f"fp-{coverage.value}-{summary}", **kw)


def test_catalog_only_result_does_not_replace_text_analysis(archive, make_release, settings):
    release = make_release("DOW-UAP-D183")
    with Store(settings.database_path) as store:
        store.save_releases([release])
        assert store.save_analysis(_result(release.url, SourceCoverage.FULL_TEXT, "from the document")) is True
        assert store.save_analysis(_result(release.url, SourceCoverage.CATALOG_ONLY, "catalog blurb")) is False
        assert store.save_analysis(_result(release.url, SourceCoverage.UNAVAILABLE, "nothing")) is False
        stored = store.get_analysis_by_url(release.url)
        assert stored["summary"] == "from the document" and stored["coverage"] == "full_text"
        # text-based results (paid model calls) always replace, so they stay reusable
        assert store.save_analysis(_result(release.url, SourceCoverage.PARTIAL_TEXT, "partial pass")) is True
        assert store.get_analysis_by_url(release.url)["summary"] == "partial pass"


def test_weaker_overwrite_is_refused_inside_the_upsert(make_release, settings):
    """The coverage guard is the ON CONFLICT WHERE clause, so a weaker write cannot race past a SELECT."""
    release = make_release("DOW-UAP-D183")
    with Store(settings.database_path) as store:
        store.save_releases([release])
        assert store.save_analysis(_result(release.url, SourceCoverage.FULL_TEXT, "from the document")) is True
        # Simulate the TOCTOU window: skip the pre-check path by writing a catalog-only row that the
        # SQL WHERE must still reject. save_analysis itself owns that guard; assert the stored row.
        assert store.save_analysis(_result(release.url, SourceCoverage.CATALOG_ONLY, "should not land")) is False
        row = store.get_analysis_by_url(release.url)
        assert row["summary"] == "from the document"
        assert row["coverage"] == "full_text"


def test_failed_results_are_never_stored(make_release, settings):
    release = make_release("DOW-UAP-D183")
    with Store(settings.database_path) as store:
        store.save_releases([release])
        failed = _result(release.url, SourceCoverage.UNAVAILABLE, "failed", failed=True)
        assert store.save_analysis(failed) is False
        assert store.get_analysis_by_url(release.url) is None


# --------------------------------------------------------------------------------------------------------------
# Failures are not examined text
# --------------------------------------------------------------------------------------------------------------


def test_failed_result_is_unavailable_even_when_text_was_retrieved(archive, make_release):
    release = make_release("DOW-UAP-D183")
    apply_acquisition(release, Acquirer(fetch=FakeNetwork(archive, mirror={"DOW-UAP-D183": pages_from_fixture(archive, "DOW-UAP-D183")})).acquire(release))
    result = failed_result(release, Classification.GENUINELY_NEW, RuntimeError("outage"))
    assert result.failed and result.coverage == SourceCoverage.UNAVAILABLE
    assert "not examined by the model" in " ".join(result.limitations)


def test_provider_failure_does_not_count_as_examined_text(archive, make_release, settings, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("provider outage")

    monkeypatch.setattr(analyzer, "_call_model", boom)
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    release = make_release("DOW-UAP-D183", release_id="08")
    net = FakeNetwork(archive, mirror={"DOW-UAP-D183": pages_from_fixture(archive, "DOW-UAP-D183")})
    [item] = _analyze_items([release], settings, acquirer=Acquirer(fetch=net), release_id="08")
    assert item.analysis.failed and item.analysis.coverage == SourceCoverage.UNAVAILABLE
    with Store(settings.database_path) as store:
        assert store.get_analysis_by_url(release.url) is None


def test_empty_or_blank_summary_is_a_failure_and_is_not_cached(settings, monkeypatch):
    calls = []

    def empty_reply(*_a, **_k):
        calls.append(1)
        return {}

    monkeypatch.setattr(analyzer, "_call_model", empty_reply)
    release = _news("https://news.example/a")
    with Store(settings.database_path) as store:
        store.save_releases([release])
        first = summarize_release(release, Classification.CONTEXT, settings, store)
        assert first.failed and first.coverage == SourceCoverage.UNAVAILABLE
        assert store.get_analysis_by_url(release.url) is None
        summarize_release(release, Classification.CONTEXT, settings, store)
        assert len(calls) == 2  # nothing was cached, so the model is asked again

        monkeypatch.setattr(analyzer, "_call_model", lambda *_a, **_k: {"summary": 42, "claims": []})
        assert summarize_release(release, Classification.CONTEXT, settings, store).failed
        monkeypatch.setattr(analyzer, "_call_model", lambda *_a, **_k: {"summary": "   "})
        assert summarize_release(release, Classification.CONTEXT, settings, store).failed


def test_valid_summary_without_claims_is_cached(settings, monkeypatch):
    calls = []

    def reply(*_a, **_k):
        calls.append(1)
        return {"summary": "A short attributed summary.", "claims": []}

    monkeypatch.setattr(analyzer, "_call_model", reply)
    release = _news("https://news.example/b")
    with Store(settings.database_path) as store:
        store.save_releases([release])
        assert not summarize_release(release, Classification.CONTEXT, settings, store).failed
        again = summarize_release(release, Classification.CONTEXT, settings, store)
        assert again.from_cache and len(calls) == 1


# --------------------------------------------------------------------------------------------------------------
# Fingerprint covers the exact model input
# --------------------------------------------------------------------------------------------------------------


def test_catalog_date_publisher_and_classification_changes_invalidate_the_cache(archive, make_release, settings, fake_model):
    pages = {"DOW-UAP-D183": pages_from_fixture(archive, "DOW-UAP-D183")}

    def run(mutate=None):
        release = make_release("DOW-UAP-D183")
        if mutate:
            mutate(release)
        _analyze_items([release], settings, acquirer=Acquirer(fetch=FakeNetwork(archive, mirror=pages)), release_id="08")
        return len(fake_model.calls)

    assert run() == 1
    assert run() == 1  # identical input: cache hit, no new model call
    with Store(settings.database_path) as store:
        release = make_release("DOW-UAP-D183")
        apply_acquisition(release, Acquirer(fetch=FakeNetwork(archive, mirror=pages)).acquire(release))
        assert cached_analysis(release, Classification.GENUINELY_NEW, settings, store) is not None
        assert cached_analysis(release, Classification.CONTEXT, settings, store) is None  # other pre-classification
    assert run(lambda r: r.metadata.update(incident_date="1/1/01")) == 2  # corrected catalog date reaches the model
    assert run(lambda r: r.metadata.update(incident_date="1/1/01", agency="NASA")) == 3  # publisher only (date kept)


def test_access_status_is_part_of_the_fingerprint_but_freeform_notes_are_not(make_release):
    from uap_signal.analyzer import input_fingerprint
    from uap_signal.documents import SourceAccess

    release = make_release("DOW-UAP-D184")

    def fp(**kw):
        access = SourceAccess(coverage=SourceCoverage.CATALOG_ONLY, method="catalog_text", **kw)
        return input_fingerprint(release, access, SourceCoverage.CATALOG_ONLY, None, "none", "none", Classification.GENUINELY_NEW)

    base = fp(status="blocked_http_403")
    assert base == fp(status="blocked_http_403")
    assert base != fp(status="html_block_page")  # same catalog text, different retrieval outcome
    assert base != fp(status="blocked_http_403", catalog_truncated=True)
    # Diagnostic notes (paths, exception text) must not invalidate a paid analysis whose model input is unchanged.
    assert base == fp(status="blocked_http_403", notes=["pdf_extraction_error: UniqueTempPath /tmp/xyz.pdf"])


def test_cached_analysis_probe_is_read_only_and_needs_no_credentials(settings, monkeypatch):
    monkeypatch.setattr(analyzer, "_call_model", lambda *_a, **_k: {"summary": "Stored summary.", "claims": []})
    release = _news("https://news.example/c")
    with Store(settings.database_path) as store:
        assert cached_analysis(release, Classification.CONTEXT, settings, store) is None
        store.save_releases([release])
        summarize_release(release, Classification.CONTEXT, settings, store)
    # Clear credentials after seeding; the probe must still hit without calling the provider.
    settings.openai_api_key = None
    settings.anthropic_api_key = None
    with Store(settings.database_path, readonly=True) as store:
        hit = cached_analysis(release, Classification.CONTEXT, settings, store)
        assert hit is not None and hit.summary == "Stored summary."
        assert cached_analysis(release, Classification.CONTEXT, settings, store, model_override="other-model") is None


# --------------------------------------------------------------------------------------------------------------
# Synthesis findings need an eligible citation
# --------------------------------------------------------------------------------------------------------------


def _pair(doc_id: str, coverage: SourceCoverage):
    release = Release(url=f"https://x.test/{doc_id}", title=f"{doc_id}, Title", source_name="warufo",
                      source_trust=SourceTrust.OFFICIAL, content_type=ContentType.PDF, raw_text=doc_id,
                      metadata={"document_id": doc_id, "agency": "DoW"})
    return release, AnalysisResult(release_url=release.url, classification=Classification.GENUINELY_NEW,
                                   summary=f"summary of {doc_id}", coverage=coverage, document_id=doc_id)


def _synth(settings, monkeypatch, items, findings):
    monkeypatch.setattr(analyzer, "_call_model", lambda *_a, **_k: {
        "executive_summary": "Overview.", "key_findings": findings, "character": "c", "next_steps": ["x"]})
    return synthesize_report(release_id="08", release_date="2026-11-20", items=items, settings=settings)


def test_findings_need_a_citation_and_an_examined_document(settings, monkeypatch):
    items = [_pair("DOW-UAP-D183", SourceCoverage.FULL_TEXT), _pair("DOW-UAP-D184", SourceCoverage.CATALOG_ONLY)]
    result = _synth(settings, monkeypatch, items, [
        "DOW-UAP-D183 is a letter from a Senator.",            # eligible
        "Overall the release is about AAWSAP.",                 # no citation
        "DOW-UAP-D183 and DOW-UAP-D184 together show a plan.",  # mixes an unread item (within the 3-finding cap)
    ])
    assert result.key_findings == ["DOW-UAP-D183 is a letter from a Senator."]
    joined = " ".join(result.warnings)
    assert "cites no document id" in joined and "DOW-UAP-D184" in joined and "not examined" in joined
    # Separate case: catalog-only alone
    alone = _synth(settings, monkeypatch, items, ["DOW-UAP-D184 shows a program transition."])
    assert alone.key_findings == [] and any("not examined" in w for w in alone.warnings)


def test_malformed_synthesis_lists_are_warned(settings, monkeypatch):
    items = [_pair("DOW-UAP-D183", SourceCoverage.FULL_TEXT)]
    monkeypatch.setattr(
        analyzer,
        "_call_model",
        lambda *_a, **_k: {
            "executive_summary": "Overview of DOW-UAP-D183.",
            "key_findings": ["DOW-UAP-D183 is a letter.", None, {"not": "a string"}],
            "character": "c",
            "next_steps": True,
        },
    )
    result = synthesize_report(release_id="08", release_date="2026-11-20", items=items, settings=settings)
    assert result.key_findings == ["DOW-UAP-D183 is a letter."]
    assert result.next_steps == []
    joined = " ".join(result.warnings)
    assert "key_findings: dropped 2" in joined
    assert "next_steps: expected a string or list" in joined


def test_findings_can_cite_examined_items_from_later_synthesis_groups(settings, monkeypatch):
    monkeypatch.setattr(analyzer, "SYNTHESIS_ITEM_LIMIT", 1)
    items = [_pair("DOW-UAP-D183", SourceCoverage.FULL_TEXT), _pair("DOW-UAP-D185", SourceCoverage.FULL_TEXT)]
    result = _synth(settings, monkeypatch, items, ["DOW-UAP-D183 is shown.", "DOW-UAP-D185 is shown in a later group."])
    assert result.key_findings == ["DOW-UAP-D183 is shown.", "DOW-UAP-D185 is shown in a later group."]


# --------------------------------------------------------------------------------------------------------------
# Digest retry
# --------------------------------------------------------------------------------------------------------------


def test_digest_keeps_failed_items_eligible_for_retry(settings, monkeypatch):
    good, bad = _news("https://news.example/good", "Good item"), _news("https://news.example/bad", "Bad item")

    def model(_settings, _provider, _model, _system, user):
        if "Bad item" in user:
            raise RuntimeError("provider outage")
        return {"summary": "Fine.", "claims": []}

    monkeypatch.setattr(analyzer, "_call_model", model)
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [good, bad])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)
    out = run_digest(settings)
    assert out["item_count"] == 1
    assert "Good item" in out["markdown"]
    assert "Bad item" not in out["markdown"]
    state = load_news_state(settings.state_dir)
    assert state.has(good.url) and not state.has(bad.url)
    assert state.is_failed(bad.url)


# --------------------------------------------------------------------------------------------------------------
# `check`: acquisition and fingerprint-aware --new-only
# --------------------------------------------------------------------------------------------------------------


def _cli_env(monkeypatch, settings, releases, acquirer=None):
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "fetch_all", lambda *a, **k: list(releases))
    if acquirer is not None:
        monkeypatch.setattr(cli, "Acquirer", lambda: acquirer)


def test_check_acquires_document_text_for_warufo_items(archive, make_release, settings, fake_model, monkeypatch):
    release = make_release("DOW-UAP-D183")
    net = FakeNetwork(archive, mirror={"DOW-UAP-D183": pages_from_fixture(archive, "DOW-UAP-D183")})
    _cli_env(monkeypatch, settings, [release], Acquirer(fetch=net))
    result = CliRunner().invoke(cli.app, ["check", "--source", "warufo"])
    assert result.exit_code == 0, result.output
    assert len(fake_model.calls) == 1 and "Reid" in fake_model.calls[0]["user"]  # real text, not the truncated blurb
    with Store(settings.database_path) as store:
        assert store.get_analysis_by_url(release.url)["coverage"] in ("full_text", "partial_text")


def test_check_without_origin_or_archive_does_not_erase_a_text_analysis(archive, make_release, settings, fake_model, monkeypatch):
    release = make_release("DOW-UAP-D183")
    good = FakeNetwork(archive, mirror={"DOW-UAP-D183": pages_from_fixture(archive, "DOW-UAP-D183")})
    _cli_env(monkeypatch, settings, [release], Acquirer(fetch=good))
    assert CliRunner().invoke(cli.app, ["check", "--source", "warufo"]).exit_code == 0
    blip = FakeNetwork(archive, index=False)  # origin 403, archive catalog down
    weaker = make_release("DOW-UAP-D183")
    _cli_env(monkeypatch, settings, [weaker], Acquirer(fetch=blip))
    assert CliRunner().invoke(cli.app, ["check", "--source", "warufo"]).exit_code == 0
    with Store(settings.database_path) as store:
        assert store.get_analysis_by_url(release.url)["coverage"] in ("full_text", "partial_text")
        # Report path must also return the stored text analysis, not a fresh catalog-only result.
        items = _analyze_items(
            [make_release("DOW-UAP-D183")],
            settings,
            acquirer=Acquirer(fetch=blip),
            release_id="08",
        )
        assert items[0].analysis.coverage in (SourceCoverage.FULL_TEXT, SourceCoverage.PARTIAL_TEXT)
        assert items[0].analysis.from_cache is True
        row = store._conn.execute("SELECT raw_text, metadata_json FROM releases WHERE url = ?", (release.url,)).fetchone()
        meta = __import__("json").loads(row["metadata_json"])
        assert meta["source_access"]["coverage"] in ("full_text", "partial_text")
        assert "[[PDF p." in (row["raw_text"] or "")


def test_string_page_citations_are_accepted():
    from uap_signal.analyzer import _validate_claims

    flags: list[str] = []
    claims = _validate_claims(
        [{"statement": "A claim.", "type": "finding", "pages": ["1", 2.0, True, "x"]}],
        {1, 2},
        flags,
    )
    assert claims == [{"statement": "A claim.", "type": "finding", "pages": [1, 2]}]
    assert flags == []


def test_string_pages_value_is_one_page_not_digits():
    from uap_signal.analyzer import _validate_claims

    flags: list[str] = []
    claims = _validate_claims(
        [{"statement": "A claim.", "type": "finding", "pages": "12"}],
        {12},
        flags,
    )
    assert claims == [{"statement": "A claim.", "type": "finding", "pages": [12]}]
    assert flags == []


def test_truncated_pages_are_listed_in_limitations(archive, make_release, settings, monkeypatch):
    from uap_signal.longdoc import PreparedInput

    release = make_release("DOW-UAP-D183")
    apply_acquisition(
        release,
        Acquirer(fetch=FakeNetwork(archive, mirror={"DOW-UAP-D183": pages_from_fixture(archive, "DOW-UAP-D183")})).acquire(
            release
        ),
    )
    monkeypatch.setattr(
        analyzer,
        "select_pages",
        lambda pages: PreparedInput(
            content="x",
            examined_pages=[1],
            omitted_pages=[2],
            truncated_pages=[1],
            complete=False,
        ),
    )
    monkeypatch.setattr(analyzer, "_call_model", lambda *_a, **_k: {"summary": "ok", "claims": [], "limitations": []})
    with Store(settings.database_path) as store:
        store.save_releases([release])
        result = summarize_release(release, Classification.GENUINELY_NEW, settings, store)
    assert any("per-page character limit" in lim and "1" in lim for lim in result.limitations)


def test_new_only_dry_run_skips_only_valid_cache_hits(settings, monkeypatch):
    monkeypatch.setattr(analyzer, "_call_model", lambda *_a, **_k: {"summary": "Stored summary.", "claims": []})
    release = _news("https://news.example/seen", "Seen article")
    with Store(settings.database_path) as store:
        classification = pipeline.classify_release(release, store=store)
        store.save_releases([release])
        summarize_release(release, classification, settings, store)
    _cli_env(monkeypatch, settings, [release])
    runner = CliRunner()

    same = runner.invoke(cli.app, ["check", "--dry-run", "--new-only"])
    assert "All items already analyzed" in same.output

    other_model = runner.invoke(cli.app, ["check", "--dry-run", "--new-only", "--model", "another-model"])
    assert "Seen article" in other_model.output  # analyzed under a different model: not a valid hit

    with Store(settings.database_path) as store:  # a legacy row without a fingerprint is never a hit
        store._conn.execute("UPDATE analyses SET input_fingerprint = NULL")
        store._conn.commit()
    legacy = runner.invoke(cli.app, ["check", "--dry-run", "--new-only"])
    assert "Seen article" in legacy.output


def test_new_only_dry_run_missing_db_handles_independent_core_term_item(settings, monkeypatch, tmp_path):
    """Missing DB must not raise when classify_release queries the empty corpus stub."""
    settings.database_path = str(tmp_path / "does-not-exist.db")
    release = Release(
        url="https://example.net/uap-sighting",
        title="Independent UAP sighting writeup",
        source_name="independent_blog",
        source_trust=SourceTrust.UNKNOWN,
        content_type=ContentType.HTML,
        first_seen_date="2026-11-20",
        raw_text="A long enough independent article about a UAP sighting near a military range. " * 8,
        metadata={"text_source": "article_extract"},
    )
    _cli_env(monkeypatch, settings, [release])
    result = CliRunner().invoke(cli.app, ["check", "--dry-run", "--new-only"])
    assert result.exit_code == 0, result.output
    assert "Fetched Items (1 total)" in result.output
    assert not (tmp_path / "does-not-exist.db").exists()


def test_new_only_dry_run_recognizes_analyses_stored_from_acquired_text(archive, make_release, settings, fake_model, monkeypatch):
    release = make_release("DOW-UAP-D183")
    net = FakeNetwork(archive, mirror={"DOW-UAP-D183": pages_from_fixture(archive, "DOW-UAP-D183")})
    _cli_env(monkeypatch, settings, [release], Acquirer(fetch=net))
    runner = CliRunner()
    assert runner.invoke(cli.app, ["check", "--source", "warufo"]).exit_code == 0
    calls_after_real_run = len(fake_model.calls)

    _cli_env(monkeypatch, settings, [make_release("DOW-UAP-D183")], Acquirer(fetch=net))
    result = runner.invoke(cli.app, ["check", "--dry-run", "--new-only"])
    assert "All items already analyzed" in result.output  # the stored analysis was keyed on the acquired text
    assert len(fake_model.calls) == calls_after_real_run  # the probe made no model call

    # Acquisition degraded: dry-run still treats the restored stored text analysis as a hit (same as a real run).
    blip = FakeNetwork(archive, index=False)
    _cli_env(monkeypatch, settings, [make_release("DOW-UAP-D183")], Acquirer(fetch=blip))
    assert "All items already analyzed" in runner.invoke(cli.app, ["check", "--dry-run", "--new-only"]).output


# --------------------------------------------------------------------------------------------------------------
# Delivery verifies the recorded digest
# --------------------------------------------------------------------------------------------------------------


def _state_with(rid: str, run_id: str, markdown: str | None) -> ReleaseState:
    state = ReleaseState()
    digest = hashlib.sha256(markdown.encode("utf-8")).hexdigest() if markdown else None
    state.mark(rid, file_count=1, release_date="2026-11-20", run_id=run_id, report_sha256=digest)
    return state


def test_document_id_accepts_numeric_suffix_and_underscore_titles():
    from uap_signal.models import extract_document_id

    assert extract_document_id("CIA-UAP-002, Scientific Advisory Panel") == "CIA-UAP-002"
    assert extract_document_id("DOW-UAP-D085_Transmission-of-CIA") == "DOW-UAP-D085"
    assert extract_document_id("DOW-UAP-D1830 Extra") == "DOW-UAP-D1830"
    assert extract_document_id("prefix DOW-UAP-D1830") != "DOW-UAP-D183"
    from uap_signal.documents import parse_record_pages
    html = "<html><head><title>DOW-UAP-D1830 Extra | Archive</title></head><body><h1>DOW-UAP-D1830 Extra</h1><div class=\"doc-text\"><h3 class=\"ocr-page\" data-page=\"1\">Page 1</h3><p>body</p></div></body></html>"
    pages, err = parse_record_pages(html, "DOW-UAP-D183")
    assert pages == [] and err and "does not identify" in err
    ok_html = html.replace("D1830", "D183")
    pages, err = parse_record_pages(ok_html, "DOW-UAP-D183")
    assert err is None and pages and pages[0].text.strip() == "body"


def test_report_markdown_keeps_apostrophes_and_strips_html_from_untrusted_fields():
    from datetime import date

    from uap_signal.models import AnalysisResult, Classification, ContentType, Release, SourceCoverage, SourceTrust
    from uap_signal.report import ReportItem, Synthesis, plain_text, render_digest, render_release_report
    from uap_signal.state import ReleaseState

    assert plain_text("don't & claim") == "don't & claim"
    assert plain_text("keep <REDACTED> here") == "keep ‹REDACTED› here"
    assert plain_text("start <word rest of field") == "start ‹word rest of field"
    assert "<" not in plain_text('said <script>alert(1)</script> "hello"')
    assert "&lt;" not in plain_text("mix <b>x</b> and &amp;lt;img src=x&amp;gt;")

    release = Release(
        url="https://war.gov/ufo/x.pdf",
        title="DOW-UAP-D183 Reid's letter",
        source_name="warufo",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        first_seen_date="2026-11-20",
        metadata={"document_id": "DOW-UAP-D183"},
    )
    analysis = AnalysisResult(
        release_url=release.url,
        classification=Classification.GENUINELY_NEW,
        summary="Catalog description only: don't trust <b>markup</b> & co.",
        why_it_matters="It's relevant",
        novelty_score=0,
        source_credibility=SourceTrust.OFFICIAL,
        document_id="DOW-UAP-D183",
        claims=[{"type": "assertion", "statement": "Senator didn't <em>endorse</em> NHI", "pages": [1]}],
        passages=[{"pdf_page": 1, "printed_page": 1, "language_cue": "assertion", "excerpt": "don't inject <img src=x>"}],
        coverage=SourceCoverage.FULL_TEXT,
    )
    item = ReportItem(release=release, analysis=analysis)
    md = render_release_report(
        release_id="08",
        report_date=date(2026, 11, 21),
        release_date=date(2026, 11, 20),
        primary=[item],
        news=[],
        synthesis=Synthesis(executive_summary="Overview.", key_findings=[], next_steps=[]),
        state=ReleaseState(),
        run_id="abc123def456",
    )
    assert "don't trust ‹b›markup‹/b› & co." in md
    assert "Senator didn't ‹em›endorse‹/em› NHI" in md
    assert "don't inject ‹img src=x›" in md
    assert "&#" not in md and "&lt;" not in md
    assert "<script>" not in md and "<em>" not in md and "<b>" not in md

    digest = render_digest(report_date=date(2026, 11, 21), items=[item])
    assert "don't trust ‹b›markup‹/b› & co." in digest
    assert "&#" not in digest


def test_digest_prefers_unattempted_items_over_stuck_failures(settings, monkeypatch):
    good = _news("https://news.example/b-new", "Brand new item")
    bad = _news("https://news.example/a-fail", "Stuck failure")  # first in a max_items=1 world would block B

    def model(_settings, _provider, _model, _system, user):
        if "Stuck failure" in user:
            raise RuntimeError("provider outage")
        return {"summary": "Fine.", "claims": []}

    monkeypatch.setattr(analyzer, "_call_model", model)
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [bad])
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)
    settings.max_items = 1
    first = run_digest(settings)
    assert first["emailed"] is False
    assert first.get("blocked") is True
    state = load_news_state(settings.state_dir)
    assert state.is_failed(bad.url) and not state.has(bad.url)
    assert not Path(settings.state_dir, "digest_runs.json").exists()
    # Second digest: the never-tried item is preferred over the stuck failure.
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [bad, good])
    out = run_digest(settings)
    assert out["item_count"] == 1
    state = load_news_state(settings.state_dir)
    assert state.has(good.url) and state.is_failed(bad.url)


def test_edited_report_with_intact_run_id_is_refused(tmp_path):
    from uap_signal.report import extract_run_id

    markdown = (
        "# PURSUE Release 08 — Report\n\n"
        "**Run ID:** `abc123def456`  \n"
        "Body.\n\n"
        "_Run `abc123def456` · report date 2026-11-21 · release 08 (2026-11-20)._\n"
    )
    path: Path = tmp_path / "2026-11-21-pursue-release-08-report.md"
    path.write_text(markdown, encoding="utf-8")
    state = _state_with("08", "abc123def456", markdown)
    assert extract_run_id(markdown) == "abc123def456"

    errors, _ = validate_report_file(path, markdown, state)
    assert errors == []
    tampered = markdown.replace("Body.", "Body with an edit.")
    errors, _ = validate_report_file(path, tampered, state)
    assert any("digest" in e and "changed after generation" in e for e in errors)

    legacy_state = _state_with("08", "abc123def456", None)  # no digest recorded: warning-only behavior is preserved
    errors, _ = validate_report_file(path, tampered, legacy_state)
    assert errors == []


# --------------------------------------------------------------------------------------------------------------
# Document acquisition re-checks redirect hops; regeneration overwrites the canonical path
# --------------------------------------------------------------------------------------------------------------


def test_redirect_hop_off_allowlist_is_rejected(monkeypatch):
    from uap_signal import http as http_mod
    from uap_signal.security import is_allowed_source_url

    class _Resp:
        def __init__(self, status_code, headers, url="https://war.gov/medialink/ufo/doc.pdf"):
            self.status_code = status_code
            self.headers = headers
            self.url = url
            self.content = b""
            self.is_redirect = 300 <= status_code < 400

        @property
        def text(self):
            return ""

    class _Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            assert url == "https://war.gov/medialink/ufo/doc.pdf"
            return _Resp(302, {"location": "https://evil.example/steal"})

    monkeypatch.setattr(http_mod.httpx, "Client", _Client)
    result = http_mod.fetch_response("https://war.gov/medialink/ufo/doc.pdf", allow_url=is_allowed_source_url)
    assert result.error == "redirect_not_allowlisted"
    assert result.body == b""
    assert result.final_url == "https://evil.example/steal"


def test_regeneration_overwrites_canonical_path_and_keeps_first_seen(tmp_path, settings, monkeypatch):
    from uap_signal.pipeline import generate_release_report
    from uap_signal.release_watch import ReleaseBatch
    from uap_signal.state import load_release_state, save_release_state

    settings.state_dir = str(tmp_path / "state")
    settings.reports_dir = str(tmp_path / "reports")
    state = ReleaseState()
    state.mark(
        "08",
        file_count=1,
        release_date="2026-11-20",
        report_path="reports/2026-11-21-pursue-release-08-report.md",
        first_seen_at="2026-11-21T12:00:00Z",
    )
    save_release_state(settings.state_dir, state)

    release = Release(
        url="https://war.gov/x.pdf",
        title="DOW-UAP-D183, Letter",
        source_name="warufo",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        raw_text="catalog",
        metadata={"document_id": "DOW-UAP-D183", "agency": "DoW", "data_release": "08"},
    )
    monkeypatch.setattr(pipeline.warufo, "fetch", lambda *a, **k: [release])
    monkeypatch.setattr(pipeline, "_analyze_items", lambda *a, **k: [
        pipeline.ReportItem(
            release=release,
            analysis=AnalysisResult(
                release_url=release.url,
                classification=Classification.GENUINELY_NEW,
                summary="ok",
                coverage=SourceCoverage.CATALOG_ONLY,
                document_id="DOW-UAP-D183",
                input_fingerprint="fp",
            ),
        )
    ])
    captured: dict = {}

    def _synth(**kwargs):
        captured["release_date"] = kwargs.get("release_date")
        return pipeline.Synthesis(executive_summary="Overview.", key_findings=[], next_steps=[])

    monkeypatch.setattr(pipeline, "synthesize_report", _synth)

    # batch.release_date is None (URL shapes often fail infer_release_date); stored date must be kept.
    batch = ReleaseBatch(release_id="08", items=[release], release_date=None)
    _, path = generate_release_report(batch, settings, include_news=False)
    assert path.name == "2026-11-21-pursue-release-08-report.md"
    assert path.exists()
    assert captured["release_date"] == "2026-11-20"
    saved = load_release_state(settings.state_dir).releases["08"]
    assert saved.first_seen_at == "2026-11-21T12:00:00Z"
    assert saved.release_date == "2026-11-20"
    assert saved.report_path == str(path)
    assert saved.run_id
    assert saved.report_sha256


def test_watch_force_release_overwrites_canonical_path(tmp_path, settings, monkeypatch):
    """force_release must not pass today's date and create a second dated report beside the canonical file."""
    from datetime import date

    from uap_signal.pipeline import run_watch
    from uap_signal.release_watch import ReleaseBatch
    from uap_signal.state import load_release_state, save_release_state

    settings.state_dir = str(tmp_path / "state")
    settings.reports_dir = str(tmp_path / "reports")
    state = ReleaseState()
    state.mark(
        "08",
        file_count=1,
        release_date="2026-11-20",
        report_path="reports/2026-11-21-pursue-release-08-report.md",
        first_seen_at="2026-11-21T12:00:00Z",
    )
    save_release_state(settings.state_dir, state)

    release = Release(
        url="https://war.gov/x.pdf",
        title="DOW-UAP-D183, Letter",
        source_name="warufo",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        raw_text="catalog",
        metadata={"document_id": "DOW-UAP-D183", "agency": "DoW", "data_release": "08"},
    )
    batch = ReleaseBatch(release_id="08", items=[release], release_date=None)
    monkeypatch.setattr(pipeline, "detect_new_releases", lambda *a, **k: [batch])
    monkeypatch.setattr(pipeline.warufo, "fetch", lambda *a, **k: [release])
    monkeypatch.setattr(
        pipeline,
        "_analyze_items",
        lambda *a, **k: [
            pipeline.ReportItem(
                release=release,
                analysis=AnalysisResult(
                    release_url=release.url,
                    classification=Classification.GENUINELY_NEW,
                    summary="ok",
                    coverage=SourceCoverage.CATALOG_ONLY,
                    document_id="DOW-UAP-D183",
                    input_fingerprint="fp",
                ),
            )
        ],
    )
    monkeypatch.setattr(
        pipeline,
        "synthesize_report",
        lambda **k: pipeline.Synthesis(executive_summary="Overview.", key_findings=[], next_steps=[]),
    )
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)

    class _Date(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 12)

    monkeypatch.setattr(pipeline, "date", _Date)

    result = run_watch(settings, force_release="08")
    assert result["status"] == "reported"
    assert result["report_paths"] == [str(tmp_path / "reports" / "2026-11-21-pursue-release-08-report.md")]
    assert not (tmp_path / "reports" / "2026-12-12-pursue-release-08-report.md").exists()
    saved = load_release_state(settings.state_dir).releases["08"]
    assert saved.first_seen_at == "2026-11-21T12:00:00Z"
    assert saved.report_path.endswith("2026-11-21-pursue-release-08-report.md")


def _watch_release():
    return Release(
        url="https://war.gov/x.pdf",
        title="DOW-UAP-D183, Letter",
        source_name="warufo",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        raw_text="catalog",
        metadata={"document_id": "DOW-UAP-D183", "agency": "DoW", "data_release": "08"},
    )


def _stub_watch_generation(monkeypatch, release):
    from uap_signal.release_watch import ReleaseBatch

    batch = ReleaseBatch(release_id="08", items=[release], release_date=None)
    monkeypatch.setattr(pipeline, "detect_new_releases", lambda *a, **k: [batch])
    monkeypatch.setattr(pipeline.warufo, "fetch", lambda *a, **k: [release])
    monkeypatch.setattr(
        pipeline,
        "_analyze_items",
        lambda *a, **k: [
            pipeline.ReportItem(
                release=release,
                analysis=AnalysisResult(
                    release_url=release.url,
                    classification=Classification.GENUINELY_NEW,
                    summary="ok",
                    coverage=SourceCoverage.CATALOG_ONLY,
                    document_id="DOW-UAP-D183",
                    input_fingerprint="fp",
                ),
            )
        ],
    )
    monkeypatch.setattr(
        pipeline,
        "synthesize_report",
        lambda **k: pipeline.Synthesis(executive_summary="Overview.", key_findings=[], next_steps=[]),
    )


def test_failed_new_release_retry_reuses_the_unsent_report(tmp_path, settings, monkeypatch):
    from datetime import date

    from uap_signal.pipeline import run_watch
    from uap_signal.state import load_release_state

    settings.state_dir = str(tmp_path / "state")
    settings.reports_dir = str(tmp_path / "reports")
    release = _watch_release()
    _stub_watch_generation(monkeypatch, release)
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: False)

    class _FirstDay(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 12)

    monkeypatch.setattr(pipeline, "date", _FirstDay)
    first = run_watch(settings)
    assert first["emailed"] is False
    assert "08" not in load_release_state(settings.state_dir).releases
    assert (tmp_path / "reports" / "2026-12-12-pursue-release-08-report.md").exists()

    class _NextDay(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 13)

    monkeypatch.setattr(pipeline, "date", _NextDay)
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: True)
    second = run_watch(settings)
    assert second["report_paths"] == [str(tmp_path / "reports" / "2026-12-12-pursue-release-08-report.md")]
    assert not (tmp_path / "reports" / "2026-12-13-pursue-release-08-report.md").exists()


def test_failed_force_resend_restores_the_previous_report(tmp_path, settings, monkeypatch):
    import hashlib
    from datetime import date

    from uap_signal.pipeline import run_watch
    from uap_signal.state import ReleaseState, load_release_state, save_release_state

    settings.state_dir = str(tmp_path / "state")
    settings.reports_dir = str(tmp_path / "reports")
    report = tmp_path / "reports" / "2026-11-21-pursue-release-08-report.md"
    report.parent.mkdir()
    report.write_text("previous report\n", encoding="utf-8")
    state = ReleaseState()
    state.mark(
        "08",
        file_count=1,
        release_date="2026-11-20",
        report_path=str(report),
        first_seen_at="2026-11-21T12:00:00Z",
        run_id="oldrunid0001",
        report_sha256=hashlib.sha256(report.read_bytes()).hexdigest(),
    )
    save_release_state(settings.state_dir, state)
    release = _watch_release()
    _stub_watch_generation(monkeypatch, release)
    monkeypatch.setattr(pipeline, "send_markdown_email", lambda *a, **k: False)

    class _Date(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 12)

    monkeypatch.setattr(pipeline, "date", _Date)
    result = run_watch(settings, force_release="08")
    assert result["emailed"] is False
    assert report.read_text(encoding="utf-8") == "previous report\n"
    saved = load_release_state(settings.state_dir).releases["08"]
    assert saved.run_id == "oldrunid0001"
    assert saved.report_sha256 == hashlib.sha256(report.read_bytes()).hexdigest()


def test_openai_json_mode_appends_json_word_when_missing(settings, monkeypatch):
    captured: dict = {}

    class _Resp:
        output_text = '{"summary": "ok", "claims": []}'

    class _Client:
        def __init__(self, *a, **k):
            pass

        @property
        def responses(self):
            return self

        def create(self, **kwargs):
            captured.update(kwargs)
            return _Resp()

    monkeypatch.setattr(analyzer, "OpenAI", _Client, raising=False)
    import openai as openai_mod

    monkeypatch.setattr(openai_mod, "OpenAI", _Client)
    analyzer._openai_call(settings, "gpt-4.1-mini", "system", "No format word here.")
    assert "json" in captured["input"].lower()
    analyzer._openai_call(settings, "gpt-4.1-mini", "system", "Please return JSON now.")
    assert captured["input"] == "Please return JSON now."
