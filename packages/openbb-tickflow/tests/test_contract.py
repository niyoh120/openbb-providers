"""TickFlow row/null/timezone contract.

- one null OHLC cell keeps the rest of the bar, end to end through the Fetcher;
- a non-dict ``/v1/klines`` or ``/v1/quotes`` answer is a redacted SourceError;
- the start/end epoch is computed in the market timezone, so the request does
  not depend on the host's timezone;
- a symbol is only ever a string; the CLI's integer result and a blank value
  are rejected before any request;
- a query without ``start_date`` gets a 90-day window anchored on the market's
  own day, and an open session whose newest bar is dated today warns.
"""

from __future__ import annotations

import warnings
from datetime import date, datetime, timezone

import pytest
from openbb_core.app.model.abstract.warning import OpenBBWarning
from openbb_tickflow import intraday
from openbb_tickflow.adapter import SourceError, TickflowUpstream, _to_timestamp_ms
from openbb_tickflow.models import (
    TickflowHistoricalData,
    TickflowHistoricalFetcher,
    TickflowHistoricalQueryParams,
    TickflowQuoteQueryParams,
)


@pytest.mark.asyncio
async def test_bar_with_null_open_keeps_the_rest_through_the_fetcher(monkeypatch):
    from tickflow_harness.http import make_transport

    payload = {
        "data": [
            {"date": "2026-02-10", "open": None, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 112},
        ]
    }
    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid", "fixture-key", transport=make_transport(klines_payload=payload)
    )
    monkeypatch.setattr("openbb_tickflow.models.TickflowUpstream", lambda *_a, **_k: adapter)

    rows = await TickflowHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": date(2026, 2, 10), "end_date": date(2026, 2, 10)}
    )

    assert len(rows) == 1
    assert isinstance(rows[0], TickflowHistoricalData)
    assert rows[0].open is None
    assert (rows[0].high, rows[0].low, rows[0].close) == (13.0, 9.0, 12.0)


def test_quote_model_keeps_null_price_with_other_cells():
    from openbb_tickflow.models import TickflowQuoteData

    row = TickflowQuoteData.model_validate({"symbol": "AAPL", "last_price": None, "prev_close": 11.0})
    assert row.last_price is None and row.prev_close == 11.0


@pytest.mark.asyncio
async def test_klines_non_object_answer_is_a_redacted_source_error():
    import httpx

    def handler(request):
        return httpx.Response(200, json=["not", "an", "object"])

    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid", "fixture-key", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(SourceError) as excinfo:
        await adapter.fetch_price("AAPL")
    assert "not a JSON object" in str(excinfo.value)
    assert excinfo.value.__cause__ is None


@pytest.mark.asyncio
async def test_quotes_non_object_answer_is_a_redacted_source_error():
    import httpx

    def handler(request):
        return httpx.Response(200, json="a string body")

    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid", "fixture-key", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(SourceError) as excinfo:
        await adapter.fetch_quote("AAPL")
    assert "not a JSON object" in str(excinfo.value)


@pytest.mark.asyncio
async def test_invalid_json_answer_is_a_redacted_source_error():
    import httpx

    def handler(request):
        return httpx.Response(200, text="see https://u:p@h.invalid/x?token=zz")

    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid", "fixture-key", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(SourceError) as excinfo:
        await adapter.fetch_price("AAPL")
    message = str(excinfo.value)
    assert "not valid JSON" in message
    assert "u:p" not in message and "token=zz" not in message


@pytest.mark.asyncio
async def test_transport_error_is_a_redacted_source_error():
    import httpx

    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid", "fixture-key", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(SourceError) as excinfo:
        await adapter.fetch_price("AAPL")
    assert "ConnectError" in str(excinfo.value)
    assert excinfo.value.__cause__ is None


@pytest.mark.parametrize(
    ("market", "expected_epoch"),
    [
        # 2026-02-10 00:00 Asia/Shanghai == 2026-02-09 16:00 UTC
        ("cn", 1770652800000),
        # 2026-02-10 00:00 Asia/Hong_Kong == 2026-02-09 16:00 UTC
        ("hk", 1770652800000),
        # 2026-02-10 00:00 America/New_York == 2026-02-10 05:00 UTC
        ("us", 1770699600000),
    ],
)
def test_window_start_is_market_local_not_host_local(market, expected_epoch):
    assert _to_timestamp_ms(date(2026, 2, 10), market=market, is_end=False) == expected_epoch


def test_window_end_is_market_local():
    # 2026-02-10 23:59:59.999 Asia/Shanghai
    assert _to_timestamp_ms(date(2026, 2, 10), market="cn", is_end=True) == 1770739199999


