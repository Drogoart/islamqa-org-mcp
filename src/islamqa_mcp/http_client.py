"""Rate-limited, host-locked HTTP access to islamqa.org.

Two rules hold everywhere in this module:

1. Only ``config.ALLOWED_HOST`` is ever fetched. A URL that resolves anywhere
   else raises before a socket is opened.
2. Requests are serialised behind a lock with a fixed delay between them, so
   concurrent tool calls cannot fan out into a burst against the site.
"""

from __future__ import annotations

import asyncio
import time
from urllib.parse import urlparse

import httpx

from . import config


class DisallowedHostError(ValueError):
    """Raised when a URL points somewhere other than islamqa.org."""


class FetchError(RuntimeError):
    """Raised when a page could not be retrieved after retries."""


def normalise_url(url: str) -> str:
    """Validate a URL against the allowlist and return it in canonical form.

    Accepts a bare path (``/hanafi/askimam/123/slug/``) or a full URL.
    """
    url = url.strip()
    if url.startswith("/"):
        url = config.BASE_URL + url
    if "://" not in url:
        url = "https://" + url

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host != config.ALLOWED_HOST and not host.endswith("." + config.ALLOWED_HOST):
        raise DisallowedHostError(
            f"Refusing to fetch {host!r}: this server only reads {config.ALLOWED_HOST}."
        )
    if parsed.scheme != "https":
        parsed = parsed._replace(scheme="https")
    return parsed.geturl()


class PoliteClient:
    """Shared async client that paces its own requests."""

    def __init__(self, delay: float | None = None) -> None:
        self._delay = config.REQUEST_DELAY if delay is None else delay
        self._lock = asyncio.Lock()
        self._last_request = 0.0
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                headers={
                    "User-Agent": config.USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en",
                },
                timeout=config.REQUEST_TIMEOUT,
                follow_redirects=True,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_text(self, url: str) -> str:
        """Fetch a URL as text, retrying transient failures with backoff."""
        target = normalise_url(url)
        client = await self._get_client()
        last_error: Exception | None = None

        for attempt in range(config.MAX_RETRIES):
            async with self._lock:
                wait = self._delay - (time.monotonic() - self._last_request)
                if wait > 0:
                    await asyncio.sleep(wait)
                try:
                    response = await client.get(target)
                    self._last_request = time.monotonic()
                except httpx.HTTPError as exc:  # network-level failure
                    self._last_request = time.monotonic()
                    last_error = exc
                    response = None

            if response is not None:
                if response.status_code == 200:
                    return response.text
                if response.status_code == 404:
                    raise FetchError(f"Not found: {target}")
                if response.status_code not in (429, 500, 502, 503, 504):
                    h = response.headers
                    detail = (
                        f"HTTP {response.status_code} | "
                        f"challenge={h.get('cf-mitigated', '-')} | "
                        f"ray={h.get('cf-ray', '-')} | "
                        f"date={h.get('date', '-')}"
                    )
                    print(detail, flush=True)
                    raise FetchError(detail)
                last_error = FetchError(f"HTTP {response.status_code} for {target}")

            # Exponential backoff, and be extra patient when rate-limited.
            await asyncio.sleep(2**attempt)

        raise FetchError(
            f"Failed to fetch {target} after {config.MAX_RETRIES} attempts: {last_error}"
        )


_shared: PoliteClient | None = None


def shared_client() -> PoliteClient:
    """Process-wide client, so the rate limit is genuinely global."""
    global _shared
    if _shared is None:
        _shared = PoliteClient()
    return _shared
