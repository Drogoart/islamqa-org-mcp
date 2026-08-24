"""The host allowlist is the main safety property of this server: no matter
what URL a model passes in, only islamqa.org is ever contacted."""

from __future__ import annotations

import pytest

from islamqa_mcp.http_client import DisallowedHostError, normalise_url


class TestNormaliseUrl:
    def test_accepts_a_full_answer_url(self) -> None:
        url = "https://islamqa.org/hanafi/askimam/1/a/"
        assert normalise_url(url) == url

    def test_expands_a_bare_path(self) -> None:
        assert normalise_url("/hanafi/askimam/1/a/") == "https://islamqa.org/hanafi/askimam/1/a/"

    def test_upgrades_http_to_https(self) -> None:
        assert normalise_url("http://islamqa.org/x/").startswith("https://")

    def test_allows_subdomains(self) -> None:
        assert normalise_url("https://www.islamqa.org/x/").startswith("https://www.islamqa.org")

    @pytest.mark.parametrize(
        "url",
        [
            "https://example.com/",
            "https://islamqa.org.evil.com/",
            "https://evil.com/?x=islamqa.org",
            "http://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
        ],
    )
    def test_rejects_everything_else(self, url: str) -> None:
        with pytest.raises((DisallowedHostError, ValueError)):
            normalise_url(url)
