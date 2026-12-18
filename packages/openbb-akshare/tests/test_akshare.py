"""openbb_akshare unit tests: CN quotes/K-lines and HK snapshot/daily/minute bars.

The akshare SDK is stubbed in-process (``tests/akshare_harness``); every SDK call
is recorded to the shared wire log so tests assert which endpoint each query
hits and with which arguments. No network, no credentials, no .env reads.
"""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest
from openbb_akshare.adapter import (
    AkshareUpstream,
    EmptyResponseError,
    SourceError,
    hk_code,
)


@pytest.fixture()
def upstream() -> AkshareUpstream:
    return AkshareUpstream()


# --------------------------------------------------------------------- #
# HK code validation
# --------------------------------------------------------------------- #


def test_hk_code_pads_numeric_codes():
    assert hk_code("700.HK") == "00700"
    assert hk_code("00700.HK") == "00700"
    assert hk_code(" 8001 ") == "08001"
    assert hk_code("700 . HK") == "00700"


@pytest.mark.parametrize("symbol", ["BOSS.HK", "700001.HK", ""])
def test_hk_code_rejects_non_numeric_or_too_long(symbol):
    with pytest.raises(SourceError, match="numeric Hong Kong stock code"):
        hk_code(symbol)


# --------------------------------------------------------------------- #
# CN quotes
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_cn_quote_reads_market_spot(upstream, wire_log):
    row = await upstream.fetch_quote("600519.XSHG")
    provider, path, symbol = wire_log()[-1]
    assert (provider, path) == ("akshare", "stock_zh_a_spot_em")
    assert row["symbol"] == "600519.XSHG"
    assert row["name"] == "样例"
    assert row["last_price"] == 12.0
    assert row["change_percent"] == pytest.approx(0.0909)
    assert row["source"] == "akshare"


@pytest.mark.asyncio
async def test_cn_quote_rejects_non_cn_symbol(upstream):
    with pytest.raises(SourceError, match="China A-share"):
        await upstream.fetch_quote("AAPL")


@pytest.mark.asyncio
async def test_cn_quote_falls_back_only_for_a_symbol_miss(monkeypatch, upstream, wire_log):
    """A code absent from the table is the only fallback trigger."""

    class FakeAK:
        def stock_zh_a_spot_em(self):
            return pd.DataFrame(
                [
                    {
                        "代码": "000001",
                        "名称": "平安银行",
                        "最新价": 9.0,
                        "今开": 8.0,
                        "最高": 10.0,
                        "最低": 7.0,
                        "昨收": 8.5,
                        "成交量": 50,
                        "涨跌额": 0.5,
                        "涨跌幅": 5.88,
                    }
                ]
            )

        def stock_individual_info_em(self, **kwargs):
            return pd.DataFrame([{"item": "股票简称", "value": "样例"}, {"item": "最新", "value": 12.0}])

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    row = await upstream.fetch_quote("600519.XSHG")
    assert row["last_price"] == 12.0


@pytest.mark.asyncio
async def test_cn_spot_http_failure_is_an_error_not_a_silent_empty(monkeypatch, upstream):
    """A 429/HTTP failure of the market-wide request must fail, not answer ok+[]."""

    class FakeAK:
        def stock_zh_a_spot_em(self):
            raise RuntimeError("HTTP 429 see https://push2.eastmoney.com/api?token=zz")

        def stock_individual_info_em(self, **kwargs):  # must never be reached
            raise AssertionError("fallback must not run on a failed market-wide request")

    import sys

    # setitem restores the shared stub afterwards, so later tests keep their SDK.
    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    with pytest.raises(SourceError) as excinfo:
        await upstream.fetch_quote("600519.XSHG")
    message = str(excinfo.value)
    assert "spot request failed" in message
    assert "RuntimeError" in message
    assert "eastmoney" not in message and "token=zz" not in message


