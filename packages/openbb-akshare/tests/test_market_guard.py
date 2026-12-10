"""AKShare contract details from the review.

- an empty DataFrame **without columns** is a valid empty window;
- the market guard matches what akshare 1.20.74 actually does (``6`` -> Shanghai,
  everything else Shenzhen), so 5/9-prefix Shanghai instruments and conflicting
  explicit suffixes fail *before* any request instead of returning a peer;
- ``test_sdk_contract`` checks the installed module through its ``__file__``.
"""

from __future__ import annotations

import sys
import types

import pandas as pd
import pytest
from openbb_akshare.adapter import AkshareUpstream, SourceError


def fake_akshare(**functions):
    module = types.ModuleType("akshare")
    for name, function in functions.items():
        setattr(module, name, function)
    return module


@pytest.mark.asyncio
async def test_empty_frame_without_columns_is_an_empty_window(monkeypatch):
    """``pd.DataFrame()`` has no columns at all: still a legal empty result."""

    def hist_em(**_kwargs):
        return pd.DataFrame()

    monkeypatch.setitem(sys.modules, "akshare", fake_akshare(stock_zh_a_hist_em=hist_em))
    assert await AkshareUpstream().fetch_price("600519.XSHG", "cn", "1d") == []


@pytest.mark.asyncio
async def test_empty_frame_with_columns_is_an_empty_window(monkeypatch):
    def hist_em(**_kwargs):
        return pd.DataFrame(columns=["日期", "开盘", "最高", "最低", "收盘", "成交量", "成交额"])

    monkeypatch.setitem(sys.modules, "akshare", fake_akshare(stock_zh_a_hist_em=hist_em))
    assert await AkshareUpstream().fetch_price("600519.XSHG", "cn", "1d") == []


@pytest.mark.asyncio
async def test_frame_without_ohlc_columns_fails_loudly(monkeypatch):
    def hist_em(**_kwargs):
        return pd.DataFrame([{"日期": "2026-02-10", "价格": 12.0}])

    monkeypatch.setitem(sys.modules, "akshare", fake_akshare(stock_zh_a_hist_em=hist_em))
    with pytest.raises(SourceError, match="OHLC columns"):
        await AkshareUpstream().fetch_price("600519.XSHG", "cn", "1d")


@pytest.mark.asyncio
@pytest.mark.parametrize("symbol", ["510300.XSHG", "510300", "900901.XSHG", "900901"])
async def test_shanghai_5_and_9_prefixes_fail_early(symbol):
    """The SDK only maps a ``6`` prefix to Shanghai: 5/9 instruments cannot be served."""
    with pytest.raises(SourceError, match="5/9-prefix"):
        await AkshareUpstream().fetch_price(symbol, "cn", "1d")


@pytest.mark.asyncio
async def test_explicit_sh_on_a_shenzhen_prefix_fails_early():
    with pytest.raises(SourceError, match="would query Shenzhen"):
        await AkshareUpstream().fetch_price("000001.SH", "cn", "1d")
    with pytest.raises(SourceError, match="would query Shenzhen"):
        await AkshareUpstream().fetch_quote("000001.SH")


@pytest.mark.asyncio
async def test_explicit_sz_on_a_shanghai_prefix_fails_early():
    with pytest.raises(SourceError, match="would query Shanghai"):
        await AkshareUpstream().fetch_price("600519.SZ", "cn", "1d")


@pytest.mark.asyncio
async def test_six_prefix_and_plain_shenzhen_codes_are_addressable(monkeypatch):
    calls: list[str] = []

    def hist_em(**kwargs):
        calls.append(kwargs["symbol"])
        return pd.DataFrame(
            [{"日期": "2026-02-10", "开盘": 10, "最高": 13, "最低": 9, "收盘": 12, "成交量": 112, "成交额": 1344}]
        )

    monkeypatch.setitem(sys.modules, "akshare", fake_akshare(stock_zh_a_hist_em=hist_em))
    upstream = AkshareUpstream()
    shanghai = await upstream.fetch_price("600123.XSHG", "cn", "1d")
    shenzhen = await upstream.fetch_price("000999.XSHE", "cn", "1d")
    bare_shenzhen = await upstream.fetch_price("000999", "cn", "1d")
    assert shanghai[0]["symbol"] == "600123.XSHG"
    assert shenzhen[0]["symbol"] == "000999.XSHE"
    assert bare_shenzhen[0]["symbol"] == "000999.XSHE"
    assert calls == ["600123", "000999", "000999"]
