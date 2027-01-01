#!/usr/bin/env python3
"""Build static dashboard JSON and HTML from PURSUE markdown reports."""

from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from dashboard.cases import publish_cases, reviewed_cases  # noqa: E402
from dashboard.check import check_site  # noqa: E402
from dashboard.parser import (  # noqa: E402
    build_aggregates,
    dedupe_for_home,
    make_anchor,
    parse_report,
    validate_newness,
)
from dashboard.render import (  # noqa: E402
    assign_document_pages,
    render_data,
    render_document,
    render_gallery,
    render_home,
    render_how_this_works,
    render_release,
    render_search,
    write_search_index,
)
from dashboard.research_model import archive_ids, load_research, validate_research  # noqa: E402
from dashboard.research_render import (  # noqa: E402
    attach_archive_hrefs,
    document_related_block,
    home_panel,
    plate_related_block,
    related_block,
    write_research_site,
)

REPORTS = ROOT / "reports"
STATE = ROOT / "state" / "releases.json"
CASES = ROOT / "cases"
DASH = Path(__file__).resolve().parent
DATA = DASH / "data"
ASSETS = DASH / "assets"
RECON = ROOT / "reconstructions"
PLATES_JSON = RECON / "plates.json"
PLATE_DIR = RECON / "plates"

FAMILY_ORDER = [
    ("discs_and_spheres", "Discs and spheres"),
    ("elongated", "Elongated"),
    ("triangles", "Triangles"),
    ("structured", "Structured oddities"),
    ("creatures", "Creatures"),
    ("affidavit", "Affidavit-only"),
]

INDEX_SHELL = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>UAP Signal — PURSUE Dashboard</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&family=Syne:wght@500;700&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="assets/theme.css" />
</head>
<body class="page-home" data-page="home">
  <header class="site-header">
    <div class="hero">
      <p class="eyebrow">PURSUE releases {release_range}</p>
      <h1>UAP Signal</h1>
      <p class="lede">Browse regenerated intelligence reports with coverage, catalog context, and page-cited claims linked to sources.</p>
      <a class="gallery-callout" href="reconstructions.html">
        <span class="gallery-callout-kicker">Also on this site</span>
        <strong class="gallery-callout-title">Look through the reconstruction gallery</strong>
        <span class="gallery-callout-copy">34 hypothetical plates drawn from the reports. Not recovered photographs.</span>
        <span class="gallery-callout-cta">Open the gallery</span>
      </a>
      <div id="stat-line" class="stat-line" aria-live="polite"></div>
    </div>
  </header>
  <main class="layout">
    <section class="chart-grid" id="home-charts" aria-label="Corpus charts"></section>
    <section class="release-cards" id="release-cards" aria-label="Releases"></section>
    <section class="list-section" id="corpus-section">
      <h2>Corpus list</h2>
      <p class="caption" id="corpus-caption">Every listing across all releases. Home charts count distinct labels once; this list shows every row.</p>
      <div class="filters" id="corpus-filters"></div>
      <div class="table-wrap">
        <table class="doc-table" id="corpus-table">
          <thead><tr><th>Label</th><th>Release</th><th>Publisher</th><th>Year</th><th>Place</th><th>Coverage</th></tr></thead>
          <tbody id="corpus-body"></tbody>
        </table>
      </div>
    </section>
  </main>
  <footer class="site-footer"><p>Built from <code>reports/</code> via <code>python dashboard/build.py</code></p></footer>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
  <script src="assets/app.js"></script>
</body>
</html>
"""

RELEASE_SHELL = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Release {release_id} — UAP Signal</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&family=Syne:wght@500;700&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="assets/theme.css" />
</head>
<body class="page-release" data-page="release" data-release-id="{release_id}">
  <header class="site-header compact">
    <p class="back"><a href="index.html">← All releases</a></p>
    <h1>Release {release_id}</h1>
    <div id="release-meta" class="meta-line"></div>
  </header>
  <main class="layout">
    <section class="chart-grid" id="release-charts" aria-label="Release charts"></section>
    <section id="exec-summary" class="prose panel"></section>
    <section id="key-findings" class="panel"></section>
    <section class="list-section" id="release-list-section">
      <h2>Documents</h2>
      <div class="filters" id="release-filters"></div>
      <div id="document-cards" class="doc-cards"></div>
    </section>
    <section id="quality-panel" class="panel"></section>
    <details id="news-panel" class="panel"><summary>News cycle</summary><div id="news-body"></div></details>
  </main>
  <footer class="site-footer"><p>Run ID and sources in report footer</p></footer>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
  <script src="assets/app.js"></script>
</body>
</html>
"""


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"releases": {}}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def report_paths() -> list[Path]:
    return sorted(REPORTS.glob("*-pursue-release-*-report.md"))


