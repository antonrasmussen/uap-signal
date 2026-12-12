import json

from uap_signal.models import AnalysisResult, Classification, ContentType, Release, SourceTrust
from uap_signal.store import Store


def test_store_saves_releases_and_analysis(tmp_path):
    db_path = tmp_path / "uap.db"
    release = Release(
        url="https://example.gov/doc.pdf",
        title="Document",
        source_name="war_gov",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        raw_text="Declassified UAP files.",
    )

    with Store(str(db_path)) as store:
        store.save_releases([release])
        store.save_analysis(
            AnalysisResult(
                release_url=release.url,
                classification=Classification.GENUINELY_NEW,
                summary="A new official document was released.",
                novelty_score=8,
                source_credibility=SourceTrust.OFFICIAL,
                model_used="test-model",
                content_hash=release.content_hash,
            )
        )

        assert store.get_analysis(release.url, "no-such-fingerprint") is None
        row = store.get_analysis_by_url(release.url)
        assert row is not None
        assert row["summary"] == "A new official document was released."

        recent = store.get_recent_releases(days=1)
        assert len(recent) == 1
        assert recent[0]["classification"] == Classification.GENUINELY_NEW.value

        stats = store.get_source_stats()
        assert stats[0]["source_name"] == "war_gov"
        assert stats[0]["item_count"] == 1


def test_store_preserves_first_seen_on_release_update(tmp_path):
    db_path = tmp_path / "uap.db"
    first = Release(
        url="https://example.gov/doc.pdf",
        title="Original",
        source_name="war_gov",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        first_seen_date="2026-01-01",
    )
    second = Release(
        url=first.url,
        title="Updated",
        source_name="war_gov",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        first_seen_date="2026-02-01",
    )

    with Store(str(db_path)) as store:
        store.save_releases([first])
        store.save_releases([second])
        rows = store.get_recent_releases(days=1000)

    assert rows[0]["title"] == "Updated"
    assert rows[0]["first_seen_date"] == "2026-01-01"


def test_weaker_refetch_replaces_latest_attempts_instead_of_stacking(tmp_path):
    import json

    db_path = tmp_path / "uap.db"
    url = "https://example.gov/doc.pdf"
    strong = Release(
        url=url, title="Document", source_name="war_gov", source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF, raw_text="[[PDF p.1]]\nbody",
        metadata={"source_access": {"coverage": "full_text", "attempts": [{"kind": "origin_pdf", "outcome": "pdf_ok"}]}},
    )
    def weaker(outcome: str) -> Release:
        return Release(
            url=url, title="Document", source_name="war_gov", source_trust=SourceTrust.OFFICIAL,
            content_type=ContentType.PDF, raw_text="catalog",
            metadata={"source_access": {"coverage": "catalog_only", "attempts": [{"kind": "origin_pdf", "outcome": outcome}]}},
        )

    with Store(str(db_path)) as store:
        store.save_releases([strong])
        store.save_releases([weaker("http_403")])
        store.save_releases([weaker("http_403_again")])
        row = store._conn.execute("SELECT metadata_json FROM releases WHERE url = ?", (url,)).fetchone()
    access = json.loads(row["metadata_json"])["source_access"]
    assert access["attempts"] == [{"kind": "origin_pdf", "outcome": "pdf_ok"}]
    assert access["latest_fetch_attempts"] == [{"kind": "origin_pdf", "outcome": "http_403_again"}]
    empty = Release(
        url=url, title="Document", source_name="war_gov", source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF, raw_text="catalog",
        metadata={"source_access": {"coverage": "catalog_only", "attempts": []}},
    )
    with Store(str(db_path)) as store:
        store.save_releases([empty])
        row = store._conn.execute("SELECT metadata_json FROM releases WHERE url = ?", (url,)).fetchone()
    access = json.loads(row["metadata_json"])["source_access"]
    assert access["latest_fetch_attempts"] == []


def test_full_catalog_description_is_kept_when_ocr_fails(tmp_path):
    db_path = tmp_path / "uap.db"
    url = "https://example.gov/doc.pdf"
    strong = Release(
        url=url, title="DOW-UAP-D183 letter", source_name="war_gov", source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF, raw_text="[[PDF p.1]]\nbody",
        metadata={"document_id": "DOW-UAP-D183", "catalog_description": "short old",
                  "source_access": {"coverage": "full_text", "attempts": []}},
    )
    corrected = Release(
        url=url, title="DOW-UAP-D183 letter", source_name="war_gov", source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF, raw_text="catalog",
        metadata={"document_id": "DOW-UAP-D183", "catalog_description": "A corrected full catalog description of the letter.",
                  "source_access": {"coverage": "catalog_only", "attempts": [{"kind": "origin_pdf", "outcome": "http_403"}]}},
    )
    other = Release(
        url=url, title="CIA-UAP-002 panel", source_name="war_gov", source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF, raw_text="other catalog",
        metadata={"document_id": "CIA-UAP-002", "source_access": {"coverage": "catalog_only", "attempts": []}},
    )
    with Store(str(db_path)) as store:
        store.save_releases([strong])
        store.save_releases([corrected])
        row = store._conn.execute("SELECT raw_text, metadata_json FROM releases WHERE url = ?", (url,)).fetchone()
        meta = json.loads(row["metadata_json"])
        assert "[[PDF p.1]]" in row["raw_text"]
        assert meta["catalog_description"].startswith("A corrected full")
        long_ellipsis = Release(
            url=url, title="DOW-UAP-D183 letter", source_name="war_gov", source_trust=SourceTrust.OFFICIAL,
            content_type=ContentType.PDF, raw_text="catalog",
            metadata={"document_id": "DOW-UAP-D183",
                      "catalog_description": ("A full corrected description that happens to end in an ellipsis. " * 4) + "…",
                      "source_access": {"coverage": "catalog_only", "attempts": []}},
        )
        store.save_releases([long_ellipsis])
        row = store._conn.execute("SELECT metadata_json FROM releases WHERE url = ?", (url,)).fetchone()
        assert json.loads(row["metadata_json"])["catalog_description"].endswith("…")
        assert "full corrected description" in json.loads(row["metadata_json"])["catalog_description"]
        ascii_cut = Release(
            url=url, title="DOW-UAP-D183 letter", source_name="war_gov", source_trust=SourceTrust.OFFICIAL,
            content_type=ContentType.PDF, raw_text="catalog",
            metadata={"document_id": "DOW-UAP-D183", "catalog_description": ("x" * 140) + "...",
                      "source_access": {"coverage": "catalog_only", "attempts": []}},
        )
        store.save_releases([ascii_cut])
        row = store._conn.execute("SELECT metadata_json FROM releases WHERE url = ?", (url,)).fetchone()
        assert not json.loads(row["metadata_json"])["catalog_description"].endswith("...")
        store.save_releases([other])
        row = store._conn.execute("SELECT raw_text, metadata_json FROM releases WHERE url = ?", (url,)).fetchone()
    assert "other catalog" in row["raw_text"]
    assert json.loads(row["metadata_json"])["document_id"] == "CIA-UAP-002"
