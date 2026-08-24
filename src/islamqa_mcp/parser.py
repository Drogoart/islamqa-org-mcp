"""Turn islamqa.org markup into structured records.

The site is WordPress with a consistent answer template:

    #qna_only
      .ai-question         the user's question
      .ai-answer-heading   literally "Answer"
      .ai-answer-content   the mufti's answer, Arabic endnotes at the end
      .original_source     link back to the darul ifta that issued it
    #post-meta-bottom      attribution blurb + topic tags

Answer URLs are ``/{madhhab}/{source}/{post_id}/{slug}/``.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from html import unescape
from urllib.parse import urlparse

from selectolax.parser import HTMLParser

from .models import Fatwa, FatwaRef

_SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

# Chrome that WordPress renders inside the content column but which is not
# part of the answer.
_CHROME_SELECTORS = (
    "script",
    "style",
    "noscript",
    "iframe",
    "ins",
    ".wprpi-thumbnail",
    ".avia-iframe-wrap",
    ".gofoundme-saleem",
    # Read for metadata first, then removed so they cannot leak into the
    # answer body on templates that nest them inside the Q&A block.
    ".original_source",
    "#post-meta-bottom",
)

# A trailing Arabic endnote block starts at the first line that is
# predominantly Arabic script. Used to split citations off the answer body.
_ARABIC = re.compile(r"[؀-ۿ]")


def parse_sitemap_index(xml: str) -> list[str]:
    """Return the child sitemap URLs listed in a sitemap index."""
    root = ET.fromstring(xml)
    return [
        loc.text.strip() for loc in root.findall(".//sm:sitemap/sm:loc", _SITEMAP_NS) if loc.text
    ]


def parse_sitemap(xml: str) -> list[tuple[str, str | None]]:
    """Return ``(url, lastmod)`` pairs from a sitemap document."""
    root = ET.fromstring(xml)
    out: list[tuple[str, str | None]] = []
    for url in root.findall(".//sm:url", _SITEMAP_NS):
        loc = url.find("sm:loc", _SITEMAP_NS)
        if loc is None or not loc.text:
            continue
        lastmod = url.find("sm:lastmod", _SITEMAP_NS)
        out.append(
            (
                loc.text.strip(),
                lastmod.text.strip() if lastmod is not None and lastmod.text else None,
            )
        )
    return out


def title_from_slug(slug: str) -> str:
    """Best-effort readable title from a URL slug.

    Slugs are lossy (punctuation and case are gone), so this is only a
    placeholder until a listing page or the answer page gives us the real one.
    """
    words = slug.replace("-", " ").strip()
    return words[:1].upper() + words[1:] if words else slug


def ref_from_url(url: str, lastmod: str | None = None) -> FatwaRef | None:
    """Parse an answer URL into a reference, or None if it isn't an answer.

    Non-answer URLs (category pages, /about/, the homepage) return None so the
    indexer can skip them without special-casing each one.
    """
    parts = [p for p in urlparse(url).path.split("/") if p]
    if len(parts) < 4 or not parts[2].isdigit():
        return None
    madhhab, source, post_id, slug = parts[0], parts[1], int(parts[2]), parts[3]
    return FatwaRef(
        url=url,
        post_id=post_id,
        madhhab=madhhab,
        source=source,
        slug=slug,
        title=title_from_slug(slug),
        lastmod=lastmod,
    )


def _clean(tree: HTMLParser) -> None:
    for selector in _CHROME_SELECTORS:
        for node in tree.css(selector):
            node.decompose()


_BLOCK_TAGS = "p|div|li|tr|h[1-6]|blockquote|section|article|ul|ol|table|pre"
_BLOCK_BOUNDARY = re.compile(rf"</?(?:{_BLOCK_TAGS})\b[^>]*>|<br\s*/?>", re.I)
_TAG = re.compile(r"<[^>]+>")


def _text(node: object | None) -> str:
    """Readable text from a node, preserving paragraph breaks.

    selectolax's own ``text(separator=...)`` inserts the separator at every
    inline boundary too, which shatters sentences wrapped in <strong>/<em> —
    and this site wraps a great deal of them. So split on block-level tags
    only and let inline text run together as it does on the page.
    """
    if node is None:
        return ""
    html_fragment: str = node.html or ""  # type: ignore[attr-defined]
    with_breaks = _BLOCK_BOUNDARY.sub("\n", html_fragment)
    text = unescape(_TAG.sub("", with_breaks))
    # Normalise whitespace inside each line, then collapse blank-line runs
    # left behind by WordPress's <p>&#13;</p> filler paragraphs.
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _split_citations(answer: str) -> tuple[str, list[str]]:
    """Peel the Arabic endnote block off the end of an answer.

    Muftis cite classical texts in Arabic after the English answer. Keeping
    them separate lets a client show the ruling without a wall of Arabic,
    while preserving the evidence.
    """
    lines = answer.split("\n")
    split_at = len(lines)
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i].strip()
        if not line:
            continue
        arabic = len(_ARABIC.findall(line))
        if arabic >= 4 and arabic > len(line) * 0.3:
            split_at = i
        else:
            break
    if split_at >= len(lines):
        return answer.strip(), []
    body = "\n".join(lines[:split_at]).strip()
    citations = [ln.strip() for ln in lines[split_at:] if ln.strip()]
    return body, citations


def parse_fatwa(html: str, url: str) -> Fatwa:
    """Parse a full answer page.

    Raises ValueError if the page has no answer body — that means the URL was
    a listing or the template changed, and callers should not cache it.
    """
    tree = HTMLParser(html)

    published = modified = None
    ld = tree.css_first('script[type="application/ld+json"]')
    if ld is not None:
        published, modified = _dates_from_ld(ld.text())

    # Read these before _clean strips them.
    original = tree.css_first(".original_source a")
    original_url = (original.attributes.get("href") or "").strip() if original else None
    attribution, topics = _parse_post_meta(tree)

    _clean(tree)

    ref = ref_from_url(url)
    heading = tree.css_first("h1")
    title = _text(heading) or (ref.title if ref else url)

    question, answer = _split_question_answer(tree)
    question = _tidy(question, _INLINE_QUESTION, _QUESTION_LABEL)
    answer = _tidy(answer, _INLINE_ANSWER, _ANSWER_LABEL)
    if not answer:
        raise ValueError(f"No answer content found at {url}; not an answer page?")

    answer, citations = _split_citations(answer)

    return Fatwa(
        url=url,
        post_id=ref.post_id if ref else 0,
        title=title,
        madhhab=ref.madhhab if ref else "",
        source=ref.source if ref else "",
        question=question,
        answer=answer,
        published=published,
        modified=modified,
        topics=topics,
        citations=citations,
        attribution=attribution,
        original_source_url=original_url,
    )


_QUESTION_LABEL = re.compile(r"^(question|query|q)\s*[:.]?\s*$", re.I)
_ANSWER_LABEL = re.compile(r"^(answer|response|reply|a)\s*[:.]?\s*$", re.I)

# Some sources prefix the text inline instead of on its own line: "Q: I have
# been given money…". Single letters require a colon, so that a genuinely
# lettered list ("A. First…") is left alone.
_INLINE_QUESTION = re.compile(r"^(?:question\s*[:.]|q\s*:)\s+", re.I)
_INLINE_ANSWER = re.compile(r"^(?:answer\s*[:.]|a\s*:)\s+", re.I)

# On a few sources the back-link is plain text inside the answer rather than
# the .original_source div, so decomposing the div does not remove it.
_TRAILING_CHROME = re.compile(r"(?:\n\s*)?Original Source Link\s*$", re.I)


def _strip_leading_label(text: str, label: re.Pattern[str]) -> str:
    """Drop a standalone 'Question' / 'Answer' heading line off the front."""
    lines = text.split("\n")
    while lines and (not lines[0].strip() or label.match(lines[0].strip())):
        lines.pop(0)
    return "\n".join(lines).strip()


def _tidy(text: str, inline: re.Pattern[str], label: re.Pattern[str]) -> str:
    text = _strip_leading_label(text, label)
    text = inline.sub("", text, count=1)
    return _TRAILING_CHROME.sub("", text).strip()


def _is_label_only(text: str) -> bool:
    """True if this is a bare 'Question:' heading rather than a real question."""
    return not text.strip() or bool(_QUESTION_LABEL.match(text.strip()))


def _split_on_labels(blocks: list[str]) -> tuple[str, str] | None:
    """Split paragraphs on an explicit 'Answer:' label, if there is one."""
    index = next((i for i, b in enumerate(blocks) if _ANSWER_LABEL.match(b)), None)
    if index is None:
        return None
    question = [b for b in blocks[:index] if not _QUESTION_LABEL.match(b)]
    return "\n\n".join(question).strip(), "\n\n".join(blocks[index + 1 :]).strip()


def _split_question_answer(tree: HTMLParser) -> tuple[str, str]:
    """Separate the question from the answer.

    Three page shapes exist in the archive, because answers were imported from
    47 different sites over many years:

    1. ``.ai-question`` / ``.ai-answer-content`` wrappers — most sources.
    2. Bare paragraphs in ``#qna_only`` with explicit "Question:" / "Answer:"
       label paragraphs (Shafiifiqh.com and others).
    3. Bare paragraphs with no labels at all, question first (BinBayyah).

    Shape 2 also turns up wearing shape 1's wrappers, with ``.ai-question``
    holding nothing but the word "Question:" and the real question sitting in
    the answer block — so a label-only question falls through to the paragraph
    scan rather than being returned as-is.
    """
    answer_node = tree.css_first(".ai-answer-content")
    if answer_node is not None:
        question = _text(tree.css_first(".ai-question"))
        answer = _text(answer_node)
        if question and answer.startswith(question):
            answer = answer[len(question) :].lstrip()
        answer = re.sub(r"^Answer\s*[:.]?\s*\n+", "", answer)
        if not _is_label_only(question):
            return question, answer

    container = tree.css_first("#qna_only") or tree.css_first(".entry-content")
    if container is None:
        return "", ""

    blocks = [t for t in (_text(p) for p in container.css("p")) if t]
    labelled = _split_on_labels(blocks)
    if labelled and labelled[1]:
        return labelled

    if len(blocks) >= 2:
        return blocks[0], "\n\n".join(blocks[1:])

    # Single undivided block: better to return it all as the answer than to
    # guess a split that isn't there.
    return "", _text(container)


def _dates_from_ld(raw: str) -> tuple[str | None, str | None]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None, None
    nodes = data.get("@graph", [data]) if isinstance(data, dict) else []
    for node in nodes:
        if isinstance(node, dict) and "datePublished" in node:
            return node.get("datePublished"), node.get("dateModified")
    return None, None


def _parse_post_meta(tree: HTMLParser) -> tuple[str | None, list[str]]:
    """Pull the 'collected from X' blurb and the topic tags."""
    meta = tree.css_first("#post-meta-bottom")
    if meta is None:
        return None, []
    text = _text(meta)
    attribution = None
    # The blurb runs until the topic-tag line. Stopping at the first full stop
    # would truncate at the dot in "Askimam.org".
    match = re.search(
        r"(This answer was collected from .*?)(?:\n|Read answers with similar topics|$)",
        text,
        re.S,
    )
    if match:
        attribution = re.sub(r"\s+", " ", match.group(1)).strip()
    topics = [
        t
        for t in (_text(a) for a in meta.css("a"))
        if t and t.lower() not in {"original source link"}
    ]
    return attribution, topics


def parse_listing(html: str) -> list[FatwaRef]:
    """Extract answer references from a category or archive page.

    Listing pages carry the real titles, which is why they are worth reading
    even though the sitemap already gave us the URLs.
    """
    tree = HTMLParser(html)
    refs: list[FatwaRef] = []
    seen: set[str] = set()
    for heading in tree.css("h2 a[href], h3 a[href]"):
        href = heading.attributes.get("href") or ""
        ref = ref_from_url(href)
        if ref is None or ref.url in seen:
            continue
        seen.add(ref.url)
        title = _text(heading)
        if title:
            ref.title = title
        refs.append(ref)
    return refs
