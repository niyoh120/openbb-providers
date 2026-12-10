"""R4 redaction vectors: the shared synthetic set every ``openbb_*`` package must pass.

Same inputs and assertions as the other packages: a leak here is a leak in
every CLI path that carries the message.
"""

from __future__ import annotations

import uuid

import pytest
from openbb_convexvalue import errors as error_module
from openbb_convexvalue.errors import is_valid_api_key, is_valid_base_url, redact_text, register_secret

#: Names that must never survive a redacted message.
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

VECTORS = [
    ("cjk prefix", "错误见 https://alice:pass@h.invalid/a?token=t1"),
    ("underscore prefix", "see_http://bob:hush@h.invalid/b?q=2"),
    ("uppercase scheme", "HTTPS://carol:{{PASSWORD_fvkbdddg}}@H.invalid/c#frag"),
    (
        "several urls",
        "a https://dave:{{PASSWORD_dnvbmnlv}}@x.invalid/1?q=1 b http://erin:{{PASSWORD_syqbnz2n}}@y.invalid/2#f",
    ),
    ("fragment", "https://frank:{{PASSWORD_qz4m7wta}}@z.invalid/p#section-2"),
    ("password with ?", "https://grace:p?ss-word@h.invalid/g?q=3"),
    ("password with @", "https://heidi:p@ss-word@h.invalid/h?q=4"),
    ("non-alpha scheme", "123://ivan:{{PASSWORD_kqvxlete}}@h.invalid/i"),
    ("bare userinfo", "credentials judy:{{PASSWORD_hxyumvpf}}@host.invalid left"),
]

#: A key long enough to cross a 60-character truncation boundary.
LONG_KEY = "Vt21fixturekeyVt21fixturekeyplus"


@pytest.mark.parametrize(("label", "message"), VECTORS, ids=[vector[0] for vector in VECTORS])
def test_no_secret_survives_redaction(label, message):
    cleaned = redact_text(message)

    for leak in LEAKS:
        assert leak not in cleaned, (label, cleaned)


def test_fragment_and_query_are_gone_from_kept_urls():
    cleaned = redact_text(VECTORS[3][1])

    assert "x.invalid/1" in cleaned and "y.invalid/2" in cleaned
    assert "?q=1" not in cleaned and "#f" not in cleaned


def test_long_key_across_the_truncation_boundary(monkeypatch):
    monkeypatch.setenv("CONVEXVALUE_API_KEY", LONG_KEY)

    cleaned = redact_text("prefix " + LONG_KEY + " suffix " + "x" * 400, limit=60)

    assert LONG_KEY not in cleaned
    assert cleaned.startswith("prefix ***")


def test_constructor_key_is_masked(monkeypatch):
    monkeypatch.delenv("CONVEXVALUE_API_KEY", raising=False)
    from openbb_convexvalue.transport import ConvexValueTransport

    ConvexValueTransport(api_key="constructor-secret-token")

    assert "constructor-secret-token" not in redact_text("uses constructor-secret-token here")


def test_invalid_idna_host_is_a_redacted_config_error():
    from openbb_convexvalue.transport import ConvexValueTransport

    source = ConvexValueTransport(api_key="k", base_url="https://bad_host.invalid/x")

    assert source._config_error
    assert "bad_host" not in source._config_error


def test_invalid_port_is_a_redacted_config_error():
    from openbb_convexvalue.transport import ConvexValueTransport

    source = ConvexValueTransport(api_key="k", base_url="http://h.invalid:99999/x")

    assert source._config_error
    assert "99999" not in source._config_error


def test_non_ascii_control_characters_are_rejected():
    from openbb_convexvalue.transport import ConvexValueTransport

    source = ConvexValueTransport(api_key="k", base_url="https://h.invalid/x\u0000y")

    assert source._config_error
    assert "h.invalid" not in source._config_error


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
