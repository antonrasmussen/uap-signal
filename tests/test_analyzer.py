import pytest

from uap_signal.analyzer import AnalysisConfigurationError, _parse_json_response, summarize_release
from uap_signal.config import Settings
from uap_signal.models import Classification, ContentType, Release, SourceTrust
from uap_signal.store import Store


def _settings(provider: str = "anthropic", model: str = "test-model") -> Settings:
    return Settings(
        database_path=":memory:",
        provider=provider,
        anthropic_api_key=None,
        openai_api_key=None,
        model=model,
        max_items=25,
        request_timeout_seconds=30,
        email_provider="smtp",
        email_from="from@example.com",
        email_to="to@example.com",
        alert_email_to="",
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        smtp_user="",
        smtp_password="",
        resend_api_key="",
        reports_dir="reports",
        state_dir="state",
    )


def _release() -> Release:
    return Release(
        url="https://example.gov/doc.pdf",
        title="Document",
        source_name="war_gov",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        raw_text="Declassified UAP files.",
    )


def test_parse_json_response_marks_non_json_as_failed_instead_of_inventing_a_summary():
    parsed = _parse_json_response("plain text response")
    assert parsed["_parse_failed"] is True
    assert "summary" not in parsed
    assert "novelty_score" not in parsed


def _text_release() -> Release:
    """A release that carries real page text, so a model call is required."""
    from uap_signal.documents import PageText, tag_pages

    return Release(
        url="https://example.gov/doc.pdf",
        title="DOW-UAP-D900, Document",
        source_name="war_gov",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        raw_text=tag_pages([PageText(1, "A memo about unidentified anomalous phenomena from the review office.")]),
    )


def test_summarize_release_requires_provider_api_key(tmp_path):
    release = _text_release()
    with Store(str(tmp_path / "uap.db")) as store:
        store.save_releases([release])
        with pytest.raises(AnalysisConfigurationError, match="ANTHROPIC_API_KEY"):
            summarize_release(release, Classification.GENUINELY_NEW, _settings(), store)


def test_catalog_only_item_needs_no_provider_and_is_not_called_document_analysis(tmp_path):
    release = _release()  # catalog text only
    with Store(str(tmp_path / "uap.db")) as store:
        store.save_releases([release])
        result = summarize_release(release, Classification.GENUINELY_NEW, _settings(), store)
    assert result.coverage.value == "catalog_only"
    assert result.summary.startswith("Catalog description only (document text not examined)")
    assert result.model_used is None


def test_summarize_release_uses_cache_before_provider_validation(tmp_path, monkeypatch):
    from uap_signal import analyzer

    release = _text_release()
    calls = []
    monkeypatch.setattr(analyzer, "_call_model", lambda *a, **k: calls.append(1) or {
        "summary": "Cached summary", "relevance_note": "r", "claims": [], "limitations": []})
    settings = _settings(provider="openai")
    settings.openai_api_key = "k"
    with Store(str(tmp_path / "uap.db")) as store:
        store.save_releases([release])
        first = summarize_release(release, Classification.GENUINELY_NEW, settings, store)
        settings.openai_api_key = None  # credentials missing now: a valid cache hit must not need them
        second = summarize_release(release, Classification.GENUINELY_NEW, settings, store)

    assert calls == [1]
    assert first.from_cache is False and second.from_cache is True
    assert second.summary == "Cached summary"
