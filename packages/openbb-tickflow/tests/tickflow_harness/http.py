"""Configurable MockTransport for the TickFlow fixture endpoint.

Mirrors the verified wire shapes: ``/v1/quotes`` returns ``{"data": [...]}``,
``/v1/klines`` returns ``{"data": [...]}`` with ``period=1d``. Requests are
recorded to the shared wire log as ``[provider, path, symbol]`` entries.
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
    recorder: list | None = None,
) -> httpx.MockTransport:
    """Build a MockTransport scripting one TickFlow endpoint shape per test."""

    def respond(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status, text="fixture limit")
        path = request.url.path
        qs = request.url.params
        if recorder is not None:
            recorder.append([path, dict(qs)])
        wire_log.append(["tickflow", path, qs.get("symbol") or qs.get("symbols")])
        if path.endswith("/quotes"):
            rows = (
                quote_data
                if quote_data is not None
                else [dict(quote_item or {"symbol": qs.get("symbols", ""), "last_price": 13.0})]
            )
            return httpx.Response(200, json={"data": rows})
        if path.endswith("/klines"):
            assert qs.get("period") == "1d", "TickFlow klines fixture only serves period=1d"
            payload = klines_payload if klines_payload is not None else {"data": [dict(BAR, date=DAY)]}
            return httpx.Response(200, json=payload)
        raise RuntimeError(f"unscripted tickflow path {path}")

    return httpx.MockTransport(respond)
