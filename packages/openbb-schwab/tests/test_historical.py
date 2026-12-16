"""Price history: America/New_York ISO window, default lookbacks, partial-bar warning, malformed candles."""

from __future__ import annotations

import warnings
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from openbb_core.app.model.abstract.warning import OpenBBWarning
from openbb_schwab import intraday
from openbb_schwab.errors import SchwabError
from openbb_schwab.models.historical import DEFAULT_LOOKBACK_DAYS, SchwabHistoricalFetcher
from pydantic import ValidationError

from .conftest import json_response

HISTORY_PATH = "/api/v1/equity/price/historical"

ET = ZoneInfo("America/New_York")

# 2026-09-09 09:30 ET == 13:30 UTC.
DAY_MS = 86_400_000
ET_2026_09_09 = 1788960600000  # 2026-09-09 13:30 UTC
ET_2026_08_03 = 1785763800000  # 2026-08-03 09:30 ET
ET_2026_09_08 = 1788874200000  # 2026-09-08 09:30 ET


def candle(ms: int, close: float = 10.0) -> dict:
    return {"datetime": ms, "open": 9.0, "high": 11.0, "low": 8.0, "close": close, "volume": 100}


def et_bar(day: date, hour: int = 9, minute: int = 30) -> int:
    """Epoch milliseconds of one ET timestamp (US-only source: one timezone)."""
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=ET).timestamp() * 1000)


def et_iso_bounds(day: date) -> tuple[str, str]:
    """The America/New_York ISO 8601 bounds the source sends for one day."""
    start = datetime(day.year, day.month, day.day, tzinfo=ET)
    end = datetime(day.year, day.month, day.day, 23, 59, 59, 999000, tzinfo=ET)
    return start.isoformat(), end.isoformat()


def et_ms(iso: str) -> int:
    """Epoch milliseconds of one ISO bound (the instant schwabdev converts to)."""
    return int(round(datetime.fromisoformat(iso).timestamp() * 1000))


def freeze_now(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    """Pin the package clock (``intraday.now_utc``) so sessions are deterministic."""
    monkeypatch.setattr(intraday, "now_utc", lambda: moment)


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
    assert params["start"] == "2026-09-05T00:00:00-04:00"  # ET midnight, EDT offset
    assert params["end"] == "2026-09-09T23:59:59.999000-04:00"  # last ms of the end day
    # Identical epoch-millisecond instants the old integer bounds carried
    # (schwaBdev converts the ISO strings back to these numbers).
    assert et_ms(params["start"]) == 1788580800000
    assert et_ms(params["end"]) == 1789012799999

    rows = result.result
    assert all(row.symbol == "AAPL" and row.source == "schwab" for row in rows)
    dates = [row.date for row in rows]
    assert dates == sorted(dates)  # ascending regardless of the page order
    assert dates[0] == date(2026, 9, 8)
    assert dates[-1] == date(2026, 9, 9)
    assert result.metadata == {"returned": 2}


@pytest.mark.anyio
async def test_no_window_still_sends_the_default_lookback(wire, monkeypatch):
    """No dates: the default start_date travels, end stays absent (one window edge)."""
    freeze_now(monkeypatch, datetime(2026, 9, 9, 20, 0, tzinfo=timezone.utc))  # 16:00 ET
    wire.add(HISTORY_PATH, json_response({"candles": [candle(ET_2026_09_09)]}))

    await SchwabHistoricalFetcher.fetch_data({"symbol": "SPY", "interval": "5m", "extended": True})

    params = wire.requests[0]["params"]
    expected_start, _ = et_iso_bounds(date(2026, 8, 30))
    assert params == {
        "symbol": "SPY",
        "interval": "5m",
        "extended": "true",
        "start": expected_start,  # 2026-09-09 - 10 days, ET midnight
    }
    assert et_ms(params["start"]) == 1788062400000


@pytest.mark.anyio
async def test_same_day_window_sends_both_edges_with_identical_instants(wire):
    """start_date == end_date: both edges travel; the instants never collapse."""
    wire.add(HISTORY_PATH, json_response({"candles": [candle(ET_2026_09_09)]}))

    await SchwabHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": "2026-09-09", "end_date": "2026-09-09"}
    )

    params = wire.requests[0]["params"]
    assert params["start"] == "2026-09-09T00:00:00-04:00"
    assert params["end"] == "2026-09-09T23:59:59.999000-04:00"
    assert et_ms(params["start"]) == 1788926400000
    assert et_ms(params["end"]) == 1789012799999


