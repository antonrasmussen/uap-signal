"""SQLite persistence for releases and analyses.

Analyses are keyed by release URL and valid only for the exact input they were produced from
(``input_fingerprint``: document identity, text hash, coverage, prompt version, provider and model). A row written
without a fingerprint (by an earlier version) is never reused.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable

from uap_signal.models import AnalysisResult, Classification, Release, SourceCoverage, SourceTrust, extract_document_id

_TEXT_COVERAGE = {SourceCoverage.FULL_TEXT.value, SourceCoverage.PARTIAL_TEXT.value}


def _description_is_thin(text: str) -> bool:
    """Empty, or the short archive-table truncation (140 characters plus an ellipsis)."""
    from uap_signal.documents import CATALOG_TRUNCATION_CHARS

    stripped = text.strip()
    if not stripped:
        return True
    # The constant counts 140 characters plus one Unicode ellipsis. Three ASCII dots are two characters longer.
    if stripped.endswith("…"):
        return len(stripped) <= CATALOG_TRUNCATION_CHARS + 1
    if stripped.endswith("..."):
        return len(stripped) <= CATALOG_TRUNCATION_CHARS + 3
    return False


def _reuse_stored_text(metadata: dict, old_meta: dict) -> dict:
    """Keep stored document text provenance, and keep this fetch's failed attempts visible."""
    merged = dict(metadata)
    old_access = old_meta.get("source_access")
    if isinstance(old_access, dict):
        access = dict(old_access)
        # Always replace, including an empty list, so a later refetch cannot leave a stale failure labeled latest.
        new_attempts = list((metadata.get("source_access") or {}).get("attempts") or [])
        access["latest_fetch_attempts"] = new_attempts
        notes = list(access.get("notes") or [])
        note = "document text reused from a prior acquisition; this fetch did not obtain text"
        if note not in notes:
            notes.append(note)
        access["notes"] = notes
        merged["source_access"] = access
    current = str(merged.get("catalog_description") or "")
    old = str(old_meta.get("catalog_description") or "")
    # A new full description must stay, so a corrected catalog can invalidate the cached analysis.
    if old and _description_is_thin(current):
        merged["catalog_description"] = old_meta["catalog_description"]
    return merged


def _same_document(old_meta: dict, old_title: str | None, release: Release) -> bool:
    """Same URL is not enough: do not attach another document's text to this catalog entry."""
    old_id = old_meta.get("document_id") or extract_document_id(old_title)
    new_id = release.document_id
    if old_id and new_id and str(old_id).upper() != str(new_id).upper():
        return False
    return True

_ANALYSIS_EXTRA_COLUMNS = {
    "document_id": "TEXT",
    "coverage": "TEXT",
    "input_fingerprint": "TEXT",
    "prompt_version": "TEXT",
    "details_json": "TEXT",
}


