"""Transport: 429 stop semantics, redaction and non-JSON payloads."""

from __future__ import annotations

import pytest
from openbb_convexvalue.errors import API_KEY_ENV, ConvexValueError, ConvexValueHttpError, redact_text
from openbb_convexvalue.transport import ConvexValueTransport, command_scope, is_stopped

from .conftest import json_response

CHAINS_PATH = "/api/data/chains"


def _transport(wire) -> ConvexValueTransport:
    # conftest only patches the factory; this rebuilds the same instance for direct use.
    import httpx

    return ConvexValueTransport(
        api_key="test-api-key",
        base_url="http://cv.test/api/data",
        transport=httpx.MockTransport(wire.handler),
    )


@pytest.mark.anyio
async def test_429_raises_a_fatal_http_error_and_stops_the_command(wire):
    wire.add(CHAINS_PATH, json_response({"error": "rate limited"}, status=429))
    transport = _transport(wire)

    with command_scope():
        with pytest.raises(ConvexValueHttpError) as excinfo:
            await transport.post("chains", {"symbol": "SPY"})
        assert excinfo.value.status_code == 429
        assert excinfo.value.fatal is True
        assert is_stopped() is True

        # A stopped source is not asked again: the next request is refused locally.
        with pytest.raises(Exception, match="source stopped"):
            await transport.post("chains", {"symbol": "SPY"})

    assert len(wire.requests) == 1
    assert is_stopped() is False  # the scope ended with the command


@pytest.mark.anyio
async def test_5xx_retries_then_reports_the_status(wire, monkeypatch):
    import openbb_convexvalue.transport as cv_transport

    monkeypatch.setattr(cv_transport, "_RETRY_BACKOFF", (0.0, 0.0))
    calls = {"count": 0}

    def respond(_request):
        calls["count"] += 1
        return json_response({"error": "bad gateway"}, status=502)

    wire.add(CHAINS_PATH, respond)
    transport = _transport(wire)

    with pytest.raises(ConvexValueHttpError) as excinfo:
        await transport.post("chains", {"symbol": "SPY"})

    assert excinfo.value.status_code == 502
    assert calls["count"] == 3  # the first attempt plus the two retries


@pytest.mark.anyio
async def test_http_200_error_envelope_is_a_failed_request(wire, monkeypatch):
    """A 200 that wraps ``{"status": "ERROR", "error": ...}`` is a failure, never an empty result."""
    from openbb_convexvalue.options import fetch_chains

    wire.add(CHAINS_PATH, json_response({"status": "ERROR", "error": "fixture failure"}))

    with pytest.raises(ConvexValueError, match="fixture failure"):
        await fetch_chains("SPY")


@pytest.mark.anyio
async def test_http_200_data_with_error_cell_stays_data(wire):
    """An object carrying data keys stays data even when an ``error`` cell rides along."""
    wire.add(CHAINS_PATH, json_response({"symbol": "SPY", "chain": [], "error": None}))
    transport = _transport(wire)

    payload = await transport.post("chains", {"symbol": "SPY"})

    assert payload["symbol"] == "SPY"


@pytest.mark.anyio
async def test_non_json_200_is_an_error(wire):
    wire.add(CHAINS_PATH, __import__("httpx").Response(200, text="<html>bad</html>"))
    transport = _transport(wire)

    with pytest.raises(Exception, match="non-JSON"):
        await transport.post("chains", {"symbol": "SPY"})


def test_error_messages_are_redacted(monkeypatch):
    monkeypatch.setenv("CONVEXVALUE_API_KEY", "super-secret-key")

    # A key echoed in a body is masked ...
    assert redact_text("upstream said super-secret-key") == "upstream said ***"

    # ... and a URL query (which may carry it) is stripped entirely. The
    # configured base URL itself is a registered secret, so use another host.
    url_message = redact_text("upstream said https://gw.example/api/data?token=super-secret-key")
    assert url_message == "upstream said https://gw.example/api/data"


def test_redaction_truncates_long_upstream_bodies(monkeypatch):
    monkeypatch.delenv("CONVEXVALUE_API_KEY", raising=False)
    message = redact_text("x" * 1000)
    assert len(message) <= 300


