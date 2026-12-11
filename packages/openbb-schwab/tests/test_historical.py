"""Price history: ET-anchored window, single-request passthrough, malformed candles."""

from __future__ import annotations

from datetime import date

import pytest
from openbb_schwab.errors import SchwabError
from openbb_schwab.models.historical import SchwabHistoricalFetcher
from pydantic import ValidationError

from .conftest import json_response

HISTORY_PATH = "/api/v1/equity/price/historical"

# 2026-09-09 09:30 ET == 13:30 UTC.
DAY_MS = 86_400_000
ET_2026_09_09 = 1788960600000  # 2026-09-09 13:30 UTC
ET_2026_08_03 = 1785763800000  # 2026-08-03 09:30 ET
ET_2026_09_08 = 1788874200000  # 2026-09-08 09:30 ET


def candle(ms: int, close: float = 10.0) -> dict:
    return {"datetime": ms, "open": 9.0, "high": 11.0, "low": 8.0, "close": close, "volume": 100}


@pytest.mark.anyio
async def test_single_request_passes_symbol_interval_extended_and_window(wire):
    wire.add(HISTORY_PATH, json_response({"candles": [candle(ET_2026_09_09 - DAY_MS), candle(ET_2026_09_09)]}))

    result = await SchwabHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": "2026-09-05", "end_date": "2026-09-09"}
    )

    # One upstream request, exactly as configured: the window travels whole.
    assert len(wire.requests) == 1
    params = wire.requests[0]["params"]
    assert params["symbol"] == "AAPL"
    assert params["interval"] == "1d"
    assert params["extended"] == "false"
    assert params["start"] == "1788580800000"  # ET midnight of the start day (epoch ms)
    assert params["end"] == "1789012799999"  # ET midnight of end + 1d, minus 1 ms

    rows = result.result
    assert all(row.symbol == "AAPL" and row.source == "schwab" for row in rows)
    dates = [row.date for row in rows]
    assert dates == sorted(dates)  # ascending regardless of the page order
    assert dates[0] == date(2026, 9, 8)
    assert dates[-1] == date(2026, 9, 9)
    assert result.metadata == {"returned": 2}


@pytest.mark.anyio
async def test_no_window_sends_symbol_interval_extended_only(wire):
    wire.add(HISTORY_PATH, json_response({"candles": [candle(ET_2026_09_09)]}))

    await SchwabHistoricalFetcher.fetch_data({"symbol": "SPY", "interval": "5m", "extended": True})

    params = wire.requests[0]["params"]
    assert params == {"symbol": "SPY", "interval": "5m", "extended": "true"}


@pytest.mark.anyio
async def test_intraday_bar_keeps_market_local_naive_time(wire):
    wire.add(HISTORY_PATH, json_response({"candles": [candle(ET_2026_09_09)]}))

    rows = (
        await SchwabHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "5m", "start_date": "2026-09-09", "end_date": "2026-09-09"}
        )
    ).result

    assert rows[0].date.hour == 9 and rows[0].date.minute == 30
    assert rows[0].date.tzinfo is None


def test_reversed_window_is_rejected_before_any_request():
    with pytest.raises(ValidationError, match="comes after"):
        SchwabHistoricalFetcher.transform_query(
            {"symbol": "AAPL", "start_date": "2026-09-10", "end_date": "2026-09-09"}
        )


def test_unsupported_interval_is_rejected_before_any_request():
    with pytest.raises(ValidationError):
        SchwabHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": "60m"})


def test_adjustment_defaults_to_splits_only_and_rejects_other_modes():
    assert SchwabHistoricalFetcher.transform_query({"symbol": "AAPL"}).adjustment == "splits_only"
    assert (
        SchwabHistoricalFetcher.transform_query({"symbol": "AAPL", "adjustment": "splits_only"}).adjustment
        == "splits_only"
    )
    for rejected in ("splits_and_dividends", "backward", "unadjusted"):
        with pytest.raises(ValidationError):
            SchwabHistoricalFetcher.transform_query({"symbol": "AAPL", "adjustment": rejected})


@pytest.mark.anyio
async def test_unordered_page_is_sorted_oldest_first(wire):
    wire.add(
        HISTORY_PATH,
        json_response({"candles": [candle(ET_2026_09_08, close=2.0), candle(ET_2026_08_03, close=1.0)]}),
    )

    result = await SchwabHistoricalFetcher.fetch_data({"symbol": "AAPL", "interval": "1m"})

    assert [row.date for row in result.result] == sorted(row.date for row in result.result)
    assert [row.close for row in result.result] == [1.0, 2.0]
    assert len(wire.requests) == 1


