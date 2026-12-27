"""Historical bars must survive one null OHLC cell, end to end through the Fetcher.

Also covers the window-mode boundary rules: the service delivers one ascending
response per window (a US session crossing Beijing midnight arrives whole and
is rolled over in a single pass), an inverted window is rejected before any
request, and the fitted model accepts a partially null bar.

The last section pins the two official-style defaults: a per-interval
``start_date`` when the caller passes none, and the ``OpenBBWarning`` raised
when the newest bar belongs to a session that is still running.
"""

from __future__ import annotations

import warnings
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from openbb_core.app.model.abstract.warning import OpenBBWarning
from openbb_tdx.adapter import TdxUpstream
from openbb_tdx.intraday import last_bar_is_partial, warn_if_last_bar_partial
from openbb_tdx.models import (
    DEFAULT_LOOKBACK_DAYS,
    TdxHistoricalData,
    TdxHistoricalFetcher,
)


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
async def test_window_response_is_delivered_ascending_in_one_request():
    """The whole window arrives in one ascending response; the rows pass through as-is."""
    from tdx_harness.http import make_transport

    bars = [
        {"datetime": "2026-02-09 15:00", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 3},
        {"datetime": "2026-02-10 09:31", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 4},
        {"datetime": "2026-02-10 11:00", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1},
        {"datetime": "2026-02-10 14:00", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 2},
    ]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars))
    rows = (
        await adapter.fetch_price("600519.XSHG", "cn", "5m", start_date=date(2026, 2, 9), end_date=date(2026, 2, 10))
    ).rows

    # one request serves the whole window; every bar survives in ascending wire order
    assert [row["volume"] for row in rows] == [3.0, 4.0, 1.0, 2.0]


