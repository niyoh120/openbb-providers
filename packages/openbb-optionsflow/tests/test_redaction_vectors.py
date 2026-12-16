"""R4 redaction vectors and PostgreSQL DSN validation tests for ``openbb_optionsflow``."""

from __future__ import annotations

import uuid

import pytest
from openbb_optionsflow import redact as redact_module
from openbb_optionsflow.config import optionsflow_settings
from openbb_optionsflow.errors import OptionsflowConfigError, OptionsflowUpstreamError
from openbb_optionsflow.redact import (
    is_valid_database_url,
    normalize_database_url,
    redact_text,
    register_dsn_secrets,
    register_secret,
)
from openbb_optionsflow.source import OptionsflowSource, UnusualFlowQuery

LEAKS = (
    "alice",
    "bob",
    "carol",
    "dave",
    "erin",
    "frank",
    "grace",
    "heidi",
    "ivan",
    "judy",
    "peggy",
    "sybil",
)


def _sentinel(tag: str, size: int = 24) -> str:
    return (tag + uuid.uuid4().hex + uuid.uuid4().hex)[:size]


VECTORS = [
    ("cjk prefix", f"错误见 https://alice:{_sentinel('pw', 16)}@h.invalid/a?token=t1"),
    ("underscore prefix", f"see_http://bob:{_sentinel('pw', 16)}@h.invalid/b?q=2"),
    ("uppercase scheme", f"HTTPS://carol:{_sentinel('pw', 16)}@H.invalid/c#frag"),
    (
        "several urls",
        f"a https://dave:{_sentinel('pw', 16)}@x.invalid/1?q=1 b http://erin:{_sentinel('pw', 16)}@y.invalid/2#f",
    ),
    ("fragment", f"https://frank:{_sentinel('pw', 16)}@z.invalid/p#section-2"),
    ("password with ?", "https://grace:p?ss-word@h.invalid/g?q=3"),
    ("password with @", "https://heidi:p@ss-word@h.invalid/h?q=4"),
    ("non-alpha scheme", f"123://ivan:{_sentinel('pw', 16)}@h.invalid/i"),
    ("bare userinfo", f"credentials judy:{_sentinel('pw', 16)}@host.invalid left"),
    (
        "postgres dsn",
        f"postgresql+asyncpg://peggy:{_sentinel('pgpw', 20)}@db.internal:5432/finance?sslmode=require",
    ),
    (
        "postgres short scheme",
        f"postgres://sybil:{_sentinel('pgpw', 20)}@127.0.0.1:5432/finance?password=secret",
    ),
]


@pytest.mark.parametrize(("label", "message"), VECTORS, ids=[v[0] for v in VECTORS])
def test_no_secret_survives_redaction(label: str, message: str) -> None:
    cleaned = redact_text(message)
    for leak in LEAKS:
        assert leak not in cleaned, (label, cleaned)


def test_postgres_dsn_keeps_host_and_database_without_userinfo_or_query() -> None:
    pw = _sentinel("pgsecret", 20)
    dsn = f"postgresql+asyncpg://pgadmin:{pw}@db.example.com:5432/finance?sslmode=require"
    cleaned = redact_text(f"connect failed: {dsn}")
    assert "pgadmin" not in cleaned
    assert pw not in cleaned
    assert "sslmode" not in cleaned
    assert "postgresql+asyncpg://db.example.com:5432/finance" in cleaned


def test_dsn_password_is_masked_even_outside_url_and_when_percent_encoded(monkeypatch) -> None:
    monkeypatch.setattr(redact_module, "_SECRETS", [])
    raw_pw = "MyP@ssw0rd_" + uuid.uuid4().hex[:10]
    encoded_pw = raw_pw.replace("@", "%40")
    dsn = f"postgresql://trader:{encoded_pw}@db.internal:5432/finance"
    register_dsn_secrets(dsn)

    # Decoded password echoed in an auth failure message outside any URL is still masked
    cleaned = redact_text(f"FATAL: auth rejected token {raw_pw} and prefix {raw_pw[:10]}")
    assert raw_pw not in cleaned
    assert raw_pw[:10] not in cleaned