# --------------------------------------------------------------------- #
# CN K-lines
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_cn_daily_kline_uses_the_em_endpoint(upstream, wire_log):
    rows = await upstream.fetch_price(
        "600519.XSHG", "cn", "1d", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10)
    )
    provider, path, symbol = wire_log()[-1]
    assert (provider, path, symbol) == ("akshare", "stock_zh_a_hist_em", "600519")
    assert rows[0]["symbol"] == "600519.XSHG"
    assert rows[0]["date"] == date(2026, 2, 10)
    assert (rows[0]["open"], rows[0]["close"]) == (10.0, 12.0)
    assert rows[0]["amount"] == 1344.0


@pytest.mark.asyncio
async def test_cn_minute_kline_passes_the_window_and_keeps_datetime(upstream, wire_log):
    seen: dict = {}
    import sys

    stub = sys.modules["akshare"]
    original = stub.stock_zh_a_hist_min_em

    def spy(**kwargs):
        seen.update(kwargs)
        return original(**kwargs)

    stub.stock_zh_a_hist_min_em = spy
    try:
        rows = await upstream.fetch_price(
            "600519.XSHG", "cn", "5m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10)
        )
    finally:
        stub.stock_zh_a_hist_min_em = original
    assert seen["start_date"] == "2026-02-10 00:00:00"
    assert seen["end_date"] == "2026-02-10 23:59:59"
    assert seen["period"] == "5"
    assert rows[0]["date"] == datetime(2026, 2, 10, 9, 31)


@pytest.mark.asyncio
async def test_cn_minute_window_filters_locally(monkeypatch, upstream):
    """Rows outside [start, end] are dropped even when the SDK returns them."""

    class FakeAK:
        def stock_zh_a_hist_min_em(self, **kwargs):
            return pd.DataFrame(
                [
                    {
                        "时间": "2026-02-09 09:31",
                        "开盘": 10,
                        "收盘": 12,
                        "最高": 13,
                        "最低": 9,
                        "成交量": 1,
                        "成交额": 10,
                    },
                    {
                        "时间": "2026-02-10 09:31",
                        "开盘": 10,
                        "收盘": 12,
                        "最高": 13,
                        "最低": 9,
                        "成交量": 2,
                        "成交额": 20,
                    },
                    {
                        "时间": "2026-02-11 09:31",
                        "开盘": 10,
                        "收盘": 12,
                        "最高": 13,
                        "最低": 9,
                        "成交量": 3,
                        "成交额": 30,
                    },
                ]
            )

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    rows = await upstream.fetch_price(
        "600519.XSHG", "cn", "5m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10)
    )
    assert [row["volume"] for row in rows] == [2.0]


@pytest.mark.asyncio
async def test_cn_empty_window_is_an_empty_result(monkeypatch, upstream):
    class FakeAK:
        def stock_zh_a_hist_em(self, **kwargs):
            return pd.DataFrame()

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    rows = await upstream.fetch_price("600519.XSHG", "cn", "1d")
    assert rows == []


@pytest.mark.asyncio
async def test_cn_price_rejects_non_cn_symbol(upstream):
    with pytest.raises(SourceError, match="China A-share"):
        await upstream.fetch_price("AAPL", "us", "1d")


@pytest.mark.asyncio
async def test_cn_explicit_suffix_must_match_the_prefix_heuristic(upstream):
    """``000001.SH`` would query Shenzhen through the SDK: rejected before the request."""
    with pytest.raises(SourceError, match="would query Shenzhen"):
        await upstream.fetch_price("000001.SH", "cn", "1d")
    with pytest.raises(SourceError, match="would query Shenzhen"):
        await upstream.fetch_quote("000001.SH")


# --------------------------------------------------------------------- #
# HK quotes / K-lines
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_hk_quote_scans_snapshot(upstream, wire_log):
    row = await upstream.fetch_quote("00700.HK")
    provider, path, _symbol = wire_log()[-1]
    assert (provider, path) == ("akshare", "stock_hk_spot_em")
    assert row["symbol"] == "00700.HK"
    assert row["name"] == "腾讯控股"
    assert row["last_price"] == 12.0
    assert row["prev_close"] == 11.0
    assert row["change_percent"] == pytest.approx(0.0909)


