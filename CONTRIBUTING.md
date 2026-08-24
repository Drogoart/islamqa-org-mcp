# Contributing

Thanks for looking. Bug reports, parser fixes and new source coverage are all
welcome.

## Setup

```bash
git clone https://github.com/RealYusufIsmail/islamqa-org-mcp.git
cd islamqa-org-mcp
uv sync --extra dev
uv run pytest
```

## Before opening a PR

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src/islamqa_mcp
```

CI runs the same three on Python 3.11, 3.12 and 3.13.

## The rules that matter here

**Tests must not touch islamqa.org.** The suite runs against saved fixtures in
`tests/fixtures/`. A test that hits the network is slow, flaky, and puts load on
someone else's donation-funded server. If you need a new page shape, add a
trimmed fixture rather than fetching at test time.

**Don't lower the rate limit.** `ISLAMQA_REQUEST_DELAY` defaults to one second
and requests are serialised globally. A PR that parallelises fetching or drops
the delay will not be merged without a very good reason.

**Don't add a bulk crawler.** The index is built from the sitemap precisely so
that nobody has to download 98,000 pages. Full-text coverage grows lazily as
answers are actually read. Keep it that way.

**Keep the host allowlist intact.** `normalise_url` is the one thing standing
between a model-supplied URL and an open proxy. Changes there need tests.

**Tool contracts are additive-only.** Renaming a tool or changing what an
argument means breaks every client config in the wild. Add a new tool instead.

## Fixing the parser

The most likely reason something breaks is a page shape the parser hasn't seen.
Answers were imported from 47 sites over many years, so `parser.py` currently
handles three:

- **Modern** — `.ai-question` / `.ai-answer-heading` / `.ai-answer-content`
- **Labelled** — bare `<p>` tags in `#qna_only` with `Question:` / `Answer:`
  label paragraphs. Also appears wearing the modern wrappers, with
  `.ai-question` holding nothing but the word "Question:"
- **Legacy** — bare `<p>` tags, question first, no labels

If you find a fourth, add a trimmed fixture and a test class alongside
`TestLabelledTemplate` in `tests/test_parser.py`.

To generate a fixture, keep only the parts the parser reads — the `<h1>`, the
JSON-LD block, `#qna_only` and `#post-meta-bottom`. A full page is ~500 KB and
does not belong in git. Add a comment at the top of the fixture recording the
source URL and noting that the content belongs to the issuing institution.

Check your change against a spread of sources before opening the PR — the
templates vary by which darul ifta an answer was imported from:

```bash
uv run islamqa get <url>
```

## Reporting a bad answer

If the server returns a mangled or truncated fatwa, please include the URL. A
parse bug that silently drops half an answer is the worst failure mode this
project has, and it's worth a priority fix.

## Scope

In scope: parser robustness, search quality, caching, new MCP tools over the
same archive, and improvements to `skills/islamqa-fatwa`.

Out of scope: anything that redistributes the archive in bulk, generates
rulings, or ranks scholars or madhahib against each other. This tool retrieves
and attributes; it does not adjudicate.
