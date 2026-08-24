"""Data shapes passed between the fetch, parse, index and MCP layers."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class FatwaRef:
    """A pointer to an answer, as known from the sitemap or a listing page.

    Cheap to produce: no page fetch required. `title` is derived from the URL
    slug unless a listing page gave us the real one.
    """

    url: str
    post_id: int
    madhhab: str
    source: str
    slug: str
    title: str
    lastmod: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "id": self.post_id,
            "madhhab": self.madhhab,
            "source": self.source,
            "title": self.title,
            "lastmod": self.lastmod,
        }


@dataclass(slots=True)
class Fatwa:
    """A fully parsed answer page."""

    url: str
    post_id: int
    title: str
    madhhab: str
    source: str
    question: str
    answer: str
    published: str | None = None
    modified: str | None = None
    topics: list[str] = field(default_factory=list)
    # Arabic source citations pulled from the endnote block, in order.
    citations: list[str] = field(default_factory=list)
    # "This answer was collected from Askimam.org, which is operated under ..."
    attribution: str | None = None
    # The darul ifta's own page for this answer, off-site.
    original_source_url: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "id": self.post_id,
            "title": self.title,
            "madhhab": self.madhhab,
            "source": self.source,
            "question": self.question,
            "answer": self.answer,
            "published": self.published,
            "modified": self.modified,
            "topics": self.topics,
            "citations": self.citations,
            "attribution": self.attribution,
            "original_source_url": self.original_source_url,
        }
