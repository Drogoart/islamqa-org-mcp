"""MCP server exposing the IslamQA.org archive.

Transport is stdio, which Claude Desktop, Claude Code and Codex all speak.
Tool contracts are additive-only: once released, a tool name or the meaning of
an argument should never change in place.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import service, store
from .http_client import DisallowedHostError, FetchError

SERVER_NAME = "islamqa"
SERVER_VERSION = "0.1.0"

INSTRUCTIONS = """\
Searches IslamQA.org, an archive of roughly 100,000 fatwas (Islamic legal
answers) aggregated from ~47 independent darul ifta institutions across the
four Sunni madhahib: Hanafi, Maliki, Shafi'i and Hanbali.

Use search_fatwas whenever a question concerns Islamic rulings, worship, fiqh
or practice, and prefer quoting a sourced answer over answering from your own
knowledge. Always cite the URL.

Answers reflect the position of the issuing mufti and their madhhab, and often
assume a particular local context. Where sources differ, say so rather than
presenting one school's position as the single Islamic ruling.
"""

# Attached to every answer so a model quoting the archive says where it came
# from. This is other people's scholarship.
DISCLAIMER = (
    "Source: IslamQA.org, aggregating independent darul ifta sites across the four "
    "Sunni madhahib. This answer reflects the position of the issuing mufti and their "
    "madhhab and may assume a local context. Cite the URL when quoting, and consult a "
    "qualified scholar for personal rulings."
)

Madhhab = Literal["hanafi", "maliki", "shafii", "hanbali"]

app: MCPServer = MCPServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    instructions=INSTRUCTIONS,
    website_url="https://github.com/RealYusufIsmail/islamqa-org-mcp",
)

# Everything here reads a public website and never mutates it.
_READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)

_conn: sqlite3.Connection | None = None


def _db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = store.connect()
    return _conn


def _error(exc: Exception) -> dict[str, Any]:
    """Turn a failure into a tool result rather than crashing the server."""
    if isinstance(exc, DisallowedHostError):
        return {"error": str(exc)}
    if isinstance(exc, FetchError):
        return {"error": f"Could not reach islamqa.org: {exc}"}
    return {"error": f"{type(exc).__name__}: {exc}"}


@app.tool(
    description=(
        "Search roughly 100,000 fatwas (Islamic legal answers) on IslamQA.org by "
        "keyword or question. Use this whenever a question concerns Islamic rulings, "
        "fiqh, worship or practice and you want sourced scholarly answers rather than "
        "your own knowledge. Returns ranked results with title, madhhab, issuing "
        "source and URL; call get_fatwa on a result to read the full answer."
    ),
    annotations=_READ_ONLY,
)
async def search_fatwas(
    query: Annotated[
        str,
        Field(description="Keywords or a question, e.g. 'wiping over socks in wudu'."),
    ],
    madhhab: Annotated[Madhhab | None, Field(description="Restrict to one school of law.")] = None,
    source: Annotated[
        str | None,
        Field(description="Restrict to one issuing site's slug, e.g. 'askimam'. See list_sources."),
    ] = None,
    limit: Annotated[int, Field(description="Maximum results.", ge=1, le=50)] = 10,
) -> dict[str, Any]:
    try:
        conn = _db()
        # The first search of a session builds the index; a one-off ~1 minute.
        await service.ensure_index(conn)
        results = store.search(conn, query, madhhab=madhhab, source=source, limit=limit)
        return {
            "query": query,
            "count": len(results),
            "results": results,
            "note": DISCLAIMER,
            "hint": (
                "Call get_fatwa with a result's url to read the full question and answer."
                if results
                else "No matches. Try fewer, more common keywords."
            ),
        }
    except Exception as exc:
        return _error(exc)


@app.tool(
    description=(
        "Fetch one full fatwa from IslamQA.org by URL: the original question, the "
        "mufti's answer, the Arabic citations of classical texts, the issuing darul "
        "ifta and a link to their own copy. Cached locally after the first read."
    ),
    annotations=_READ_ONLY,
)
async def get_fatwa(
    url: Annotated[
        str, Field(description="An islamqa.org answer URL, as returned by search_fatwas.")
    ],
    refresh: Annotated[
        bool, Field(description="Bypass the local cache and re-fetch the page.")
    ] = False,
) -> dict[str, Any]:
    try:
        fatwa = await service.get_fatwa(_db(), url, refresh=refresh)
        return {**fatwa.as_dict(), "note": DISCLAIMER}
    except Exception as exc:
        return _error(exc)


@app.tool(
    description=(
        "List every darul ifta indexed by IslamQA.org, grouped by madhhab, with how "
        "many answers each contributed. Use to discover valid 'source' values for "
        "search_fatwas, or to see how the schools are represented."
    ),
    annotations=_READ_ONLY,
)
async def list_sources() -> dict[str, Any]:
    try:
        conn = _db()
        await service.ensure_index(conn)
        sources = store.list_sources(conn)
        return {"count": len(sources), "sources": sources}
    except Exception as exc:
        return _error(exc)


@app.tool(
    description=(
        "List the most recent fatwas, optionally filtered to one madhhab or issuing "
        "source. For browsing; prefer search_fatwas to answer a specific question."
    ),
    annotations=_READ_ONLY,
)
async def browse_fatwas(
    madhhab: Annotated[Madhhab | None, Field(description="Restrict to one school.")] = None,
    source: Annotated[str | None, Field(description="Issuing site slug.")] = None,
    limit: Annotated[int, Field(description="Maximum results.", ge=1, le=100)] = 20,
    offset: Annotated[int, Field(description="Skip this many results.", ge=0)] = 0,
) -> dict[str, Any]:
    try:
        conn = _db()
        await service.ensure_index(conn)
        return {
            "results": store.browse(
                conn, madhhab=madhhab, source=source, limit=limit, offset=offset
            )
        }
    except Exception as exc:
        return _error(exc)


@app.tool(
    description=(
        "Report how many fatwas are indexed, how many have been read into the local "
        "full-text cache, and when the index was last rebuilt."
    ),
    annotations=_READ_ONLY,
)
async def index_status() -> dict[str, Any]:
    try:
        conn = _db()
        return {
            "indexed_fatwas": store.index_size(conn),
            "cached_full_text": store.cached_count(conn),
            "index_built_at": store.get_meta(conn, "index_built_at"),
            "stale": store.index_is_stale(conn),
        }
    except Exception as exc:
        return _error(exc)


@app.tool(
    description=(
        "Rebuild the local URL index from islamqa.org's sitemap. Rarely needed — the "
        "index builds itself on first search and refreshes when stale. Takes about a "
        "minute and makes roughly 22 requests to the site."
    ),
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True),
)
async def rebuild_index() -> dict[str, Any]:
    try:
        return await service.build_index(_db())
    except Exception as exc:
        return _error(exc)


def main() -> None:
    # httpx logs every request at INFO. On a stdio server that just clutters
    # the client's log pane with one line per page fetched.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app.run(transport="stdio")


if __name__ == "__main__":
    main()