@pytest.mark.asyncio
async def test_us_session_crossing_midnight_rolls_over_in_one_pass():
    """A US session crossing Beijing midnight arrives whole (wire date D on every bar,
    time running 21:30 -> 04:00); one rollover pass restores the true datetimes."""
    from tdx_harness.http import make_transport

    bars = [
        {"datetime": "2026-02-10 21:30", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1},
        {"datetime": "2026-02-10 23:55", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 2},
        {"datetime": "2026-02-10 00:05", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 3},
        {"datetime": "2026-02-10 04:00", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 4},
    ]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars))
    rows = (
        await adapter.fetch_price("AAPL", "us", "60m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 11))
    ).rows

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
    from openbb_tdx.adapter import _validate_window_meta

    with pytest.raises(Exception, match="limit"):
        _validate_window_meta({"complete": True, "count": 1, "limit": True, "truncated": None}, rows=[{}])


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


# --------------------------------------------------------------------------- #
# Default start_date per interval (no explicit start_date)
# --------------------------------------------------------------------------- #

#: Tuesday 2026-02-10 02:00 UTC = 10:00 Shanghai = 21:00 Monday in New York.
FIXED_NOW_UTC = datetime(2026, 2, 10, 2, 0, tzinfo=timezone.utc)
SHANGHAI = ZoneInfo("Asia/Shanghai")
NEW_YORK = ZoneInfo("America/New_York")


def _pin_clock(monkeypatch, now: datetime) -> None:
    """Pin the module clock every default/partial-bar decision reads."""
    monkeypatch.setattr("openbb_tdx.intraday.now_utc", lambda: now)


@pytest.mark.parametrize("interval", ["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1M"])
def test_default_start_date_covers_every_interval(monkeypatch, interval):
    """A missing start_date becomes one lookback window back from the exchange date."""
    _pin_clock(monkeypatch, FIXED_NOW_UTC)

    query = TdxHistoricalFetcher.transform_query({"symbol": "600519.SH", "interval": interval})

    assert query.start_date == date(2026, 2, 10) - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
    assert query.end_date is None


def test_default_start_date_counts_back_from_end_date(monkeypatch):
    """An explicit end_date is the anchor, so the window ends where the caller asked."""
    _pin_clock(monkeypatch, FIXED_NOW_UTC)

    query = TdxHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": "1w", "end_date": date(2026, 1, 5)})

    assert query.start_date == date(2026, 1, 5) - timedelta(days=365)
    assert query.end_date == date(2026, 1, 5)


def test_default_start_date_uses_the_exchange_date_across_beijing_midnight(monkeypatch):
    """00:30 Beijing is still the previous US session: US counts back from New York's today."""
    after_beijing_midnight = datetime(2026, 2, 11, 0, 30, tzinfo=SHANGHAI)  # 11:30 Tuesday in New York
    _pin_clock(monkeypatch, after_beijing_midnight)

    cn_query = TdxHistoricalFetcher.transform_query({"symbol": "600519.SH", "interval": "1d"})
    us_query = TdxHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": "1d"})

    assert cn_query.start_date == date(2026, 2, 11) - timedelta(days=90)
    assert us_query.start_date == date(2026, 2, 10) - timedelta(days=90)


def test_explicit_start_date_is_kept(monkeypatch):
    """An explicit window is never widened or replaced."""
    _pin_clock(monkeypatch, FIXED_NOW_UTC)

    query = TdxHistoricalFetcher.transform_query(
        {"symbol": "600519.SH", "interval": "1M", "start_date": date(2020, 1, 2), "end_date": date(2020, 12, 31)}
    )

    assert query.start_date == date(2020, 1, 2)


def test_bare_params_default_to_the_daily_lookback(monkeypatch):
    """No interval means the model default (1d), so the daily window applies."""
    _pin_clock(monkeypatch, FIXED_NOW_UTC)

    query = TdxHistoricalFetcher.transform_query({"symbol": "600519.SH"})

    assert query.start_date == date(2026, 2, 10) - timedelta(days=DEFAULT_LOOKBACK_DAYS["1d"])


# --------------------------------------------------------------------------- #
# Partial-session OpenBBWarning
# --------------------------------------------------------------------------- #


def _caught(symbol, last_bar, now):
    """Run the warning helper and return what it emitted."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        warn_if_last_bar_partial(symbol, [{"date": last_bar}], now=now)
    return list(caught)


CN_SESSION = datetime(2026, 2, 10, 10, 0, tzinfo=SHANGHAI)  # Tuesday mid-morning
HK_SESSION = datetime(2026, 2, 10, 14, 0, tzinfo=SHANGHAI)  # Tuesday afternoon
US_SESSION = datetime(2026, 2, 11, 0, 30, tzinfo=SHANGHAI)  # 11:30 Tuesday in New York


@pytest.mark.parametrize(
    ("symbol", "last_bar", "now", "market"),
    [
        ("600519.SH", "2026-02-10", CN_SESSION, "CN"),
        ("700.HK", "2026-02-10", HK_SESSION, "HK"),
        ("AAPL", "2026-02-10", US_SESSION, "US"),
    ],
)
def test_partial_bar_in_session_warns(symbol, last_bar, now, market):
    """An in-session bar dated on the exchange's today is flagged as not final."""
    caught = _caught(symbol, last_bar, now)

    assert len(caught) == 1
    assert issubclass(caught[0].category, OpenBBWarning)
    message = str(caught[0].message)
    assert message.startswith(f"{symbol}: {market} market is currently open;")
    assert "partial-session snapshot" in message


@pytest.mark.parametrize(
    ("symbol", "last_bar", "now"),
    [
        ("600519.SH", "2026-02-10", datetime(2026, 2, 10, 20, 0, tzinfo=SHANGHAI)),  # after the close
        ("600519.SH", "2026-02-10", datetime(2026, 2, 14, 10, 0, tzinfo=SHANGHAI)),  # Saturday
        ("600519.SH", "2026-02-09", CN_SESSION),  # yesterday's bar
        ("AAPL", "2026-02-10", datetime(2026, 2, 10, 2, 0, tzinfo=timezone.utc)),  # Monday 21:00 in New York
        ("^GSPC", "2026-02-10", US_SESSION),  # index level, no partial equity bar
        ("HSI.HK", "2026-02-10", HK_SESSION),  # Hong Kong index level
        ("SPX", "2026-02-10", US_SESSION),  # international index
    ],
)
def test_no_warning_outside_the_session_or_for_stale_and_index_bars(symbol, last_bar, now):
    """Closed markets, weekends, stale bars and index levels carry no warning."""
    assert _caught(symbol, last_bar, now) == []


def test_index_symbol_is_never_partial_even_when_its_market_is_open():
    """Indices classify as the equity market around them; the level itself is complete."""
    assert last_bar_is_partial("^GSPC", "2026-02-10", now=US_SESSION) is None
    assert last_bar_is_partial("HSI.HK", "2026-02-10", now=HK_SESSION) is None
    assert last_bar_is_partial("AAPL", "2026-02-10", now=US_SESSION) == "us"


def test_warning_reads_models_and_skips_empty_results():
    """The helper accepts validated rows and stays silent on an empty result."""
    row = TdxHistoricalData.model_validate({"symbol": "600519.SH", "date": "2026-02-10", "close": 12.0})
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        warn_if_last_bar_partial("600519.SH", [row], now=CN_SESSION)
        warn_if_last_bar_partial("600519.SH", [], now=CN_SESSION)
        warn_if_last_bar_partial(None, [row], now=CN_SESSION)
    assert len(caught) == 1


@pytest.mark.asyncio
async def test_fetcher_warns_on_an_in_session_last_bar(monkeypatch):
    """The CLI path (fetch_data) emits the official warning for today's open session."""
    from tdx_harness.http import make_transport

    _pin_clock(monkeypatch, US_SESSION)
    bars = [{"datetime": "2026-02-10", "open": 10.0, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 112}]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars))
    monkeypatch.setattr("openbb_tdx.models.TdxUpstream", lambda *_a, **_k: adapter)

    with pytest.warns(OpenBBWarning, match="AAPL: US market is currently open"):
        result = await TdxHistoricalFetcher.fetch_data({"symbol": "AAPL", "interval": "1d"})

    assert len(result.result) == 1
    # The hint rides the warning only: no extra results metadata key is written.
    assert "last_bar_partial" not in (result.metadata or {})