@pytest.mark.anyio
async def test_winter_window_sends_est_offsets(wire):
    """A January window carries -05:00 offsets with the same instants as ET midnights."""
    wire.add(HISTORY_PATH, json_response({"candles": []}))

    await SchwabHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": "2026-01-15", "end_date": "2026-01-16"}
    )

    params = wire.requests[0]["params"]
    assert params["start"] == "2026-01-15T00:00:00-05:00"
    assert params["end"] == "2026-01-16T23:59:59.999000-05:00"
    assert et_ms(params["start"]) == 1768453200000
    assert et_ms(params["end"]) == 1768625999999


@pytest.mark.parametrize("bad_symbol", [123, True])
def test_non_string_symbol_is_rejected_before_any_request(bad_symbol):
    """Pure digits arrive as int (CLI ast.literal_eval); bool is an int subclass."""
    with pytest.raises(ValidationError, match="symbol must be a string"):
        SchwabHistoricalFetcher.transform_query({"symbol": bad_symbol})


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
async def test_unordered_page_is_sorted_oldest_first(wire, monkeypatch):
    freeze_now(monkeypatch, datetime(2026, 9, 9, 20, 0, tzinfo=timezone.utc))
    wire.add(
        HISTORY_PATH,
        json_response({"candles": [candle(ET_2026_09_08, close=2.0), candle(ET_2026_08_03, close=1.0)]}),
    )

    result = await SchwabHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1m", "start_date": "2026-08-03", "end_date": "2026-09-09"}
    )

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
async def test_finite_values_and_real_zero_stay_data(wire, monkeypatch):
    """Control: numeric strings and a real zero keep flowing; null stays null."""
    freeze_now(monkeypatch, datetime(2026, 9, 9, 20, 0, tzinfo=timezone.utc))  # 16:00 ET, market closed""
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

    result = await SchwabHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": "2026-09-08", "end_date": "2026-09-09"}
    )

    rows = result.result
    assert len(rows) == 2
    assert rows[0].open == pytest.approx(9.5)  # numeric string is data
    assert rows[0].close == 0  # a real zero is data
    assert rows[1].open is None  # null stays null


# ---- default start_date ----------------------------------------------------


@pytest.mark.parametrize(("interval", "lookback"), sorted(DEFAULT_LOOKBACK_DAYS.items()))
def test_default_start_date_covers_every_interval(monkeypatch, interval, lookback):
    """UTC has rolled over (01:00Z == 21:00 ET yesterday): the ET day is the anchor."""
    freeze_now(monkeypatch, datetime(2026, 9, 9, 1, 0, tzinfo=timezone.utc))

    query = SchwabHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": interval})

    assert query.start_date == date(2026, 9, 8) - timedelta(days=lookback)
    assert query.end_date is None  # only the left edge is defaulted


def test_default_lookback_table_matches_the_interval_whitelist():
    assert DEFAULT_LOOKBACK_DAYS == {
        "1m": 5,
        "5m": 10,
        "10m": 15,
        "15m": 15,
        "30m": 30,
        "1d": 90,
        "1w": 365,
        "1M": 1095,
    }


def test_omitted_interval_defaults_to_daily_lookback(monkeypatch):
    freeze_now(monkeypatch, datetime(2026, 9, 9, 20, 0, tzinfo=timezone.utc))  # 16:00 ET

    assert SchwabHistoricalFetcher.transform_query({"symbol": "AAPL"}).start_date == date(2026, 6, 11)


