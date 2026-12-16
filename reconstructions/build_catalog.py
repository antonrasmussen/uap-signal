"""Build a morphology catalog from the committed PURSUE dashboard JSON.

Reads dashboard/data/release-01.json through release-09.json and writes
reconstructions/catalog.json. Visual attributes are taken from claims and
passages. Summary-only wording is recorded separately and is not scored as
a drawable attribute.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dashboard" / "data"
OUT = Path(__file__).resolve().parent / "catalog.json"

SHAPE = re.compile(
    r"\b("
    r"disc-shaped|disk-shaped|flying disc|flying discs|flying saucer|flying saucers|"
    r"disc|discs|disk|disks|saucer|saucers|"
    r"sphere|spheres|spherical|ball-shaped|"
    r"elliptical|ellipse|ellipsoid|"
    r"oval|ovals|egg-shaped|egg shaped|"
    r"cigar-shaped|cigar|cylinder|cylindrical|"
    r"torpedo-shaped|torpedo|"
    r"triangle|triangular|delta wing|delta-wing|"
    r"bell-shaped|bell shaped|dome-shaped|dome shaped|dome|"
    r"lenticular|tic[- ]?tac|oblong|"
    r"diamond-shaped|diamond|carrot-shaped|carrot|"
    r"ring-shaped|ring shaped|circular rings|"
    r"cube|rectangular|boomerang|chevron|"
    r"pie tin|football-shaped|football shaped|"
    r"half-oval|half oval"
    r")\b",
    re.I,
)
SIZE = re.compile(
    r"(?:"
    r"about the size of (?:a |an |the )?(?:(?!\d)[A-Za-z0-9][A-Za-z0-9'-]*\s+){0,3}(?!\d)[A-Za-z0-9][A-Za-z0-9'-]*|"
    r"size of (?:a |an |the )?(?:(?!\d)[A-Za-z0-9][A-Za-z0-9'-]*\s+){0,3}(?!\d)[A-Za-z0-9][A-Za-z0-9'-]*|"
    r"\d[\d,\.]*\s*(?:to|-|–)\s*\d[\d,\.]*\s*(?:feet|foot|ft\.?|yards?|meters?|metres|miles|inches|inch)"
    r"\s*(?:long|wide|in diameter|diameter|in circumference|circumference|high|tall|across|deep|in depth|by)?|"
    r"\d[\d,\.]*\s*(?:feet|foot|ft\.?|yards?|meters?|metres|miles|inches|inch)\s*(?:long|wide|in diameter|diameter|in circumference|circumference|high|tall|across|deep|in depth|by)?"
    r")",
    re.I,
)
COLOR = re.compile(
    r"\b("
    r"silver-gray|silver gray|silver|metallic-colored|metallic|white|black|"
    r"red-orange|red|orange|blue-green|blue|greenish|green|yellow|gold|golden|"
    r"gray|grey|chrome|chromium|mother-of-pearl|bronze|tan|purple|purplish|"
    r"matte black|dark gray|dark grey|glowing|luminous|bright"
    r")\b",
    re.I,
)
APPENDAGE = re.compile(
    r"\b("
    r"trihedral|protrusion|protrusions|porthole|port hole|port holes|"
    r"radial projection|radial projections|cylindrical pole|cylindrical bar|"
    r"pole or bar|pole/bar|antenna|window|windows|dome|dividing|"
    r"heavy line|transparent walls"
    r")\b",
    re.I,
)
LIGHTS = re.compile(
    r"\b(lights?|glowing|luminous|fireball|fireballs|strobe|flashing|pulsat\w+)\b",
    re.I,
)
EFFECTS = re.compile(
    r"\b("
    r"no sound|no exhaust|hover\w*|electrical|engine cut|radio went|"
    r"vapor trail|yellow flame|white smoke|humming|hum like"
    r")\b",
    re.I,
)
BODY = re.compile(
    r"\b("
    r"occupants?|humanoids?|entities|creature|creatures|"
    r"bipedal|troll-like|worm-like|little people|striped clothing|"
    r"large heads|bodies with"
    r")\b",
    re.I,
)
RADAR_ONLY = re.compile(r"\b(radar only|radar track|radar targets?|no visual)\b", re.I)
PHYSICS = re.compile(
    r"\b(wormhole|metamaterial|cloaking|antigravity|anti-gravity|DIRD)\b",
    re.I,
)
NEGATED = re.compile(
    r"\b(?:no|not|without|none)\b(?!\.)(?:\s+[A-Za-z'-]+){0,2}\s*$",
    re.I,
)
IDENTIFIED = re.compile(
    r"\b("
    r"looks like a balloon|"
    r"likely a moonset|"
    r"mistook the moonset|"
    r"assessed the first patrol'?s object as likely a moonset|"
    r"assessed that the first patrol likely mistook the moonset|"
    r"assessed these objects as likely satellites or conventional aircraft"
    r")\b",
    re.I,
)
SIZE_CONTEXT = re.compile(
    r"\b("
    r"away|visibility|altitude|distance|below|above|overhead|"
    r"per hour|per minute|mph|knots|speed|off|msl|agl|separation|"
    r"clouds?|ceiling"
    r")\b",
    re.I,
)
DIMENSION = re.compile(
    r"\b(long|wide|diameter|circumference|high|tall|across|deep|depth|size of|in depth)\b",
    re.I,
)
LIGHT_ONLY_SHAPE = re.compile(
    r"\b(light|lights|glow|glowing|luminous|fireball|streak|flare)\b",
    re.I,
)


def _uniq(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.lower().strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item.strip())
    return out


def _negated(text: str, start: int) -> bool:
    return bool(NEGATED.search(text[max(0, start - 32) : start]))


def _unrelated(text: str, start: int, end: int) -> bool:
    before = text[max(0, start - 28) : start]
    after = text[end : end + 20]
    if re.match(r"\s+oil spot\b", after, re.I):
        return True
    return bool(re.search(r"\boil spot\b(?:\W+\w+){0,3}\W*$", before, re.I))


def _matches(pattern: re.Pattern[str], text: str) -> list[str]:
    return _uniq([m.group(0) for m in pattern.finditer(text)])


def _object_colors(text: str) -> list[str]:
    colors = []
    for match in COLOR.finditer(text):
        value = match.group(0)
        tail = text[match.end() : match.end() + 12]
        if value.lower() == "silver" and re.match(r"\s+Springs?\b", tail, re.I):
            continue
        if _negated(text, match.start()) or _unrelated(text, match.start(), match.end()):
            continue
        colors.append(value)
    return _uniq(colors)


def _object_appendages(text: str) -> list[str]:
    appendages = []
    for match in APPENDAGE.finditer(text):
        value = match.group(0)
        if value.lower() in {"window", "windows"}:
            before = text[max(0, match.start() - 24) : match.start()]
            after = text[match.end() : match.end() + 16]
            if (
                re.search(r"\b(?:looking out|out(?: the)?|screen of)\s*$", before, re.I)
                or re.match(r"\s+faced\b", after, re.I)
                or re.match(r"\s+of (?:the )?dwelling\b", after, re.I)
            ):
                continue
        if _negated(text, match.start()):
            continue
        appendages.append(value)
    return _uniq(appendages)


COMPARE_STOP = re.compile(
    r"\s+(?:and|or|but|behind|near|with|from|that|which|while|as|"
    r"held|moving|suspended|floated|seen|observed|decreases|comparable|"
    r"were|was|is|are|appeared|at|on|in|to)\b.*$",
    re.I,
)


def _trim_comparison(value: str) -> str:
    if not re.search(r"\bsize of\b", value, re.I):
        return value
    return COMPARE_STOP.sub("", value).strip(" .,;:")


SUBJECT_SIZE = re.compile(
    r"\bsize of the (?:object|objects|uaps?|cantilevers?)\b",
    re.I,
)


def _context_applies(text: str, start: int, end: int) -> bool:
    window_start = max(0, start - 36)
    window_end = min(len(text), end + 36)
    for found in SIZE_CONTEXT.finditer(text[window_start:window_end]):
        context_start = window_start + found.start()
        context_end = window_start + found.end()
        if context_start >= end:
            return True
        if context_end <= start and not re.search(r"\bsizes?\b", text[context_end:start], re.I):
            return True
    return False


def _object_sizes(text: str) -> list[str]:
    sizes = []
    for match in SIZE.finditer(text):
        value = _trim_comparison(match.group(0))
        if SUBJECT_SIZE.search(value):
            continue
        if _unrelated(text, match.start(), match.end()):
            continue
        if DIMENSION.search(value):
            sizes.append(value)
            continue
        before = text[max(0, match.start() - 16) : match.start()]
        if re.search(r"\bmoving\s*$", before, re.I):
            continue
        if _context_applies(text, match.start(), match.end()):
            continue
        if re.search(r"\bmiles?\b", value, re.I):
            continue
        sizes.append(value)
    return _uniq(sizes)


def _size_kind(sizes: list[str], text: str) -> str | None:
    if not sizes:
        return None
    if all(re.search(r"\bsize of\b", size, re.I) for size in sizes):
        return "apparent"
    for size in sizes:
        index = text.lower().find(size.lower())
        if index < 0:
            continue
        window = text[max(0, index - 36) : min(len(text), index + len(size) + 36)]
        if re.search(r"\b(away|at a distance|estimated at)\b", window, re.I):
            return "estimated_at_range"
    return "stated"


def _physics_paper(title: str, blob: str, shapes: list[str]) -> bool:
    if re.search(r"\bDIRD\b", title or "", re.I):
        return True
    return bool(PHYSICS.search(blob)) and not shapes


def _identified(text: str) -> bool:
    if not text:
        return False
    if IDENTIFIED.search(text):
        return True
    return False


def _claim_text(doc: dict) -> tuple[str, str, list[str]]:
    claims = []
    for claim in doc.get("claims") or []:
        statement = (claim.get("statement") or "").strip()
        if statement:
            claims.append(statement)
    passages = []
    for passage in doc.get("passages") or []:
        excerpt = (passage.get("excerpt") or passage.get("text") or "").strip()
        if excerpt:
            passages.append(excerpt)
    summary = (doc.get("summary") or "").strip()
    cited = "\n".join(claims + passages)
    return cited, summary, claims


def _object_shapes(text: str) -> list[str]:
    shapes = []
    for match in SHAPE.finditer(text):
        after = text[match.end() : match.end() + 16]
        if re.match(r"\s+(?:course|path)\b", after, re.I):
            continue
        shapes.append(match.group(0))
    return _uniq(shapes)


def _visual(text: str) -> dict:
    shapes = _object_shapes(text)
    sizes = _object_sizes(text)
    colors = _object_colors(text)
    appendages = _object_appendages(text)
    lights = _matches(LIGHTS, text)
    effects = _matches(EFFECTS, text)
    bodies = _matches(BODY, text)
    return {
        "shapes": shapes,
        "sizes": sizes,
        "size_kind": _size_kind(sizes, text),
        "colors": colors,
        "appendages": appendages,
        "lights": lights,
        "effects": effects,
        "bodies": bodies,
    }


def _tier(cited: dict, coverage: str, identified: bool) -> str:
    visual_attrs = (
        len(cited["shapes"])
        + (1 if cited["sizes"] else 0)
        + (1 if cited["colors"] else 0)
        + len(cited["appendages"])
        + (1 if cited["bodies"] else 0)
    )
    has_shape = bool(cited["shapes"] or cited["bodies"])
    if not has_shape and cited["lights"] and not cited["colors"]:
        return "C"
    if has_shape and visual_attrs >= 3 and coverage in {"full_text", "partial_text"}:
        tier = "A"
    elif has_shape and visual_attrs >= 2:
        tier = "B"
    elif has_shape:
        tier = "B"
    elif cited["lights"]:
        return "C"
    else:
        return "C"
    if identified and tier == "A":
        return "A"
    if identified and tier != "A":
        return "C"
    return tier


def _family(cited: dict) -> str | None:
    blob = " ".join(
        cited["shapes"] + cited["bodies"] + cited["appendages"] + cited["colors"]
    ).lower()
    if cited["bodies"]:
        return "creatures"
    if any(token in blob for token in ("triangle", "triangular", "delta")):
        return "triangles"
    if re.search(r"\btic[- ]?tac\b", blob) or any(
        token in blob
        for token in ("cylinder", "torpedo", "cigar", "carrot", "bell", "oblong")
    ):
        return "elongated"
    if any(
        token in blob
        for token in (
            "trihedral",
            "radial",
            "ring",
            "pie tin",
            "football",
            "half-oval",
            "half oval",
            "protrusion",
        )
    ):
        return "structured"
    if any(
        token in blob
        for token in (
            "disc",
            "disk",
            "saucer",
            "sphere",
            "spherical",
            "oval",
            "egg",
            "ellipsoid",
            "elliptical",
            "dome",
        )
    ):
        return "discs_and_spheres"
    shapes = " ".join(cited["shapes"]).lower()
    if "cylindrical" in shapes:
        return "elongated"
    if "diamond" in shapes or "rectangular" in shapes:
        return "structured"
    return None


def build() -> dict:
    documents = []
    for path in sorted(DATA.glob("release-*.json")):
        payload = json.loads(path.read_text())
        release_id = payload.get("release_id")
        for doc in payload.get("documents") or []:
            cited_text, summary, claims = _claim_text(doc)
            cited = _visual(cited_text)
            summary_visual = _visual(summary)
            summary_only = {
                key: [
                    item
                    for item in summary_visual[key]
                    if item.lower().strip() not in {value.lower().strip() for value in cited[key]}
                ]
                if isinstance(summary_visual[key], list)
                else summary_visual[key]
                for key in ("shapes", "sizes", "colors", "appendages", "lights", "effects", "bodies")
            }
            blob = f"{cited_text}\n{summary}"
            identified = _identified(blob)
            physics = _physics_paper(doc.get("title") or "", blob, cited["shapes"])
            radar_only = bool(RADAR_ONLY.search(cited_text)) and not cited["shapes"]
            coverage = doc.get("coverage") or "unavailable"
            tier = _tier(cited, coverage, identified)
            if physics or radar_only:
                tier = "C"
            if not cited["shapes"] and not cited["bodies"] and LIGHT_ONLY_SHAPE.search(cited_text or summary):
                if not cited["shapes"]:
                    tier = "C"
            documents.append(
                {
                    "listing_label": doc.get("listing_label"),
                    "title": doc.get("title"),
                    "release_id": release_id,
                    "coverage": coverage,
                    "catalog_date": doc.get("catalog_date"),
                    "catalog_year": doc.get("catalog_year"),
                    "location": doc.get("location"),
                    "source_url": doc.get("source_url"),
                    "limitations": doc.get("limitations") or "",
                    "shapes": cited["shapes"],
                    "sizes": cited["sizes"],
                    "size_kind": cited["size_kind"],
                    "colors": cited["colors"],
                    "appendages": cited["appendages"],
                    "lights": cited["lights"],
                    "effects": cited["effects"],
                    "bodies": cited["bodies"],
                    "summary_only": summary_only,
                    "verbatim_claims": claims,
                    "identified_later": identified,
                    "physics_paper": physics,
                    "radar_only": radar_only,
                    "family": _family(cited),
                    "tier": tier,
                }
            )
    counts = {
        "documents": len(documents),
        "tier_a": sum(1 for d in documents if d["tier"] == "A"),
        "tier_b": sum(1 for d in documents if d["tier"] == "B"),
        "tier_c": sum(1 for d in documents if d["tier"] == "C"),
        "with_shape": sum(1 for d in documents if d["shapes"]),
        "with_body": sum(1 for d in documents if d["bodies"]),
    }
    return {
        "source": "dashboard/data/release-01.json through release-09.json",
        "rule": "Visual fields come from claims and passages. summary_only is not a drawable attribute.",
        "counts": counts,
        "documents": documents,
    }


def main() -> None:
    catalog = build()
    OUT.write_text(json.dumps(catalog, indent=2) + "\n")
    print(json.dumps(catalog["counts"], indent=2))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
