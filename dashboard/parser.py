"""Parse PURSUE markdown reports into dashboard JSON structures."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

# Keep in lockstep with src/uap_signal/models.py DOCUMENT_ID_RE and quality.AGENCY_GLOSSARY.
DOCUMENT_ID_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2,5}-UAP-(?:[A-Z]{1,2})?\d{1,4})(?![A-Z0-9])")
AGENCY_GLOSSARY = {
    "DoW": "Department of War",
    "DoD": "Department of Defense",
    "DoS": "Department of State",
    "DOE": "Department of Energy",
    "EOP": "Executive Office of the President",
    "ODNI": "Office of the Director of National Intelligence",
    "FBI": "Federal Bureau of Investigation",
    "CIA": "Central Intelligence Agency",
    "NASA": "National Aeronautics and Space Administration",
}


def expand_agency(code: str | None) -> str:
    if not code:
        return "not stated"
    return AGENCY_GLOSSARY.get(code, code)

COVERAGE_TO_KEY = {
    "full text": "full_text",
    "partial text": "partial_text",
    "catalog description only": "catalog_only",
    "unavailable": "unavailable",
}

COVERAGE_RANK = {
    "full_text": 4,
    "partial_text": 3,
    "catalog_only": 2,
    "unavailable": 1,
}

ITEM_HEADER_RE = re.compile(r"^#### (.+?) — (.+)$", re.M)
COMPUTED_RE = re.compile(
    r"\*\*Computed from this run's records:\*\* (\d+) catalog records "
    r"\(\d+ distinct document identities\), published by: (.+?)\. "
    r"Coverage: (\d+) full text, (\d+) partial text, "
    r"(\d+) catalog description only, (\d+) unavailable\."
)
META_REPORT_DATE = re.compile(r"\*\*Report date:\*\* (\S+)")
META_RELEASE_DATE = re.compile(r"\*\*Release date \(publisher\):\*\* (\S+)")
META_RUN_ID = re.compile(r"\*\*Run ID:\*\* `([^`]+)`")
META_RELEASE_ID = re.compile(r"# PURSUE Release (\d+) —")

CATALOG_LINE = re.compile(
    r"^- \*\*(.+?)\*\* \((.+?)\)(?:; also listed in release\(s\) ([^:]+))?: (.+) \(\[link\]\((.+)\)\)\s*$"
)
UNAVAIL_LINE = re.compile(r"^- \*\*(.+?)\*\*: (.+) \(\[link\]\((.+)\)\)\s*$")


def _parse_catalog_paren(inner: str) -> tuple[str, str, str, list[str]]:
    other: list[str] = []
    if "; also listed in release(s)" in inner:
        inner, _, tail = inner.partition("; also listed in release(s)")
        other = [x.strip() for x in tail.strip().split(",")]
    publisher, _, rest = inner.partition("; catalog date ")
    if not rest:
        raise ValueError(f"bad catalog paren: {inner!r}")
    catalog_date, _, location = rest.partition("; ")
    return publisher.strip(), catalog_date.strip(), location.strip(), other

PUBLISHER_LINE = re.compile(
    r"Published by \(catalog bucket\):\*\* ([^|]+)\| \*\*Coverage:\*\* (.+)$",
    re.M,
)
CATALOG_DATE_LINE = re.compile(
    r"Catalog date \(encounter or document date, unspecified\):\*\* (.+?) \| "
    r"\*\*Place \(catalog\):\*\* (.+?) \|",
    re.M,
)
NEWNESS_LINE = re.compile(r"Catalog newness:\*\* (.+?)(?: —|$)", re.M)
SOURCE_ACCESS_LINE = re.compile(r"Source access:\*\* (.+)$", re.M)
PAGES_LINE = re.compile(r"Pages examined:\*\* (.+)$", re.M)
SUMMARY_LINE = re.compile(r"Summary:\*\* (.+)$", re.M)
RELEVANCE_LINE = re.compile(r"Relevance to the research question:\*\* (.+)$", re.M)
SOURCE_LINK = re.compile(r"\[Source link\]\(([^)]+)\)")
CLAIM_LINE = re.compile(
    r"^\s+- \[([^\]]+)\] (.+?) \(PDF p\.([^)]+)\)\s*$",
    re.M,
)
PASSAGE_LINE = re.compile(
    r"^\s+- (?:PDF p\.(\d+) \(printed p\.(\d+)\)|PDF p\.(\d+)) \[([^\]]+)\]: [“\"](.+?)[”\"]\s*$",
    re.M,
)
LIMITS_LINE = re.compile(r"Limits:\*\* (.+)$", re.M)
FLAGS_LINE = re.compile(r"Quality flags:\*\* (.+)$", re.M)
QUALITY_ISSUE = re.compile(
    r"^- \*\*([A-Z]+)\*\* `([^`]+)` — (.+)$",
    re.M,
)
KEY_FINDING = re.compile(r"^\d+\. (.+)$", re.M)
CROSS_ROW = re.compile(r"^\| (\d+) \| ([^|]+) \| (\d+) \|", re.M)
NEWS_ITEM = re.compile(
    r"^- \*\*(.+?)\*\* \(([^)]+)\) — (.+?) \(\[link\]\(([^)]+)\)\)\s*$",
    re.M,
)
AGENCY_COUNT = re.compile(r"([A-Za-z][A-Za-z0-9 .&'-]+?) \((\d+)\)")


def parse_catalog_year(raw: str | None) -> int | None:
    if not raw:
        return None
    text = raw.strip()
    four = re.search(r"\b((?:19|20)\d{2})\b", text)
    if four:
        return int(four.group(1))
    short = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2})\b", text)
    if short:
        yy = int(short.group(3))
        return 1900 + yy if yy >= 30 else 2000 + yy
    return None


def coverage_key(label: str) -> str:
    key = COVERAGE_TO_KEY.get(label.strip().lower())
    if not key:
        raise ValueError(f"unknown coverage label: {label!r}")
    return key


def make_anchor(label: str, used: set[str]) -> str:
    base = re.sub(r"[^a-zA-Z0-9]+", "-", label.strip()).strip("-").lower()
    if not base:
        base = "doc"
    if base[0].isdigit():
        base = f"doc-{base}"
    anchor = base
    n = 2
    while anchor in used:
        anchor = f"{base}-{n}"
        n += 1
    used.add(anchor)
    return anchor


def parse_source_access(line: str | None) -> dict[str, Any]:
    if not line:
        return {}
    parts = [p.strip() for p in line.split(";")]
    out: dict[str, Any] = {"raw": line}
    if parts:
        method = parts[0].replace(" ", "_")
        out["method"] = method
    for part in parts[1:]:
        if part.startswith("status "):
            out["status"] = part[7:].replace(" ", "_")
        elif part.startswith("original file:"):
            out["origin_outcome"] = part.split(":", 1)[1].strip()
    return out


def parse_pages_examined(line: str | None) -> int | None:
    if not line:
        return None
    m = re.search(r"(\d+) page\(s\)", line)
    return int(m.group(1)) if m else None


def parse_examined_pages(line: str | None) -> list[int]:
    """Return the PDF page numbers the report says were examined."""
    if not line:
        return []
    match = re.search(r"supplied to the analysis \(([^)]+)\)", line)
    if not match:
        return []
    pages: list[int] = []
    for part in match.group(1).split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            start, _, end = token.partition("-")
            if start.isdigit() and end.isdigit():
                pages.extend(range(int(start), int(end) + 1))
            continue
        if token.isdigit():
            pages.append(int(token))
    return pages


def parse_publisher_counts(agency_summary: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, num in AGENCY_COUNT.findall(agency_summary):
        raw = name.strip()
        expanded = expand_agency(raw) if len(raw) <= 6 else raw
        counts[expanded] = counts.get(expanded, 0) + int(num)
    return counts


def _section(text: str, start: str, ends: list[str]) -> str:
    if start not in text:
        return ""
    _, _, body = text.partition(start)
    end_at = len(body)
    for end in ends:
        idx = body.find(end)
        if idx != -1:
            end_at = min(end_at, idx)
    return body[:end_at]


def _split_sections(text: str) -> dict[str, str]:
    ends_after_items = ["### Catalog description only", "### Unavailable —", "## Quality Checks"]
    return {
        "items": _section(text, "### Items with document text examined", ends_after_items),
        "catalog": _section(
            text,
            "### Catalog description only",
            ["### Unavailable —", "## Quality Checks"],
        ),
        "unavailable": _section(text, "### Unavailable —", ["## Quality Checks"]),
        "quality": _section(text, "## Quality Checks", ["## News Cycle"]),
        "news": _section(text, "## News Cycle", ["## Cross-Release Comparison"]),
        "cross": _section(text, "## Cross-Release Comparison", ["## Suggested Next Steps"]),
    }


def _parse_item_block(block: str, release_id: str) -> dict[str, Any]:
    header = ITEM_HEADER_RE.search(block)
    if not header:
        raise ValueError("item block missing header")
    listing_label = header.group(1).strip()
    title = header.group(2).strip()
    pub_m = PUBLISHER_LINE.search(block)
    date_m = CATALOG_DATE_LINE.search(block)
    if not pub_m or not date_m:
        raise ValueError(f"missing metadata for {listing_label}")
    coverage = coverage_key(pub_m.group(2).strip())
    catalog_date = date_m.group(1).strip()
    location = date_m.group(2).strip()
    publisher = pub_m.group(1).strip()
    newness_m = NEWNESS_LINE.search(block)
    newness = newness_m.group(1).strip() if newness_m else ""
    other: list[str] = []
    if "already listed in release(s)" in newness:
        m = re.search(r"already listed in release\(s\) ([^—]+)", newness)
        if m:
            other = [x.strip() for x in m.group(1).split(",")]
    access = parse_source_access(SOURCE_ACCESS_LINE.search(block).group(1) if SOURCE_ACCESS_LINE.search(block) else None)
    pages_line = PAGES_LINE.search(block)
    pages_raw = pages_line.group(1) if pages_line else None
    pages_examined = parse_pages_examined(pages_raw)
    pages_examined_pages = parse_examined_pages(pages_raw)
    summary_m = SUMMARY_LINE.search(block)
    rel_m = RELEVANCE_LINE.search(block)
    link_m = SOURCE_LINK.search(block)
    claims = []
    for cm in CLAIM_LINE.finditer(block):
        ctype = cm.group(1).strip().lower().replace(" ", "_")
        pages = [int(p.strip()) for p in cm.group(3).split(",") if p.strip().isdigit()]
        claims.append({"type": ctype, "statement": cm.group(2).strip(), "pages": pages})
    passages = []
    for pm in PASSAGE_LINE.finditer(block):
        if pm.group(1):
            pdf_page = int(pm.group(1))
            printed = int(pm.group(2))
        else:
            pdf_page = int(pm.group(3))
            printed = pdf_page
        passages.append(
            {
                "pdf_page": pdf_page,
                "printed_page": printed,
                "cue": pm.group(4).strip().lower().replace(" ", "_"),
                "excerpt": pm.group(5).strip(),
            }
        )
    limits_m = LIMITS_LINE.search(block)
    flags_m = FLAGS_LINE.search(block)
    return {
        "listing_label": listing_label,
        "title": title,
        "coverage": coverage,
        "catalog_date": catalog_date,
        "catalog_year": parse_catalog_year(catalog_date),
        "location": location,
        "publisher": publisher,
        "newness": newness,
        "other_releases": other,
        "source_access": access,
        "pages_examined": pages_examined,
        "pages_examined_pages": pages_examined_pages,
        "summary": summary_m.group(1).strip() if summary_m else "",
        "relevance": rel_m.group(1).strip() if rel_m else "",
        "claims": claims,
        "passages": passages,
        "limitations": limits_m.group(1).strip() if limits_m else "",
        "flags": flags_m.group(1).strip() if flags_m else "",
        "source_url": link_m.group(1) if link_m else "",
        "release_id": release_id,
    }


def parse_report(path: Path, release_id: str | None = None) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    rid_m = META_RELEASE_ID.search(text)
    release_id = release_id or (rid_m.group(1) if rid_m else path.name.split("-")[3] if "release" in path.name else "00")
    computed = COMPUTED_RE.search(text)
    if not computed:
        raise ValueError(f"computed summary missing in {path}")
    total, agency_summary, full, partial, catalog, unavailable = computed.groups()
    expected_counts = {
        "total": int(total),
        "full_text": int(full),
        "partial_text": int(partial),
        "catalog_only": int(catalog),
        "unavailable": int(unavailable),
    }
    publisher_expected = parse_publisher_counts(agency_summary)

    sections = _split_sections(text)
    documents: list[dict[str, Any]] = []

    items_part = sections["items"]
    if items_part:
        blocks = re.split(r"\n#### ", items_part)
        for block in blocks[1:]:
            documents.append(_parse_item_block("#### " + block, release_id))

    catalog_part = sections.get("catalog", "")
    if catalog_part:
        for line in catalog_part.splitlines():
            m = CATALOG_LINE.match(line.strip())
            if not m:
                continue
            label, inner, also_listed, summary, url = m.groups()
            publisher, catalog_date, location, other = _parse_catalog_paren(inner)
            if also_listed:
                other = [x.strip() for x in also_listed.split(",") if x.strip()]
            documents.append(
                {
                    "listing_label": label.strip(),
                    "title": label.strip(),
                    "coverage": "catalog_only",
                    "catalog_date": catalog_date.strip(),
                    "catalog_year": parse_catalog_year(catalog_date),
                    "location": location.strip(),
                    "publisher": publisher.strip(),
                    "newness": "",
                    "other_releases": other,
                    "source_access": {},
                    "pages_examined": None,
                    "pages_examined_pages": [],
                    "summary": summary.strip(),
                    "relevance": "",
                    "claims": [],
                    "passages": [],
                    "limitations": "",
                    "flags": "",
                    "source_url": url.strip(),
                    "release_id": release_id,
                }
            )

    unavail_part = sections.get("unavailable", "")
    if unavail_part:
        for line in unavail_part.splitlines():
            m = UNAVAIL_LINE.match(line.strip())
            if not m:
                continue
            label, summary, url = m.groups()
            documents.append(
                {
                    "listing_label": label.strip(),
                    "title": label.strip(),
                    "coverage": "unavailable",
                    "catalog_date": "",
                    "catalog_year": None,
                    "location": "",
                    "publisher": "",
                    "newness": "",
                    "other_releases": [],
                    "source_access": {},
                    "pages_examined": None,
                    "pages_examined_pages": [],
                    "summary": summary.strip(),
                    "relevance": "",
                    "claims": [],
                    "passages": [],
                    "limitations": "",
                    "flags": "",
                    "source_url": url.strip(),
                    "release_id": release_id,
                }
            )

    coverage_actual = Counter(d["coverage"] for d in documents)
    if len(documents) != expected_counts["total"]:
        raise ValueError(
            f"release {release_id}: parsed {len(documents)} records, expected {expected_counts['total']}"
        )
    for key in ("full_text", "partial_text", "catalog_only", "unavailable"):
        if coverage_actual.get(key, 0) != expected_counts[key]:
            raise ValueError(
                f"release {release_id}: {key} {coverage_actual.get(key, 0)} != {expected_counts[key]}"
            )

    validate_publisher_counts(documents, publisher_expected, release_id)

    key_findings: list[dict[str, Any]] = []
    kf_section = re.search(
        r"\*\*Key findings \((?:model-written )?overview.*?\*\*\n\n(.*?)(?:\n\nCatalog records|\n---)",
        text,
        re.S,
    )
    if kf_section:
        for line in kf_section.group(1).strip().split("\n"):
            line = line.strip()
            if not line or not line[0].isdigit():
                continue
            body = re.sub(r"^\d+\.\s*", "", line)
            ids = DOCUMENT_ID_RE.findall(body.upper())
            seen: list[str] = []
            for i in ids:
                if i not in seen:
                    seen.append(i)
            key_findings.append({"text": body, "document_ids": seen})

    quality_text = sections.get("quality", "").split("## ")[0]
    quality_checks: Any
    if "No duplicate-summary" in quality_text and "overview was not checked" not in quality_text.lower():
        quality_checks = {"status": "clean"}
    else:
        issues = [
            {"severity": m.group(1).lower(), "code": m.group(2), "message": m.group(3)}
            for m in QUALITY_ISSUE.finditer(quality_text)
        ]
        quality_checks = issues if issues else {"status": "clean"}

    news = []
    news_part = sections.get("news", "").split("## ")[0]
    for m in NEWS_ITEM.finditer(news_part):
        cov = coverage_key(m.group(2)) if m.group(2).lower() in COVERAGE_TO_KEY else m.group(2)
        news.append({"title": m.group(1), "coverage": cov, "summary": m.group(3), "url": m.group(4)})

    cross_rows = []
    cross_part = sections.get("cross", "")
    for m in CROSS_ROW.finditer(cross_part):
        cross_rows.append({"id": m.group(1), "date": m.group(2).strip(), "files": int(m.group(3))})

    exec_summary = ""
    exec_m = re.search(
        r"## Executive Summary\n\n.*?\n\n((?:Corrected on .+?\n\n)?(?:This |The ).*?)(?:\n\n\*\*Key findings|\n\nCatalog records)",
        text,
        re.S,
    )
    if exec_m:
        exec_summary = exec_m.group(1).strip()

    return {
        "release_id": release_id,
        "report_date": META_REPORT_DATE.search(text).group(1) if META_REPORT_DATE.search(text) else "",
        "release_date": META_RELEASE_DATE.search(text).group(1) if META_RELEASE_DATE.search(text) else "",
        "run_id": META_RUN_ID.search(text).group(1) if META_RUN_ID.search(text) else "",
        "report_path": str(path),
        "coverage": {
            **expected_counts,
            "total": expected_counts["total"],
        },
        "publisher_expected": publisher_expected,
        "executive_summary": exec_summary,
        "key_findings": key_findings,
        "documents": documents,
        "quality_checks": quality_checks,
        "news": news,
        "cross_release_rows": cross_rows,
    }


def build_aggregates(documents: list[dict[str, Any]]) -> dict[str, Any]:
    claim_types: Counter[str] = Counter()
    source_methods: Counter[str] = Counter()
    publisher_cov: dict[str, Counter[str]] = defaultdict(Counter)
    year_counts: Counter[str] = Counter()
    place_counts: Counter[str] = Counter()

    for doc in documents:
        pub = doc["publisher"] or "unknown"
        publisher_cov[pub][doc["coverage"]] += 1
        y = doc["catalog_year"]
        year_counts[str(y) if y is not None else "unknown"] += 1
        place = doc["location"] or "unknown"
        place_counts[place] += 1
        for c in doc.get("claims", []):
            claim_types[c["type"]] += 1
        method = doc.get("source_access", {}).get("method", "unknown")
        if doc["coverage"] in ("full_text", "partial_text"):
            source_methods[method or "unknown"] += 1

    return {
        "publisher_coverage": {p: dict(c) for p, c in publisher_cov.items()},
        "catalog_year_counts": dict(year_counts),
        "place_counts": dict(place_counts),
        "claim_type_counts": dict(claim_types),
        "source_method_counts": dict(source_methods),
    }


def dedupe_for_home(all_docs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    by_label: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for doc in all_docs:
        by_label[doc["listing_label"]].append(doc)

    kept: list[dict[str, Any]] = []
    for _label, group in by_label.items():
        group.sort(
            key=lambda d: (
                COVERAGE_RANK.get(d["coverage"], 0),
                int(d["release_id"]),
            ),
            reverse=True,
        )
        winner = group[0]
        others = [d["release_id"] for d in group[1:]]
        merged = dict(winner)
        merged["other_releases"] = sorted(set(winner.get("other_releases", []) + others))
        kept.append(merged)
    return kept, by_label


def validate_publisher_counts(
    documents: list[dict[str, Any]],
    publisher_expected: dict[str, int],
    release_id: str,
) -> None:
    publisher_actual: Counter[str] = Counter()
    unknown = 0
    for doc in documents:
        if doc["publisher"]:
            publisher_actual[doc["publisher"]] += 1
        else:
            unknown += 1
    if sum(publisher_expected.values()) != len(documents):
        raise ValueError(
            f"release {release_id}: publisher totals {sum(publisher_expected.values())} != {len(documents)}"
        )
    missing = 0
    for pub, count in publisher_expected.items():
        actual = publisher_actual.get(pub, 0)
        if actual > count:
            raise ValueError(f"release {release_id}: publisher {pub} {actual} != {count}")
        missing += count - actual
    extra = [pub for pub in publisher_actual if pub not in publisher_expected]
    if extra:
        raise ValueError(f"release {release_id}: unexpected publisher {extra[0]}")
    if missing != unknown:
        raise ValueError(
            f"release {release_id}: publisher shortfall {missing} != unknown-publisher rows {unknown}"
        )


def validate_newness(all_by_release: dict[str, list[dict[str, Any]]], by_label: dict[str, list[dict[str, Any]]]) -> None:
    label_to_releases = {label: {d["release_id"] for d in docs} for label, docs in by_label.items()}
    for release_id, docs in all_by_release.items():
        for doc in docs:
            label = doc["listing_label"]
            newness = doc.get("newness", "")
            if "already listed in release(s)" in newness:
                m = re.search(r"already listed in release\(s\) ([^—]+)", newness)
                if m:
                    for rid in [x.strip() for x in m.group(1).split(",")]:
                        if rid not in label_to_releases.get(label, set()):
                            raise ValueError(f"{label}: newness cites missing release {rid}")
            if newness.startswith("first listing") and any(
                rid < release_id for rid in label_to_releases.get(label, set())
            ):
                raise ValueError(f"{label}: first listing but appears in an earlier release")


def extract_document_ids_from_finding(text: str) -> list[str]:
    ids = DOCUMENT_ID_RE.findall(text.upper())
    out: list[str] = []
    for i in ids:
        if i not in out:
            out.append(i)
    return out