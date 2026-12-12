"""BEFORE: run the ORIGINAL pipeline code (exported from git HEAD, read-only) on the replay inputs.

Usage (from the repo root, with the project venv):
    git archive HEAD | tar -x -C /tmp/uapaudit/old
    PYTHONPATH=/tmp/uapaudit/old/src .venv/bin/python docs/audit/artifacts/replay_before.py

Inputs are the REAL catalog entries in tests/fixtures/replay/archive_excerpts.json, reduced to what the original
warufo source stored as ``raw_text`` (the archive table's 140-character catalog text, ellipsis included).

The language model is replaced by a deterministic OFFLINE STAND-IN (``_openai_summarize`` patched). It is NOT a
model. It writes "<title>: <first sentence of the content it was given>", so each summary is a faithful function of
exactly the prompt the original code built. Every wrong summary below therefore comes from the original code's
cache and input handling, not from the stand-in. No network and no API calls are made.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

from uap_signal import analyzer, pipeline
from uap_signal.config import Settings
from uap_signal.models import ContentType, Release, SourceTrust
from uap_signal.report import Synthesis, render_release_report
from uap_signal.state import ReleaseState

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
FIXTURE = json.loads((ROOT / "tests/fixtures/replay/archive_excerpts.json").read_text())

RELEASES = {  # release id -> document codes, in archive order
    "06": ["DOW-UAP-D117", "DOW-UAP-D129", "DOW-UAP-D130", "DOW-UAP-D138", "DOW-UAP-D150", "DOW-UAP-D153"],
    "07": ["DOW-UAP-D155", "DOW-UAP-D174"],
    "08": ["DOW-UAP-D172", "DOW-UAP-D182", "DOW-UAP-D183", "DOW-UAP-D184", "DOW-UAP-D185", "DOW-UAP-D186",
           "DOW-UAP-D187", "DOW-UAP-D188", "DOW-UAP-D189", "DOW-UAP-D190", "DOW-UAP-D191",
           "DOW-UAP-PR166", "DOW-UAP-PR168", "DOW-UAP-PR169"],
}


def truncate_catalog(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= 140 else text[:140].rstrip() + "…"


def stand_in(_settings, _model, prompt: str) -> dict:
    title = re.search(r"Title: (.*)", prompt).group(1).strip()
    content = prompt.split("Content:", 1)[-1].strip().split("\n")[0]
    sentence = re.split(r"(?<=[.!?])\s", content)[0]
    return {"summary": f"{title}: {sentence}", "why_it_matters": "stand-in", "novelty_score": 6, "reasoning": "stand-in"}


def main() -> None:
    analyzer._openai_summarize = stand_in
    tmp = tempfile.mkdtemp(prefix="uap_before_")
    settings = Settings(database_path=f"{tmp}/before.db", provider="openai", anthropic_api_key=None, openai_api_key="x",
                        model="stand-in", max_items=50, request_timeout_seconds=1, email_provider="smtp",
                        email_from="a@b", email_to="a@b", alert_email_to="", smtp_host="", smtp_port=25, smtp_user="",
                        smtp_password="", resend_api_key="", reports_dir=f"{tmp}/r", state_dir=f"{tmp}/s")
    out, sections = [], {}
    for rid, codes in RELEASES.items():
        releases = []
        for code in codes:
            cat = FIXTURE["catalog"][code]
            releases.append(Release(url=cat["war_gov_url"], title=cat["title"], source_name="warufo",
                                    source_trust=SourceTrust.OFFICIAL, content_type=ContentType.PDF,
                                    raw_text=truncate_catalog(cat["description"]),
                                    metadata={"agency": "DoW", "data_release": rid}))
        items = pipeline._analyze_items(releases, settings)
        for it in items:
            out.append({"release": rid, "document": re.match(r"[A-Z]+-UAP-[A-Z]+\d+", it.release.title).group(0), "title": it.release.title,
                        "content_hash": it.release.content_hash[:12], "summary": it.analysis.summary,
                        "novelty_score": it.analysis.novelty_score})
        sections[rid] = render_release_report(release_id=rid, report_date=date(2026, 11, 21), release_date=date(2026, 11, 20),
                                              primary=items, news=[], synthesis=Synthesis(executive_summary="(omitted in replay)", character="n/a"),
                                              state=ReleaseState())
    (OUT / "replay_before.json").write_text(json.dumps({"stand_in": "offline deterministic, not a model", "items": out}, indent=2))
    (OUT / "replay_before_release08.md").write_text(sections["08"])
    groups: dict[str, list[str]] = {}
    for x in out:
        groups.setdefault(x["summary"], []).append(x["document"])
    shared = [v for v in groups.values() if len(v) > 1]
    print(f"items={len(out)} distinct_summaries={len(groups)} groups_sharing_one_summary={len(shared)}")
    for v in shared:
        print("  ", v)


if __name__ == "__main__":
    sys.exit(main())
