"""Parser tests.

These run against a saved copy of a real answer page. If islamqa.org changes
its template these fail loudly, which is the point — a silent parse regression
would feed the model empty answers.
"""

from __future__ import annotations

import pytest

from islamqa_mcp import parser

ANSWER_URL = "https://islamqa.org/hanafi/askimam/127638/can-i-wipe-make-masah-over-the-new-socks/"


class TestRefFromUrl:
    def test_parses_answer_url(self) -> None:
        ref = parser.ref_from_url(ANSWER_URL)
        assert ref is not None
        assert ref.post_id == 127638
        assert ref.madhhab == "hanafi"
        assert ref.source == "askimam"
        assert ref.slug == "can-i-wipe-make-masah-over-the-new-socks"

    @pytest.mark.parametrize(
        "url",
        [
            "https://islamqa.org/",
            "https://islamqa.org/about/",
            "https://islamqa.org/category/hanafi/askimam/",
            "https://islamqa.org/hanafi/askimam/",
        ],
    )
    def test_rejects_non_answer_urls(self, url: str) -> None:
        assert parser.ref_from_url(url) is None

    def test_title_from_slug_is_readable(self) -> None:
        assert parser.title_from_slug("can-i-wipe-over-socks") == "Can i wipe over socks"


class TestParseFatwa:
    def test_extracts_core_fields(self, answer_html: str) -> None:
        f = parser.parse_fatwa(answer_html, ANSWER_URL)
        assert f.title == "Can I wipe (make Masah) over the new socks?"
        assert f.post_id == 127638
        assert f.madhhab == "hanafi"
        assert f.source == "askimam"
        assert f.published is not None and f.published.startswith("2019-11-28")

    def test_question_and_answer_are_separated(self, answer_html: str) -> None:
        f = parser.parse_fatwa(answer_html, ANSWER_URL)
        assert "I was wondering if I make wudu" in f.question
        assert f.question not in f.answer
        assert "In the name of Allah" in f.answer

    def test_inline_markup_does_not_shatter_sentences(self, answer_html: str) -> None:
        """The site wraps fragments in <strong>/<em>; text must still read."""
        f = parser.parse_fatwa(answer_html, ANSWER_URL)
        assert "As-salaamu ‘alaykum" in f.answer
        assert "As- salaamu" not in f.answer

    def test_arabic_citations_split_off_the_answer(self, answer_html: str) -> None:
        f = parser.parse_fatwa(answer_html, ANSWER_URL)
        assert f.citations, "expected Arabic endnotes"
        assert f.answer.rstrip().endswith("Mufti Ebrahim Desai.")
        assert all("\n" not in c for c in f.citations)

    def test_attribution_survives_the_dot_in_askimam_org(self, answer_html: str) -> None:
        f = parser.parse_fatwa(answer_html, ANSWER_URL)
        assert f.attribution is not None
        assert "Askimam.org" in f.attribution
        assert "Mufti Ebrahim Desai" in f.attribution

    def test_topics_and_original_source(self, answer_html: str) -> None:
        f = parser.parse_fatwa(answer_html, ANSWER_URL)
        assert "Wudu" in f.topics
        assert f.original_source_url is not None
        assert "askimam.org" in f.original_source_url

    def test_chrome_does_not_leak_into_the_answer(self, answer_html: str) -> None:
        f = parser.parse_fatwa(answer_html, ANSWER_URL)
        assert "Original Source Link" not in f.answer
        assert "This answer was collected from" not in f.answer


class TestLegacyTemplate:
    """Some sources predate the .ai-question / .ai-answer-content wrappers and
    use bare <p> tags, with the question as the first paragraph."""

    URL = "https://islamqa.org/maliki/binbayyah/29891/ruling-on-wiping-over-socks/"

    def test_first_paragraph_is_the_question(self, legacy_answer_html: str) -> None:
        f = parser.parse_fatwa(legacy_answer_html, self.URL)
        assert f.question.startswith("Is it permissible to perform wudu")
        assert "It is permissible to wipe over socks" in f.answer
        assert f.question not in f.answer

    def test_chrome_does_not_leak_into_the_answer(self, legacy_answer_html: str) -> None:
        f = parser.parse_fatwa(legacy_answer_html, self.URL)
        assert "Original Source Link" not in f.answer
        assert "This answer was collected from" not in f.answer

    def test_metadata_still_extracted(self, legacy_answer_html: str) -> None:
        f = parser.parse_fatwa(legacy_answer_html, self.URL)
        assert f.madhhab == "maliki"
        assert f.attribution is not None and "BinBayyah.net" in f.attribution
        assert f.original_source_url is not None