@pytest.mark.asyncio
async def test_hk_quote_missing_code_is_empty_response(monkeypatch, upstream):
    class FakeAK:
        def stock_hk_spot_em(self):
            return pd.DataFrame(
                [
                    {
                        "代码": "00005",
                        "名称": "其他",
                        "最新价": 1.0,
                        "今开": 1.0,
                        "最高": 1.0,
                        "最低": 1.0,
                        "昨收": 1.0,
                        "成交量": 10,
                    }
                ]
            )

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    with pytest.raises(EmptyResponseError, match="missing in HK quote snapshot"):
        await upstream.fetch_quote("00700.HK")


@pytest.mark.asyncio
async def test_hk_daily_kline_uses_the_em_endpoint(upstream, wire_log):
    rows = await upstream.fetch_price("00700.HK", "hk", "1d", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))
    provider, path, symbol = wire_log()[-1]
    assert (provider, path, symbol) == ("akshare", "stock_hk_hist_em", "00700")
    assert rows[0]["symbol"] == "00700.HK"
    assert rows[0]["date"] == date(2026, 2, 10)
    assert rows[0]["amount"] == 1344.0


@pytest.mark.asyncio
async def test_hk_minute_kline_keeps_datetime(upstream, wire_log):
    rows = await upstream.fetch_price("00700.HK", "hk", "5m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))
    provider, path, symbol = wire_log()[-1]
    assert (provider, path, symbol) == ("akshare", "stock_hk_hist_min_em", "00700")
    assert rows[0]["date"] == datetime(2026, 2, 10, 9, 35)


@pytest.mark.asyncio
async def test_hk_empty_history_returns_empty_list(monkeypatch, upstream):
    class FakeAK:
        def stock_hk_hist_em(self, **kwargs):
            return pd.DataFrame()

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    rows = await upstream.fetch_price("00700.HK", "hk", "1d")
    assert rows == []


# --------------------------------------------------------------------- #
# Interval mapping / query validation
# --------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [("1d", "1d"), ("1m", "1m"), ("1M", "1M"), ("d", "1d"), ("m", "1M"), ("1h", "60m"), ("60", "60m")],
)
def test_normalize_interval(raw, normalized):
    from openbb_akshare.intervals import normalize_interval

    assert normalize_interval(raw) == normalized


def test_historical_rejects_inverted_range():
    from openbb_akshare.models import AkshareHistoricalQueryParams

    with pytest.raises(ValueError, match="start_date comes after end_date"):
        AkshareHistoricalQueryParams(symbol="600519.XSHG", start_date=date(2026, 2, 11), end_date=date(2026, 2, 10))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("adjustment", "expected_adjust"),
    [
        (None, "qfq"),
        ("splits_and_dividends", "qfq"),
        ("backward", "hfq"),
        ("unadjusted", ""),
    ],
)
async def test_historical_forwards_adjustment_to_akshare_sdk(monkeypatch, adjustment, expected_adjust):
    from openbb_akshare.models import AkshareHistoricalFetcher

    seen: list[tuple[str, str]] = []

    class FakeAK:
        def stock_zh_a_hist_em(self, **kwargs):
            seen.append(("cn_daily", kwargs["adjust"]))
            return pd.DataFrame([{"日期": "2026-02-10", "开盘": 10, "最高": 13, "最低": 9, "收盘": 12, "成交量": 1}])

        def stock_zh_a_hist_min_em(self, **kwargs):
            seen.append(("cn_min", kwargs["adjust"]))
            return pd.DataFrame(
                [{"时间": "2026-02-10 09:31", "开盘": 10, "收盘": 12, "最高": 13, "最低": 9, "成交量": 1}]
            )

        def stock_hk_hist_em(self, **kwargs):
            seen.append(("hk_daily", kwargs["adjust"]))
            return pd.DataFrame([{"日期": "2026-02-10", "开盘": 10, "最高": 13, "最低": 9, "收盘": 12, "成交量": 1}])

        def stock_hk_hist_min_em(self, **kwargs):
            seen.append(("hk_min", kwargs["adjust"]))
            return pd.DataFrame(
                [{"时间": "2026-02-10 09:31", "开盘": 10, "收盘": 12, "最高": 13, "最低": 9, "成交量": 1}]
            )

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    monkeypatch.setattr("openbb_akshare.models.AkshareUpstream", AkshareUpstream)

    base = {"start_date": date(2026, 2, 10), "end_date": date(2026, 2, 10)}
    if adjustment is not None:
        base["adjustment"] = adjustment

    await AkshareHistoricalFetcher.fetch_data({**base, "symbol": "600519.SH", "interval": "1d"})
    await AkshareHistoricalFetcher.fetch_data({**base, "symbol": "600519.SH", "interval": "5m"})
    await AkshareHistoricalFetcher.fetch_data({**base, "symbol": "00700.HK", "interval": "1d"})
    await AkshareHistoricalFetcher.fetch_data({**base, "symbol": "00700.HK", "interval": "5m"})

    assert seen == [
        ("cn_daily", expected_adjust),
        ("cn_min", expected_adjust),
        ("hk_daily", expected_adjust),
        ("hk_min", expected_adjust),
    ]


