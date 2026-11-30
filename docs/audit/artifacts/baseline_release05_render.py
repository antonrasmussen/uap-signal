"""Render the ORIGINAL report template from baseline_release05_replay.json (before any code change)."""
import json
import sys
from datetime import date

from uap_signal.models import AnalysisResult, Classification, ContentType, Release, SourceTrust
from uap_signal.report import ReportItem, Synthesis, render_release_report
from uap_signal.state import ReleaseState

d = json.load(open(sys.argv[1]))
items = []
for x in d["items"]:
    rel = Release(url="https://example.invalid/" + x["title"].split(",")[0], title=x["title"], source_name="warufo",
                  source_trust=SourceTrust.OFFICIAL, content_type=ContentType.PDF, raw_text=x["raw_text"],
                  metadata={"agency": "DoW", "data_release": "05"})
    items.append(ReportItem(rel, AnalysisResult(release_url=rel.url, classification=Classification.GENUINELY_NEW,
                 summary=x["summary"], novelty_score=6)))
md = render_release_report(release_id="05", report_date=date(2026, 8, 7), release_date=date(2026, 8, 7), primary=items,
        news=[], synthesis=Synthesis(executive_summary="(synthesis omitted in baseline replay)", character="n/a"),
        state=ReleaseState())
open(sys.argv[2], "w").write(md)