@pytest.mark.anyio
async def test_candle_without_valid_datetime_is_skipped_and_valid_bars_survive(wire):
    """A malformed candle (no datetime) loses only itself; the page's valid bars ship."""
    wire.add(
        HISTORY_PATH,
        json_response(
            {
                "candles": [
                    {"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10},  # datetime missing
                    candle(ET_2026_09_08, close=2.0),
                    {"datetime": None, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10},
                    {"datetime": True, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10},
                    {"datetime": "not-a-number", "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10},
                    candle(ET_2026_09_09, close=3.0),
                ]
            }
        ),
    )

    result = await SchwabHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": "2026-09-08", "end_date": "2026-09-09"}
    )

    assert len(wire.requests) == 1  # still one request, no retry, no error
    assert [row.close for row in result.result] == [2.0, 3.0]  # the valid bars survive, ascending
    assert [row.date for row in result.result] == sorted(row.date for row in result.result)


@pytest.mark.anyio
async def test_empty_candles_is_an_empty_success(wire):
    wire.add(HISTORY_PATH, json_response({"candles": []}))

    result = await SchwabHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": "2026-09-08", "end_date": "2026-09-09"}
    )

    assert result.result == []
    assert result.metadata == {"returned": 0}


@pytest.mark.anyio
async def test_missing_open_price_keeps_the_row(wire):
    # A valid timestamp with prices but no open: the bar must survive with
    # open=None instead of failing the whole command.
    wire.add(
        HISTORY_PATH,
        json_response(
            {
                "candles": [
                    {"datetime": ET_2026_09_09, "open": None, "high": 11.0, "low": 8.0, "close": 10.5, "volume": 100}
                ]
            }
        ),
    )

    rows = (
        await SchwabHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": "2026-09-09", "end_date": "2026-09-09"}
        )
    ).result

    assert len(rows) == 1
    row = rows[0]
    assert row.open is None
    assert (row.high, row.low, row.close) == (11.0, 8.0, 10.5)
    assert row.date == date(2026, 9, 9)


@pytest.mark.anyio
async def test_zero_price_is_data_and_survives(wire):
    wire.add(
        HISTORY_PATH,
        json_response(
            {"candles": [{"datetime": ET_2026_09_09, "open": 0.0, "high": 0.0, "low": 0.0, "close": 0.0, "volume": 0}]}
        ),
    )

    rows = (
        await SchwabHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": "2026-09-09", "end_date": "2026-09-09"}
        )
    ).result
    row = rows[0]

    assert row.open == 0.0 and row.close == 0.0


@pytest.mark.anyio
async def test_bars_outside_the_window_are_clipped(wire):
    wire.add(
        HISTORY_PATH,
        json_response({"candles": [candle(ET_2026_08_03), candle(ET_2026_09_08), candle(ET_2026_09_09)]}),
    )

    rows = (
        await SchwabHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": "2026-09-08", "end_date": "2026-09-09"}
        )
    ).result

    assert [row.date for row in rows] == [date(2026, 9, 8), date(2026, 9, 9)]


@pytest.mark.anyio
async def test_non_numeric_bar_cell_is_a_fixed_source_error(wire):
    """open="NaN" in one candle fails the command with the fixed price-history message."""
    wire.add(
        HISTORY_PATH,
        json_response(
            {
                "candles": [
                    {"datetime": ET_2026_09_09, "open": "NaN", "high": 11.0, "low": 8.0, "close": 12.0, "volume": 100}
                ]
            }
        ),
    )

    with pytest.raises(SchwabError, match="Schwab price history returned a non-numeric value"):
        await SchwabHistoricalFetcher.fetch_data({"symbol": "AAPL", "interval": "1d"})


@pytest.mark.anyio
async def test_finite_values_and_real_zero_stay_data(wire):
    """Control: numeric strings and a real zero keep flowing; null stays null."""
    wire.add(
        HISTORY_PATH,
        json_response(
            {
                "candles": [
                    {"datetime": ET_2026_09_08, "open": "9.5", "high": 11.0, "low": 8.0, "close": 0, "volume": 100},
                    {"datetime": ET_2026_09_09, "open": None, "high": 11.0, "low": 8.0, "close": 12.0, "volume": 100},
                ]
            }
        ),
    )

    result = await SchwabHistoricalFetcher.fetch_data({"symbol": "AAPL", "interval": "1d"})

    rows = result.result
    assert len(rows) == 2
    assert rows[0].open == pytest.approx(9.5)  # numeric string is data
    assert rows[0].close == 0  # a real zero is data
    assert rows[1].open is None  # null stays null
