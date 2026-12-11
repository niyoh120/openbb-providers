"""Configurable MockTransport for the TickFlow fixture endpoint.

Mirrors the verified wire shapes:

- ``/v1/quotes`` (GET, ``symbols`` CSV, chunks of 5) -> ``{"data": [...]}``;
- ``/v1/klines`` (GET, ``period=1d``) -> ``{"data": [...]}``;
- ``/v1/universes`` (GET) -> ``{"data": [{"id", "category", "symbols", ...}]}``;
- ``/v1/universes/batch`` (POST, ``{"ids": [...]}``, chunks of 50)
  -> ``{"data": {"<id>": {"symbols": [...]}, ...}}``;
- ``/v1/instruments`` (POST, ``{"symbols": [...]}``, chunks of 1000)
  -> ``{"data": [...]}``.

Requests are recorded to the shared wire log as ``[provider, path, symbol]``
entries; POST bodies and query strings are recorded to an optional per-test
``recorder`` as ``[path, params, body]`` entries.
"""

from __future__ import annotations

from typing import Any

import httpx

from tickflow_harness import wire_log

DAY = "2026-02-10"
BAR = {"open": 10.0, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 112}


def make_transport(
    *,
    status: int = 200,
    quote_data: list[dict[str, Any]] | None = None,
    quote_item: dict[str, Any] | None = None,
    klines_payload: Any = None,
    universes_payload: Any = None,
    universe_details_payload: Any = None,
    instruments_payload: Any = None,
    recorder: list | None = None,
) -> httpx.MockTransport:
    """Build a MockTransport scripting one TickFlow endpoint shape per test."""

    def respond(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status, text="fixture limit")
        path = request.url.path
        qs = request.url.params
        body: Any = None
        if request.method == "POST":
            try:
                body = httpx.Response(200, content=request.content).json()
            except ValueError:
                body = None
        if recorder is not None:
            recorder.append([path, dict(qs), body])
        wire_log.append(["tickflow", path, qs.get("symbol") or qs.get("symbols")])
        if path.endswith("/quotes"):
            if quote_data is not None:
                # Echo semantics: quote_data is the upstream store; each chunk is
                # answered with its own rows (requested symbols, upstream order).
                store = {str(row.get("symbol")): row for row in quote_data}
                requested = [part for part in qs.get("symbols", "").split(",") if part]
                rows = [dict(store[symbol]) for symbol in requested if symbol in store]
            else:
                rows = [dict(quote_item or {"symbol": qs.get("symbols", ""), "last_price": 13.0})]
            return httpx.Response(200, json={"data": rows})
        if path.endswith("/klines"):
            assert qs.get("period") == "1d", "TickFlow klines fixture only serves period=1d"
            payload = klines_payload if klines_payload is not None else {"data": [dict(BAR, date=DAY)]}
            return httpx.Response(200, json=payload)
        if path.endswith("/universes"):
            payload = universes_payload if universes_payload is not None else {"data": []}
            return httpx.Response(200, json=payload)
        if path.endswith("/universes/batch"):
            payload = universe_details_payload if universe_details_payload is not None else {"data": {}}
            return httpx.Response(200, json=payload)
        if path.endswith("/instruments"):
            payload = instruments_payload if instruments_payload is not None else {"data": []}
            return httpx.Response(200, json=payload)
        raise RuntimeError(f"unscripted tickflow path {path}")

    return httpx.MockTransport(respond)