# --------------------------------------------------------------------------- #
# Truncated-window OpenBBWarning (service's 20000-bar cap)
# --------------------------------------------------------------------------- #

#: The four historical fetchers, exercised parametrically for the truncation
#: warning contract (A5: rows + exactly one warning on max_window_bars, silent
#: on None/"limit").
HISTORICAL_FETCHER_CASES = [
    ("TdxHistoricalFetcher", {"symbol": "600519.SH", "interval": "1d"}),
    ("TdxEtfHistoricalFetcher", {"symbol": "510300.SH", "interval": "1d"}),
    ("TdxIndexHistoricalFetcher", {"symbol": "000300.XSHG", "interval": "1d"}),
    ("TdxFuturesHistoricalFetcher", {"symbol": "rb.SHFE", "interval": "1d"}),
]

#: Saturday 10:00 Shanghai: every market is closed, so the partial-session
#: warning can never fire and the truncation silence check stays deterministic.
SATURDAY_UTC = datetime(2026, 2, 14, 2, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
@pytest.mark.parametrize(("fetcher_name", "params"), HISTORICAL_FETCHER_CASES)
async def test_truncated_window_returns_rows_and_warns_through_every_fetcher(monkeypatch, fetcher_name, params):
    """meta.truncated=max_window_bars: the rows still come back AND the official
    OpenBBWarning rides every historical fetcher's transform_data exactly once per call."""
    from openbb_tdx import models
    from tdx_harness.http import make_transport

    bars = [
        {"datetime": "2026-02-09", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1},
        {"datetime": "2026-02-10", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 2},
    ]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        "fixture-key",
        transport=make_transport(klines=bars, kline_meta_overrides={"truncated": "max_window_bars"}),
    )
    monkeypatch.setattr("openbb_tdx.models.TdxUpstream", lambda *_a, **_k: adapter)
    fetcher = getattr(models, fetcher_name)

    with pytest.warns(OpenBBWarning, match="20000-bar cap") as caught:
        result = await fetcher.fetch_data({**params, "start_date": date(2026, 2, 9), "end_date": date(2026, 2, 10)})

    assert [row.close for row in result.result] == [12.0, 12.0]
    truncation_warnings = [w for w in caught if "max_window_bars" in str(w.message)]
    assert len(truncation_warnings) == 1
    assert issubclass(truncation_warnings[0].category, OpenBBWarning)
    assert "meta.truncated=max_window_bars" in str(truncation_warnings[0].message)


@pytest.mark.asyncio
@pytest.mark.parametrize(("fetcher_name", "params"), HISTORICAL_FETCHER_CASES)
@pytest.mark.parametrize("truncated", [None, "limit"])
async def test_plain_or_limit_truncation_warns_neither(monkeypatch, fetcher_name, params, truncated):
    """truncated=None and "limit" are silent on every historical fetcher: the rows
    themselves are complete for what the service chose to return."""
    from openbb_tdx import models
    from tdx_harness.http import make_transport

    _pin_clock(monkeypatch, SATURDAY_UTC)
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        "fixture-key",
        transport=make_transport(kline_meta_overrides={"truncated": truncated}),
    )
    monkeypatch.setattr("openbb_tdx.models.TdxUpstream", lambda *_a, **_k: adapter)
    fetcher = getattr(models, fetcher_name)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = await fetcher.fetch_data({**params, "start_date": date(2026, 2, 10), "end_date": date(2026, 2, 10)})
    assert len(result.result) == 1
    assert not [w for w in caught if issubclass(w.category, OpenBBWarning)]


def test_truncation_warning_helper_reads_the_adapter_flag():
    """The predicate fires only on KlineWindow with truncated=max_window_bars."""
    from openbb_tdx.adapter import KlineWindow
    from openbb_tdx.intraday import warn_if_window_truncated

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        warn_if_window_truncated(KlineWindow(rows=[], truncated="max_window_bars"))
        warn_if_window_truncated(KlineWindow(rows=[], truncated="limit"))
        warn_if_window_truncated(KlineWindow(rows=[], truncated=None))
        warn_if_window_truncated([])
    assert len(caught) == 1
    assert issubclass(caught[0].category, OpenBBWarning)
    assert "meta.truncated=max_window_bars" in str(caught[0].message)
