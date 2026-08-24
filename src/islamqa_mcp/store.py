"""SQLite storage: the answer index, the full-text cache, and search over both."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import config
from .models import Fatwa, FatwaRef

_SCHEMA = Path(__file__).parent / "db" / "schema.sql"

# FTS5 reads these as operators; someone asking about "wudu (masah)" should
# get results, not a syntax error.
_FTS_SPECIALS = re.compile(r'["\'(){}\[\]^*:~-]')


def _now() -> str:
    return datetime.now(UTC).isoformat()


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open the database, creating the schema on first use."""
    conn = sqlite3.connect(path or config.db_path())
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA.read_text())
    return conn


def escape_fts(query: str) -> str:
    """Make an arbitrary user phrase safe for an FTS5 MATCH.

    Each word becomes a quoted token so punctuation cannot be read as an
    operator, and the last word gets a ``*`` for prefix matching.
    """
    words = [w for w in _FTS_SPECIALS.sub(" ", query).split() if w]
    if not words:
        return ""
    tokens = [f'"{w}"' for w in words[:-1]]
    tokens.append(f'"{words[-1]}"*')
    return " ".join(tokens)


# --------------------------------------------------------------------------
# Index
# --------------------------------------------------------------------------


def upsert_refs(conn: sqlite3.Connection, refs: Iterable[FatwaRef]) -> int:
    """Insert or update answer references from the sitemap or a listing page.

    A verified title is never replaced by a slug-derived one, and an existing
    answer body is left untouched.
    """
    rows = [(r.url, r.post_id, r.madhhab, r.source, r.slug, r.title, r.lastmod) for r in refs]
    if not rows:
        return 0
    conn.executemany(
        """
        INSERT INTO fatwa (url, post_id, madhhab, source, slug, title, lastmod)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (url) DO UPDATE SET
            lastmod = excluded.lastmod,
            title   = CASE WHEN fatwa.title_verified = 1
                           THEN fatwa.title ELSE excluded.title END
        """,
        rows,
    )
    conn.commit()
    return len(rows)


def set_verified_title(conn: sqlite3.Connection, url: str, title: str) -> None:
    """Record a real title from a listing or answer page."""
    conn.execute("UPDATE fatwa SET title = ?, title_verified = 1 WHERE url = ?", (title, url))
    conn.commit()


