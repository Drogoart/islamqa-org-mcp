"""MCP server exposing the IslamQA.org archive.

Transport is stdio, which Claude Desktop, Claude Code and Codex all speak.
Tool contracts are additive-only: once released, a tool name or the meaning of
an argument should never change in place.
"""

from __future__ import annotations

import argparse
import logging
import os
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


# ---------------------------------------------------------------------------
# ChatGPT compatibility
#
# ChatGPT rejects any MCP server that doesn't expose tools literally named
# `search` and `fetch` unless the user has Developer Mode on, and its Deep
# Research mode only ever calls those two. Their contract is fixed by OpenAI:
#
#   search(query) -> {"results": [{"id", "title", "url"}]}
#   fetch(id)     -> {"id", "title", "text", "url", "metadata"}
#
# `url` must be a non-empty string or ChatGPT won't build a citation.
#
# These are thin adapters over search_fatwas / get_fatwa, and are registered
# only when serving over HTTP. Adding two lower-fidelity aliases to the stdio
# tool list would just give Claude and Codex a worse way to do what
# search_fatwas already does better.
# ---------------------------------------------------------------------------


async def search(query: str) -> dict[str, Any]:
    """Search Islamic legal answers (fatwas) on IslamQA.org.

    Returns a list of matching fatwas. Use `fetch` with a result's id to read
    the full question and answer.
    """
    try:
        conn = _db()
        await service.ensure_index(conn)
        hits = store.search(conn, query, limit=20)
        return {
            "results": [
                {
                    "id": hit["url"],  # the URL is a stable id and a citation
                    # ChatGPT shows this in the citation, so the school has to
                    # be visible: a fatwa without one reads as universal.
                    "title": f"{hit['title']} ({str(hit['madhhab']).title()} — {hit['source']})",
                    "url": hit["url"],
                }
                for hit in hits
            ]
        }
    except Exception:
        # ChatGPT surfaces a tool error as a dead end; an empty result set at
        # least lets it say it found nothing.
        return {"results": []}


async def fetch(id: str) -> dict[str, Any]:
    """Retrieve the full text of one fatwa by its id, as returned by `search`."""
    fatwa = await service.get_fatwa(_db(), id)
    parts = [f"QUESTION\n{fatwa.question}\n" if fatwa.question else "", f"ANSWER\n{fatwa.answer}"]
    if fatwa.citations:
        parts.append("\nSOURCE CITATIONS\n" + "\n".join(fatwa.citations))
    if fatwa.attribution:
        parts.append(f"\n{fatwa.attribution}")
    parts.append(f"\n{DISCLAIMER}")

    return {
        "id": fatwa.url,
        "title": fatwa.title,
        "text": "\n".join(p for p in parts if p),
        "url": fatwa.url,
        "metadata": {
            "madhhab": fatwa.madhhab,
            "source": fatwa.source,
            "published": fatwa.published or "",
            "topics": ", ".join(fatwa.topics),
            "original_source_url": fatwa.original_source_url or "",
        },
    }


def register_chatgpt_tools() -> None:
    """Expose the OpenAI-mandated `search` / `fetch` pair."""
    app.add_tool(search, annotations=_READ_ONLY)
    app.add_tool(fetch, annotations=_READ_ONLY)


def main() -> None:
    # httpx logs every request at INFO. On a stdio server that just clutters
    # the client's log pane with one line per page fetched.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    parser = argparse.ArgumentParser(prog="islamqa-mcp", description=__doc__)
    parser.add_argument(
        "--transport",
        default=os.environ.get("ISLAMQA_TRANSPORT", "stdio"),
        choices=["stdio", "streamable-http", "sse"],
        help="stdio for Claude Desktop/Code and Codex; streamable-http to host "
        "it for ChatGPT or another remote client.",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("ISLAMQA_HOST", "127.0.0.1"),
        help="HTTP bind address. Use 0.0.0.0 in a container.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8000")),
        help="HTTP port. Defaults to $PORT, which most hosts set for you.",
    )
    args = parser.parse_args()

    if args.transport == "stdio":
        app.run(transport="stdio")
        return

    register_chatgpt_tools()
    app.run(transport=args.transport, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
