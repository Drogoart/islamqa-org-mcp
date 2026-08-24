"""Runtime configuration.

Everything is overridable by environment variable so the server can be tuned
from an MCP client config without touching code.
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_URL = "https://islamqa.org"

# The only host this server will ever fetch from. Enforced in http_client so a
# malformed or attacker-supplied URL cannot turn the tool into an open proxy.
ALLOWED_HOST = "islamqa.org"

SITEMAP_INDEX = f"{BASE_URL}/sitemap_index.xml"

USER_AGENT = os.environ.get(
    "ISLAMQA_USER_AGENT",
    "islamqa-mcp/0.1 (+https://github.com/RealYusufIsmail/islamqa-org-mcp)",
)

# Seconds to wait between requests to islamqa.org. The archive is a free
# service run on donations; do not lower this without good reason.
REQUEST_DELAY = float(os.environ.get("ISLAMQA_REQUEST_DELAY", "1.0"))

REQUEST_TIMEOUT = float(os.environ.get("ISLAMQA_TIMEOUT", "30.0"))

MAX_RETRIES = int(os.environ.get("ISLAMQA_MAX_RETRIES", "3"))

# How long a cached answer page stays fresh. Fatwas are effectively immutable
# once published, so this is deliberately long.
CACHE_TTL_DAYS = int(os.environ.get("ISLAMQA_CACHE_TTL_DAYS", "90"))

# Rebuild the URL index if it is older than this.
INDEX_TTL_DAYS = int(os.environ.get("ISLAMQA_INDEX_TTL_DAYS", "30"))


def data_dir() -> Path:
    """Directory holding the SQLite index and page cache."""
    override = os.environ.get("ISLAMQA_DATA_DIR")
    path = Path(override).expanduser() if override else Path.home() / ".cache" / "islamqa-mcp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "islamqa.sqlite3"
