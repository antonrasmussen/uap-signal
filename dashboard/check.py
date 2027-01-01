"""Build-time checks for the static reader site."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse

HREF_RE = re.compile(r"""(?:href|src)=["']([^"']+)["']""", re.I)
ID_RE = re.compile(r"""\bid=["']([^"']+)["']""", re.I)
ENTITY_RE = re.compile(r"&(?:nbsp|amp;nbsp);", re.I)
JARGON = ("btnI", "catalog_only", "article_extract", "google.com/search")


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.links: list[str] = []
        self.plate_labels: list[str] = []
        self._in_plate = 0
        self._in_label = 0
        self._label_bits: list[str] = []
        self._plate_has_label = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        mapping = {key: value or "" for key, value in attrs}
        classes = set((mapping.get("class") or "").split())
        if mapping.get("id"):
            self.ids.add(mapping["id"])
        if tag in {"a", "link"} and mapping.get("href"):
            self.links.append(mapping["href"])
        if tag in {"img", "script"} and mapping.get("src"):
            self.links.append(mapping["src"])
        if tag == "article" and "plate-card" in classes:
            self._in_plate += 1
            self._plate_has_label = False
        if self._in_plate and "plate-label" in classes:
            self._in_label += 1
            self._label_bits = []
            self._plate_has_label = True

    def handle_endtag(self, tag: str) -> None:
        if self._in_label and tag in {"p", "span", "div"}:
            self.plate_labels.append("".join(self._label_bits).strip())
            self._in_label = 0
            self._label_bits = []
        if tag == "article" and self._in_plate:
            if not self._plate_has_label:
                self.plate_labels.append("")
            self._in_plate -= 1

    def handle_data(self, data: str) -> None:
        if self._in_label:
            self._label_bits.append(data)


def _html_files(dash: Path) -> list[Path]:
    return sorted(path for path in dash.rglob("*.html") if path.is_file())


def check_site(dash: Path) -> list[str]:
    errors: list[str] = []
    pages = {path.resolve(): path for path in _html_files(dash)}
    parsed: dict[Path, _Collector] = {}
    for path in pages.values():
        text = path.read_text(encoding="utf-8")
        collector = _Collector()
        collector.feed(text)
        parsed[path.resolve()] = collector
        if ENTITY_RE.search(text):
            errors.append(f"{path.relative_to(dash)}: raw HTML entity")
        for token in JARGON:
            if token in text:
                errors.append(f"{path.relative_to(dash)}: leaked jargon {token}")
        if "Exploratory research" in text and "does not alter case findings" not in text:
            errors.append(f"{path.relative_to(dash)}: research page missing the case-finding notice")
        if path.name == "reconstructions.html":
            if not collector.plate_labels:
                errors.append("reconstructions.html: missing plate cards")
            for index, label in enumerate(collector.plate_labels, start=1):
                if "Hypothetical reconstruction" not in label:
                    errors.append(
                        f"reconstructions.html: plate {index} is missing a visible hypothetical-reconstruction caption"
                    )

    for path in pages.values():
        text = path.read_text(encoding="utf-8")
        found = ID_RE.findall(text)
        duplicates = sorted({ident for ident in found if found.count(ident) > 1})
        for ident in duplicates:
            errors.append(f"{path.relative_to(dash)}: duplicate id {ident}")
        lowered = text.lower()
        if "status: draft" in lowered or "assistant-prepared draft" in lowered:
            errors.append(f"{path.relative_to(dash)}: unpublished draft text")
    for path, collector in parsed.items():
        for link in collector.links:
            if link.startswith(("http://", "https://", "mailto:", "#")):
                if link.startswith("#"):
                    target_id = unquote(link[1:])
                    if target_id and target_id not in collector.ids:
                        errors.append(f"{path.relative_to(dash)}: missing anchor {link}")
                continue
            parsed_url = urlparse(link)
            if parsed_url.scheme:
                continue
            target = (path.parent / unquote(parsed_url.path)).resolve()
            if parsed_url.path.endswith("/") or not parsed_url.path:
                continue
            if not target.exists():
                errors.append(f"{path.relative_to(dash)}: broken link {link}")
                continue
            if parsed_url.fragment and target.suffix == ".html":
                other = parsed.get(target)
                if other and parsed_url.fragment not in other.ids:
                    errors.append(f"{path.relative_to(dash)}: missing anchor {link}")
    return errors


def main() -> None:
    dash = Path(__file__).resolve().parent
    errors = check_site(dash)
    if errors:
        raise SystemExit("\n".join(errors))
    print("site check passed")


if __name__ == "__main__":
    main()
