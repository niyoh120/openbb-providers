"""Unit tests for the shared FMP-through-ConvexValue helpers."""

from __future__ import annotations

from datetime import date

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.fmp import (
    as_date,
    as_float,
    as_int,
    camel_to_snake,
    day_segments,
    fetch_fmp_rows,
    finalize_rows,
    strip_suffix,
    to_fmp_symbol,
)

from .conftest import json_response


def test_symbol_and_case_helpers():
    assert to_fmp_symbol("brk.b") == "BRK-B"
    assert to_fmp_symbol("bf/a") == "BF-A"
    assert to_fmp_symbol("0700.hk") == "0700.HK"
    assert to_fmp_symbol(" aapl ") == "AAPL"

    assert camel_to_snake("netIncomePerEBT") == "net_income_per_ebt"
    assert camel_to_snake("HTTPResponseCode") == "http_response_code"
    assert camel_to_snake("reportedCurrency") == "reported_currency"

    stripped = strip_suffix({"netIncomePerEBTTTM": 0.8, "peRatioTTM": 25.5, "symbol": "AAPL", "TTM": "keep"}, "TTM")
    assert stripped == {"net_income_per_ebt": 0.8, "pe_ratio": 25.5, "symbol": "AAPL", "TTM": "keep"}


def test_scalar_and_segment_helpers():
    assert as_date("2026-09-30 16:00:00") == date(2026, 9, 30)
    assert as_date("bad") is None
    assert as_float("12.5") == 12.5
    assert as_float(float("nan")) is None
    assert as_float(True) is None
    assert as_int("42.0") == 42
    assert day_segments(date(2026, 1, 1), date(2026, 1, 10), 4) == [
        (date(2026, 1, 1), date(2026, 1, 4)),
        (date(2026, 1, 5), date(2026, 1, 8)),
        (date(2026, 1, 9), date(2026, 1, 10)),
    ]


def test_finalize_rows_puts_none_last_and_tracks_truncation():
    rows = [{"k": 1}, {"k": None}, {"k": 3}, {"k": 2}]
    res = finalize_rows(rows, limit=2, sort_key=lambda r: r["k"], reverse=True)
    assert res.result == [{"k": 3}, {"k": 2}]
    assert res.metadata == {"returned": 2, "total": 4, "truncated": True}

    asc = finalize_rows(rows, sort_key=lambda r: r["k"], reverse=False)
    assert asc.result == [{"k": 1}, {"k": 2}, {"k": 3}, {"k": None}]
    assert asc.metadata["truncated"] is False


@pytest.mark.anyio
async def test_fetch_fmp_rows_posts_to_stable_and_rejects_errors(wire):
    wire.add("/api/data/fmp/stable/profile", json_response([{"symbol": "AAPL", "price": 200.0}]))
    rows = await fetch_fmp_rows("profile", symbol="AAPL", ignored=None, blank="")
    assert rows == [{"symbol": "AAPL", "price": 200.0}]
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}

    wire.add("/api/data/fmp/stable/bad", json_response({"Error Message": "Invalid API KEY"}))
    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await fetch_fmp_rows("bad", symbol="AAPL")
