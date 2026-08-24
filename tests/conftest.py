from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from islamqa_mcp import store

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def db(tmp_path: Path) -> sqlite3.Connection:
    conn = store.connect(tmp_path / "test.sqlite3")
    yield conn
    conn.close()


@pytest.fixture
def answer_html() -> str:
    return (FIXTURES / "answer.html").read_text(encoding="utf-8")


@pytest.fixture
def legacy_answer_html() -> str:
    """A source using bare <p> tags instead of the .ai-* wrappers."""
    return (FIXTURES / "answer_legacy.html").read_text(encoding="utf-8")


@pytest.fixture
def labelled_answer_html() -> str:
    """A source using bare <p> tags with explicit Question:/Answer: labels."""
    return (FIXTURES / "answer_labelled.html").read_text(encoding="utf-8")


@pytest.fixture
def listing_html() -> str:
    return (FIXTURES / "listing.html").read_text(encoding="utf-8")
