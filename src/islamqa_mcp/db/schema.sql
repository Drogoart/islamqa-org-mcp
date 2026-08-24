-- One row per answer on islamqa.org.
--
-- The sitemap gives us every URL cheaply, so a row exists for all ~100k
-- answers from the moment the index is built, with a slug-derived title and
-- empty body. Reading an answer fills in the body in place. `fetched_at IS
-- NULL` therefore means "known but never read".
--
-- Search is an FTS5 external-content index over this table, kept in sync by
-- triggers. That matters: a contentless FTS table maintained by hand needs a
-- lookup per row to avoid duplicates, which turns a bulk index build into a
-- quadratic crawl.

PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS fatwa (
    id       INTEGER PRIMARY KEY,
    url      TEXT NOT NULL UNIQUE,
    post_id  INTEGER NOT NULL,
    madhhab  TEXT NOT NULL,
    source   TEXT NOT NULL,
    slug     TEXT NOT NULL,
    title    TEXT NOT NULL,
    lastmod  TEXT,
    -- 1 once a listing or answer page gave us the real (non-slug) title, so a
    -- later sitemap rebuild does not overwrite it with a worse one.
    title_verified INTEGER NOT NULL DEFAULT 0,

    question    TEXT NOT NULL DEFAULT '',
    answer      TEXT NOT NULL DEFAULT '',
    published   TEXT,
    modified    TEXT,
    topics      TEXT NOT NULL DEFAULT '[]',  -- JSON array, for output
    topics_text TEXT NOT NULL DEFAULT '',    -- space-joined, for search
    citations   TEXT NOT NULL DEFAULT '[]',  -- JSON array of Arabic endnotes
    attribution TEXT,
    original_source_url TEXT,
    fetched_at  TEXT                          -- NULL until the page is read
);

CREATE INDEX IF NOT EXISTS idx_fatwa_source  ON fatwa (source);
CREATE INDEX IF NOT EXISTS idx_fatwa_madhhab ON fatwa (madhhab);
CREATE INDEX IF NOT EXISTS idx_fatwa_post_id ON fatwa (post_id DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS fatwa_fts USING fts5 (
    title,
    question,
    answer,
    topics_text,
    content = 'fatwa',
    content_rowid = 'id',
    -- remove_diacritics 2 lets "dua" match "du'ā" and Arabic written with or
    -- without harakat.
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS fatwa_ai AFTER INSERT ON fatwa BEGIN
    INSERT INTO fatwa_fts (rowid, title, question, answer, topics_text)
    VALUES (new.id, new.title, new.question, new.answer, new.topics_text);
END;

CREATE TRIGGER IF NOT EXISTS fatwa_ad AFTER DELETE ON fatwa BEGIN
    INSERT INTO fatwa_fts (fatwa_fts, rowid, title, question, answer, topics_text)
    VALUES ('delete', old.id, old.title, old.question, old.answer, old.topics_text);
END;

CREATE TRIGGER IF NOT EXISTS fatwa_au AFTER UPDATE ON fatwa BEGIN
    INSERT INTO fatwa_fts (fatwa_fts, rowid, title, question, answer, topics_text)
    VALUES ('delete', old.id, old.title, old.question, old.answer, old.topics_text);
    INSERT INTO fatwa_fts (rowid, title, question, answer, topics_text)
    VALUES (new.id, new.title, new.question, new.answer, new.topics_text);
END;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