def attach_anchors(docs: list[dict], used: set[str]) -> None:
    for doc in docs:
        doc["anchor"] = make_anchor(doc["listing_label"], used)


def publish_reconstructions(documents: list[dict]) -> int:
    """Copy reconstruction plates into the dashboard and write their public JSON."""
    if not PLATES_JSON.exists():
        return 0

    plates = json.loads(PLATES_JSON.read_text(encoding="utf-8"))
    by_label: dict[str, dict] = {}
    for doc in documents:
        by_label.setdefault(doc["listing_label"], doc)

    out_dir = DASH / "reconstructions" / "plates"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    published = []
    for plate in plates:
        image_name = f"{plate['id']}.png"
        src = PLATE_DIR / image_name
        if not src.is_file():
            raise SystemExit(f"missing reconstruction plate: {src}")
        shutil.copy2(src, out_dir / image_name)
        links = []
        for label in plate["documents"]:
            doc = by_label.get(label)
            href = None
            if doc:
                href = f"release-{doc['release_id']}.html#{doc['anchor']}"
            links.append({"label": label, "href": href})
        published.append(
            {
                "id": plate["id"],
                "title": plate["title"],
                "family": plate["family"],
                "documents": plate["documents"],
                "quote": plate["quote"],
                "assessment": plate["assessment"],
                "inferred": plate["inferred"],
                "label": plate.get("label") or "Hypothetical reconstruction of a reported description.",
                "image": f"reconstructions/plates/{image_name}",
                "links": links,
            }
        )

    payload = {
        "notice": (
            "These plates are hypothetical reconstructions of reported descriptions. "
            "They are not recovered photographs, and they do not override the investigating office's assessment."
        ),
        "families": [{"id": key, "label": label} for key, label in FAMILY_ORDER],
        "plates": published,
    }
    (DATA / "reconstructions.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return len(published)


def main() -> None:
    state = load_state()
    paths = report_paths()
    if not paths:
        raise SystemExit("expected at least one PURSUE report")

    parsed: list[dict] = []
    all_docs_flat: list[dict] = []
    by_release: dict[str, list[dict]] = {}

    for path in paths:
        m = re.search(r"release-(\d+)", path.name)
        rid = m.group(1) if m else "00"
        report = parse_report(path, rid)
        st = state.get("releases", {}).get(rid, {})
        report["report_sha256"] = st.get("report_sha256") or sha256_file(path)
        report["report_path"] = st.get("report_path") or f"reports/{path.name}"

        used_anchors: set[str] = set()
        attach_anchors(report["documents"], used_anchors)
        aggr = build_aggregates(report["documents"])
        report.update(aggr)

        parsed.append(report)
        by_release[rid] = report["documents"]
        for doc in report["documents"]:
            row = {k: doc[k] for k in (
                "listing_label", "anchor", "title", "coverage", "catalog_date",
                "catalog_year", "location", "publisher", "newness", "other_releases",
                "source_url", "release_id",
            )}
            all_docs_flat.append(row)

    all_documents = [d for r in parsed for d in r["documents"]]
    chosen_docs = assign_document_pages(all_documents)
    kept_home, by_label = dedupe_for_home(all_documents)
    validate_newness(by_release, by_label)
    home_aggr = build_aggregates(kept_home)

    latest = parsed[-1]
    cross = latest["cross_release_rows"]
    cumulative = 0
    cross_series = []
    for row in sorted(cross, key=lambda x: int(x["id"])):
        cumulative += row["files"]
        cross_series.append({"release_id": row["id"], "date": row["date"], "files_added": row["files"], "cumulative": cumulative})

    repeats = {k: v for k, v in by_label.items() if len(v) > 1}

    index = {
        "releases": [
            {
                "release_id": r["release_id"],
                "report_date": r["report_date"],
                "release_date": r["release_date"],
                "run_id": r["run_id"],
                "report_path": r["report_path"],
                "coverage": r["coverage"],
            }
            for r in parsed
        ],
        "stats": {
            "listings": len(all_docs_flat),
            "distinct_labels": len(by_label),
            "repeated_labels": list(repeats.keys()),
        },
        "home_aggregates": home_aggr,
        "coverage_by_release": {r["release_id"]: r["coverage"] for r in parsed},
        "publication_series": cross_series,
        "documents": all_docs_flat,
    }

    DATA.mkdir(parents=True, exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)
    (DATA / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")

    for report in parsed:
        rid = report["release_id"]
        out = {k: report[k] for k in report if k != "publisher_expected"}
        (DATA / f"release-{rid}.json").write_text(json.dumps(out, indent=2), encoding="utf-8")

    plate_count = publish_reconstructions(all_docs_flat)
    recon_payload = json.loads((DATA / "reconstructions.json").read_text(encoding="utf-8"))
    preview_cases = reviewed_cases(CASES, all_documents)
    corpus = load_research(ROOT / "research")
    archive = archive_ids(preview_cases, all_documents, recon_payload.get("plates") or [])
    validated = validate_research(corpus, archive)
    corpus["_known"] = validated["known"]
    corpus["_reverse"] = validated["reverse"]
    attach_archive_hrefs(corpus)

    doc_dir = DASH / "document"
    if doc_dir.exists():
        for old in doc_dir.glob("*.html"):
            old.unlink()
    doc_dir.mkdir(parents=True, exist_ok=True)
    for doc in chosen_docs.values():
        (doc_dir / f"{doc['document_slug']}.html").write_text(
            render_document(doc, document_related_block(doc["listing_label"], corpus, "../")),
            encoding="utf-8",
        )

    published_cases = publish_cases(
        CASES,
        DASH,
        all_documents,
        related_research={
            case["slug"]: related_block(f"case:{case['slug']}", corpus, "../")
            for case in preview_cases
        },
    )
    latest_issue = None
    issues_dir = ROOT / "issues"
    if issues_dir.is_dir():
        sent = []
        for path in issues_dir.glob("*.json"):
            issue = json.loads(path.read_text(encoding="utf-8"))
            if issue.get("status") == "sent":
                sent.append(path.stem)
        latest_issue = sorted(sent)[-1] if sent else None
        archive_items = "".join(
            f'<li><a href="issue/{html.escape(day)}.html">{html.escape(day)}</a></li>'
            for day in sorted(sent, reverse=True)
        )
        (DASH / "issues.html").write_text(
            "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n"
            "  <meta charset=\"utf-8\" />\n"
            "  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />\n"
            "  <title>Issues — UAP Signal</title>\n"
            "  <link rel=\"stylesheet\" href=\"assets/theme.css\" />\n"
            "</head>\n<body class=\"page-issues\" data-page=\"issues\" data-prerendered=\"true\">\n"
            "  <header class=\"site-header compact\">\n"
            "    <p class=\"back\"><a href=\"index.html\">← UAP Signal</a></p>\n"
            "    <h1>Issues</h1>\n  </header>\n"
            "  <main class=\"layout panel\">\n"
            f"    <ul>{archive_items or '<li>No issue has been published yet.</li>'}</ul>\n"
            "  </main>\n</body>\n</html>\n",
            encoding="utf-8",
        )
    (DASH / "index.html").write_text(
        render_home(
            json.loads((DATA / "cases.json").read_text(encoding="utf-8")),
            latest,
            latest_issue,
            home_panel(corpus),
        ),
        encoding="utf-8",
    )
    for report in parsed:
        (DASH / f"release-{report['release_id']}.html").write_text(
            render_release(
                report,
                published_cases,
                related_block(f"release:{report['release_id']}", corpus, ""),
            ),
            encoding="utf-8",
        )
    recon_payload = json.loads((DATA / "reconstructions.json").read_text(encoding="utf-8"))
    (DASH / "reconstructions.html").write_text(
        render_gallery(recon_payload, plate_related_block(recon_payload.get("plates") or [], corpus, "")),
        encoding="utf-8",
    )
    (DASH / "how-this-works.html").write_text(render_how_this_works(), encoding="utf-8")
    (DASH / "data.html").write_text(render_data(index), encoding="utf-8")
    (DASH / "search.html").write_text(render_search(), encoding="utf-8")
    write_search_index(DATA / "search.json", all_documents)
    write_research_site(DASH, corpus)

    errors = check_site(DASH)
    if errors:
        raise SystemExit("\n".join(errors[:40]))

    print(f"Wrote dashboard for {len(all_docs_flat)} listings ({len(by_label)} distinct labels)")
    if plate_count:
        print(f"Wrote {plate_count} hypothetical reconstruction plates")
    if published_cases:
        print(f"Wrote {len(published_cases)} reviewed case pages")
    print(f"Wrote {len(chosen_docs)} document pages")


if __name__ == "__main__":
    main()