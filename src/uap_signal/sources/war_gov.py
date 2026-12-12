"""war.gov/ufo source fetcher (currently inaccessible via httpx — Akamai CDN blocks automated requests)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from uap_signal.documents import Acquirer, apply_acquisition
from uap_signal.http import get_text
from uap_signal.models import ContentType, Release, SourceTrust
from uap_signal.security import is_allowed_source_url

BASE_URL = "https://www.war.gov/ufo"


def fetch(target_date: date, extract_content: bool = True) -> list[Release]:
    html = get_text(BASE_URL)
    soup = BeautifulSoup(html, "html.parser")
    releases: list[Release] = []
    acquirer = Acquirer(use_mirror=False) if extract_content else None
    for anchor in soup.select("a[href]"):
        href = anchor.get("href", "")
        title = anchor.get_text(strip=True) or "Untitled war.gov item"
        if not href:
            continue
        full_url = urljoin(BASE_URL, href)
        if not full_url.lower().endswith(".pdf"):
            continue
        if not is_allowed_source_url(full_url):
            continue

        release = Release(
            url=full_url,
            title=title,
            source_name="war_gov",
            source_trust=SourceTrust.OFFICIAL,
            content_type=ContentType.PDF,
            first_seen_date=target_date.isoformat(),
            published_date=datetime.now(UTC).date().isoformat(),
            metadata={"parent_url": BASE_URL},
        )
        if acquirer is not None:
            # Records HTTP status, content type, bytes, page coverage; a 403/HTML block page is NOT document text.
            apply_acquisition(release, acquirer.acquire(release))
        releases.append(release)
    return releases