class Store:
    def __init__(self, db_path: str, *, readonly: bool = False) -> None:
        self.db_path = db_path
        self._readonly = readonly
        if readonly:
            path = Path(db_path)
            if not path.exists():
                # Missing DB is a universal cache miss; an in-memory stub avoids creating files on dry-run probes.
                self._conn = sqlite3.connect(":memory:")
                self._conn.row_factory = sqlite3.Row
                return
            self._conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
            self._conn.row_factory = sqlite3.Row
            return
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._init_schema()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS releases (
                url TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_trust TEXT NOT NULL,
                content_type TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                first_seen_date TEXT NOT NULL,
                published_date TEXT,
                raw_text TEXT,
                content_hash TEXT,
                metadata_json TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_releases_first_seen ON releases(first_seen_date);
            CREATE INDEX IF NOT EXISTS idx_releases_content_hash ON releases(content_hash);

            CREATE TABLE IF NOT EXISTS analyses (
                release_url TEXT PRIMARY KEY,
                classification TEXT NOT NULL,
                summary TEXT NOT NULL,
                why_it_matters TEXT,
                novelty_score INTEGER NOT NULL,
                source_credibility TEXT NOT NULL,
                analyzed_at TEXT NOT NULL,
                model_used TEXT,
                content_hash TEXT,
                reasoning TEXT,
                FOREIGN KEY(release_url) REFERENCES releases(url)
            );

            CREATE TABLE IF NOT EXISTS release_membership (
                release_id TEXT NOT NULL,
                document_id TEXT NOT NULL,
                url TEXT NOT NULL,
                text_sha256 TEXT,
                recorded_at TEXT NOT NULL,
                PRIMARY KEY (release_id, document_id)
            );
            """
        )
        existing = {row["name"] for row in self._conn.execute("PRAGMA table_info(analyses)").fetchall()}
        for column, ddl in _ANALYSIS_EXTRA_COLUMNS.items():
            if column not in existing:
                self._conn.execute(f"ALTER TABLE analyses ADD COLUMN {column} {ddl}")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_analyses_document ON analyses(document_id)")
        self._conn.commit()

    # -- releases ---------------------------------------------------------------------------------------------

    def save_releases(self, releases: Iterable[Release]) -> None:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            rows = []
            for r in releases:
                raw_text, content_hash, metadata = r.raw_text, r.content_hash, dict(r.metadata or {})
                existing = self._conn.execute(
                    "SELECT title, raw_text, content_hash, metadata_json FROM releases WHERE url = ?",
                    (r.url,),
                ).fetchone()
                if existing:
                    old_meta = json.loads(existing["metadata_json"] or "{}")
                    old_cov = (old_meta.get("source_access") or {}).get("coverage")
                    new_cov = (metadata.get("source_access") or {}).get("coverage")
                    # A catalog-only or failed re-fetch must not wipe stored document text / access trail.
                    if (
                        old_cov in _TEXT_COVERAGE
                        and new_cov not in _TEXT_COVERAGE
                        and _same_document(old_meta, existing["title"], r)
                    ):
                        raw_text = existing["raw_text"]
                        content_hash = existing["content_hash"]
                        metadata = _reuse_stored_text(metadata, old_meta)
                        # Keep the in-memory Release aligned with what we persist (reports/quality use both).
                        r.raw_text = raw_text
                        r.content_hash = content_hash
                        r.metadata = metadata
                rows.append(
                    (
                        r.url,
                        r.title,
                        r.source_name,
                        r.source_trust.value,
                        r.content_type.value,
                        r.fetched_at.isoformat(),
                        r.first_seen_date,
                        r.published_date,
                        raw_text,
                        content_hash,
                        json.dumps(metadata),
                    )
                )
            self._conn.executemany(
                """
                INSERT INTO releases
                (url, title, source_name, source_trust, content_type, fetched_at, first_seen_date, published_date, raw_text, content_hash, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    title=excluded.title,
                    source_name=excluded.source_name,
                    source_trust=excluded.source_trust,
                    content_type=excluded.content_type,
                    fetched_at=excluded.fetched_at,
                    published_date=COALESCE(excluded.published_date, releases.published_date),
                    raw_text=excluded.raw_text,
                    content_hash=excluded.content_hash,
                    metadata_json=excluded.metadata_json
                """,
                rows,
            )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    # -- release membership -----------------------------------------------------------------------------------

    def record_membership(self, release_id: str, releases: Iterable[Release]) -> None:
        """Remember which PURSUE release each document id was listed in (membership is not new evidence)."""
        now = datetime.now(UTC).isoformat()
        rows = [
            (release_id, r.document_id, r.url, r.content_hash, now) for r in releases if r.document_id
        ]
        self._conn.executemany(
            """
            INSERT INTO release_membership (release_id, document_id, url, text_sha256, recorded_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(release_id, document_id) DO UPDATE SET url=excluded.url, text_sha256=excluded.text_sha256
            """,
            rows,
        )
        self._conn.commit()

    def other_releases_for_document(self, document_id: str | None, release_id: str) -> list[str]:
        if not document_id:
            return []
        rows = self._conn.execute(
            "SELECT release_id FROM release_membership WHERE document_id = ? AND release_id != ? ORDER BY release_id",
            (document_id, release_id),
        ).fetchall()
        return [row["release_id"] for row in rows]

    # -- analyses ---------------------------------------------------------------------------------------------

    def save_analysis(self, result: AnalysisResult) -> bool:
        """Store the analysis for its URL. Returns ``False`` (and keeps the stored row) when a model-free result
        (catalog only / unavailable) would replace an analysis of the document text, so a fetch blip or a
        catalog-only ``check`` cannot discard it. Model-free results are cheap to rebuild, so not storing them costs
        nothing; text-based results always replace, because each one is a paid model call that should be reusable.

        The coverage guard lives in the ``ON CONFLICT`` clause so a concurrent catalog-only write cannot race past a
        separate SELECT and overwrite a stored full/partial-text row.
        """
        if result.failed:
            return False
        details = {
            "examined_pages": result.examined_pages,
            "omitted_ranges": result.omitted_ranges,
            "claims": result.claims,
            "passages": result.passages,
            "limitations": result.limitations,
            "flags": result.flags,
            "provider": result.provider,
            "generation_settings": result.generation_settings,
        }
        cursor = self._conn.execute(
            """
            INSERT INTO analyses
            (release_url, classification, summary, why_it_matters, novelty_score, source_credibility, analyzed_at,
             model_used, content_hash, reasoning, document_id, coverage, input_fingerprint, prompt_version, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(release_url) DO UPDATE SET
                classification=excluded.classification,
                summary=excluded.summary,
                why_it_matters=excluded.why_it_matters,
                novelty_score=excluded.novelty_score,
                source_credibility=excluded.source_credibility,
                analyzed_at=excluded.analyzed_at,
                model_used=excluded.model_used,
                content_hash=excluded.content_hash,
                reasoning=excluded.reasoning,
                document_id=excluded.document_id,
                coverage=excluded.coverage,
                input_fingerprint=excluded.input_fingerprint,
                prompt_version=excluded.prompt_version,
                details_json=excluded.details_json
            WHERE NOT (
                analyses.coverage IN ('full_text', 'partial_text')
                AND excluded.coverage NOT IN ('full_text', 'partial_text')
            )
            """,
            (
                result.release_url,
                result.classification.value,
                result.summary,
                result.why_it_matters,
                result.novelty_score,
                result.source_credibility.value,
                result.analyzed_at.isoformat(),
                result.model_used,
                result.content_hash,
                result.reasoning,
                result.document_id,
                result.coverage.value,
                result.input_fingerprint,
                result.prompt_version,
                json.dumps(details),
            ),
        )
        self._conn.commit()
        # rowcount is 0 when the WHERE clause rejected a weaker overwrite of an existing text analysis.
        if cursor.rowcount == 0 and result.coverage.value not in _TEXT_COVERAGE:
            return False
        return True

    def get_analyzed_urls(self) -> set[str]:
        return {
            row["release_url"]
            for row in self._conn.execute("SELECT release_url FROM analyses").fetchall()
        }

    def get_analysis_by_url(self, url: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM analyses WHERE release_url = ?",
            (url,),
        ).fetchone()

    def get_analysis(self, release_url: str, input_fingerprint: str | None) -> AnalysisResult | None:
        """Analysis for this exact release URL and input; ``None`` unless the stored fingerprint matches."""
        if not input_fingerprint:
            return None
        try:
            row = self._conn.execute(
                "SELECT * FROM analyses WHERE release_url = ? AND input_fingerprint = ?",
                (release_url, input_fingerprint),
            ).fetchone()
        except sqlite3.OperationalError:
            # Read-only open of a pre-fingerprint schema, or an empty in-memory stub: treat as a miss.
            return None
        return analysis_from_row(row) if row else None

    def get_text_analysis(self, release_url: str) -> AnalysisResult | None:
        """Stored full/partial-text analysis for ``release_url``, if any (fingerprint ignored)."""
        try:
            row = self.get_analysis_by_url(release_url)
        except sqlite3.OperationalError:
            return None
        if row is None or (row["coverage"] if "coverage" in row.keys() else None) not in _TEXT_COVERAGE:
            return None
        return analysis_from_row(row)

    def restore_stronger_document(self, release: Release) -> bool:
        """If SQLite has stronger document text for this URL than ``release``, copy it onto the object."""
        try:
            row = self._conn.execute(
                "SELECT title, raw_text, content_hash, metadata_json FROM releases WHERE url = ?",
                (release.url,),
            ).fetchone()
        except sqlite3.OperationalError:
            return False
        if row is None:
            return False
        old_meta = json.loads(row["metadata_json"] or "{}")
        old_cov = (old_meta.get("source_access") or {}).get("coverage")
        new_cov = ((release.metadata or {}).get("source_access") or {}).get("coverage")
        if old_cov not in _TEXT_COVERAGE or new_cov in _TEXT_COVERAGE:
            return False
        if not _same_document(old_meta, row["title"], release):
            return False
        release.raw_text = row["raw_text"]
        release.content_hash = row["content_hash"]
        release.metadata = _reuse_stored_text(dict(release.metadata or {}), old_meta)
        return True

    def get_recent_releases(self, days: int = 7) -> list[sqlite3.Row]:
        return self._conn.execute(
            """
            SELECT r.*, a.classification, a.summary, a.novelty_score, a.coverage
            FROM releases r
            LEFT JOIN analyses a ON a.release_url = r.url
            WHERE date(r.first_seen_date) >= date('now', ?)
            ORDER BY r.first_seen_date DESC, r.fetched_at DESC
            """,
            (f"-{days} day",),
        ).fetchall()

    def get_source_stats(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            """
            SELECT source_name, COUNT(*) AS item_count, MAX(fetched_at) AS last_seen
            FROM releases
            GROUP BY source_name
            ORDER BY item_count DESC
            """
        ).fetchall()

    def get_text_corpus_by_source(self, source_name: str) -> list[str]:
        try:
            rows = self._conn.execute(
                "SELECT raw_text FROM releases WHERE source_name = ? AND raw_text IS NOT NULL",
                (source_name,),
            ).fetchall()
        except sqlite3.OperationalError:
            # Missing-DB in-memory stub (or a DB without `releases`): empty corpus = no rehash match.
            return []
        return [row["raw_text"] for row in rows if row["raw_text"]]


def analysis_from_row(row: sqlite3.Row) -> AnalysisResult:
    keys = set(row.keys())
    details = json.loads(row["details_json"]) if "details_json" in keys and row["details_json"] else {}
    coverage = row["coverage"] if "coverage" in keys and row["coverage"] else SourceCoverage.CATALOG_ONLY.value
    return AnalysisResult(
        release_url=row["release_url"],
        classification=Classification(row["classification"]),
        summary=row["summary"],
        why_it_matters=row["why_it_matters"],
        novelty_score=int(row["novelty_score"] or 0),
        source_credibility=SourceTrust(row["source_credibility"]),
        analyzed_at=datetime.fromisoformat(row["analyzed_at"]),
        model_used=row["model_used"],
        content_hash=row["content_hash"],
        reasoning=row["reasoning"],
        document_id=row["document_id"] if "document_id" in keys else None,
        coverage=SourceCoverage(coverage),
        input_fingerprint=row["input_fingerprint"] if "input_fingerprint" in keys else None,
        prompt_version=row["prompt_version"] if "prompt_version" in keys else None,
        provider=details.get("provider"),
        generation_settings=details.get("generation_settings") or {},
        examined_pages=details.get("examined_pages") or [],
        omitted_ranges=details.get("omitted_ranges") or "",
        claims=details.get("claims") or [],
        passages=details.get("passages") or [],
        limitations=details.get("limitations") or [],
        flags=details.get("flags") or [],
        from_cache=True,
    )
