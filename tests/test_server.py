"""Tool-contract tests.

These call the tool functions directly with a temporary database and a stubbed
network, so the suite never touches islamqa.org.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from islamqa_mcp import server, service, store
from islamqa_mcp.models import FatwaRef


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch, db: sqlite3.Connection) -> sqlite3.Connection:
    """Point the server at a temp DB and pretend the index is already built."""
    monkeypatch.setattr(server, "_conn", db)
    monkeypatch.setattr(server, "_db", lambda: db)

    async def no_rebuild(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr(service, "ensure_index", no_rebuild)

    store.upsert_refs(
        db,
        [
            FatwaRef(
                url="https://islamqa.org/hanafi/askimam/1/wiping-over-socks/",
                post_id=1,
                madhhab="hanafi",
                source="askimam",
                slug="wiping-over-socks",
                title="Wiping over socks",
            ),
            FatwaRef(
                url="https://islamqa.org/shafii/qibla-shafii/2/zakat-on-gold/",
                post_id=2,
                madhhab="shafii",
                source="qibla-shafii",
                slug="zakat-on-gold",
                title="Zakat on gold",
            ),
        ],
    )
    return db


class TestToolRegistration:
    async def test_all_tools_are_registered(self) -> None:
        names = {t.name for t in await server.app.list_tools()}
        assert names == {
            "search_fatwas",
            "get_fatwa",
            "list_sources",
            "browse_fatwas",
            "index_status",
            "rebuild_index",
        }

    async def test_every_tool_is_described(self) -> None:
        """A tool with a thin description is a tool the model will misuse."""
        for tool in await server.app.list_tools():
            assert tool.description and len(tool.description) > 60, tool.name

    async def test_read_only_tools_are_marked_read_only(self) -> None:
        by_name = {t.name: t for t in await server.app.list_tools()}
        for name in ("search_fatwas", "get_fatwa", "list_sources", "browse_fatwas"):
            assert by_name[name].annotations is not None
            assert by_name[name].annotations.read_only_hint is True


class TestSearchFatwas:
    async def test_returns_results_with_attribution(self, wired: sqlite3.Connection) -> None:
        out = await server.search_fatwas("socks")
        assert out["count"] == 1
        assert out["results"][0]["title"] == "Wiping over socks"
        assert "IslamQA.org" in out["note"]

    async def test_filters_by_madhhab(self, wired: sqlite3.Connection) -> None:
        assert (await server.search_fatwas("zakat", madhhab="shafii"))["count"] == 1
        assert (await server.search_fatwas("zakat", madhhab="hanafi"))["count"] == 0

    async def test_no_matches_is_not_an_error(self, wired: sqlite3.Connection) -> None:
        out = await server.search_fatwas("xyzzy")
        assert out["count"] == 0
        assert "error" not in out
        assert "Try fewer" in out["hint"]


class TestGetFatwa:
    async def test_rejects_a_non_islamqa_url(self, wired: sqlite3.Connection) -> None:
        """The host allowlist must surface as a tool error, not an exception."""
        out = await server.get_fatwa("https://evil.com/x")
        assert "error" in out
        assert "only reads islamqa.org" in out["error"]

    async def test_serves_from_cache_without_network(
        self, wired: sqlite3.Connection, answer_html: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from islamqa_mcp import parser

        url = "https://islamqa.org/hanafi/askimam/127638/can-i-wipe-make-masah-over-the-new-socks/"
        store.put_cached(wired, parser.parse_fatwa(answer_html, url))

        async def explode(*_: Any, **__: Any) -> str:
            raise AssertionError("cache miss: should not have hit the network")

        monkeypatch.setattr("islamqa_mcp.http_client.PoliteClient.get_text", explode)

        out = await server.get_fatwa(url)
        assert out["title"] == "Can I wipe (make Masah) over the new socks?"
        assert out["citations"]
        assert "IslamQA.org" in out["note"]


class TestOtherTools:
    async def test_list_sources_groups_by_site(self, wired: sqlite3.Connection) -> None:
        out = await server.list_sources()
        assert out["count"] == 2
        assert {s["source"] for s in out["sources"]} == {"askimam", "qibla-shafii"}

    async def test_browse_is_newest_first(self, wired: sqlite3.Connection) -> None:
        assert [r["id"] for r in (await server.browse_fatwas())["results"]] == [2, 1]

    async def test_index_status_reports_counts(self, wired: sqlite3.Connection) -> None:
        out = await server.index_status()
        assert out["indexed_fatwas"] == 2
        assert out["cached_full_text"] == 0


class TestChatGPTTools:
    """OpenAI fixes the shape of `search` and `fetch`. ChatGPT rejects a
    connector without them (outside Developer Mode), and builds citations only
    when every result carries a non-empty `url` — so these assertions are the
    contract, not style preferences."""

    async def test_search_returns_results_with_id_title_url(
        self, wired: sqlite3.Connection
    ) -> None:
        out = await server.search("socks")
        assert set(out) == {"results"}
        for result in out["results"]:
            assert set(result) == {"id", "title", "url"}
            assert all(isinstance(v, str) and v for v in result.values())

    async def test_search_title_names_the_madhhab(self, wired: sqlite3.Connection) -> None:
        """ChatGPT shows the title in the citation, so it has to carry the
        school — a fatwa without one is misleading."""
        out = await server.search("socks")
        assert "Hanafi" in out["results"][0]["title"]

    async def test_search_degrades_to_empty_rather_than_erroring(
        self, wired: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*_: Any, **__: Any) -> None:
            raise RuntimeError("index exploded")

        monkeypatch.setattr(store, "search", boom)
        assert await server.search("socks") == {"results": []}

    async def test_fetch_returns_the_required_fields(
        self, wired: sqlite3.Connection, answer_html: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from islamqa_mcp import parser

        url = "https://islamqa.org/hanafi/askimam/127638/can-i-wipe-make-masah-over-the-new-socks/"
        store.put_cached(wired, parser.parse_fatwa(answer_html, url))

        async def explode(*_: Any, **__: Any) -> str:
            raise AssertionError("should have been served from cache")

        monkeypatch.setattr("islamqa_mcp.http_client.PoliteClient.get_text", explode)

        out = await server.fetch(url)
        assert {"id", "title", "text", "url"} <= set(out)
        assert out["id"] == url and out["url"] == url
        assert "QUESTION" in out["text"] and "ANSWER" in out["text"]
        assert out["metadata"]["madhhab"] == "hanafi"

    async def test_fetch_text_carries_the_disclaimer(
        self, wired: sqlite3.Connection, answer_html: str
    ) -> None:
        from islamqa_mcp import parser

        url = "https://islamqa.org/hanafi/askimam/127638/can-i-wipe-make-masah-over-the-new-socks/"
        store.put_cached(wired, parser.parse_fatwa(answer_html, url))
        out = await server.fetch(url)
        assert "IslamQA.org" in out["text"]

    async def test_id_round_trips_from_search_into_fetch(
        self, wired: sqlite3.Connection, answer_html: str
    ) -> None:
        from islamqa_mcp import parser

        url = "https://islamqa.org/hanafi/askimam/127638/can-i-wipe-make-masah-over-the-new-socks/"
        store.put_cached(wired, parser.parse_fatwa(answer_html, url))

        hit = next(r for r in (await server.search("masah"))["results"] if r["id"] == url)
        assert (await server.fetch(hit["id"]))["url"] == url

    async def test_not_registered_for_stdio_clients(self) -> None:
        """Claude and Codex get search_fatwas; adding a weaker `search` alias
        to their tool list would only invite them to use the worse one."""
        assert {t.name for t in await server.app.list_tools()}.isdisjoint({"search", "fetch"})


class TestPackaging:
    def test_version_is_consistent(self) -> None:
        import islamqa_mcp

        pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
        assert f'version = "{islamqa_mcp.__version__}"' in pyproject
        assert islamqa_mcp.__version__ == server.SERVER_VERSION
