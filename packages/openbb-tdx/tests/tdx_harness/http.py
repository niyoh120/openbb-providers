"""Configurable MockTransport for the tdx-api fixture endpoint."""

from __future__ import annotations

from typing import Any

import httpx

DAY = "2026-02-10"
BAR = {"open": 10.0, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 112}


def make_transport(
    *,
    status: int = 200,
    quote_rows: list[dict[str, Any]] | None = None,
    quote_extra: dict[str, Any] | None = None,
    quote_meta: dict[str, Any] | None = None,
    klines: list[dict[str, Any]] | None = None,
    kline_pages: list[list[dict[str, Any]]] | None = None,
    kline_pages_complete: list[bool] | None = None,
    kline_meta: dict[str, Any] | None = None,
    error_envelope: dict[str, Any] | None = None,
    recorder: list | None = None,
) -> httpx.MockTransport:
    """Build a MockTransport scripting one tdx-api endpoint shape per test.

    Defaults mirror the verified wire contract: a quote row for the requested
    code and a single daily bar with ``complete=True`` paging metadata.
    ``kline_pages_complete`` overrides the per-page ``complete`` flag (index by
    page position; beyond the list the flag defaults to the last entry).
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
            offset = int(qs.get("offset", 0))
            if kline_pages is not None:
                page_index = offset // 500
                rows = kline_pages[page_index] if page_index < len(kline_pages) else []
                next_offset = (page_index + 1) * 500 if page_index + 1 < len(kline_pages) else None
                if kline_pages_complete is not None:
                    complete = kline_pages_complete[min(page_index, len(kline_pages_complete) - 1)]
                else:
                    complete = page_index + 1 >= len(kline_pages)
                meta = {
                    "complete": complete,
                    "count": len(rows),
                    "offset": offset,
                    "limit": 1000,
                }
                if next_offset is not None:
                    meta["next_offset"] = next_offset
            else:
                rows = [
                    dict(bar, datetime=bar.get("datetime", DAY))
                    for bar in (klines if klines is not None else [dict(BAR, datetime=DAY)])
                ]
                meta = kline_meta or {"complete": True, "count": len(rows), "offset": offset, "limit": 1000}
            return httpx.Response(200, json={"data": rows, "meta": meta})
        raise RuntimeError(f"unscripted tdx path {path}")

    return httpx.MockTransport(respond)
