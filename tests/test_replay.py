"""Replay regressions for the report-quality audit (see docs/audit/report-generation-audit.md).

Real source text: see tests/conftest.py. The fake network and fake model are synthetic and derive output only from
what they are given, so these tests assert pipeline behaviour (identity, provenance, attribution), not model quality.
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from tests.conftest import FakeModel, FakeNetwork, pages_from_fixture
from uap_signal import analyzer, pipeline
from uap_signal.analyzer import summarize_release
from uap_signal.documents import Acquirer, PageText, SourceAccess, apply_acquisition
from uap_signal.models import AnalysisResult, Classification, ContentType, Release, SourceCoverage, SourceTrust
from uap_signal.pipeline import ReportDeliveryError, _analyze_items, prepare_existing_report, run_watch
from uap_signal.quality import check_items
from uap_signal.release_watch import ReleaseBatch
from uap_signal.report import ReportItem, Synthesis, render_release_report
from uap_signal.state import ReleaseState, load_release_state
from uap_signal.store import Store

ROOT = Path(__file__).resolve().parent.parent


def _mirror(archive, *codes):
    return {c: pages_from_fixture(archive, c) for c in codes}


def _by_doc(items):
    return {i.release.document_id: i for i in items}


# --------------------------------------------------------------------------------------------------------------
# 1. Different technical papers (D117 vs D150)
# --------------------------------------------------------------------------------------------------------------


def test_root_cause_shared_catalog_prefix_means_identical_hash_before_acquisition(make_release):
    """The original cache key was sha256(catalog text). The archive truncates at 140 chars, so DIRDs collide."""
    keys = {code: make_release(code).content_hash for code in ("DOW-UAP-D117", "DOW-UAP-D130", "DOW-UAP-D138", "DOW-UAP-D150")}
    assert len(set(keys.values())) == 1  # one cache key for four different technical papers


def test_d117_and_d150_receive_distinct_source_supported_summaries(archive, make_release, settings, fake_model):
    releases = [make_release("DOW-UAP-D117"), make_release("DOW-UAP-D150")]
    net = FakeNetwork(archive, mirror=_mirror(archive, "DOW-UAP-D117", "DOW-UAP-D150"))
    items = _by_doc(_analyze_items(releases, settings, acquirer=Acquirer(fetch=net), release_id="06"))
    d117, d150 = items["DOW-UAP-D117"], items["DOW-UAP-D150"]

    assert len(fake_model.calls) == 2  # no cache transfer between the two
    assert d117.analysis.summary != d150.analysis.summary
    assert d117.release.content_hash != d150.release.content_hash
    assert d117.analysis.input_fingerprint != d150.analysis.input_fingerprint
    prompts = {re.search(r"Document id: (\S+)", c["user"]).group(1): c["user"] for c in fake_model.calls}
    assert "Metallic Glasses" in prompts["DOW-UAP-D117"] and "Quantum Computing" not in prompts["DOW-UAP-D117"].split("<<<SOURCE START")[1]
    assert "Quantum Computing" in prompts["DOW-UAP-D150"]
    assert "Metallic" not in prompts["DOW-UAP-D150"].split("<<<SOURCE START")[1]
    assert d117.analysis.coverage == SourceCoverage.PARTIAL_TEXT  # fixture OCR is 4 of 30 catalog text units
    assert d150.analysis.coverage == SourceCoverage.PARTIAL_TEXT
    assert not [x for x in check_items([(i.release, i.analysis) for i in items.values()]) if x.severity == "error"]


# --------------------------------------------------------------------------------------------------------------
# 2. Different institutional positions (D182, D183, D185)
# --------------------------------------------------------------------------------------------------------------


def test_d182_d183_d185_keep_their_separate_subjects_and_positions(archive, make_release, settings, fake_model):
    codes = ("DOW-UAP-D182", "DOW-UAP-D183", "DOW-UAP-D185")
    releases = [make_release(c, release_id="08") for c in codes]
    assert len({r.content_hash for r in releases}) == 1  # old key: one hash for all three
    net = FakeNetwork(archive, mirror=_mirror(archive, *codes))
    items = _by_doc(_analyze_items(releases, settings, acquirer=Acquirer(fetch=net), release_id="08"))

    prompts = {re.search(r"Document id: (\S+)", c["user"]).group(1): c["user"].split("<<<SOURCE START")[1] for c in fake_model.calls}
    assert "Solicitation Number" in prompts["DOW-UAP-D182"]  # August 2008 statement of work / solicitation
    assert "Reid" in prompts["DOW-UAP-D183"] and "adequate justification" not in prompts["DOW-UAP-D183"]  # the request
    assert "adequate justification" in prompts["DOW-UAP-D185"]  # DIA's finding on that request
    assert "Solicitation Number" not in prompts["DOW-UAP-D183"] + prompts["DOW-UAP-D185"]

    summaries = {code: items[code].analysis.summary for code in codes}
    assert len(set(summaries.values())) == 3
    assert all(code in summaries[code] for code in codes)  # each summary is anchored to its own record
    assert not [x for x in check_items([(i.release, i.analysis) for i in items.values()]) if x.severity == "error"]


# --------------------------------------------------------------------------------------------------------------
# 5. Result ordering: shuffled order, retry, one failed item
# --------------------------------------------------------------------------------------------------------------


def test_shuffled_order_retry_and_one_failure_do_not_misassign_neighbours(archive, make_release, settings, monkeypatch):
    codes = ["DOW-UAP-D182", "DOW-UAP-D183", "DOW-UAP-D185", "DOW-UAP-D188"]
    attempts: Counter = Counter()
    backend = FakeModel()

    def flaky_openai(_settings, model, system, user):
        doc = re.search(r"Document id: (\S+)", user).group(1)
        attempts[doc] += 1
        if doc == "DOW-UAP-D185":
            raise RuntimeError("provider outage")
        if doc == "DOW-UAP-D183" and attempts[doc] == 1:
            raise TimeoutError("transient")
        return backend(_settings, "openai", model, system, user)

    monkeypatch.setattr(analyzer, "_openai_call", flaky_openai)
    monkeypatch.setattr(analyzer.time, "sleep", lambda _s: None)

    releases = [make_release(c, release_id="08") for c in codes]
    random.Random(7).shuffle(releases)
    net = FakeNetwork(archive, mirror=_mirror(archive, *codes))
    items = _by_doc(_analyze_items(releases, settings, acquirer=Acquirer(fetch=net), release_id="08"))

    assert attempts["DOW-UAP-D183"] == 2  # retried, then succeeded
    assert attempts["DOW-UAP-D185"] == 2  # retried, then surfaced as a visible failure
    failed = items["DOW-UAP-D185"].analysis
    assert failed.summary.startswith("Analysis failed") and failed.flags
    for code in ("DOW-UAP-D182", "DOW-UAP-D183", "DOW-UAP-D188"):
        analysis = items[code].analysis
        assert analysis.summary.startswith(f"{code}:")  # own record's content
        assert analysis.document_id == code and analysis.release_url == items[code].release.url
    assert [i.release.document_id for i in _analyze_items(releases, settings, release_id="08")]  # still runs offline
    with Store(settings.database_path) as store:
        assert store.get_analysis_by_url(items["DOW-UAP-D185"].release.url) is None  # failures are never cached


def test_a_result_cannot_be_attached_to_a_different_document(make_release):
    a, b = make_release("DOW-UAP-D182"), make_release("DOW-UAP-D183")
    wrong = AnalysisResult(release_url=a.url, classification=Classification.GENUINELY_NEW, summary="s", document_id="DOW-UAP-D182")
    with pytest.raises(ValueError):
        ReportItem(release=b, analysis=wrong)


# --------------------------------------------------------------------------------------------------------------
# 6. Cache behaviour
# --------------------------------------------------------------------------------------------------------------


def _run(archive, settings, make_release, codes, *, mirror=None, **kwargs):
    releases = [make_release(c, release_id="08") for c in codes]
    net = FakeNetwork(archive, mirror=mirror if mirror is not None else _mirror(archive, *codes))
    return _by_doc(_analyze_items(releases, settings, acquirer=Acquirer(fetch=net), release_id="08", **kwargs))


def test_unchanged_inputs_reuse_valid_results(archive, make_release, settings, fake_model):
    codes = ["DOW-UAP-D183", "DOW-UAP-D185"]
    first = _run(archive, settings, make_release, codes)
    assert len(fake_model.calls) == 2 and not any(i.analysis.from_cache for i in first.values())
    second = _run(archive, settings, make_release, codes)
    assert len(fake_model.calls) == 2  # no new model calls
    assert all(i.analysis.from_cache for i in second.values())
    assert {k: v.analysis.summary for k, v in first.items()} == {k: v.analysis.summary for k, v in second.items()}


def test_changed_text_prompt_or_model_do_not_reuse_incompatible_analysis(archive, make_release, settings, fake_model, monkeypatch):
    codes = ["DOW-UAP-D183", "DOW-UAP-D185"]
    _run(archive, settings, make_release, codes)
    assert len(fake_model.calls) == 2

    changed = _mirror(archive, *codes)
    changed["DOW-UAP-D183"] = {**changed["DOW-UAP-D183"], 1: changed["DOW-UAP-D183"][1] + " A corrected OCR line was added."}
    _run(archive, settings, make_release, codes, mirror=changed)
    assert len(fake_model.calls) == 3  # only D183 changed

    monkeypatch.setattr(analyzer, "PROMPT_VERSION", "future-prompt-version")
    _run(archive, settings, make_release, codes, mirror=changed)
    assert len(fake_model.calls) == 5  # new prompt: both re-analysed

    _run(archive, settings, make_release, codes, mirror=changed, model="another-model")
    assert len(fake_model.calls) == 7  # new model: both re-analysed


def test_identical_text_under_different_document_ids_never_shares_a_summary(make_release, settings, fake_model):
    pages = [PageText(1, "A shared boilerplate page of text about a technical reference topic, long enough to count.")]
    items = []
    for code in ("DOW-UAP-D117", "DOW-UAP-D150"):
        release = make_release(code)
        access = SourceAccess(coverage=SourceCoverage.FULL_TEXT, method="archive_mirror_ocr", status="text_extracted",
                              total_pages=1, pages_with_text=1)
        apply_acquisition(release, __import__("uap_signal.documents", fromlist=["SourceDocument"]).SourceDocument(pages=pages, access=access))
        items.append(release)
    assert items[0].content_hash == items[1].content_hash
    with Store(settings.database_path) as store:
        store.save_releases(items)
        results = [summarize_release(r, Classification.GENUINELY_NEW, settings, store) for r in items]
    assert len(fake_model.calls) == 2
    assert [r.document_id for r in results] == ["DOW-UAP-D117", "DOW-UAP-D150"]
    assert results[0].summary.startswith("DOW-UAP-D117:") and results[1].summary.startswith("DOW-UAP-D150:")


def test_rows_from_the_old_schema_are_never_reused_and_the_database_migrates(archive, make_release, settings, fake_model):
    release = make_release("DOW-UAP-D183")
    apply_acquisition(release, Acquirer(fetch=FakeNetwork(archive, mirror=_mirror(archive, "DOW-UAP-D183"))).acquire(release))
    conn = sqlite3.connect(settings.database_path)
    conn.executescript(
        """
        CREATE TABLE releases (url TEXT PRIMARY KEY, title TEXT NOT NULL, source_name TEXT NOT NULL, source_trust TEXT NOT NULL,
            content_type TEXT NOT NULL, fetched_at TEXT NOT NULL, first_seen_date TEXT NOT NULL, published_date TEXT,
            raw_text TEXT, content_hash TEXT, metadata_json TEXT);
        CREATE TABLE analyses (release_url TEXT PRIMARY KEY, classification TEXT NOT NULL, summary TEXT NOT NULL,
            why_it_matters TEXT, novelty_score INTEGER NOT NULL, source_credibility TEXT NOT NULL, analyzed_at TEXT NOT NULL,
            model_used TEXT, content_hash TEXT, reasoning TEXT, FOREIGN KEY(release_url) REFERENCES releases(url));
        """
    )
    conn.execute("INSERT INTO releases VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (release.url, release.title, "warufo", "official", "pdf", "2026-11-21T00:00:00", "2026-11-21", None, "x", release.content_hash, "{}"))
    conn.execute("INSERT INTO analyses VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (release.url, "GENUINELY_NEW", "STALE summary from the old cache", None, 3, "official", "2026-11-21T00:00:00+00:00", "gpt-4.1-mini", release.content_hash, None))
    conn.commit()
    conn.close()

    with Store(settings.database_path) as store:  # opens the old database: columns are added in place
        columns = {r["name"] for r in store._conn.execute("PRAGMA table_info(analyses)")}
        assert {"input_fingerprint", "document_id", "coverage", "prompt_version", "details_json"} <= columns
        store.save_releases([release])
        result = summarize_release(release, Classification.GENUINELY_NEW, settings, store)
    assert "STALE" not in result.summary and result.from_cache is False
    assert len(fake_model.calls) == 1


# --------------------------------------------------------------------------------------------------------------
# 7. Legitimate duplicate sources
# --------------------------------------------------------------------------------------------------------------


def test_re_released_document_keeps_membership_without_counting_as_independent(archive, make_release, settings, fake_model):
    net = FakeNetwork(archive, mirror=_mirror(archive, "DOW-UAP-D190"))
    first = _analyze_items([make_release("DOW-UAP-D190", release_id="07")], settings, acquirer=Acquirer(fetch=net), release_id="07")
    assert first[0].other_releases == []
    second = _analyze_items([make_release("DOW-UAP-D190", release_id="08")], settings, acquirer=Acquirer(fetch=net), release_id="08")
    item = second[0]
    assert item.other_releases == ["07"]
    assert item.analysis.from_cache is True  # unchanged document: legitimate reuse, same identity
    assert len(fake_model.calls) == 1

    markdown = render_release_report(
        release_id="08", report_date=date(2026, 11, 21), release_date=date(2026, 11, 20), primary=second, news=[],
        synthesis=Synthesis(executive_summary="x"), state=ReleaseState(),
    )
    assert "already listed in release(s) 07" in markdown
    assert "not independent corroboration" in markdown
    from uap_signal.report import composition_stats

    stats = composition_stats(second + second)  # the same document listed twice still counts once
    assert stats["independent_documents"] == 1
    with Store(settings.database_path) as store:
        assert store.other_releases_for_document("DOW-UAP-D190", "08") == ["07"]
        assert store.other_releases_for_document("DOW-UAP-D190", "07") == ["08"]


def test_news_coverage_is_labelled_secondary_not_corroboration(make_release):
    news = Release(url="https://news.example/a", title="CBS covers release", source_name="news_rss",
                   source_trust=SourceTrust.MAJOR_NEWS, content_type=ContentType.RSS_ENTRY, raw_text="Headline only")
    analysis = AnalysisResult(release_url=news.url, classification=Classification.CONTEXT, summary="s", coverage=SourceCoverage.CATALOG_ONLY)
    markdown = render_release_report(
        release_id="08", report_date=date(2026, 11, 21), release_date=None, primary=[], news=[ReportItem(news, analysis)],
        synthesis=Synthesis(executive_summary="x"), state=ReleaseState(),
        news_status={"fetched": 12, "analyzed": 1, "errors": [], "query": "UAP OR UFO"},
    )
    assert "secondary reporting, not independent corroboration" in markdown
    assert "Scope examined: 12 items fetched" in markdown  # "no evidence found" always states what was examined


# --------------------------------------------------------------------------------------------------------------
# 8. Report and delivery consistency
# --------------------------------------------------------------------------------------------------------------


@pytest.fixture
def delivery_env(archive, make_release, settings, fake_model, monkeypatch):
    codes = ["DOW-UAP-D183", "DOW-UAP-D185"]
    releases = [make_release(c, release_id="08") for c in codes]
    net = FakeNetwork(archive, mirror=_mirror(archive, *codes))
    batch = ReleaseBatch(release_id="08", items=releases, release_date=date(2026, 11, 20))
    sent: list[dict] = []
    monkeypatch.setattr(pipeline, "detect_new_releases", lambda state, target_date=None, force_release=None: [batch])
    monkeypatch.setattr(pipeline.warufo, "fetch", lambda *a, **k: [make_release(c, release_id="08") for c in codes])
    monkeypatch.setattr(pipeline, "fetch_all", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "Acquirer", lambda *a, **k: Acquirer(fetch=net))
    monkeypatch.setattr(pipeline, "send_markdown_email",
                        lambda _settings, subject, markdown_body, to=None: sent.append({"subject": subject, "body": markdown_body}) or True)
    return sent


def test_delivery_payload_is_the_run_that_was_rendered_and_recorded(settings, delivery_env):
    result = run_watch(settings)
    assert result["status"] == "reported" and len(delivery_env) == 1
    path = Path(result["report_paths"][0])
    on_disk = path.read_text(encoding="utf-8")
    assert delivery_env[0]["body"] == on_disk  # payload == the file for this run
    run_id = re.search(r"\*\*Run ID:\*\* `([0-9a-f]{12})`", on_disk).group(1)
    state = load_release_state(settings.state_dir).releases["08"]
    assert state.run_id == run_id
    assert state.report_sha256 and "Release 08" in delivery_env[0]["subject"]
    # sending the saved file later re-verifies identity and sends the same content
    payload = prepare_existing_report(settings, path)
    assert payload.markdown == on_disk and payload.run_id == run_id


def test_stale_or_foreign_report_files_are_refused(settings, delivery_env):
    path = Path(run_watch(settings)["report_paths"][0])
    body = path.read_text(encoding="utf-8")

    misnamed = path.with_name("2026-11-21-pursue-release-07-report.md")
    misnamed.write_text(body, encoding="utf-8")  # a release 08 report under release 07's name
    with pytest.raises(ReportDeliveryError, match="file name says release 07"):
        prepare_existing_report(settings, misnamed)

    state = load_release_state(settings.state_dir)
    state.releases["08"].run_id = "000000000000"  # state records a different run than the file on disk
    from uap_signal.state import save_release_state

    save_release_state(settings.state_dir, state)
    with pytest.raises(ReportDeliveryError, match="differs from the run id"):
        prepare_existing_report(settings, path)


def test_legacy_reports_without_run_ids_are_still_sendable_with_a_warning(tmp_path, settings, caplog):
    # Use a synthetic pre-run-id report; live reports/ files are regenerated with run ids.
    legacy = tmp_path / "2026-08-07-pursue-release-05-report.md"
    legacy.write_text(
        "# PURSUE Release 05 — UAP Signal Intelligence Report\n\n"
        "**Report date:** 2026-08-07\n\nBody without a run id marker.\n",
        encoding="utf-8",
    )
    settings.reports_dir = str(tmp_path)
    # State knows the release but has no run_id / digest (legacy).
    from uap_signal.state import ReleaseState, save_release_state

    state = ReleaseState()
    state.mark("05", file_count=41, release_date="2026-08-07", report_path=str(legacy))
    save_release_state(settings.state_dir, state)
    caplog.set_level("WARNING")
    payload = prepare_existing_report(settings, legacy)
    assert payload.run_id == "legacy"
    assert any("no run id" in r.message for r in caplog.records)


# --------------------------------------------------------------------------------------------------------------
# 9. Generalisation beyond the reported failure set
# --------------------------------------------------------------------------------------------------------------


def test_d188_does_not_inherit_the_statement_of_work_summary(archive, make_release, settings, fake_model):
    codes = ("DOW-UAP-D182", "DOW-UAP-D188")
    items = _run(archive, settings, make_release, list(codes))
    assert items["DOW-UAP-D188"].analysis.summary != items["DOW-UAP-D182"].analysis.summary
    prompt = [c["user"] for c in fake_model.calls if "DOW-UAP-D188" in c["user"].split("\n")[0]][0]
    assert "October 2009" in prompt or "30 October 2009" in prompt


def test_other_ids_with_the_same_catalog_prefix_are_told_apart_by_their_full_descriptions(archive, make_release, settings, fake_model):
    codes = ["DOW-UAP-D129", "DOW-UAP-D153", "DOW-UAP-D184", "DOW-UAP-D186", "DOW-UAP-D187", "DOW-UAP-D189", "DOW-UAP-D191"]
    truncated = {make_release(c).raw_text for c in codes}
    assert len(truncated) < len(codes)  # the 140-char prefixes collide across these ids
    items = _run(archive, settings, make_release, codes, mirror={})  # no page text: catalog index only
    summaries = {c: items[c].analysis.summary for c in codes}
    assert len(set(summaries.values())) == len(codes)  # distinct full descriptions -> distinct entries
    assert all(i.analysis.coverage == SourceCoverage.CATALOG_ONLY for i in items.values())
    assert fake_model.calls == []
    assert not [x for x in check_items([(i.release, i.analysis) for i in items.values()]) if x.severity == "error"]


def test_geographically_distinct_reports_stay_distinct(archive, make_release, settings, fake_model):
    items = _run(archive, settings, make_release, ["DOW-UAP-D155", "DOW-UAP-D190", "DOW-UAP-D174"])
    assert len({i.analysis.summary for i in items.values()}) == 3
    assert {c: i.release.metadata["location"] for c, i in items.items()}["DOW-UAP-D155"] == "Saudi Arabia"


# --------------------------------------------------------------------------------------------------------------
# Real data: the Release 05 catalog texts that were actually collapsed by the old cache
# --------------------------------------------------------------------------------------------------------------


def test_release_05_regression_no_item_borrows_a_siblings_summary(settings, fake_model):
    baseline = json.loads((ROOT / "docs/audit/artifacts/baseline_release05_replay.json").read_text())
    assert baseline["items_without_own_analysis"] == 19  # old pipeline: 19 of 41 items had no analysis of their own
    releases = []
    for x in baseline["items"]:
        doc_id = x["title"].split(",")[0]
        releases.append(Release(url=f"https://example.invalid/{doc_id}", title=x["title"], source_name="warufo",
                                source_trust=SourceTrust.OFFICIAL, content_type=ContentType.PDF, raw_text=x["raw_text"],
                                metadata={"document_id": doc_id, "agency": "DoW", "data_release": "05"}))
    items = _analyze_items(releases, settings, release_id="05")  # offline: the 403 situation, catalog text only

    assert len(items) == 41 and fake_model.calls == []
    assert all(i.analysis.coverage == SourceCoverage.CATALOG_ONLY for i in items)
    assert all(i.analysis.summary.startswith("Catalog description only") for i in items)
    issues = check_items([(i.release, i.analysis) for i in items])
    assert not [x for x in issues if x.severity == "error"]
    assert not [x for x in issues if x.code == "summary_names_other_document"]  # the old output had these
    shared = [x for x in issues if x.code == "identical_source_text_across_documents"]
    assert shared and any("DOW-UAP-PR117" in x.ids and "DOW-UAP-PR149" in x.ids for x in shared)  # disclosed, not hidden

    markdown = render_release_report(release_id="05", report_date=date(2026, 8, 7), release_date=date(2026, 8, 7),
                                     primary=items, news=[], synthesis=Synthesis(executive_summary="x"), state=ReleaseState())
    assert "Primary Document Analysis" not in markdown
    assert "0 full text, 0 partial text, 41 catalog description only, 0 unavailable" in markdown
    assert "41 of 41 items were not read" in markdown
