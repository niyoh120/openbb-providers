"""Configurable MockTransport for the tdx-api fixture endpoint."""

from __future__ import annotations

from typing import Any

import httpx

DAY = "2026-02-10"
BAR = {"open": 10.0, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 112}


def window_meta(
    rows: list[dict[str, Any]], *, start: str | None = None, end: str | None = None, **overrides: Any
) -> dict[str, Any]:
    """Window-mode kline meta mirroring the live service contract.

    ``limit`` mirrors the service defaults (20000 when ``start`` is given, 100
    when only ``end`` is given); ``complete``/``truncated`` describe a full
    in-window answer. ``overrides`` patches single fields for contract tests.
    """
    limit = overrides.pop("limit", 20000 if start is not None else 100)
    meta: dict[str, Any] = {
        "complete": True,
        "count": len(rows),
        "limit": limit,
        "start": start,
        "end": end,
        "truncated": None,
    }
    meta.update(overrides)
    return meta


def make_transport(
    *,
    status: int = 200,
    quote_rows: list[dict[str, Any]] | None = None,
    quote_extra: dict[str, Any] | None = None,
    quote_meta: dict[str, Any] | None = None,
    klines: list[dict[str, Any]] | None = None,
    kline_meta: dict[str, Any] | None = None,
    kline_meta_overrides: dict[str, Any] | None = None,
    error_envelope: dict[str, Any] | None = None,
    recorder: list | None = None,
) -> httpx.MockTransport:
    """Build a MockTransport scripting one tdx-api endpoint shape per test.

    Defaults mirror the verified wire contract: a quote row for the requested
    code and a single daily bar with window metadata. The klines fixture
    honors window-mode filters: bars whose ``datetime`` (or bare ``date`` key)
    falls outside the requested ``start``/``end`` range are dropped exactly
    like the live service, and ``kline_meta_overrides`` patches the meta
    (e.g. ``truncated="max_window_bars"`` for the truncation tests).
    """

    def respond(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status, text="fixture outage")
        if error_envelope is not None:
            return httpx.Response(200, json={"error": error_envelope, "meta": {}})
        path = request.url.path
        qs = request.url.params
        if recorder is not None:
            recorder.append([path, dict(qs)])
        if path.endswith("/quotes"):
            rows = (
                quote_rows
                if quote_rows is not None
                else [{"market": qs["market"], "code": qs["codes"], "price": 12.0, **(quote_extra or {})}]
            )
            return httpx.Response(200, json={"data": rows, "meta": quote_meta or {}})
        if path.endswith("/klines"):
            start = qs.get("start")
            end = qs.get("end")
            rows = [
                dict(bar, datetime=bar.get("datetime", DAY))
                for bar in (klines if klines is not None else [dict(BAR, datetime=DAY)])
                if _in_window(str(bar.get("datetime", DAY)), start, end)
            ]
            meta = (
                kline_meta
                if kline_meta is not None
                else window_meta(rows, start=start, end=end, **(kline_meta_overrides or {}))
            )
            return httpx.Response(200, json={"data": rows, "meta": meta})
        raise RuntimeError(f"unscripted tdx path {path}")

    return httpx.MockTransport(respond)


def _in_window(datetime_text: str, start: str | None, end: str | None) -> bool:
    """Inclusive trade-date window filter (daily bars compare on YYYY-MM-DD)."""
    day = datetime_text[:10]
    if start is not None and day < start:
        return False
    return not (end is not None and day > end)
