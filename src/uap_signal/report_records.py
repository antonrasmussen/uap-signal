"""Read per-document records out of a committed markdown report."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from uap_signal.overview_check import DocRecord, records_from_report_documents

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard.parser import parse_report  # noqa: E402

PAGES_RANGE = re.compile(r"(\d+)\s*-\s*(\d+)|(\d+)")


def parse_page_list(pages_line: str | None) -> list[int]:
    if not pages_line:
        return []
    supplied = pages_line.split(";")[0]
    match = re.search(r"\(([^)]+)\)", supplied)
    blob = match.group(1) if match else supplied
    pages: list[int] = []
    for start, end, single in PAGES_RANGE.findall(blob):
        if start and end:
            pages.extend(range(int(start), int(end) + 1))
        elif single:
            pages.append(int(single))
    # Preserve order while dropping duplicates.
    seen: set[int] = set()
    ordered: list[int] = []
    for page in pages:
        if page not in seen:
            seen.add(page)
            ordered.append(page)
    return ordered


def load_report_records(path: Path) -> dict[str, Any]:
    parsed = parse_report(path)
    text = path.read_text(encoding="utf-8")
    for doc in parsed["documents"]:
        header = f"#### {doc['listing_label']} —"
        idx = text.find(header)
        pages_line = None
        if idx != -1:
            block = text[idx : idx + 4000]
            found = re.search(r"Pages examined:\*\* (.+)$", block, re.M)
            pages_line = found.group(1) if found else None
        doc["pages_examined_list"] = parse_page_list(pages_line)
    records = records_from_report_documents(parsed["documents"])
    return {"parsed": parsed, "records": records, "text": text}


def records_by_id(records: list[DocRecord]) -> dict[str, DocRecord]:
    return {record.document_id: record for record in records}
