"""Build tests/fixtures/replay/*.json from the public archive mirror (declassifieduap.org).

Provenance: catalog entries come from the archive's declassifieduap-records.json; page text is the archive's
OCR of the war.gov PDF (OCR can contain errors; the scan is the record). The archive's own commentary
(machine summaries, corrections) is NOT copied into page text. Run with network access; tests never do.
"""
import json
import urllib.request

from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (compatible; uap-signal-audit)"}


def get(u):
    return urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=90).read()


cat = {r["code"]: r for r in json.loads(get("https://declassifieduap.org/downloads/declassifieduap-records.json"))["records"]}
FIELDS = ("code", "slug", "title", "agency", "release", "release_date", "incident_date", "incident_place", "media_type",
          "description", "record_url", "war_gov_url", "text_units")
WANT = {  # code -> pages to keep (None = all)
    "DOW-UAP-D117": range(1, 5), "DOW-UAP-D130": range(1, 5), "DOW-UAP-D138": range(1, 5), "DOW-UAP-D150": range(1, 5),
    "DOW-UAP-D155": None, "DOW-UAP-D174": range(1, 6), "DOW-UAP-D190": None,
    "DOW-UAP-D182": None, "DOW-UAP-D183": None, "DOW-UAP-D185": None, "DOW-UAP-D188": None,
}
D172_KEEP = set(range(1, 5)) | set(range(470, 492)) | {537, 538}
out = {"_provenance": "archive OCR of war.gov PDFs via declassifieduap.org; excerpts only; see build script", "catalog": {}, "pages": {}}
CATALOG_EXTRA = ["DOW-UAP-D129", "DOW-UAP-D153", "DOW-UAP-D184", "DOW-UAP-D186", "DOW-UAP-D187", "DOW-UAP-D189",
                 "DOW-UAP-D191", "DOW-UAP-PR166", "DOW-UAP-PR168", "DOW-UAP-PR169", "DOW-UAP-D172"]
for code in list(WANT) + CATALOG_EXTRA:
    out["catalog"][code] = {k: cat[code].get(k) for k in FIELDS}
for code, keep in list(WANT.items()) + [("DOW-UAP-D172", D172_KEEP)]:
    soup = BeautifulSoup(get(cat[code]["record_url"]), "html.parser")
    doc = soup.select_one("div.doc-text")
    pages = {}
    for h in doc.find_all("h3", class_="ocr-page"):
        n = int(h["data-page"])
        parts = []
        for sib in h.next_siblings:
            if getattr(sib, "name", None) == "h3":
                break
            parts.append(sib.get_text(" ", strip=True) if hasattr(sib, "get_text") else str(sib).strip())
        pages[n] = " ".join(p for p in parts if p)
    keepset = set(pages) if keep is None else set(keep)
    out["pages"][code] = {"total_pages": len(pages), "pages": {str(n): pages[n] for n in sorted(pages) if n in keepset}}
    print(code, len(pages), "pages total;", len(out["pages"][code]["pages"]), "kept")
json.dump(out, open("tests/fixtures/replay/archive_excerpts.json", "w"), indent=1, ensure_ascii=False)
