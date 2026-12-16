"""Recover archive OCR for shortlist documents whose summaries dropped visual detail."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from uap_signal.documents import Acquirer, tag_pages  # noqa: E402
from uap_signal.http import fetch_response  # noqa: E402
from uap_signal.models import ContentType, Release, SourceTrust  # noqa: E402
from uap_signal.security import is_allowed_source_url  # noqa: E402

OUT = Path(__file__).resolve().parent / "sources"
CATALOG = Path(__file__).resolve().parent / "catalog.json"

RECOVER = [
    "DOW-UAP-D192",
    "DOW-UAP-D190",
    "DOW-UAP-D173",
    "DOW-UAP-D174",
    "DOW-UAP-D169",
    "DOW-UAP-D105",
    "DOW-UAP-D235",
    "DOW-UAP-D191",
    "DOW-UAP-D197",
    "DOW-UAP-D204",
    "DOW-UAP-D213",
    "DOW-UAP-D168",
    "DOW-UAP-D176",
    "FBI-UAP-D043",
    "DOW-UAP-D027",
    "CIA-UAP-D027",
    "DOE-UAP-D005",
    "DOW-UAP-D205",
    "DOW-UAP-D245",
    "FBI-UAP-D028",
    "DOW-UAP-D217",
    "DOW-UAP-D193",
    "DOW-UAP-D194",
    "DOW-UAP-D163",
    "DOW-UAP-D164",
    "DOW-UAP-D216",
]

IMG_RE = re.compile(r"""<img[^>]+src=["']([^"']+)["']""", re.I)


def _docs() -> dict[str, dict]:
    catalog = json.loads(CATALOG.read_text())
    return {doc["listing_label"]: doc for doc in catalog["documents"]}


def _release(doc: dict, code: str) -> Release:
    return Release(
        url=doc.get("source_url") or f"pursue:{code}",
        title=doc.get("title") or code,
        source_name="pursue-reconstruction",
        source_trust=SourceTrust.OFFICIAL,
        content_type=ContentType.PDF,
        metadata={"document_id": code},
    )


def _save_images(record_html: str, base_url: str, dest: Path) -> list[str]:
    saved: list[str] = []
    for src in IMG_RE.findall(record_html):
        if src.startswith("//"):
            url = "https:" + src
        elif src.startswith("/"):
            url = "https://declassifieduap.org" + src
        elif src.startswith("http"):
            url = src
        else:
            url = base_url.rsplit("/", 1)[0] + "/" + src
        if not is_allowed_source_url(url):
            continue
        result = fetch_response(url, allow_url=is_allowed_source_url)
        ctype = (result.content_type or "").lower()
        if result.error or (result.status or 0) >= 400 or not result.body:
            continue
        if "image" not in ctype and not url.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp")):
            continue
        suffix = ".jpg"
        if "png" in ctype or url.lower().endswith(".png"):
            suffix = ".png"
        elif "webp" in ctype:
            suffix = ".webp"
        path = dest / f"page-image-{len(saved) + 1}{suffix}"
        path.write_bytes(result.body)
        saved.append(path.name)
    return saved


def recover_one(acquirer: Acquirer, doc: dict, code: str) -> dict:
    dest = OUT / code
    dest.mkdir(parents=True, exist_ok=True)
    release = _release(doc, code)
    document = acquirer.acquire(release)
    text = tag_pages(document.pages) if document.pages else (document.catalog_text or "")
    (dest / "ocr.txt").write_text(text)
    meta = {
        "document_id": code,
        "coverage": document.access.coverage.value if document.access.coverage else None,
        "method": document.access.method,
        "status": document.access.status,
        "provenance": document.access.provenance,
        "pages": len(document.pages),
        "attempts": document.access.attempts,
        "notes": document.access.notes,
        "images": [],
    }
    # Origin PDF, if the earlier acquisition did not already keep bytes.
    url = doc.get("source_url")
    if url and is_allowed_source_url(url):
        pdf = fetch_response(url, allow_url=is_allowed_source_url)
        if not pdf.error and pdf.status and pdf.status < 400 and pdf.body[:4] == b"%PDF":
            (dest / "origin.pdf").write_bytes(pdf.body)
            meta["origin_pdf"] = "saved"
        else:
            meta["origin_pdf"] = pdf.error or f"HTTP {pdf.status}"
    record = None
    index = acquirer._archive_index()
    if index is not None:
        record = index.lookup(code)
    if record and record.record_url and is_allowed_source_url(record.record_url):
        page = fetch_response(record.record_url, allow_url=is_allowed_source_url)
        if not page.error and page.body:
            html = page.body.decode("utf-8", errors="replace")
            (dest / "record.html").write_text(html)
            meta["images"] = _save_images(html, record.record_url, dest)
            meta["record_url"] = record.record_url
    (dest / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def recover_catalog_only(label: str, source_url: str | None) -> dict:
    dest = OUT / re.sub(r"[^A-Za-z0-9._-]+", "_", label)
    dest.mkdir(parents=True, exist_ok=True)
    meta = {"listing_label": label, "origin_pdf": None, "images": []}
    if source_url and is_allowed_source_url(source_url):
        pdf = fetch_response(source_url, allow_url=is_allowed_source_url)
        if not pdf.error and pdf.status and pdf.status < 400 and pdf.body[:4] == b"%PDF":
            (dest / "origin.pdf").write_bytes(pdf.body)
            meta["origin_pdf"] = "saved"
        else:
            meta["origin_pdf"] = pdf.error or f"HTTP {pdf.status}"
    else:
        meta["origin_pdf"] = "no allowlisted source url"
    (dest / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    docs = _docs()
    acquirer = Acquirer()
    summary = []
    for code in RECOVER:
        doc = docs[code]
        print(f"recover {code}", flush=True)
        meta = recover_one(acquirer, doc, code)
        summary.append(
            {
                "id": code,
                "coverage": meta.get("coverage"),
                "method": meta.get("method"),
                "pages": meta.get("pages"),
                "origin_pdf": meta.get("origin_pdf"),
                "images": meta.get("images"),
            }
        )
        print(f"  {meta.get('method')} pages={meta.get('pages')} pdf={meta.get('origin_pdf')} images={meta.get('images')}", flush=True)
    for label in (
        "FBI September 2023 Sighting - Composite Sketch",
        "DOW-UAP-PR046",
    ):
        doc = docs[label]
        print(f"recover catalog {label}", flush=True)
        meta = recover_catalog_only(label, doc.get("source_url"))
        summary.append({"id": label, **meta})
        print(f"  pdf={meta.get('origin_pdf')}", flush=True)
    (OUT / "recovery-summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
