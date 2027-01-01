"""Shared site navigation. Standard library only."""

from __future__ import annotations

import html

NAV = (
    ("index.html", "Home"),
    ("reading-room.html", "Reading Room"),
    ("how-this-works.html", "How this works"),
    ("reconstructions.html", "Gallery"),
    ("data.html", "Data"),
    ("search.html", "Search"),
)

RESEARCH_NAV = (
    ("reading-room.html", "Reading Room"),
    ("library.html", "Library"),
    ("research-methodology.html", "Methodology"),
    ("papers.html", "Papers"),
    ("field-notes.html", "Field notes"),
    ("phenomenology.html", "Phenomenology"),
    ("hypotheses.html", "Hypotheses"),
    ("connections.html", "Connections"),
)


def site_nav(prefix: str = "") -> str:
    return "".join(
        f'<a href="{html.escape(prefix + href, quote=True)}">{html.escape(label)}</a>'
        for href, label in NAV
    )


def research_nav(prefix: str = "", current: str = "") -> str:
    links = []
    for href, label in RESEARCH_NAV:
        current_attr = ' aria-current="page"' if href == current else ""
        links.append(
            f'<a href="{html.escape(prefix + href, quote=True)}"{current_attr}>{html.escape(label)}</a>'
        )
    return '<nav class="research-nav" aria-label="Reading Room">' + "".join(links) + "</nav>"