def test_historical_rejects_unsupported_adjustment():
    from openbb_akshare.models import AkshareHistoricalFetcher

    with pytest.raises(ValueError):
        AkshareHistoricalFetcher.transform_query({"symbol": "600519.SH", "adjustment": "splits_only"})


def test_quote_rejects_empty_symbol():
    from openbb_akshare.models import AkshareQuoteQueryParams

    with pytest.raises(ValueError):
        AkshareQuoteQueryParams(symbol="")


def test_quote_has_market_data_rejects_identifier_only():
    from openbb_akshare.models import quote_has_market_data

    assert quote_has_market_data({"symbol": "600519.XSHG", "source": "akshare"}) is False
    assert quote_has_market_data({"symbol": "600519.XSHG", "source": "akshare", "last_price": 12.0}) is True


# --------------------------------------------------------------------- #
# Configuration gating
# --------------------------------------------------------------------- #


def test_disabled_source_is_skipped(monkeypatch):
    import asyncio

    monkeypatch.setenv("AKSHARE_ENABLED", "0")
    adapter = AkshareUpstream()
    assert adapter.enabled is False
    with pytest.raises(SourceError):
        asyncio.run(adapter.fetch_quote("600519.XSHG"))


# --------------------------------------------------------------------- #
# Default start_date per interval + intraday partial-bar warning
# --------------------------------------------------------------------- #


ALL_INTERVALS = ["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1M"]
EXPECTED_DEFAULT_STARTS = {
    "1m": date(2026, 2, 6),
    "5m": date(2026, 2, 1),
    "15m": date(2026, 1, 27),
    "30m": date(2026, 1, 12),
    "60m": date(2025, 12, 13),
    "1d": date(2025, 11, 13),
    "1w": date(2025, 2, 11),
    "1M": date(2023, 2, 12),
}


