"""HTTP utilities with retries and sane defaults."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; uap-signal/0.1; "
        "+https://github.com/antonrasmussen/uap-signal)"
    ),
    "Accept": "text/html,application/xhtml+xml,application/pdf,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

UrlAllowed = Callable[[str], bool]
MAX_REDIRECTS = 10


def get_text(url: str, timeout_seconds: int = 30) -> str:
    last_error: Exception | None = None
    for _attempt in range(3):
        try:
            with httpx.Client(timeout=timeout_seconds, headers=DEFAULT_HEADERS, follow_redirects=True) as client:
                response = client.get(url)
                response.raise_for_status()
                return response.text
        except httpx.HTTPError as exc:
            last_error = exc
    assert last_error is not None
    raise last_error


@dataclass
class FetchResult:
    """Everything observed about one HTTP fetch, including failures (nothing is raised for HTTP errors)."""

    url: str
    final_url: str | None = None
    status: int | None = None
    content_type: str = ""
    body: bytes = b""
    error: str | None = None

    @property
    def byte_length(self) -> int:
        return len(self.body)

    @property
    def sha256(self) -> str | None:
        return hashlib.sha256(self.body).hexdigest() if self.body else None


def fetch_response(
    url: str,
    timeout_seconds: int = 45,
    *,
    allow_url: UrlAllowed | None = None,
    max_redirects: int = MAX_REDIRECTS,
) -> FetchResult:
    """GET ``url`` and report status, content type, and bytes. Retries only transport errors, never 4xx/5xx.

    When ``allow_url`` is set, redirects are walked manually and each hop (including the first URL) must pass
    that check. A hop that fails the check returns an error result without fetching it, so document acquisition
    can fall through to archive OCR or the catalog. News fetchers leave ``allow_url`` unset and follow redirects.
    """
    if allow_url is not None and not allow_url(url):
        return FetchResult(url=url, error="url_not_allowlisted")

    last_error: str | None = None
    for _attempt in range(2):
        try:
            if allow_url is None:
                with httpx.Client(timeout=timeout_seconds, headers=DEFAULT_HEADERS, follow_redirects=True) as client:
                    response = client.get(url)
                return FetchResult(
                    url=url,
                    final_url=str(response.url),
                    status=response.status_code,
                    content_type=response.headers.get("content-type", ""),
                    body=response.content,
                )
            return _fetch_with_allowlisted_redirects(
                url, timeout_seconds=timeout_seconds, allow_url=allow_url, max_redirects=max_redirects
            )
        except httpx.HTTPError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
    return FetchResult(url=url, error=last_error)


def _fetch_with_allowlisted_redirects(
    url: str,
    *,
    timeout_seconds: int,
    allow_url: UrlAllowed,
    max_redirects: int,
) -> FetchResult:
    current = url
    with httpx.Client(timeout=timeout_seconds, headers=DEFAULT_HEADERS, follow_redirects=False) as client:
        for _hop in range(max_redirects + 1):
            if not allow_url(current):
                return FetchResult(url=url, final_url=current, error="redirect_not_allowlisted")
            response = client.get(current)
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    return FetchResult(
                        url=url,
                        final_url=current,
                        status=response.status_code,
                        content_type=response.headers.get("content-type", ""),
                        body=response.content,
                        error="redirect_missing_location",
                    )
                current = urljoin(current, location)
                continue
            return FetchResult(
                url=url,
                final_url=str(response.url) if response.url else current,
                status=response.status_code,
                content_type=response.headers.get("content-type", ""),
                body=response.content,
            )
    return FetchResult(url=url, final_url=current, error="too_many_redirects")


def get_bytes(url: str, timeout_seconds: int = 30) -> bytes:
    last_error: Exception | None = None
    for _attempt in range(3):
        try:
            with httpx.Client(timeout=timeout_seconds, headers=DEFAULT_HEADERS, follow_redirects=True) as client:
                response = client.get(url)
                response.raise_for_status()
                return response.content
        except httpx.HTTPError as exc:
            last_error = exc
    assert last_error is not None
    raise last_error
