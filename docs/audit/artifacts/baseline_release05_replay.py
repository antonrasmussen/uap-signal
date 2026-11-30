"""Replay the ORIGINAL pipeline against a copy of the local DB (no network, no provider, no email).

Usage: python docs/audit/artifacts/baseline_release05_replay.py /tmp/copy_of.db out.json
Every Release 05 warufo row is pushed through the unmodified cache path in
analyzer.summarize_release. Because the analyses table already holds a row for
the same content hash, no provider is needed; a provider call would raise.
"""
import json
import sys
from collections import defaultdict

from uap_signal.analyzer import summarize_release
from uap_signal.config import Settings
from uap_signal.models import Classification, ContentType, Release, SourceTrust
from uap_signal.store import Store

db, out = sys.argv[1], sys.argv[2]
settings = Settings(database_path=db, provider="openai", anthropic_api_key=None, openai_api_key=None,
    model="gpt-4.1-mini", max_items=25, request_timeout_seconds=30, email_provider="smtp", email_from="", email_to="",
    alert_email_to="", smtp_host="", smtp_port=587, smtp_user="", smtp_password="", resend_api_key="",
    reports_dir="reports", state_dir="state")
rows = []
with Store(db) as store:
    cur = store._conn.execute("select * from releases where source_name='warufo' order by url")
    for r in cur.fetchall():
        rel = Release(url=r["url"], title=r["title"], source_name="warufo", source_trust=SourceTrust.OFFICIAL,
                      content_type=ContentType(r["content_type"]), raw_text=r["raw_text"], metadata=json.loads(r["metadata_json"]))
        own = store.get_analysis_by_url(rel.url)
        res = summarize_release(rel, Classification.GENUINELY_NEW, settings, store)  # original code path
        rows.append({"title": rel.title, "raw_text": rel.raw_text, "own_row_in_db": own is not None,
                     "summary": res.summary, "novelty": res.novelty_score})
by_summary = defaultdict(list)
for x in rows:
    by_summary[x["summary"]].append(x["title"].split(",")[0])
shared = {k[:100]: v for k, v in by_summary.items() if len(v) > 1}
payload = {"items": rows, "n": len(rows), "items_without_own_analysis": sum(not x["own_row_in_db"] for x in rows),
           "distinct_summaries": len(by_summary), "summary_shared_by_multiple_ids": shared}
json.dump(payload, open(out, "w"), indent=1)
print(json.dumps({k: v for k, v in payload.items() if k != "items"}, indent=1))
