"""Historical bars must survive one null OHLC cell, end to end through the Fetcher.

Also covers the minute pagination boundary rules (B9): a page that reaches the
start day must keep paging for that day's early minutes, an inverted window is
rejected before any request, and the fitted model accepts a partially null bar.
"""

from __future__ import annotations

from datetime import date

import pytest
from openbb_tdx.adapter import TdxUpstream
from openbb_tdx.models import TdxHistoricalData, TdxHistoricalFetcher


@pytest.mark.asyncio
async def test_bar_with_null_open_keeps_the_rest_through_the_fetcher(monkeypatch):
    """A bar with ``open: null`` reaches the CLI with the other cells intact."""
    from tdx_harness.http import make_transport

    bars = [
        {"datetime": "2026-02-10", "open": None, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 112},
    ]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars))
    monkeypatch.setattr("openbb_tdx.models.TdxUpstream", lambda *_a, **_k: adapter)

    result = await TdxHistoricalFetcher.fetch_data(
        {"symbol": "600519.XSHG", "interval": "1d", "start_date": date(2026, 2, 10), "end_date": date(2026, 2, 10)}
    )
    rows = result.result if hasattr(result, "result") else result

    assert len(rows) == 1
    assert isinstance(rows[0], TdxHistoricalData)
    assert rows[0].open is None
    assert (rows[0].high, rows[0].low, rows[0].close, rows[0].volume) == (13.0, 9.0, 12.0, 112.0)


def test_historical_model_accepts_a_null_cell():
    row = TdxHistoricalData.model_validate(
        {"symbol": "600519.XSHG", "date": "2026-02-10", "open": None, "high": 13.0, "low": None, "close": 12.0}
    )
    assert row.open is None and row.low is None and row.close == 12.0


@pytest.mark.asyncio
async def test_page_reaching_the_start_day_keeps_paging():
    """Reaching the start *day* is not enough: that day's earlier minutes may sit on the next page."""
    from tdx_harness.http import make_transport

    # offset 0 = newest window; each page is ascending; the next page is older.
    first_page = [
        {"datetime": "2026-02-10 11:00", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1},
        {"datetime": "2026-02-10 14:00", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 2},
    ]
    second_page = [
        {"datetime": "2026-02-09 15:00", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 3},
        {"datetime": "2026-02-10 09:31", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 4},
    ]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid", "fixture-key", transport=make_transport(kline_pages=[first_page, second_page])
    )
    rows = await adapter.fetch_price(
        "600519.XSHG", "cn", "5m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10)
    )

    # the 02-09 bar is outside the window; the start day's early minute is kept
    assert [row["volume"] for row in rows] == [4.0, 1.0, 2.0]


@pytest.mark.asyncio
async def test_us_session_split_across_pages_rolls_over_before_comparing():
    """A US session crossing Beijing midnight must not lose the post-midnight tail."""
    from tdx_harness.http import make_transport

    # offset 0 (newest window): the session tail after Beijing midnight. The wire
    # keeps the session's start date D on every bar, so these read "D 00:05"/"D 04:00".
    first_page = [
        {"datetime": "2026-02-10 00:05", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 3},
        {"datetime": "2026-02-10 04:00", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 4},
    ]
    # the next (older) page holds the same session's pre-midnight bars, also wire date D.
    second_page = [
        {"datetime": "2026-02-10 21:30", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1},
        {"datetime": "2026-02-10 23:55", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 2},
    ]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid", "fixture-key", transport=make_transport(kline_pages=[first_page, second_page])
    )
    rows = await adapter.fetch_price("AAPL", "us", "60m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 11))

    assert [row["volume"] for row in rows] == [1.0, 2.0, 3.0, 4.0]
    # the post-midnight tail is dated on the next calendar day, ascending
    assert [row["date"].day for row in rows] == [10, 10, 11, 11]


@pytest.mark.asyncio
async def test_inverted_window_is_rejected_before_any_request():
    from tdx_harness.http import make_transport

    recorder: list = []
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(recorder=recorder))
    with pytest.raises(Exception, match="invalid date range"):
        await adapter.fetch_price("600519.XSHG", "cn", "1d", start_date=date(2026, 2, 11), end_date=date(2026, 2, 10))
    assert recorder == []


def test_meta_bool_is_not_an_integer():
    from openbb_tdx.adapter import _validate_page_meta

    with pytest.raises(Exception, match="offset"):
        _validate_page_meta({"complete": True, "count": True, "offset": True, "limit": 1000}, rows=[{}], cursor=0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("symbol", "adjustment", "expected_adjust"),
    [
        ("600519.SH", None, "qfq"),
        ("600519.SH", "splits_and_dividends", "qfq"),
        ("600519.SH", "unadjusted", "none"),
        ("AAPL", None, "qfq"),
        ("SPX", None, "none"),
        ("HSI", "splits_and_dividends", "none"),
    ],
)
async def test_historical_adjustment_wire_and_index_fallback(monkeypatch, symbol, adjustment, expected_adjust):
    """Stocks send qfq/none; indices always send none because tdx-api rejects qfq on indices."""
    from tdx_harness.http import make_transport

    recorder: list = []
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(recorder=recorder))
    monkeypatch.setattr("openbb_tdx.models.TdxUpstream", lambda *_a, **_k: adapter)

    params: dict = {"symbol": symbol, "interval": "1d", "start_date": date(2026, 2, 10), "end_date": date(2026, 2, 10)}
    if adjustment is not None:
        params["adjustment"] = adjustment

    await TdxHistoricalFetcher.fetch_data(params)
    assert len(recorder) == 1
    assert recorder[0][1]["adjust"] == expected_adjust


@pytest.mark.parametrize("rejected", ["backward", "splits_only"])
def test_historical_rejects_unsupported_adjustment(rejected):
    with pytest.raises(ValueError):
        TdxHistoricalFetcher.transform_query({"symbol": "600519.SH", "adjustment": rejected})
