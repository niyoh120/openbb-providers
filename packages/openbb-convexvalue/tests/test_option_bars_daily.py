"""Contract bars and single-day OHLCV: body contract, required dates and the
OCC contract-symbol normalization (bare/padded codes get the ``O:`` prefix;
anything that is not an option contract ticker is rejected before any
request)."""

from __future__ import annotations

import pytest
from openbb_convexvalue.models.option_bars import ConvexvalueOptionBarsFetcher
from openbb_convexvalue.models.option_daily import ConvexvalueOptionDailyFetcher
from pydantic import ValidationError

from .conftest import json_response

BARS_PATH = "/api/data/mas/aggs"
DAILY_PATH = "/api/data/mas/open-close"


@pytest.mark.anyio
async def test_bars_require_both_dates_before_any_request(wire):
    with pytest.raises(ValidationError, match="required"):
        await ConvexvalueOptionBarsFetcher.fetch_data({"symbol": "O:SPY260918C00600000", "start_date": "2026-09-01"})
    assert wire.requests == []


@pytest.mark.anyio
async def test_bars_body_and_normalization(wire):
    payload = {
        "ticker": "O:SPY260918C00600000",
        "status": "OK",
        "count": 2,
        "results": [
            {"o": 17.8, "h": 20.7, "l": 17.8, "c": 19.14, "v": 416, "n": 127, "t": 1781496000000, "vw": 19.34},
            {"o": 19.2, "h": 19.5, "l": 18.1, "c": 18.4, "v": 210, "n": 61, "t": 1781582400000, "vw": 18.7},
        ],
    }
    wire.add(BARS_PATH, json_response(payload))

    result = await ConvexvalueOptionBarsFetcher.fetch_data(
        {
            "symbol": "O:SPY260918C00600000",
            "start_date": "2026-06-15",
            "end_date": "2026-06-16",
            "timespan": "day",
        }
    )

    body = wire.requests[0]["body"]
    assert body["ticker"] == "O:SPY260918C00600000"
    assert body["multiplier"] == 1
    assert body["timespan"] == "day"
    assert body["from"] == "2026-06-15" and body["to"] == "2026-06-16"
    assert result.metadata == {"returned": 2}
    first = result.result[0]
    assert first.symbol == "O:SPY260918C00600000"
    assert first.vwap == 19.34
    assert first.transactions == 127
    assert first.source == "convexvalue"


@pytest.mark.anyio
async def test_daily_resolves_date_from_start_date(wire):
    wire.add(
        DAILY_PATH,
        json_response(
            {
                "symbol": "O:SPY260918C00600000",
                "from": "2026-09-02",
                "open": 3.0,
                "high": 3.4,
                "low": 2.9,
                "close": 3.15,
                "volume": 340,
                "preMarket": 3.01,
                "afterHours": None,
            }
        ),
    )

    result = await ConvexvalueOptionDailyFetcher.fetch_data(
        {"symbol": "O:SPY260918C00600000", "start_date": "2026-09-02"}
    )

    assert wire.requests[0]["body"] == {"ticker": "O:SPY260918C00600000", "date": "2026-09-02"}
    row = result.result[0]
    assert row.close == 3.15 and row.pre_market == 3.01
    assert row.date.isoformat() == "2026-09-02"
    assert row.source == "convexvalue"


@pytest.mark.anyio
async def test_daily_without_any_date_is_rejected_before_any_request(wire):
    with pytest.raises(ValidationError, match="one of date"):
        await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": "O:SPY260918C00600000"})
    assert wire.requests == []


@pytest.mark.anyio
async def test_missing_open_price_keeps_the_bar(wire):
    payload = {
        "ticker": "O:SPY260918C00600000",
        "status": "OK",
        "count": 1,
        "results": [{"o": None, "h": 20.7, "l": 17.8, "c": 19.14, "v": 416, "n": 127, "t": 1781496000000, "vw": 19.34}],
    }
    wire.add(BARS_PATH, json_response(payload))

    result = await ConvexvalueOptionBarsFetcher.fetch_data(
        {"symbol": "O:SPY260918C00600000", "start_date": "2026-06-15", "end_date": "2026-06-16"}
    )

    bar = result.result[0]
    assert bar.open is None
    assert (bar.high, bar.low, bar.close) == (20.7, 17.8, 19.14)
    assert bar.vwap == 19.34 and bar.transactions == 127


@pytest.mark.anyio
async def test_zero_close_is_data(wire):
    payload = {
        "ticker": "O:SPY260918C00600000",
        "status": "OK",
        "count": 1,
        "results": [{"o": 0.0, "h": 0.0, "l": 0.0, "c": 0.0, "v": 0, "n": 0, "t": 1781496000000, "vw": 0.0}],
    }
    wire.add(BARS_PATH, json_response(payload))

    result = await ConvexvalueOptionBarsFetcher.fetch_data(
        {"symbol": "O:SPY260918C00600000", "start_date": "2026-06-15", "end_date": "2026-06-16"}
    )
    bar = result.result[0]

    assert bar.open == 0.0 and bar.close == 0.0 and bar.volume == 0