class TestLabelledTemplate:
    """Some sources mark the split with literal "Question:" / "Answer:"
    paragraphs. Splitting on the first paragraph instead would return the
    label as the question and bury the real question inside the answer."""

    URL = "https://islamqa.org/shafii/shafiifiqh/30030/does-one-pay-zakat-on-gold-jewelry/"

    def test_splits_on_the_answer_label(self, labelled_answer_html: str) -> None:
        f = parser.parse_fatwa(labelled_answer_html, self.URL)
        assert "zakat paid on gold" in f.question
        assert f.answer.startswith("In principle, Zakah must be paid on gold")

    def test_label_is_not_returned_as_the_question(self, labelled_answer_html: str) -> None:
        f = parser.parse_fatwa(labelled_answer_html, self.URL)
        assert not f.question.strip().lower().startswith("question")
        assert not f.answer.strip().lower().startswith("answer:")

    def test_question_does_not_leak_into_the_answer(self, labelled_answer_html: str) -> None:
        f = parser.parse_fatwa(labelled_answer_html, self.URL)
        assert "My question is pertaining to" not in f.answer


class TestLabelHelpers:
    @pytest.mark.parametrize("text", ["Question:", "question", "Q.", " Query : ", ""])
    def test_recognises_bare_labels(self, text: str) -> None:
        assert parser._is_label_only(text)

    @pytest.mark.parametrize(
        "text", ["Question about zakat", "Is my wudu valid?", "Questioning a ruling"]
    )
    def test_real_questions_are_not_labels(self, text: str) -> None:
        assert not parser._is_label_only(text)


class TestInlineLabels:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Q: Is my wudu valid?", "Is my wudu valid?"),
            ("Question: Is my wudu valid?", "Is my wudu valid?"),
            ("Question. Is my wudu valid?", "Is my wudu valid?"),
            ("Is my wudu valid?", "Is my wudu valid?"),
        ],
    )
    def test_strips_inline_question_prefix(self, raw: str, expected: str) -> None:
        assert parser._INLINE_QUESTION.sub("", raw, count=1).strip() == expected

    def test_leaves_lettered_lists_alone(self) -> None:
        """'A. First point' is a list, not an answer label."""
        text = "A. First point"
        assert parser._INLINE_ANSWER.sub("", text, count=1) == text


class TestTidy:
    """Cleanups applied to every answer regardless of template."""

    def test_drops_a_standalone_question_heading(self) -> None:
        out = parser._tidy(
            "Question\n\nWe are arranging a carnival.",
            parser._INLINE_QUESTION,
            parser._QUESTION_LABEL,
        )
        assert out == "We are arranging a carnival."

    def test_drops_a_trailing_source_link_left_as_plain_text(self) -> None:
        """A few sources put the back-link inside the answer body, where
        decomposing the .original_source div cannot reach it."""
        out = parser._tidy(
            "Mufti Ebrahim Desai\n\nOriginal Source Link",
            parser._INLINE_ANSWER,
            parser._ANSWER_LABEL,
        )
        assert out == "Mufti Ebrahim Desai"

    def test_leaves_ordinary_text_untouched(self) -> None:
        text = "In principle, zakah must be paid on gold."
        assert parser._tidy(text, parser._INLINE_ANSWER, parser._ANSWER_LABEL) == text


class TestParseFatwaEdgeCases:
    def test_rejects_a_page_with_no_answer(self, listing_html: str) -> None:
        with pytest.raises(ValueError):
            parser.parse_fatwa(listing_html, "https://islamqa.org/category/hanafi/askimam/")


class TestParseListing:
    def test_extracts_real_titles(self, listing_html: str) -> None:
        refs = parser.parse_listing(listing_html)
        assert len(refs) >= 10
        titles = [r.title for r in refs]
        # A real title, not a slug: has punctuation and mixed case.
        assert any("?" in t or "–" in t for t in titles)
        assert all(r.post_id > 0 for r in refs)


class TestSitemap:
    def test_parses_index(self) -> None:
        xml = """<?xml version="1.0"?>
        <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <sitemap><loc>https://islamqa.org/sitemap-posts.xml</loc></sitemap>
          <sitemap><loc>https://islamqa.org/sitemap-pages.xml</loc></sitemap>
        </sitemapindex>"""
        assert parser.parse_sitemap_index(xml) == [
            "https://islamqa.org/sitemap-posts.xml",
            "https://islamqa.org/sitemap-pages.xml",
        ]

    def test_parses_urlset_with_lastmod(self) -> None:
        xml = """<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://islamqa.org/hanafi/askimam/1/a/</loc>
               <lastmod>2025-06-11T23:16:03+00:00</lastmod></url>
          <url><loc>https://islamqa.org/about/</loc></url>
        </urlset>"""
        entries = parser.parse_sitemap(xml)
        assert entries[0] == (
            "https://islamqa.org/hanafi/askimam/1/a/",
            "2025-06-11T23:16:03+00:00",
        )
        assert entries[1][1] is None
