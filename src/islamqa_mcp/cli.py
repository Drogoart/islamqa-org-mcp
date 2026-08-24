"""Command line access to the same operations the MCP tools expose.

Useful for building the index ahead of time, and for checking that parsing
still works after the site changes its template.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from . import config, service, store
from .http_client import shared_client


async def _run(args: argparse.Namespace) -> int:
    conn = store.connect()

    if args.command == "index":
        result = await service.build_index(conn, on_progress=lambda m: print(m, file=sys.stderr))
        print(json.dumps(result, indent=2))

    elif args.command == "search":
        await service.ensure_index(conn, on_progress=lambda m: print(m, file=sys.stderr))
        results = store.search(
            conn, args.query, madhhab=args.madhhab, source=args.source, limit=args.limit
        )
        if not results:
            print("No matches.")
        for r in results:
            print(f"\n{r['title']}\n  {r['madhhab']}/{r['source']}  {r['url']}")
            if r["excerpt"]:
                print(f"  {r['excerpt']}")

    elif args.command == "get":
        fatwa = await service.get_fatwa(conn, args.url, refresh=args.refresh)
        if args.json:
            print(json.dumps(fatwa.as_dict(), indent=2, ensure_ascii=False))
        else:
            print(f"{fatwa.title}\n{'=' * len(fatwa.title)}")
            print(f"{fatwa.madhhab}/{fatwa.source} — {fatwa.url}\n")
            print(f"QUESTION\n{fatwa.question}\n\nANSWER\n{fatwa.answer}")
            if fatwa.citations:
                print(f"\nCITATIONS ({len(fatwa.citations)})")
                for c in fatwa.citations:
                    print(f"  {c}")
            if fatwa.attribution:
                print(f"\n{fatwa.attribution}")

    elif args.command == "sources":
        await service.ensure_index(conn, on_progress=lambda m: print(m, file=sys.stderr))
        for s in store.list_sources(conn):
            print(f"{s['madhhab']:<10} {s['source']:<28} {s['answers']:>7}")

    elif args.command == "status":
        print(
            json.dumps(
                {
                    "indexed_fatwas": store.index_size(conn),
                    "cached_full_text": store.cached_count(conn),
                    "index_built_at": store.get_meta(conn, "index_built_at"),
                    "stale": store.index_is_stale(conn),
                    "database": str(config.db_path()),
                },
                indent=2,
            )
        )

    await shared_client().close()
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="islamqa", description="Query the IslamQA.org archive from the terminal."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("index", help="build the URL index from the sitemap")
    sub.add_parser("status", help="show index and cache statistics")
    sub.add_parser("sources", help="list indexed darul ifta sites")

    s = sub.add_parser("search", help="search the archive")
    s.add_argument("query")
    s.add_argument("--madhhab", choices=["hanafi", "maliki", "shafii", "hanbali"])
    s.add_argument("--source")
    s.add_argument("--limit", type=int, default=10)

    g = sub.add_parser("get", help="fetch one fatwa by URL")
    g.add_argument("url")
    g.add_argument("--refresh", action="store_true", help="bypass the cache")
    g.add_argument("--json", action="store_true", help="emit JSON")

    raise SystemExit(asyncio.run(_run(parser.parse_args())))


if __name__ == "__main__":
    main()
