"""The operations behind the MCP tools: index, fetch, search, browse.

Kept free of MCP types so it can be driven from the CLI and tests too.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

from . import parser, store
from .config import SITEMAP_INDEX
from .http_client import PoliteClient, normalise_url, shared_client
from .models import Fatwa

ProgressFn = Callable[[str], None]


async def build_index(
    conn: sqlite3.Connection,
    client: PoliteClient | None = None,
    *,
    on_progress: ProgressFn | None = None,
) -> dict[str, object]:
    """Walk the sitemap index and record every answer URL.

    This is the one bulk operation against the site: roughly 20 XML requests,
    paced by the shared rate limiter. It stores URLs and slug-derived titles
    only — no answer bodies are downloaded here.
    """
    client = client or shared_client()

    def report(message: str) -> None:
        if on_progress:
            on_progress(message)

    report("Fetching sitemap index…")
    sitemaps = parser.parse_sitemap_index(await client.get_text(SITEMAP_INDEX))
    report(f"{len(sitemaps)} sitemaps to read.")

    total = 0
    skipped = 0
    for i, sitemap_url in enumerate(sitemaps, 1):
        xml = await client.get_text(sitemap_url)
        refs = []
        for url, lastmod in parser.parse_sitemap(xml):
            ref = parser.ref_from_url(url, lastmod)
            if ref is None:
                skipped += 1  # category page, /about/, etc.
                continue
            refs.append(ref)
        total += store.upsert_refs(conn, refs)
        report(f"[{i}/{len(sitemaps)}] {len(refs)} answers ({total} total)")

    store.set_meta(conn, "index_built_at", datetime.now(UTC).isoformat())
    return {
        "indexed": store.index_size(conn),
        "added_or_updated": total,
        "non_answer_urls_skipped": skipped,
        "sitemaps_read": len(sitemaps),
    }


async def ensure_index(
    conn: sqlite3.Connection,
    client: PoliteClient | None = None,
    *,
    on_progress: ProgressFn | None = None,
) -> bool:
    """Build the index if it is missing or stale. Returns True if it rebuilt."""
    if not store.index_is_stale(conn):
        return False
    await build_index(conn, client, on_progress=on_progress)
    return True


async def get_fatwa(
    conn: sqlite3.Connection,
    url: str,
    client: PoliteClient | None = None,
    *,
    refresh: bool = False,
) -> Fatwa:
    """Return a full answer, from cache when possible.

    Fetching also upgrades the search index for this answer from title-only to
    full text, so repeated use of the server steadily improves search.
    """
    url = normalise_url(url)
    client = client or shared_client()

    if not refresh:
        cached = store.get_cached(conn, url)
        if cached is not None:
            return cached

    fatwa = parser.parse_fatwa(await client.get_text(url), url)
    store.put_cached(conn, fatwa)
    return fatwa


async def refresh_listing(
    conn: sqlite3.Connection,
    madhhab: str,
    source: str,
    client: PoliteClient | None = None,
    *,
    pages: int = 1,
) -> dict[str, object]:
    """Read a source's archive pages to pick up real titles and new answers.

    Sitemap slugs lose punctuation and capitalisation; listing pages carry the
    titles as written, which measurably improves search quality.
    """
    client = client or shared_client()
    base = f"https://islamqa.org/category/{madhhab.lower()}/{source.lower()}/"
    found = 0
    for page in range(1, max(1, pages) + 1):
        url = base if page == 1 else f"{base}page/{page}/"
        refs = parser.parse_listing(await client.get_text(url))
        if not refs:
            break
        store.upsert_refs(conn, refs)
        for ref in refs:
            store.set_verified_title(conn, ref.url, ref.title)
        found += len(refs)
    return {"source": source, "madhhab": madhhab, "titles_updated": found}