def test_default_start_date_counts_back_from_an_explicit_end_date(monkeypatch):
    """A historical window keeps its own right edge: the anchor is end_date."""
    freeze_now(monkeypatch, datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc))

    query = SchwabHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": "1d", "end_date": "2026-09-09"})

    assert query.end_date == date(2026, 9, 9)
    assert query.start_date == date(2026, 9, 9) - timedelta(days=90)


def test_explicit_start_date_is_never_overwritten(monkeypatch):
    freeze_now(monkeypatch, datetime(2026, 9, 9, 20, 0, tzinfo=timezone.utc))

    query = SchwabHistoricalFetcher.transform_query(
        {"symbol": "AAPL", "interval": "1m", "start_date": "2026-01-02", "end_date": "2026-01-03"}
    )

    assert query.start_date == date(2026, 1, 2)


def test_unparseable_end_date_is_reported_instead_of_defaulted(monkeypatch):
    """The bad value must reach Pydantic, so no default is filled in for it."""
    freeze_now(monkeypatch, datetime(2026, 9, 9, 20, 0, tzinfo=timezone.utc))

    with pytest.raises(ValidationError, match="end_date"):
        SchwabHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": "1d", "end_date": "not-a-date"})


# ---- partial last bar during the regular session ---------------------------


def test_market_session_window_is_half_open():
    """09:30 ET belongs to the session, 16:00 ET does not; weekends are closed."""
    assert intraday.is_market_open(datetime(2026, 9, 9, 9, 30, tzinfo=ET)) is True
    assert intraday.is_market_open(datetime(2026, 9, 9, 15, 59, tzinfo=ET)) is True
    assert intraday.is_market_open(datetime(2026, 9, 9, 16, 0, tzinfo=ET)) is False
    assert intraday.is_market_open(datetime(2026, 9, 9, 9, 29, tzinfo=ET)) is False
    assert intraday.is_market_open(datetime(2026, 9, 12, 12, 0, tzinfo=ET)) is False  # Saturday
    # The session is decided in ET, regardless of how the caller's clock is expressed.
    assert intraday.is_market_open(datetime(2026, 9, 9, 14, 30, tzinfo=timezone.utc)) is True


@pytest.mark.anyio
async def test_open_session_last_bar_raises_the_partial_bar_warning(wire, monkeypatch):
    """10:30 ET on a trading day: today's bar is still forming."""
    freeze_now(monkeypatch, datetime(2026, 9, 9, 14, 30, tzinfo=timezone.utc))
    wire.add(HISTORY_PATH, json_response({"candles": [candle(ET_2026_09_09)]}))

    with pytest.warns(OpenBBWarning, match="partial-session snapshot"):
        result = await SchwabHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": "2026-09-09", "end_date": "2026-09-09"}
        )

    assert result.metadata == {"returned": 1}  # the warning is the only channel
    assert "last_bar_partial" not in result.metadata


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("case", "now", "bar_day"),
    [
        ("pre-market", datetime(2026, 9, 9, 13, 0, tzinfo=timezone.utc), date(2026, 9, 9)),  # 09:00 ET
        ("after-hours", datetime(2026, 9, 9, 21, 0, tzinfo=timezone.utc), date(2026, 9, 9)),  # 17:00 ET
        ("weekend", datetime(2026, 9, 12, 14, 30, tzinfo=timezone.utc), date(2026, 9, 11)),
        ("earlier-bar", datetime(2026, 9, 9, 14, 30, tzinfo=timezone.utc), date(2026, 9, 8)),
    ],
)
async def test_closed_session_or_earlier_last_bar_does_not_warn(wire, monkeypatch, case, now, bar_day):
    del case
    freeze_now(monkeypatch, now)
    wire.add(HISTORY_PATH, json_response({"candles": [candle(et_bar(bar_day))]}))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = await SchwabHistoricalFetcher.fetch_data(
            {
                "symbol": "AAPL",
                "interval": "1d",
                "start_date": bar_day.isoformat(),
                "end_date": bar_day.isoformat(),
            }
        )

    assert [w for w in caught if issubclass(w.category, OpenBBWarning)] == []
    assert result.metadata == {"returned": 1}
