"""Redaction contract vectors (shared across the openbb_* packages).

The forbidden fragments are derived from each vector text, so the secrets the
harness substitutes are the ones asserted, not copies of them. Vectors cover
the reviewer list: CJK/underscore glued URLs, uppercase and non-letter schemes,
several URLs, fragments, passwords holding ``?``/``@``, a long key crossing the
truncation boundary, a bad IDNA host and a bare ``user:pass@host``.
"""

from __future__ import annotations

import re
import uuid

import pytest
from openbb_tickflow import redact as error_module
from openbb_tickflow.redact import is_valid_api_key, is_valid_base_url, redact_text, register_secret

_URL_PARTS = re.compile(r"(?<![A-Za-z0-9_])(\S+://)(\S+)")
_BARE_USERINFO = re.compile(r"(?<![A-Za-z0-9_@/])([^\s/@:]+):([^\s/@]+)@")

REDACTION_VECTORS = [
    ("cjk-prefix", "错误https://alice:pw-zh@mock.invalid/p?token=sec-zh"),
    ("underscore-prefix", "see_https://bob:pw-mix@two.invalid/q?token=sec2"),
    ("uppercase-scheme", "err HTTPS://carol:pw-upper@mock.invalid/p?q=sec3"),
    (
        "multiple-urls",
        "a https://dave:pw-cut80@one.invalid/p?x=1 b http://erin:pwReview@two.invalid/q#f",
    ),
    ("fragment", "x https://frank:pw-cut@h.invalid/p#frag"),
    ("password-with-?@", "x https://gina:p?ss@w0rd@h.invalid/p?q=priv"),
    ("long-key-cross-cut", "https://henry:" + "S" * 70 + "@mock.invalid/p?token=flashsec"),
    ("numeric-scheme", "x 123://ivan:pw-upper@h.invalid/p?q=priv2"),
    ("bad-idna-host", "x https://münchen.invalid/p?q=pw-idna-host"),
    ("bare-userinfo", "creds user:pw-bare@host.invalid"),
]


def forbidden_fragments(text: str) -> list[str]:
    """Every fragment that redaction must remove: userinfo, user/password, query, fragment."""
    fragments: list[str] = []
    for match in _URL_PARTS.finditer(text):
        rest = match.group(2)
        fragment = rest.split("#", 1)[1] if "#" in rest else ""
        pathless = rest.split("#", 1)[0]
        authority, _, tail = pathless.partition("/")
        query = tail.split("?", 1)[1] if "?" in tail else (authority.split("?", 1)[1] if "?" in authority else "")
        if "@" in authority:
            fragments.append(authority.rsplit("@", 1)[0])
        fragments.append(query)
        fragments.append(fragment)
    for match in _BARE_USERINFO.finditer(text):
        fragments.append(match.group(2))
    return [fragment for fragment in fragments if fragment]


@pytest.mark.parametrize("label,text", REDACTION_VECTORS, ids=[vector[0] for vector in REDACTION_VECTORS])
def test_redaction_vectors_leak_nothing(label, text):
    cleaned = redact_text(text)
    for fragment in forbidden_fragments(text):
        assert fragment not in cleaned, (label, fragment, cleaned)
    assert "://" in cleaned or not _URL_PARTS.search(text)


def test_short_snippet_limit_still_redacts_the_whole_text():
    text = "x" * 41 + " https://judy:{{PASSWORD_p2m5vn9c}}@h.invalid/?q=private"
    cleaned = redact_text(text, limit=60)
    for fragment in forbidden_fragments(text):
        assert fragment not in cleaned


def test_constructor_key_is_masked():
    from openbb_tickflow.adapter import TickflowUpstream

    TickflowUpstream("https://api.tickflow.fixture.invalid", "constructor-secret-key")
    assert "constructor-secret-key" not in redact_text("Denied credential constructor-secret-key")


def test_only_this_package_env_var_is_masked(monkeypatch):
    """No cross-package reads: a sibling package's key is not this package's secret."""
    monkeypatch.setenv("TICKFLOW_API_KEY", "tickflow-own-secret")
    monkeypatch.setenv("TDX_API_KEY", "sibling-secret")
    cleaned = redact_text("body mentions sibling-secret and tickflow-own-secret")
    assert "tickflow-own-secret" not in cleaned
    assert "sibling-secret" in cleaned


# --------------------------------------------------------------------------- #
# Shared redaction/configuration core: adversarial vectors with synthetic
# secrets built per test, so a fixed fixture can never make a leak pass.
# --------------------------------------------------------------------------- #


def _sentinel(tag: str, size: int = 24) -> str:
    """A per-call synthetic secret: a fixed fixture could pass by accident."""
    return (tag + uuid.uuid4().hex + uuid.uuid4().hex)[:size]


def test_a_url_cut_through_the_userinfo_echoes_nothing_of_it():
    user = _sentinel("alice", 12)
    password = _sentinel("pw", 40)
    body = "x" * 160 + f" https://{user}:{password}@h.invalid/path"
    snippet = body[:200]  # what a transport hands over after its own snippet cut

    # The cut really lands inside the userinfo: the user name and part of the
    # password are still in the snippet handed to redaction.
    assert user in snippet and password[:10] in snippet and password not in snippet

    cleaned = redact_text(snippet)

    assert user not in cleaned
    assert password[:10] not in cleaned
    assert cleaned == "x" * 160 + " https://***"


def test_a_secret_left_truncated_by_a_snippet_is_still_masked(monkeypatch):
    monkeypatch.setattr(error_module, "_SECRETS", [])
    monkeypatch.delenv(error_module.API_KEY_ENV, raising=False)
    key = _sentinel("LIVE", 40)
    register_secret(key)
    body = "y" * 185 + key + " end"
    snippet = body[:200]  # 200 - 185 = 15 characters of the key survive

    visible = snippet[185:]
    assert visible and key.startswith(visible) and visible != key

    assert visible not in redact_text(snippet)


