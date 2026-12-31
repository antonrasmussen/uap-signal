"""Quality checks: agency expansion, duplicate-summary detection, and synthesis validation (synthetic fixtures)."""

from uap_signal.analyzer import synthesis_input, synthesize_report
from uap_signal.models import AnalysisResult, Classification, ContentType, Release, SourceCoverage, SourceTrust
from uap_signal.quality import check_items, coverage_counts, expand_agency, find_bad_expansions, scrub_agency_expansions


def _pair(doc_id: str, summary: str, text: str, coverage=SourceCoverage.FULL_TEXT):
    release = Release(url=f"https://x.test/{doc_id}", title=f"{doc_id}, Title", source_name="warufo",
                      source_trust=SourceTrust.OFFICIAL, content_type=ContentType.PDF, raw_text=text,
                      metadata={"document_id": doc_id, "agency": "DoW"})
    analysis = AnalysisResult(release_url=release.url, classification=Classification.GENUINELY_NEW, summary=summary,
                              coverage=coverage, document_id=doc_id)
    return release, analysis


def test_wrong_dow_expansions_are_detected_and_corrected():
    # The two expansions reported in the Release 06 and Release 08 executive summaries.
    for wrong in ("the Department of the Workforce (DoW)", "the Department of the Navy (DoW)"):
        assert find_bad_expansions(f"On November 20, {wrong} published Release 08.")
    fixed, corrections = scrub_agency_expansions("The Department of the Workforce (DoW) published files; DoW (Department of the Navy) too.")
    assert "Department of War (DoW)" in fixed and "Workforce" not in fixed and "Navy" not in fixed
    assert len(corrections) == 2
    assert find_bad_expansions("The Department of War (DoW) published files.") == []
    assert expand_agency("DoW") == "Department of War" and expand_agency(None) == "not stated"


def test_identical_summary_for_different_source_text_is_an_error():
    items = [_pair("DOW-UAP-D117", "A memo about metallic glasses.", "text about metallic glasses"),
             _pair("DOW-UAP-D150", "A memo about metallic glasses.", "text about quantum computing")]
    issues = check_items(items)
    assert any(i.severity == "error" and i.code == "identical_summary_different_sources" for i in issues)


def test_identical_source_text_is_disclosed_as_a_warning_not_an_error():
    items = [_pair("DOW-UAP-PR117", "Catalog description only: x", "same catalog text", SourceCoverage.CATALOG_ONLY),
             _pair("DOW-UAP-PR118", "Catalog description only: x", "same catalog text", SourceCoverage.CATALOG_ONLY)]
    issues = check_items(items)
    assert [i.severity for i in issues] == ["warning"]
    assert issues[0].code == "identical_source_text_across_documents"


def test_similar_catalog_only_summaries_are_warnings_not_errors():
    """Images and other catalog-only items often share truncated boilerplate; that is not cross-document reuse."""
    items = [
        _pair("FBI-UAP-D015", "Catalog description only: artistic interpretation near a site.", "blurbs A", SourceCoverage.CATALOG_ONLY),
        _pair("FBI-UAP-D016", "Catalog description only: artistic interpretation near a site.", "blurbs B", SourceCoverage.CATALOG_ONLY),
    ]
    issues = check_items(items)
    assert all(i.severity == "warning" for i in issues)
    assert any(i.code == "identical_catalog_summary_across_documents" for i in issues)
    assert not any(i.severity == "error" for i in issues)


def test_summary_that_names_other_documents_but_not_its_own_is_flagged():
    items = [_pair("DOW-UAP-PR125", "DOW-UAP-PR123 is an unresolved report over the Pacific.", "text a")]
    assert any(i.code == "summary_names_other_document" for i in check_items(items))
    assert not check_items([_pair("DOW-UAP-PR123", "DOW-UAP-PR123 is an unresolved report.", "text b")])


def test_near_duplicate_summaries_for_different_text_are_flagged():
    base = "The memo describes a request for a restricted access program and asks for review by the office of the director"
    items = [_pair("DOW-UAP-D183", base + ".", "alpha"), _pair("DOW-UAP-D185", base + " today.", "beta")]
    assert any(i.code == "near_duplicate_summary" for i in check_items(items))


def test_coverage_counts_cover_every_class():
    items = [_pair("A-UAP-D1", "s1", "t1", SourceCoverage.FULL_TEXT), _pair("A-UAP-D2", "s2", "t2", SourceCoverage.UNAVAILABLE)]
    assert coverage_counts(items) == {"full_text": 1, "partial_text": 0, "catalog_only": 0, "unavailable": 1}


def test_synthesis_is_validated_against_the_runs_records(settings, monkeypatch):
    from uap_signal import analyzer

    items = [_pair("DOW-UAP-D183", "Letter from Senator Reid.", "t1"), _pair("DOW-UAP-D185", "DIA review of that request.", "t2")]

    def fake(_settings, _provider, _model, system, user):
        assert "Coverage counts" in user and "DOW-UAP-D183" in user  # computed facts and ids are supplied
        return {
            "executive_summary": "On Nov 20 the Department of the Workforce (DoW) released files. See DOW-UAP-D999.",
            "key_findings": ["DOW-UAP-D183 and DOW-UAP-D185 differ in position.", "DOW-UAP-D404 proves something."],
            "character": "AAWSAP correspondence",
            "next_steps": ["Read D185."],
        }

    monkeypatch.setattr(analyzer, "_call_model", fake)
    synthesis = synthesize_report(release_id="08", release_date="2026-11-20", items=items, settings=settings)
    assert "Department of War (DoW)" in synthesis.executive_summary and "Workforce" not in synthesis.executive_summary
    assert synthesis.key_findings == ["DOW-UAP-D183 and DOW-UAP-D185 differ in position."]  # unknown id finding dropped
    joined = " ".join(synthesis.warnings)
    assert "agency expansion corrected" in joined and "DOW-UAP-D404" in joined and "DOW-UAP-D999" in joined


def test_synthesis_input_states_coverage_and_marks_unread_items():
    items = [_pair("DOW-UAP-D183", "Letter.", "t", SourceCoverage.FULL_TEXT), _pair("DOW-UAP-D185", "Catalog description only: ...", "t2", SourceCoverage.CATALOG_ONLY)]
    text = synthesis_input("08", "2026-11-20", items)
    assert "coverage full_text" in text and "coverage catalog_only" in text
    assert '"catalog_only": 1' in text
    assert "catalog date" in text and "claims:" in text
    assert "say the overview covers a subset" not in text
