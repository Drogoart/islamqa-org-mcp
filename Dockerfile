# Container for hosting the server over HTTP (ChatGPT connectors, or any
# remote MCP client). For Claude Desktop / Claude Code / Codex you want stdio
# and don't need this at all — see the README.

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS build

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

# Dependencies first, so edits to the source don't invalidate the layer.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project --no-dev

COPY src/ ./src/
RUN uv sync --frozen --no-dev

# Build the URL index at image build time rather than on first request.
#
# This is the polite choice and the fast one: the index costs ~22 requests to
# islamqa.org, and baking it in means that happens once per image build instead
# of on every cold start of every replica. It also means the first user search
# is instant. Adds roughly 35 MB.
ENV ISLAMQA_DATA_DIR=/data
RUN mkdir -p /data && uv run islamqa index


FROM python:3.12-slim-bookworm AS runtime

# Run unprivileged: this process fetches remote HTML and parses it.
RUN useradd --create-home --uid 1000 islamqa

WORKDIR /app
COPY --from=build --chown=islamqa:islamqa /app/.venv /app/.venv
COPY --from=build --chown=islamqa:islamqa /app/src /app/src
COPY --from=build --chown=islamqa:islamqa /data /data

ENV PATH="/app/.venv/bin:$PATH" \
    ISLAMQA_DATA_DIR=/data \
    ISLAMQA_TRANSPORT=streamable-http \
    ISLAMQA_HOST=0.0.0.0 \
    PORT=8000

USER islamqa
EXPOSE 8000

# $PORT is set by most hosts (Render, Railway, Fly, Cloud Run); the ENV above
# is only the fallback for `docker run` with no port given.
CMD ["sh", "-c", "islamqa-mcp --transport streamable-http --host 0.0.0.0 --port ${PORT:-8000}"]
