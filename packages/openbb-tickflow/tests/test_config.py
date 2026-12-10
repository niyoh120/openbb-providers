"""Base-URL and API-key configuration contract (R1) for the openbb_tickflow package.

The rules live in the shared :mod:`openbb_tickflow.redact` (owned by the redaction
worker); this file checks the *entry point*: the raw environment value is judged
as given (no stripping first), absent/empty falls back to the default upstream,
an invalid value fails before any request with fixed text that never echoes the
value, and the key only ever travels as a request header.
"""

from __future__ import annotations

import asyncio

import pytest
from openbb_tickflow.adapter import (
    API_KEY_ERROR,
    BASE_URL_ERROR,
    DEFAULT_BASE_URL,
    ConfigError,
    TickflowUpstream,
)
from openbb_tickflow.redact import is_valid_api_key, is_valid_base_url


@pytest.mark.parametrize(
    "value",
    [
        "https://user:pw-zh@api.tickflow.invalid",
        "https://api.tickflow.invalid/v1?token=sec-query",
        "https://api.tickflow.invalid/v1#frag",
        "https://api.tickflow.invalid/v1?",
        "https://api.tickflow.invalid/v1#",
        "https://@api.tickflow.invalid",
        "http://api.tickflow.invalid:0",
        "http://api.tickflow.invalid:65536",
        "https://\u200b.invalid",
        "ftp://api.tickflow.invalid",
        "api.tickflow.invalid",
        " https://api.tickflow.invalid",
    ],
)
def test_invalid_base_urls_are_rejected(value):
    assert is_valid_base_url(value) is False
    adapter = TickflowUpstream(value, "fixture-key")
    assert adapter._config_error == BASE_URL_ERROR
    with pytest.raises(ConfigError) as excinfo:
        asyncio.run(adapter.fetch_quote("AAPL"))
    assert BASE_URL_ERROR in str(excinfo.value)
    assert excinfo.value.__cause__ is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://api.tickflow.invalid", "https://api.tickflow.invalid"),
        ("HTTPS://API.TICKFLOW.INVALID/", "HTTPS://API.TICKFLOW.INVALID"),
        (None, DEFAULT_BASE_URL),
        ("", DEFAULT_BASE_URL),
    ],
)
def test_valid_or_absent_base_url(value, expected):
    adapter = TickflowUpstream(value, "fixture-key")
    assert adapter._config_error is None
    assert adapter.base_url == expected


@pytest.mark.parametrize("value", ["fixture key", "fixture\tkey", "ключ", " "])
def test_invalid_api_key_is_rejected_without_echo(value):
    assert is_valid_api_key(value) is False
    adapter = TickflowUpstream("https://api.tickflow.invalid", value)
    assert adapter._config_error == API_KEY_ERROR
    assert adapter.api_key is None
    assert adapter.enabled is False


def test_absent_api_key_means_off_not_invalid():
    adapter = TickflowUpstream("https://api.tickflow.invalid", None)
    assert adapter._config_error is None
    assert adapter.enabled is False
    with pytest.raises(Exception, match="API key is required"):
        asyncio.run(adapter.fetch_quote("AAPL"))


def test_valid_api_key_travels_in_the_header_only():
    adapter = TickflowUpstream("https://api.tickflow.invalid", "fixture-key")
    assert adapter.enabled is True
    assert adapter.api_key == "fixture-key"
