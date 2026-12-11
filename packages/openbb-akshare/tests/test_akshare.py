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
    assert row["change_percent"] == pytest.approx(9.09)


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