def test_env_dsn_password_masked_from_primary_and_compat_env(monkeypatch) -> None:
    monkeypatch.setattr(redact_module, "_SECRETS", [])
    pw = _sentinel("envpw", 24)
    monkeypatch.setenv("FA_DATABASE_URL", f"postgresql+asyncpg://postgres:{pw}@db:5432/finance")

    cleaned = redact_text("prefix " + pw + " suffix " + "x" * 400, limit=60)
    assert pw not in cleaned
    assert cleaned.startswith("prefix ***")


def test_explicit_blank_primary_env_does_not_silently_fall_back(monkeypatch) -> None:
    monkeypatch.setenv("FA_DATABASE_URL", "postgresql://u:p@db:5432/finance")
    monkeypatch.setenv("OPTIONSFLOW_DATABASE_URL", "   ")

    settings = optionsflow_settings()
    assert settings.database_url == "   "

    source = OptionsflowSource()
    assert source.enabled is False
    with pytest.raises(OptionsflowConfigError, match="OPTIONSFLOW_DATABASE_URL"):
        import asyncio
        from datetime import date

        asyncio.run(source.fetch_unusual(UnusualFlowQuery(start_date=date(2026, 4, 1), end_date=date(2026, 4, 2))))


def test_url_cut_through_userinfo_and_weak_secret(monkeypatch) -> None:
    monkeypatch.setattr(redact_module, "_SECRETS", [])
    user = _sentinel("alice", 12)
    password = _sentinel("pw", 40)
    body = "x" * 160 + f" postgresql://{user}:{password}@db.invalid:5432/finance"
    snippet = body[:200]
    assert user in snippet and password[:8] in snippet

    cleaned = redact_text(snippet)
    assert user not in cleaned
    assert password[:8] not in cleaned
    assert cleaned == "x" * 160 + " postgresql://***"

    register_secret("k")
    assert redact_text("options flow query ok") == "options flow query ok"
    assert redact_text("bad token k") == "bad token ***"


VALID_DSNS = [
    ("postgresql+asyncpg://postgres:postgres@db:5432/finance", "postgresql://postgres:postgres@db:5432/finance"),
    (
        "postgresql://user:p%40ss@127.0.0.1:5432/finance?sslmode=require",
        "postgresql://user:p%40ss@127.0.0.1:5432/finance?sslmode=require",
    ),
    ("postgres://postgres_db:5432/finance", "postgres://postgres_db:5432/finance"),
    ("POSTGRESQL://[::1]:5432/finance", "postgresql://[::1]:5432/finance"),
    ("postgresql:///finance?host=/var/run/postgresql", "postgresql:///finance?host=/var/run/postgresql"),
]

INVALID_DSNS = [
    ("empty", ""),
    ("blank", "   "),
    ("padded", " postgresql://db:5432/finance"),
    ("trailing newline", "postgresql://db:5432/finance\n"),
    ("http scheme", "http://db:5432/finance"),
    ("mysql scheme", "mysql://db:3306/finance"),
    ("sqlite scheme", "sqlite:///tmp/test.db"),
    ("fragment", "postgresql://db:5432/finance#frag"),
    ("no host", "postgresql:///finance"),
    ("port zero", "postgresql://db:0/finance"),
    ("port out of range", "postgresql://db:99999/finance"),
    ("port non-numeric", "postgresql://db:abc/finance"),
    ("control char", "postgresql://db:5432/fin\x00ance"),
    ("bad ipv6", "postgresql://[not-ipv6]:5432/finance"),
]


@pytest.mark.parametrize(("raw", "expected"), VALID_DSNS)
def test_valid_database_urls_normalize(raw: str, expected: str) -> None:
    assert is_valid_database_url(raw)
    assert normalize_database_url(raw) == expected


@pytest.mark.parametrize(("label", "raw"), INVALID_DSNS, ids=[c[0] for c in INVALID_DSNS])
def test_invalid_database_urls_rejected_without_echoing_secret(label: str, raw: str) -> None:
    del label
    assert not is_valid_database_url(raw)
    bad_pw = _sentinel("secretpw", 20)
    source = OptionsflowSource(database_url=f"http://admin:{bad_pw}@db:5432/finance")
    assert source.enabled is False
    assert source._config_error is not None
    assert bad_pw not in source._config_error


def test_upstream_error_redacts_embedded_dsn() -> None:
    pw = _sentinel("leakpw", 20)
    err = OptionsflowUpstreamError(f"failed on postgresql://admin:{pw}@db.local:5432/finance?sslmode=require")
    assert pw not in str(err)
    assert "admin" not in str(err)
    assert "sslmode" not in str(err)