def index_size(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM fatwa").fetchone()[0])


def cached_count(conn: sqlite3.Connection) -> int:
    return int(
        conn.execute("SELECT COUNT(*) FROM fatwa WHERE fetched_at IS NOT NULL").fetchone()[0]
    )


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()


def index_is_stale(conn: sqlite3.Connection) -> bool:
    built = get_meta(conn, "index_built_at")
    if not built or index_size(conn) == 0:
        return True
    try:
        age = datetime.now(UTC) - datetime.fromisoformat(built)
    except ValueError:
        return True
    return age > timedelta(days=config.INDEX_TTL_DAYS)


# --------------------------------------------------------------------------
# Full text
# --------------------------------------------------------------------------


def _to_fatwa(row: sqlite3.Row) -> Fatwa:
    return Fatwa(
        url=row["url"],
        post_id=row["post_id"],
        title=row["title"],
        madhhab=row["madhhab"],
        source=row["source"],
        question=row["question"],
        answer=row["answer"],
        published=row["published"],
        modified=row["modified"],
        topics=json.loads(row["topics"]),
        citations=json.loads(row["citations"]),
        attribution=row["attribution"],
        original_source_url=row["original_source_url"],
    )


def get_cached(conn: sqlite3.Connection, url: str) -> Fatwa | None:
    """Return a stored answer if it has been read and is still within its TTL."""
    row = conn.execute(
        "SELECT * FROM fatwa WHERE url = ? AND fetched_at IS NOT NULL", (url,)
    ).fetchone()
    if row is None:
        return None
    try:
        age = datetime.now(UTC) - datetime.fromisoformat(row["fetched_at"])
    except ValueError:
        return None
    if age > timedelta(days=config.CACHE_TTL_DAYS):
        return None
    return _to_fatwa(row)


def put_cached(conn: sqlite3.Connection, fatwa: Fatwa) -> None:
    """Store a parsed answer, making its full text searchable."""
    upsert_refs(
        conn,
        [
            FatwaRef(
                url=fatwa.url,
                post_id=fatwa.post_id,
                madhhab=fatwa.madhhab,
                source=fatwa.source,
                slug=fatwa.url.rstrip("/").rsplit("/", 1)[-1],
                title=fatwa.title,
            )
        ],
    )
    conn.execute(
        """
        UPDATE fatwa SET
            title = ?, title_verified = 1,
            question = ?, answer = ?, published = ?, modified = ?,
            topics = ?, topics_text = ?, citations = ?,
            attribution = ?, original_source_url = ?, fetched_at = ?
        WHERE url = ?
        """,
        (
            fatwa.title,
            fatwa.question,
            fatwa.answer,
            fatwa.published,
            fatwa.modified,
            json.dumps(fatwa.topics, ensure_ascii=False),
            " ".join(fatwa.topics),
            json.dumps(fatwa.citations, ensure_ascii=False),
            fatwa.attribution,
            fatwa.original_source_url,
            _now(),
            fatwa.url,
        ),
    )
    conn.commit()


# --------------------------------------------------------------------------
# Search
# --------------------------------------------------------------------------


def search(
    conn: sqlite3.Connection,
    query: str,
    *,
    madhhab: str | None = None,
    source: str | None = None,
    limit: int = 10,
) -> list[dict[str, object]]:
    """Rank answers by BM25 over title, question, answer and topics.

    Titles carry the most weight because for any answer not yet read they are
    the only text held locally.
    """
    match = escape_fts(query)
    if not match:
        return []

    sql = """
        SELECT f.url, f.post_id, f.madhhab, f.source, f.title,
               f.fetched_at IS NOT NULL AS has_text,
               snippet(fatwa_fts, 2, '', '', ' … ', 24) AS excerpt
        FROM fatwa_fts
        JOIN fatwa f ON f.id = fatwa_fts.rowid
        WHERE fatwa_fts MATCH ?
    """
    params: list[object] = [match]
    if madhhab:
        sql += " AND f.madhhab = ?"
        params.append(madhhab.lower())
    if source:
        sql += " AND f.source = ?"
        params.append(source.lower())
    sql += " ORDER BY bm25(fatwa_fts, 10.0, 3.0, 1.0, 5.0) LIMIT ?"
    params.append(limit)

    return [
        {
            "url": row["url"],
            "id": row["post_id"],
            "title": row["title"],
            "madhhab": row["madhhab"],
            "source": row["source"],
            "excerpt": (row["excerpt"] or "").strip() or None,
            "full_text_indexed": bool(row["has_text"]),
        }
        for row in conn.execute(sql, params)
    ]


def list_sources(conn: sqlite3.Connection) -> list[dict[str, object]]:
    """Every darul ifta in the index, with how many answers each contributed."""
    return [
        {"madhhab": r["madhhab"], "source": r["source"], "answers": r["n"]}
        for r in conn.execute(
            """
            SELECT madhhab, source, COUNT(*) AS n
            FROM fatwa GROUP BY madhhab, source ORDER BY madhhab, n DESC
            """
        )
    ]


def browse(
    conn: sqlite3.Connection,
    *,
    madhhab: str | None = None,
    source: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[dict[str, object]]:
    """Most recent answers, optionally filtered."""
    sql = "SELECT url, post_id, madhhab, source, title FROM fatwa WHERE 1=1"
    params: list[object] = []
    if madhhab:
        sql += " AND madhhab = ?"
        params.append(madhhab.lower())
    if source:
        sql += " AND source = ?"
        params.append(source.lower())
    sql += " ORDER BY post_id DESC LIMIT ? OFFSET ?"
    params += [limit, offset]
    return [
        {
            "url": r["url"],
            "id": r["post_id"],
            "title": r["title"],
            "madhhab": r["madhhab"],
            "source": r["source"],
        }
        for r in conn.execute(sql, params)
    ]
