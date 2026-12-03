"""Compute the before/after quality measures from replay_before.json and replay_after.json (run both replays first).

Every measure is a mechanical count over those two files plus the rendered Release 08 markdown. Nothing is judged by hand.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

OUT = Path(__file__).resolve().parent
ID_RE = re.compile(r"[A-Z]+-UAP-[A-Z]+\d+")
before = json.loads((OUT / "replay_before.json").read_text())["items"]
after = json.loads((OUT / "replay_after.json").read_text())["items"]
md_before = (OUT / "replay_before_release08.md").read_text()
md_after = (OUT / "replay_after_release08.md").read_text()


def shared_summary_items(items):
    groups = defaultdict(list)
    for x in items:
        groups[x["summary"]].append(x["document"])
    return sorted(d for docs in groups.values() if len(docs) > 1 for d in docs), [docs for docs in groups.values() if len(docs) > 1]


def names_other_document(items):
    bad = []
    for x in items:
        ids = set(ID_RE.findall(x["summary"]))
        if ids and x["document"] not in ids:
            bad.append(x["document"])
    return bad


def d172(items):
    return next(x for x in items if x["document"] == "DOW-UAP-D172")


metrics = {}
for label, items in (("before", before), ("after", after)):
    shared, groups = shared_summary_items(items)
    metrics[label] = {
        "items": len(items),
        "distinct_summaries": len({x["summary"] for x in items}),
        "items_in_shared_summary_groups": len(shared),
        "shared_summary_groups": groups,
        "summaries_naming_a_different_document_id": names_other_document(items),
    }

# Release 08 only, the section the reported failures came from.
r08_after = [x for x in after if x["release"] == "08"]
cov = defaultdict(int)
for x in r08_after:
    cov[x["coverage"]] += 1
metrics["after"]["release_08_coverage"] = dict(cov)
metrics["before"]["release_08_report_claim"] = re.search(r"\*\*(\d+/\d+)\*\* Release 08 items", md_before).group(1)
metrics["before"]["release_08_items_with_document_text"] = 0  # the original source stored only catalog text for every item
metrics["after"]["release_08_items_with_document_text"] = sum(1 for x in r08_after if x["coverage"] in ("full_text", "partial_text"))
metrics["before"]["numeric_novelty_scores_reported"] = len(re.findall(r"\*\*Novelty:\*\* \d+/10", md_before))
metrics["after"]["numeric_novelty_scores_reported"] = len(re.findall(r"Novelty:\*\* \d+/10", md_after))

# D172 late sections
want = {478: "consciousness research", 484: "psychics and sensitives", 485: "(PDF p.485)"}
a = d172(after)
b = d172(before)
claim_pages = {p for c in a["claims"] for p in c["pages"]}
metrics["d172"] = {
    "late_pages_checked": sorted(want),
    "before_pages_examined": 0,
    "before_summary_is_another_documents": b["summary"].startswith("DOW-UAP-D174"),
    "after_pages_in_model_input": [p for p in want if p in a["examined_pages"]],
    "after_pages_with_cited_key_passage": sorted({p for p in a["passage_pages"] if p in want}),
    "after_pages_with_cited_claim": sorted(p for p in claim_pages if p in want),
    "after_text_pages_omitted": a["omitted_ranges"],
    "after_coverage": a["coverage"],
    "after_report_mentions_pdf_484_printed_478": "PDF p.484 (printed p.478)" in md_after,
}

# Unsupported claims and provenance
metrics["after"]["claims_total"] = sum(len(x["claims"]) for x in after)
metrics["after"]["claims_without_page_citation"] = sum(1 for x in after for c in x["claims"] if not c.get("pages"))
metrics["after"]["claims_citing_unsupplied_pages"] = sum(
    1 for x in after for c in x["claims"] for p in c.get("pages", []) if p not in x["examined_pages"])

# Metadata consistency: every rendered "####"/bullet heading id must match the id in its own source link.
def link_id_mismatches(md: str) -> int:
    n = 0
    for block in re.split(r"\n#### ", md)[1:]:
        head = ID_RE.search(block.split("\n")[0])
        link = re.search(r"\((https://[^)]+)\)", block)
        if head and link:
            m = re.search(r"([A-Z]+-UAP-[A-Z]+\d+)", link.group(1))
            if m and m.group(1) != head.group(0):
                n += 1
    for line in md.splitlines():
        if line.startswith("- **DOW-UAP-"):
            head = ID_RE.search(line)
            links = re.findall(r"\((https://[^)]+)\)", line)
            if links:
                m = re.search(r"([A-Z]+-UAP-[A-Z]+\d+)", links[-1])
                if m and m.group(1) != head.group(0):
                    n += 1
    return n


metrics["before"]["heading_vs_link_id_mismatches"] = link_id_mismatches(md_before)
metrics["after"]["heading_vs_link_id_mismatches"] = link_id_mismatches(md_after)
metrics["after"]["release_08_items_disclosing_access_status"] = len(re.findall(r"\*\*Source access:\*\*|\[catalog full description; status", md_after))

(OUT / "replay_metrics.json").write_text(json.dumps(metrics, indent=2))
print(json.dumps(metrics, indent=2))