def _frozen_now(monkeypatch) -> None:
    """Freeze ``intraday.now_utc`` at a Wednesday 10:00 Shanghai (2026-02-11)."""
    from zoneinfo import ZoneInfo

    from openbb_akshare import intraday

    frozen = datetime(2026, 2, 11, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(intraday, "now_utc", lambda: frozen.astimezone(ZoneInfo("UTC")))


@pytest.mark.parametrize("interval", ALL_INTERVALS)
def test_default_start_date_lookback_per_interval(monkeypatch, interval):
    from openbb_akshare.models import DEFAULT_LOOKBACK_DAYS, AkshareHistoricalFetcher

    _frozen_now(monkeypatch)
    query = AkshareHistoricalFetcher.transform_query({"symbol": "600519.SH", "interval": interval})
    assert query.start_date == EXPECTED_DEFAULT_STARTS[interval]
    assert DEFAULT_LOOKBACK_DAYS[interval] == (date(2026, 2, 11) - EXPECTED_DEFAULT_STARTS[interval]).days


def test_default_start_date_anchors_on_end_date(monkeypatch):
    from openbb_akshare.models import AkshareHistoricalFetcher

    _frozen_now(monkeypatch)
    query = AkshareHistoricalFetcher.transform_query(
        {"symbol": "600519.SH", "interval": "1d", "end_date": "2026-01-30"}
    )
    assert query.end_date == date(2026, 1, 30)
    assert query.start_date == date(2025, 11, 1)


def test_explicit_start_date_is_kept(monkeypatch):
    from openbb_akshare.models import AkshareHistoricalFetcher

    _frozen_now(monkeypatch)
    query = AkshareHistoricalFetcher.transform_query(
        {"symbol": "600519.SH", "interval": "1d", "start_date": "2025-01-01"}
    )
    assert query.start_date == date(2025, 1, 1)


def test_params_dict_is_not_mutated(monkeypatch):
    from openbb_akshare.models import AkshareHistoricalFetcher

    _frozen_now(monkeypatch)
    params = {"symbol": "600519.SH", "interval": "1d"}
    AkshareHistoricalFetcher.transform_query(params)
    assert "start_date" not in params


def _warn_row(value: object):
    from openbb_akshare.models import AkshareHistoricalData

    return AkshareHistoricalData.model_validate({"date": value, "close": 12.0})


def test_cn_mid_session_last_bar_warns(monkeypatch):
    from openbb_akshare.models import AkshareHistoricalFetcher
    from openbb_core.app.model.abstract.warning import OpenBBWarning

    _frozen_now(monkeypatch)  # Wednesday 10:00 Shanghai: inside the CN morning session
    rows = [_warn_row(date(2026, 2, 10)), _warn_row(date(2026, 2, 11))]
    with pytest.warns(OpenBBWarning, match="CN market is currently open"):
        AkshareHistoricalFetcher.transform_data(
            AkshareHistoricalFetcher.transform_query({"symbol": "600519.SH", "interval": "1d"}), rows
        )


def test_hk_mid_session_last_bar_warns(monkeypatch):
    from openbb_akshare.models import AkshareHistoricalFetcher
    from openbb_core.app.model.abstract.warning import OpenBBWarning

    _frozen_now(monkeypatch)  # Wednesday 10:00 Shanghai == Hong Kong local: inside the HK morning session
    rows = [_warn_row(date(2026, 2, 11))]
    with pytest.warns(OpenBBWarning, match="HK market is currently open"):
        AkshareHistoricalFetcher.transform_data(
            AkshareHistoricalFetcher.transform_query({"symbol": "00700.HK", "interval": "1d"}), rows
        )


@pytest.mark.parametrize(
    ("symbol", "frozen_local", "last_date"),
    [
        # CN lunch break (11:45), after close (16:30), weekend (Saturday 10:00), yesterday's bar
        ("600519.SH", (2026, 2, 11, 11, 45), date(2026, 2, 11)),
        ("600519.SH", (2026, 2, 11, 16, 30), date(2026, 2, 11)),
        ("600519.SH", (2026, 2, 14, 10, 0), date(2026, 2, 14)),
        ("600519.SH", (2026, 2, 11, 10, 0), date(2026, 2, 10)),
        # HK lunch break, after close, weekend, yesterday's bar
        ("00700.HK", (2026, 2, 11, 12, 30), date(2026, 2, 11)),
        ("00700.HK", (2026, 2, 11, 16, 30), date(2026, 2, 11)),
        ("00700.HK", (2026, 2, 14, 10, 0), date(2026, 2, 14)),
        ("00700.HK", (2026, 2, 11, 10, 0), date(2026, 2, 10)),
    ],
)
def test_no_warning_outside_session_or_for_older_last_bar(monkeypatch, symbol, frozen_local, last_date):
    import warnings as warnings_mod
    from zoneinfo import ZoneInfo

    from openbb_akshare import intraday
    from openbb_akshare.models import AkshareHistoricalFetcher

    frozen = datetime(*frozen_local, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(
        intraday,
        "now_utc",
        lambda: frozen.astimezone(ZoneInfo("UTC")),
    )
    rows = [_warn_row(last_date)]
    with warnings_mod.catch_warnings():
        warnings_mod.simplefilter("error")
        AkshareHistoricalFetcher.transform_data(
            AkshareHistoricalFetcher.transform_query({"symbol": symbol, "interval": "1d"}), rows
        )