def test_symbol_is_a_string_only():
    assert TickflowQuoteQueryParams(symbol="  AAPL ").symbol == "AAPL"
    assert TickflowQuoteQueryParams(symbol="00700.HK").symbol == "00700.HK"
    for rejected in (1, 600519, True, -1, "   "):
        with pytest.raises(ValueError):
            TickflowQuoteQueryParams(symbol=rejected)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("adjustment", "expected_adjust"),
    [
        (None, "forward"),
        ("splits_and_dividends", "forward"),
        ("backward", "backward"),
        ("unadjusted", "none"),
    ],
)
async def test_historical_forwards_adjustment_to_tickflow(monkeypatch, adjustment, expected_adjust):
    from tickflow_harness.http import make_transport

    recorder: list = []
    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid", "key", transport=make_transport(recorder=recorder)
    )
    monkeypatch.setattr("openbb_tickflow.models.TickflowUpstream", lambda *_a, **_k: adapter)

    params: dict = {"symbol": "AAPL", "interval": "1d"}
    if adjustment is not None:
        params["adjustment"] = adjustment

    await TickflowHistoricalFetcher.fetch_data(params)
    assert len(recorder) == 1
    assert recorder[0][1]["adjust"] == expected_adjust


def test_historical_rejects_unsupported_adjustment():
    with pytest.raises(ValueError):
        TickflowHistoricalFetcher.transform_query({"symbol": "AAPL", "adjustment": "splits_only"})


# --------------------------------------------------------------------------- #
# Default lookback window and the in-session partial-bar warning
# --------------------------------------------------------------------------- #

#: 2026-02-10 is a Monday. 01:00 UTC is 09:00 in Shanghai (already the 10th) and
#: 20:00 on the 9th in New York: one instant, two market-local days.
_CROSS_DATE = datetime(2026, 2, 10, 1, tzinfo=timezone.utc)
_BAR = {"open": 10.0, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 112}


def _freeze(monkeypatch, moment: datetime) -> None:
    monkeypatch.setattr(intraday, "now_utc", lambda: moment)


def _historical_rows(symbol: str, rows: list[dict]) -> list:
    return TickflowHistoricalFetcher.transform_data(TickflowHistoricalQueryParams(symbol=symbol), rows)


def test_missing_start_date_defaults_to_90_days_before_the_market_local_today(monkeypatch):
    _freeze(monkeypatch, _CROSS_DATE)

    cn = TickflowHistoricalFetcher.transform_query({"symbol": "600519.SH", "interval": "1d"})
    us = TickflowHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": "1d"})

    # Same instant: Shanghai is already on the 10th, New York still on the 9th.
    assert cn.start_date == date(2025, 11, 12)
    assert us.start_date == date(2025, 11, 11)


def test_missing_start_date_anchors_on_the_given_end_date(monkeypatch):
    _freeze(monkeypatch, datetime(2030, 6, 1, 12, tzinfo=timezone.utc))

    query = TickflowHistoricalFetcher.transform_query(
        {"symbol": "AAPL", "interval": "1d", "end_date": date(2026, 2, 10)}
    )

    assert query.start_date == date(2025, 11, 12)


def test_explicit_start_date_is_not_replaced(monkeypatch):
    _freeze(monkeypatch, _CROSS_DATE)

    query = TickflowHistoricalFetcher.transform_query(
        {"symbol": "AAPL", "interval": "1d", "start_date": date(2026, 1, 5)}
    )

    assert query.start_date == date(2026, 1, 5)


def test_unparsable_end_date_skips_the_default_and_fails_in_the_parameter_layer():
    with pytest.raises(ValueError):
        TickflowHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": "1d", "end_date": "not-a-date"})


@pytest.mark.parametrize(
    ("symbol", "moment", "market"),
    [
        # 02:00 UTC = 10:00 Asia/Shanghai and 10:00 Asia/Hong_Kong.
        ("600519.SH", datetime(2026, 2, 10, 2, tzinfo=timezone.utc), "CN"),
        ("700.HK", datetime(2026, 2, 10, 2, tzinfo=timezone.utc), "HK"),
        # 15:00 UTC = 10:00 America/New_York (EST).
        ("AAPL", datetime(2026, 2, 10, 15, tzinfo=timezone.utc), "US"),
    ],
)
def test_open_session_bar_dated_today_warns(monkeypatch, symbol, moment, market):
    _freeze(monkeypatch, moment)

    with pytest.warns(OpenBBWarning, match=rf"{market} market is currently open"):
        _historical_rows(symbol, [dict(_BAR, date="2026-02-10")])


@pytest.mark.parametrize(
    ("symbol", "moment", "bar_date"),
    [
        # 12:00 Asia/Shanghai is the CN lunch break: the session is not open.
        ("600519.SH", datetime(2026, 2, 10, 4, tzinfo=timezone.utc), "2026-02-10"),
        # 17:00 America/New_York: the regular session has closed.
        ("AAPL", datetime(2026, 2, 10, 22, tzinfo=timezone.utc), "2026-02-10"),
        # Saturday 10:00 Asia/Shanghai: no weekday session.
        ("600519.SH", datetime(2026, 2, 7, 2, tzinfo=timezone.utc), "2026-02-07"),
        # In session, but the newest bar belongs to the previous day: it is final.
        ("600519.SH", datetime(2026, 2, 10, 2, tzinfo=timezone.utc), "2026-02-09"),
    ],
)
def test_closed_session_weekend_or_earlier_bar_does_not_warn(monkeypatch, symbol, moment, bar_date):
    _freeze(monkeypatch, moment)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        _historical_rows(symbol, [dict(_BAR, date=bar_date)])

    assert [item for item in caught if issubclass(item.category, OpenBBWarning)] == []
