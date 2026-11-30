"""AFTER: run the REVISED pipeline on the same replay inputs as replay_before.py, fully offline.

Usage (repo root):  .venv/bin/python docs/audit/artifacts/replay_after.py

* Catalog entries and page text are the REAL archive excerpts in tests/fixtures/replay/archive_excerpts.json.
  D172 is padded to its real 538 pages with synthetic filler; only the real pages (1-4, 470-491, 537-538) carry content.
* Items with page text in the fixtures are served through the archive mirror path (origin PDFs return a 403 block page,
  as war.gov does). Items without page text in the fixtures stay catalog-only, and the report says so.
* The model is the OFFLINE STAND-IN ``tests.conftest.FakeModel``. It is NOT a model: it quotes the first sentence of the
  first supplied page and emits a claim for any supplied page containing "psychic". Summary prose quality is therefore
  not evaluated here; what is evaluated is which source text reaches the model, how results are attributed, and how
  the report labels coverage. No network, no API calls, no mail, no production state.
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from tests.conftest import FakeModel, FakeNetwork, pages_from_fixture  # noqa: E402
from uap_signal import analyzer, pipeline  # noqa: E402
from uap_signal.config import Settings  # noqa: E402
from uap_signal.documents import Acquirer  # noqa: E402
from uap_signal.models import ContentType, Release, SourceTrust, extract_document_id  # noqa: E402
from uap_signal.quality import check_items  # noqa: E402
from uap_signal.report import Synthesis, render_release_report  # noqa: E402
from uap_signal.state import ReleaseState  # noqa: E402

OUT = Path(__file__).resolve().parent
FIXTURE = json.loads((ROOT / "tests/fixtures/replay/archive_excerpts.json").read_text())
FILLER = "Synthetic filler page {n}. Routine administrative schedule and budget table for the reporting period. " * 14

sys.path.insert(0, str(OUT))
from replay_before import RELEASES, truncate_catalog  # noqa: E402


def mirror_pages() -> dict[str, dict[int, str]]:
    mirror = {}
    for code, entry in FIXTURE["pages"].items():
        real = pages_from_fixture(FIXTURE, code)
        total = entry["total_pages"]
        mirror[code] = {n: real.get(n, FILLER.format(n=n)) for n in range(1, total + 1)} if total > 60 else real
    return mirror


def main() -> None:
    tmp = tempfile.mkdtemp(prefix="uap_after_")
    settings = Settings(database_path=f"{tmp}/after.db", provider="openai", anthropic_api_key=None, openai_api_key="x",
                        model="stand-in", max_items=50, request_timeout_seconds=1, email_provider="smtp",
                        email_from="a@b", email_to="a@b", alert_email_to="", smtp_host="", smtp_port=25, smtp_user="",
                        smtp_password="", resend_api_key="", reports_dir=f"{tmp}/r", state_dir=f"{tmp}/s")
    model = FakeModel()
    analyzer._call_model = model
    acquirer = Acquirer(fetch=FakeNetwork(FIXTURE, mirror=mirror_pages()))

    out, sections, issues_by_release = [], {}, {}
    for rid, codes in RELEASES.items():
        releases = []
        for code in codes:
            cat = FIXTURE["catalog"][code]
            releases.append(Release(url=cat["war_gov_url"], title=cat["title"], source_name="warufo",
                                    source_trust=SourceTrust.OFFICIAL, content_type=ContentType.PDF,
                                    raw_text=truncate_catalog(cat["description"]),
                                    metadata={"document_id": extract_document_id(cat["title"]), "agency": "DoW",
                                              "incident_date": cat["incident_date"], "location": cat["incident_place"],
                                              "data_release": rid}))
        items = pipeline._analyze_items(releases, settings, acquirer=acquirer, release_id=rid)
        issues = check_items([(i.release, i.analysis) for i in items])
        issues_by_release[rid] = [i.__dict__ for i in issues]
        for it in items:
            a = it.analysis
            out.append({"release": rid, "document": it.release.document_id, "title": it.release.title,
                        "coverage": a.coverage.value, "summary": a.summary, "fingerprint": a.input_fingerprint[:12],
                        "examined_pages": a.examined_pages, "omitted_ranges": a.omitted_ranges,
                        "claims": a.claims, "passage_pages": [p["pdf_page"] for p in a.passages], "flags": a.flags,
                        "limitations": a.limitations})
        sections[rid] = render_release_report(release_id=rid, report_date=date(2026, 11, 21), release_date=date(2026, 11, 20),
                                              primary=items, news=[], synthesis=Synthesis(executive_summary="(omitted in replay)", character="n/a"),
                                              state=ReleaseState(), quality_issues=issues)
    (OUT / "replay_after.json").write_text(json.dumps({"stand_in": "offline deterministic, not a model", "items": out,
                                                       "quality_issues": issues_by_release}, indent=2))
    (OUT / "replay_after_release08.md").write_text(sections["08"])
    groups: dict[str, list[str]] = {}
    for x in out:
        groups.setdefault(x["summary"], []).append(x["document"])
    print(f"items={len(out)} distinct_summaries={len(groups)} model_calls={len(model.calls)}")
    for rid, issues in issues_by_release.items():
        print(rid, [(i["severity"], i["code"]) for i in issues])


if __name__ == "__main__":
    main()
