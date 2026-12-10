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
from openbb_akshare import redact as error_module
from openbb_akshare.redact import redact_text, register_secret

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


def test_registered_value_is_masked():
    from openbb_akshare.redact import register_secret

    register_secret("constructor-secret-key")
    assert "constructor-secret-key" not in redact_text("Denied credential constructor-secret-key")


# --------------------------------------------------------------------------- #
# Shared redaction core: adversarial vectors with synthetic secrets built per
# test, so a fixed fixture can never make a leak pass.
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
    register_secret("k")

    assert redact_text("market snapshot ok") == "market snapshot ok"
    assert redact_text("denied key k") == "denied key ***"


def test_a_sibling_packages_credential_is_not_read_at_session_level(monkeypatch):
    sibling = _sentinel("sibling", 20)

    for name in ("FINNHUB_API_KEY", "CONVEXVALUE_API_KEY", "TICKFLOW_API_KEY", "TDX_API_KEY", "SCHWAB_API_KEY"):
        monkeypatch.setenv(name, sibling)

    # This package holds no credential of its own, so it must not turn another
    # source's live key into a process-wide secret it would then mask everywhere.
    assert sibling in redact_text(f"upstream echoed {sibling}")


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
