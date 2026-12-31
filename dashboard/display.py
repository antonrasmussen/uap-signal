"""Site-display helpers. Reports stay unedited; this module only changes what pages show."""

from __future__ import annotations

import re
from typing import Any

SITE_ORIGIN = "https://antonrasmussen.com/uap-signal/"

COVERAGE_LABELS = {
    "full_text": "Read in full",
    "partial_text": "Read in part",
    "catalog_only": "Listed, not read",
    "unavailable": "Unavailable",
}

STREET_RE = re.compile(
    r"\b\d{1,6}\s+[A-Za-z0-9.'-]+(?:\s+[A-Za-z0-9.'-]+){0,5}\s+"
    r"(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Drive|Dr\.?|Lane|Ln\.?|Boulevard|Blvd\.?|"
    r"Court|Ct\.?|Place|Pl\.?|Penn\.?)\b",
    re.I,
)
NON_ADDRESS_TOKENS = {
    "investigation",
    "led",
    "by",
    "guest",
    "speaker",
    "will",
    "be",
    "of",
    "nm",
    "se",
    "ne",
    "nw",
    "sw",
    "p.m",
    "pm",
    "a.m",
    "am",
}

# First display cases from the repair plan, plus private witnesses named in the published case files.
PRIVATE_NAMES = {
    "DOW-UAP-D192": [
        ("Reinhold Oscar Schmidt", "a witness"),
        ("Reinhold Schmidt", "a witness"),
        ("Schmidt", "the witness"),
    ],
    "DOW-UAP-D193": [
        ("Cpl Glenn H. Toy and PFC James E. Wilbanks", "two government employees"),
        ("SP-3 Henry R. Barlow and SP-3 Forest R. Oakes", "two government employees"),
        ("Glenn H. Toy", "a government employee"),
        ("James E. Wilbanks", "a government employee"),
        ("Henry R. Barlow", "a government employee"),
        ("Forest R. Oakes", "a government employee"),
    ],
    "DOW-UAP-D225": [
        ("Mrs. John F. Markle", "a witness"),
    ],
    "DOW-UAP-D245": [
        ("Mr. Edward O'Connor", "a government employee"),
        ("Edward O'Connor", "a government employee"),
    ],
    "NARA-UAP-D002": [
        ("Mr. and Mrs. Dan Wilmot", "two witnesses"),
        ("Daniel K. Wilmot", "a family correspondent"),
        ("Mrs. Wilmot", "a witness"),
        ("Mr. Wilmot", "a witness"),
        ("Dan Wilmot", "a witness"),
        ("Wilmot", "the witness"),
    ],
}


def document_slug(label: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9]+", "-", label.strip()).strip("-").lower()
    if not base:
        base = "doc"
    if base[0].isdigit():
        base = f"doc-{base}"
    return base


def coverage_label(key: str) -> str:
    return COVERAGE_LABELS.get(key, key.replace("_", " "))


def pages_line(doc: dict[str, Any]) -> str:
    count = doc.get("pages_examined")
    total = doc.get("total_pages")
    if not count:
        if doc.get("coverage") == "catalog_only":
            return "Listed, not read."
        if doc.get("coverage") == "unavailable":
            return "Document text was unavailable."
        return "Pages read are not recorded."
    if total:
        return f"Read {count} of {total} pages."
    return f"Read {count} pages."


def _looks_like_street_address(match: re.Match[str]) -> bool:
    tokens = [token.strip(".").lower() for token in match.group(0).split()]
    return not any(token in NON_ADDRESS_TOKENS for token in tokens)


def redact_display(text: str, document_id: str | None = None) -> str:
    if not text:
        return ""
    out = STREET_RE.sub(
        lambda match: "a street address withheld" if _looks_like_street_address(match) else match.group(0),
        text,
    )
    for needle, replacement in PRIVATE_NAMES.get(document_id or "", []):
        out = out.replace(needle, replacement)
    if out.startswith("the witness"):
        out = "The witness" + out[len("the witness") :]
    out = out.replace(". the witness", ". The witness")
    return out


def split_paragraphs(text: str) -> list[str]:
    chunks = [part.strip() for part in re.split(r"\n\s*\n", text or "") if part.strip()]
    return chunks or ([text.strip()] if text and text.strip() else [])


def canonical_url(path: str) -> str:
    return SITE_ORIGIN + path.lstrip("/")
