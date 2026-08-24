from __future__ import annotations

import sqlite3

from islamqa_mcp import store
from islamqa_mcp.models import Fatwa, FatwaRef


def _ref(post_id: int, title: str, *, madhhab: str = "hanafi", source: str = "askimam") -> FatwaRef:
    slug = title.lower().replace(" ", "-")
    return FatwaRef(
        url=f"https://islamqa.org/{madhhab}/{source}/{post_id}/{slug}/",
        post_id=post_id,
        madhhab=madhhab,
        source=source,
        slug=slug,
        title=title,
    )


class TestEscapeFts:
    def test_quotes_words_and_prefixes_the_last(self) -> None:
        assert store.escape_fts("wudu socks") == '"wudu" "socks"*'

    def test_strips_fts_operators_so_they_are_not_syntax(self) -> None:
        # Would be an FTS5 syntax error if passed through raw.
        assert store.escape_fts('wudu (masah) "x"') == '"wudu" "masah" "x"*'

    def test_empty_query_yields_empty_match(self) -> None:
        assert store.escape_fts("   ()  ") == ""


class TestSearch:
    def test_finds_by_title(self, db: sqlite3.Connection) -> None:
        store.upsert_refs(db, [_ref(1, "Wiping over socks"), _ref(2, "Zakat on gold")])
        results = store.search(db, "socks")
        assert len(results) == 1
        assert results[0]["id"] == 1
        assert results[0]["full_text_indexed"] is False

    def test_punctuation_in_query_does_not_error(self, db: sqlite3.Connection) -> None:
        store.upsert_refs(db, [_ref(1, "Wiping over socks")])
        assert store.search(db, "socks (masah)?") == store.search(db, "socks masah")

    def test_filters_by_madhhab_and_source(self, db: sqlite3.Connection) -> None:
        store.upsert_refs(
            db,
            [
                _ref(1, "Prayer times"),
                _ref(2, "Prayer times", madhhab="shafii", source="qibla"),
            ],
        )
        assert len(store.search(db, "prayer")) == 2
        assert len(store.search(db, "prayer", madhhab="shafii")) == 1
        assert len(store.search(db, "prayer", source="askimam")) == 1

    def test_empty_query_returns_nothing(self, db: sqlite3.Connection) -> None:
        store.upsert_refs(db, [_ref(1, "Wiping over socks")])
        assert store.search(db, "()") == []

    def test_full_text_becomes_searchable_after_caching(self, db: sqlite3.Connection) -> None:
        ref = _ref(1, "Wiping over socks")
        store.upsert_refs(db, [ref])
        # A word that appears only in the body, not the title.
        assert store.search(db, "flatulence") == []

        store.put_cached(
            db,
            Fatwa(
                url=ref.url,
                post_id=1,
                title="Wiping over socks",
                madhhab="hanafi",
                source="askimam",
                question="Does flatulence break wudu?",
                answer="Yes, it does.",
            ),
        )
        results = store.search(db, "flatulence")
        assert len(results) == 1
        assert results[0]["full_text_indexed"] is True


class TestRefs:
    def test_verified_titles_are_not_clobbered_by_slug_titles(self, db: sqlite3.Connection) -> None:
        ref = _ref(1, "can i wipe over socks")
        store.upsert_refs(db, [ref])
        store.set_verified_title(db, ref.url, "Can I wipe (make Masah) over socks?")

        store.upsert_refs(db, [ref])  # a later sitemap rebuild
        row = db.execute("SELECT title FROM fatwa WHERE url = ?", (ref.url,)).fetchone()
        assert row["title"] == "Can I wipe (make Masah) over socks?"

    def test_reindexing_does_not_duplicate_fts_rows(self, db: sqlite3.Connection) -> None:
        refs = [_ref(1, "Wiping over socks")]
        store.upsert_refs(db, refs)
        store.upsert_refs(db, refs)
        store.upsert_refs(db, refs)
        assert len(store.search(db, "socks")) == 1

    def test_list_sources_counts_per_site(self, db: sqlite3.Connection) -> None:
        store.upsert_refs(
            db,
            [
                _ref(1, "A"),
                _ref(2, "B"),
                _ref(3, "C", madhhab="shafii", source="qibla"),
            ],
        )
        by_source = {s["source"]: s["answers"] for s in store.list_sources(db)}
        assert by_source == {"askimam": 2, "qibla": 1}

    def test_browse_is_newest_first(self, db: sqlite3.Connection) -> None:
        store.upsert_refs(db, [_ref(1, "Old"), _ref(9, "New")])
        assert [r["id"] for r in store.browse(db)] == [9, 1]


class TestCache:
    def test_round_trips_a_fatwa(self, db: sqlite3.Connection) -> None:
        ref = _ref(1, "Wiping over socks")
        fatwa = Fatwa(
            url=ref.url,
            post_id=1,
            title="Wiping over socks",
            madhhab="hanafi",
            source="askimam",
            question="Q?",
            answer="A.",
            topics=["Wudu", "masah"],
            citations=["الأصل للشيباني"],
            attribution="This answer was collected from Askimam.org.",
        )
        store.put_cached(db, fatwa)

        got = store.get_cached(db, ref.url)
        assert got is not None
        assert got.topics == ["Wudu", "masah"]
        assert got.citations == ["الأصل للشيباني"]
        assert got.attribution == fatwa.attribution

    def test_miss_returns_none(self, db: sqlite3.Connection) -> None:
        assert store.get_cached(db, "https://islamqa.org/hanafi/askimam/1/x/") is None