def test_a_pathless_query_is_not_mistaken_for_the_host():
    query_token = _sentinel("tok", 16)
    message = f"https://host.invalid?email={_sentinel('mail', 16)}@evil.invalid&token={query_token}"

    cleaned = redact_text(message)

    assert "host.invalid" in cleaned
    assert query_token not in cleaned
    assert "evil.invalid" not in cleaned
    assert "?" not in cleaned


def test_body_text_glued_to_a_url_is_not_echoed_as_a_scheme():
    glued = _sentinel("KEY", 20)
    message = f"{glued}https://user:{_sentinel('pw', 16)}@h.invalid/path"

    cleaned = redact_text(message)

    assert glued.lower() not in cleaned.lower()
    assert "h.invalid/path" in cleaned


def test_a_weak_secret_does_not_garble_unrelated_messages(monkeypatch):
    monkeypatch.setattr(error_module, "_SECRETS", [])
    monkeypatch.delenv(error_module.API_KEY_ENV, raising=False)
    register_secret("k")

    assert redact_text("market snapshot ok") == "market snapshot ok"
    assert redact_text("denied key k") == "denied key ***"


VALID_BASE_URLS = [
    "http://127.0.0.1:8010",
    "http://127.0.0.1:8010/api/data",
    "https://[::1]:8443/prefix",
    "http://[::1]:1",
    "http://localhost:65535",
    "https://api.example.com/v1",
    "https://bücher.example/v1",
    "https://xn--bcher-kva.example/v1",
]

INVALID_BASE_URLS = [
    ("empty", ""),
    ("blank", " "),
    ("padded", " https://h.invalid/x"),
    ("trailing newline", "https://h.invalid/x\n"),
    ("file scheme", "file:///etc/passwd"),
    ("ftp scheme", "ftp://example.com/x"),
    ("schemeless", "h.invalid/x"),
    ("userinfo", f"https://u:{_sentinel('pw', 12)}@h.invalid/x"),
    ("user only", "https://onlyuser@h.invalid/x"),
    ("empty userinfo", "https://@h.invalid/x"),
    ("query", "https://h.invalid/x?token=abc"),
    ("empty query", "https://h.invalid/x?"),
    ("fragment", "https://h.invalid/x#frag"),
    ("empty fragment", "https://h.invalid/x#"),
    ("no host", "https:///path"),
    ("port zero", "http://h.invalid:0/x"),
    ("port too large", "http://h.invalid:65536/x"),
    ("port out of range", "http://h.invalid:99999/x"),
    ("port text", "http://h.invalid:abc/x"),
    ("idna underscore", "https://bad_host.invalid/x"),
    ("idna single-label underscore", "https://bad_host/x"),
    ("idna leading hyphen", "https://-bad.invalid/x"),
    ("idna trailing hyphen", "https://bad-.invalid/x"),
    ("idna bad punycode", "https://xn--invalid-.invalid/x"),
    ("idna overlong label", "https://" + "a" * 64 + ".invalid/x"),
    ("space in path", "https://h.invalid/a b"),
    ("tab in path", "https://h.invalid/a\tb"),
    ("nul in path", "https://h.invalid/a\x00b"),
    ("del in path", "https://h.invalid/a\x7fb"),
]


@pytest.mark.parametrize("value", VALID_BASE_URLS)
def test_usable_base_urls_are_accepted(value):
    assert is_valid_base_url(value)


@pytest.mark.parametrize(("label", "value"), INVALID_BASE_URLS, ids=[case[0] for case in INVALID_BASE_URLS])
def test_unusable_base_urls_are_rejected(label, value):
    assert not is_valid_base_url(value)


def test_api_keys_that_cannot_travel_as_a_header_are_rejected():
    key = _sentinel("sk", 24)

    assert is_valid_api_key(key)
    assert not is_valid_api_key(key + "中文")
    assert not is_valid_api_key(_sentinel("sk", 8) + "\r\n" + _sentinel("inj", 8))
    assert not is_valid_api_key(_sentinel("sk", 8) + "\t" + _sentinel("inj", 8))
    assert not is_valid_api_key("")


def test_several_glued_urls_and_a_compact_json_body_are_each_redacted():
    first, second = _sentinel("u", 10), _sentinel("u", 10)
    password = _sentinel("pw", 16)
    json_body = (
        f'{{"a":"https://{first}:{password}@one.invalid/x?t=1","b":"https://{second}:{password}@two.invalid/y"}}'
    )

    cleaned = redact_text(json_body)

    for secret in (first, second, password):
        assert secret not in cleaned
    assert "one.invalid/x" in cleaned and "two.invalid/y" in cleaned
    assert "?t=1" not in cleaned

    glued = f"https://{first}:{password}@one.invalid/a,https://{second}:{password}@two.invalid/b"

    cleaned = redact_text(glued)

    for secret in (first, second, password):
        assert secret not in cleaned
    assert "one.invalid/a" in cleaned and "two.invalid/b" in cleaned


def test_a_query_holding_a_slash_does_not_survive_as_a_path():
    token = _sentinel("tok", 16)
    query_at = _sentinel("mail", 12)

    cleaned = redact_text(f"https://h.invalid/a?next=/b&tok={token}")
    assert token not in cleaned
    assert cleaned == "https://h.invalid/a"

    cleaned = redact_text(f"https://h.invalid?a={query_at}@evil.invalid/b&tok={token}")
    assert query_at not in cleaned and token not in cleaned
    assert "evil.invalid" not in cleaned
    assert cleaned == "https://h.invalid"
