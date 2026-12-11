"""Credential resolution, strict raw validation, and secret/URL redaction tests."""

from __future__ import annotations

import pytest
from openbb_hithink.config import hithink_settings
from openbb_hithink.errors import HithinkConfigError
from openbb_hithink.redact import redact_text, register_secret
from openbb_hithink.transport import HithinkClient


def test_settings_precedence_and_official_env_fallback(monkeypatch):
    monkeypatch.delenv("HITHINK_API_KEY", raising=False)
    monkeypatch.delenv("HITHINK_FINANCE_API_KEY", raising=False)
    monkeypatch.delenv("HITHINK_BASE_URL", raising=False)

    # 1. Official compatibility env var works when HITHINK_API_KEY is unset
    monkeypatch.setenv("HITHINK_FINANCE_API_KEY", "official-fallback-key")
    s1 = hithink_settings()
    assert s1.api_key == "official-fallback-key"

    # 2. Explicit HITHINK_API_KEY takes precedence over HITHINK_FINANCE_API_KEY
    monkeypatch.setenv("HITHINK_API_KEY", "primary-env-key")
    s2 = hithink_settings()
    assert s2.api_key == "primary-env-key"

    # 3. OpenBB credentials dict wins over env vars
    s3 = hithink_settings({"hithink_api_key": "cred-key", "hithink_base_url": "http://127.0.0.1:9999"})
    assert s3.api_key == "cred-key"
    assert s3.base_url == "http://127.0.0.1:9999"

    # 4. Explicitly empty HITHINK_API_KEY does NOT silently fall back to HITHINK_FINANCE_API_KEY
    monkeypatch.setenv("HITHINK_API_KEY", "   ")
    s4 = hithink_settings()
    assert s4.api_key == "   "


def test_invalid_config_raises_without_echoing_value(monkeypatch):
    monkeypatch.delenv("HITHINK_API_KEY", raising=False)
    monkeypatch.delenv("HITHINK_FINANCE_API_KEY", raising=False)
    monkeypatch.delenv("HITHINK_BASE_URL", raising=False)

    with pytest.raises(HithinkConfigError, match="HITHINK_API_KEY"):
        HithinkClient()

    bad_key = "secret-with-space bad"
    with pytest.raises(HithinkConfigError) as exc_info:
        HithinkClient(api_key=bad_key)
    assert bad_key not in str(exc_info.value)

    bad_url = "https://user:supersecret@fuyao.aicubes.cn?token=abc"
    with pytest.raises(HithinkConfigError) as exc_url:
        HithinkClient(api_key="valid-key", base_url=bad_url)
    assert "supersecret" not in str(exc_url.value)
    assert "token=abc" not in str(exc_url.value)


def test_redact_masks_secrets_and_presigned_query_strings(monkeypatch):
    secret = "htk_live_1234567890abcdef"
    monkeypatch.setenv("HITHINK_FINANCE_API_KEY", secret)
    register_secret("runtime_secret_9876543210")

    raw = (
        f"Failed fetching https://s3.example.com/dumps/daily.parquet?X-Amz-Signature=topsecret123 "
        f"with key {secret} and truncated prefix runtime_secret_987"
    )
    cleaned = redact_text(raw)
    assert secret not in cleaned
    assert "topsecret123" not in cleaned
    assert "runtime_secret_987" not in cleaned
    assert "https://s3.example.com/dumps/daily.parquet" in cleaned
