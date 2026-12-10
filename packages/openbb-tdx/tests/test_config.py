"""Base-URL and API-key configuration contract (R1) for the openbb_tdx package.

The rules themselves live in the shared :mod:`openbb_tdx.redact` (owned by the
redaction worker); this file checks the *entry point*: the raw environment value
is judged as given (no stripping first), an absent value means "off", an
explicitly invalid one fails before any request with fixed text that never
echoes the value, and the key only ever travels as a request header.
"""

from __future__ import annotations

import asyncio

import pytest
from openbb_tdx.adapter import API_KEY_ERROR, BASE_URL_ERROR, ConfigError, TdxUpstream
from openbb_tdx.redact import is_valid_api_key, is_valid_base_url


@pytest.mark.parametrize(
    "value",
    [
        "https://user:pw-zh@tdx.invalid",
        "https://tdx.invalid/api?token=sec-query",
        "https://tdx.invalid/api#frag",
        "https://tdx.invalid/api?",
        "https://tdx.invalid/api#",
        "https://@tdx.invalid",
        "http://tdx.invalid:0",
        "http://tdx.invalid:65536",
        "http://tdx.invalid:not-a-port",
        "https://\u200b.invalid",
        "ftp://tdx.invalid",
        "tdx.invalid",
        " http://tdx.invalid",
        "http://tdx.invalid ",
        "http://in\tvalid.invalid",
    ],
)
def test_invalid_base_urls_are_rejected(value):
    assert is_valid_base_url(value) is False
    adapter = TdxUpstream(value)
    assert adapter.enabled is False
    assert adapter._config_error == BASE_URL_ERROR


@pytest.mark.parametrize(
    "value",
    [
        "https://tdx.fixture.invalid",
        "https://tdx.fixture.invalid/",
        "http://127.0.0.1:8011",
        "http://localhost:8011/api/v1",
    ],
)
def test_valid_base_urls_are_accepted(value):
    assert is_valid_base_url(value) is True
    adapter = TdxUpstream(value, "fixture-key")
    assert adapter._config_error is None
    assert adapter.enabled is True


def test_absent_base_url_means_off_not_invalid():
    adapter = TdxUpstream(None)
    assert adapter._config_error is None
    assert adapter.enabled is False
    with pytest.raises(Exception, match="no base_url configured"):
        asyncio.run(adapter.fetch_quote("600519.XSHG"))


def test_invalid_base_url_fails_before_any_request():
    adapter = TdxUpstream("https://user:pw@tdx.fixture.invalid")
    with pytest.raises(ConfigError) as excinfo:
        asyncio.run(adapter.fetch_quote("600519.XSHG"))
    message = str(excinfo.value)
    assert BASE_URL_ERROR in message
    assert "pw" not in message.replace("http", "")
    assert excinfo.value.__cause__ is None


@pytest.mark.parametrize("value", ["fixture key", "fixture\tkey", "fixture\x00key", "fixture-ключ", " "])
def test_invalid_api_key_is_rejected_without_echo(value):
    assert is_valid_api_key(value) is False
    adapter = TdxUpstream("https://tdx.fixture.invalid", value)
    assert adapter._config_error == API_KEY_ERROR
    assert adapter.api_key is None
    with pytest.raises(ConfigError) as excinfo:
        asyncio.run(adapter.fetch_quote("600519.XSHG"))
    assert API_KEY_ERROR in str(excinfo.value)
    assert (value.strip() or "<empty>") not in str(excinfo.value)


def test_valid_api_key_is_kept_for_the_header_only():
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key")
    client = adapter._make_client()
    assert client.headers["X-API-Key"] == "fixture-key"


def test_key_error_survives_redaction_of_the_message():
    """The fixed text names the variable and never carries the configured key."""
    adapter = TdxUpstream("https://tdx.fixture.invalid", "bad key with spaces")
    with pytest.raises(ConfigError) as excinfo:
        asyncio.run(adapter.fetch_quote("600519.XSHG"))
    assert "bad key with spaces" not in str(excinfo.value)