@pytest.mark.anyio
async def test_daily_null_prices_keep_the_row(wire):
    wire.add(
        DAILY_PATH,
        json_response(
            {
                "symbol": "O:SPY260918C00600000",
                "from": "2026-09-02",
                "open": None,
                "high": None,
                "low": None,
                "close": 3.15,
                "volume": 340,
            }
        ),
    )

    result = await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": "O:SPY260918C00600000", "date": "2026-09-02"})
    row = result.result[0]

    assert row.open is None and row.high is None and row.low is None
    assert row.close == 3.15


def test_daily_date_is_normalized_to_the_calendar_day():
    """``--server`` sends a date-typed value as an ISO datetime; the wire day is ``YYYY-MM-DD``."""
    from datetime import date, datetime

    from openbb_convexvalue.models.option_daily import ConvexvalueOptionDailyQueryParams

    for value in ("2026-09-02", date(2026, 9, 2), datetime(2026, 9, 2, 15, 30)):
        assert ConvexvalueOptionDailyQueryParams(symbol="O:X", date=value).date == "2026-09-02"
    assert ConvexvalueOptionDailyQueryParams(symbol="O:X", start_date=datetime(2026, 9, 2, 15, 30)).date == "2026-09-02"


def _aggs_ok(ticker: str) -> dict:
    return {
        "ticker": ticker,
        "status": "OK",
        "count": 1,
        "results": [{"o": 3.0, "h": 4.0, "l": 2.9, "c": 3.15, "v": 340, "n": 40, "t": 1770741000000, "vw": 3.2}],
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("raw_symbol", "wire_ticker"),
    [
        ("SPY260918C00600000", "O:SPY260918C00600000"),
        ("spy   260918c00600000", "O:SPY260918C00600000"),
        ("O:SPY260918C00600000", "O:SPY260918C00600000"),
        ("  o:spy   260918c00600000  ", "O:SPY260918C00600000"),
    ],
)
async def test_bars_bare_or_padded_occ_symbol_is_normalized_on_the_wire(wire, raw_symbol, wire_ticker):
    wire.add(BARS_PATH, json_response(_aggs_ok(wire_ticker)))

    result = await ConvexvalueOptionBarsFetcher.fetch_data(
        {"symbol": raw_symbol, "start_date": "2026-06-15", "end_date": "2026-06-16"}
    )

    assert wire.requests[0]["body"]["ticker"] == wire_ticker
    assert result.result[0].symbol == wire_ticker


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("raw_symbol", "wire_ticker"),
    [
        ("SPY260918C00600000", "O:SPY260918C00600000"),
        ("spy   260918c00600000", "O:SPY260918C00600000"),
        ("O:SPY260918C00600000", "O:SPY260918C00600000"),
    ],
)
async def test_daily_bare_or_padded_occ_symbol_is_normalized_on_the_wire(wire, raw_symbol, wire_ticker):
    wire.add(DAILY_PATH, json_response({"symbol": wire_ticker, "from": "2026-09-02", "close": 3.15}))

    result = await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": raw_symbol, "date": "2026-09-02"})

    assert wire.requests[0]["body"]["ticker"] == wire_ticker
    assert result.result[0].symbol == wire_ticker


@pytest.mark.parametrize(
    "raw_symbol",
    ["SPY", "INVALID", "   ", "O:", "O:  ", 12345, True],
)
@pytest.mark.parametrize("fetcher", [ConvexvalueOptionBarsFetcher, ConvexvalueOptionDailyFetcher])
def test_non_contract_symbols_are_rejected_before_any_request(fetcher, raw_symbol):
    """A bare underlying, blank, bare ``O:`` and a non-string (``int``/``bool``)
    are parameter errors with 0 upstream requests (Pydantic wraps it as
    ValidationError)."""
    params = {"symbol": raw_symbol, "date": "2026-09-02"}
    if fetcher is ConvexvalueOptionBarsFetcher:
        params = {"symbol": raw_symbol, "start_date": "2026-06-15", "end_date": "2026-06-16"}

    with pytest.raises(ValidationError, match="symbol must be"):
        fetcher.transform_query(params)


def test_adjusted_root_contract_body_is_normalized():
    """Adjusted roots carry the extra digit inside the body (e.g. BRKB, SPY1)."""
    from openbb_convexvalue.models.option_bars import ConvexvalueOptionBarsQueryParams

    kwargs = {"start_date": "2026-12-01", "end_date": "2026-12-02"}
    brkb = ConvexvalueOptionBarsQueryParams(symbol="BRKB261218P00450000", **kwargs)
    spy1 = ConvexvalueOptionBarsQueryParams(symbol="SPY1261218C00688000", **kwargs)
    assert brkb.symbol == "O:BRKB261218P00450000"
    assert spy1.symbol == "O:SPY1261218C00688000"