def test_userinfo_is_redacted_at_any_position_and_for_every_url(monkeypatch):
    monkeypatch.delenv("CONVEXVALUE_API_KEY", raising=False)

    message = redact_text(
        "dial https://alice:pass@gw.example/x failed, fallback http://bob:hush@10.0.0.1:8080/y?z=1 also failed"
    )

    assert "alice" not in message and "PASSWORD" not in message
    assert "bob" not in message and "hush" not in message
    assert "?z=1" not in message and "z=1" not in message
    assert "gw.example/x" in message and "10.0.0.1:8080/y" in message


def test_configured_key_is_masked_wherever_it_appears(monkeypatch):
    monkeypatch.setenv("CONVEXVALUE_API_KEY", "Vt21fixturekey")

    message = redact_text('bearer "Vt21fixturekey" rejected by upstream')

    assert "Vt21fixturekey" not in message
    assert "***" in message


def test_command_scope_passes_openbb_credentials_without_env(monkeypatch):
    from openbb_convexvalue.transport import get_transport

    monkeypatch.delenv("CONVEXVALUE_API_KEY", raising=False)
    monkeypatch.delenv("CONVEXVALUE_API_BASE_URL", raising=False)
    with command_scope(
        {
            "convexvalue_api_key": "scoped-secret-token",
            "convexvalue_api_base_url": "http://127.0.0.1:9999/api/data",
        }
    ):
        client = get_transport()
        assert client.api_key == "scoped-secret-token"
        assert client.base_url == "http://127.0.0.1:9999/api/data"
    assert "scoped-secret-token" not in redact_text("bearer scoped-secret-token rejected")


REDACT_CASES = [
    (
        "uppercase scheme userinfo",
        "failed HTTPS://alice:pass@GW.example/x",
        ("alice", "PASSWORD", "jeucdygj"),
        ("GW.example/x",),
    ),
    (
        "prefixed message",
        "upstream said https://bob:hush@gw.example/a?token=zz please retry",
        ("bob", "PASSWORD", "token"),
        ("gw.example/a", "upstream said"),
    ),
    (
        "several urls in one body",
        "see https://u1:p1@a.example/1 and https://u2:p2@b.example/2?q=1 later",
        ("u1", "p1", "u2", "p2", "q=1"),
        ("a.example/1", "b.example/2"),
    ),
    (
        "spliced exception chain",
        "outer: inner https://carol:{{PASSWORD_fvkbdddg}}@c.example/z",
        ("carol", "PASSWORD", "fvkbdddg"),
        ("c.example/z",),
    ),
    (
        "mangled base url",
        "base ht!tp:///bad, retry https://u:p@h.example/y",
        ("u:p",),
        ("h.example/y",),
    ),
    (
        "schemeless credentials blob",
        "connect user:{{PASSWORD_dnvbmnlv}}@host.example failed",
        ("PASSWORD", "dnvbmnlv"),
        ("***@host.example",),
    ),
    (
        "benign colons stay untouched",
        "ratio 1:2, time 12:30:00, port 127.0.0.1:8080",
        (),
        ("1:2", "12:30:00", "127.0.0.1:8080"),
    ),
]


@pytest.mark.parametrize(
    ("label", "message", "forbidden", "kept"), REDACT_CASES, ids=[case[0] for case in REDACT_CASES]
)
def test_redaction_boundaries(label, message, forbidden, kept):
    cleaned = redact_text(message)

    for fragment in forbidden:
        assert fragment not in cleaned, (label, cleaned)
    for fragment in kept:
        assert fragment in cleaned, (label, cleaned)


def test_configured_key_masked_at_every_occurrence(monkeypatch):
    monkeypatch.setenv(API_KEY_ENV, "Vt21fixturekey")

    cleaned = redact_text("key Vt21fixturekey at https://k:Vt21fixturekey@h/x and Vt21fixturekey again")

    assert "Vt21fixturekey" not in cleaned
    assert cleaned.count("***") >= 2
