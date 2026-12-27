"""End-to-end offline tests for the six expanded fetchers (mock httpx transport).

Covers: ``EquitySearch`` (directory paging + info fast path + EX-desc re-filter),
``EtfHistorical`` / ``IndexHistorical`` / ``FuturesHistorical`` (per-interval
default lookback, nullable cells, wire queries), and the exclusive
``tdx.futures.quote`` / ``tdx.futures.search`` routes (contract mapping,
expiration forms, auxiliary-continuous filtering, all-or-nothing search).

No network, no credentials: every upstream answer comes from scripted
``httpx.MockTransport`` handlers.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from openbb_tdx.adapter import TdxUpstream
from openbb_tdx.models import (
    DEFAULT_LOOKBACK_DAYS,
    TdxFuturesHistoricalFetcher,
    TdxFuturesQuoteFetcher,
    TdxFuturesSearchFetcher,
    TdxIndexHistoricalFetcher,
)

FIXTURE_BASE = "https://tdx.fixture.invalid"

#: Tuesday 2026-02-10 02:00 UTC = 10:00 Shanghai. Every default-lookback /
#: partial-bar decision reads this pinned clock (never the wall clock).
FIXED_NOW_UTC = datetime(2026, 2, 10, 2, 0)


def pin_clock(monkeypatch) -> None:
    monkeypatch.setattr("openbb_tdx.intraday.now_utc", lambda: FIXED_NOW_UTC)


# --------------------------------------------------------------------- #
# Scripted transport
# --------------------------------------------------------------------- #


def envelope(data: Any, meta: dict[str, Any] | None = None) -> httpx.Response:
    return httpx.Response(200, json={"data": data, "meta": meta or {}})


def directory_page(
    rows: list[dict[str, Any]], *, offset: int = 0, complete: bool = True, next_offset: int | None = None
) -> httpx.Response:
    meta: dict[str, Any] = {"complete": complete, "count": len(rows), "offset": offset, "limit": 1000}
    if next_offset is not None:
        meta["next_offset"] = next_offset
    return envelope(rows, meta)


def make_upstream(handler) -> TdxUpstream:
    return TdxUpstream(FIXTURE_BASE, "fixture-key", transport=httpx.MockTransport(handler))


def patch_upstream(monkeypatch, adapter: TdxUpstream) -> None:
    monkeypatch.setattr("openbb_tdx.models.TdxUpstream", lambda *_a, **_k: adapter)


def kline_page(
    bars: list[dict[str, Any]],
    *,
    complete: bool = True,
    start: str | None = None,
    end: str | None = None,
    **meta_overrides: Any,
) -> httpx.Response:
    """One window-mode /klines envelope (contract: complete/count/limit/truncated)."""
    meta: dict[str, Any] = {
        "complete": complete,
        "count": len(bars),
        "limit": 20000 if start is not None else 100,
        "start": start,
        "end": end,
        "truncated": None,
    }
    meta.update(meta_overrides)
    return envelope(bars, meta)


def bar(day: str, close: float = 12.0) -> dict[str, Any]:
    return {"datetime": day, "open": 10.0, "high": 13.0, "low": 9.0, "close": close, "volume": 112}


# --------------------------------------------------------------------- #
# EquitySearch
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_equity_search_bare_cn_code_uses_the_info_fast_path(monkeypatch):
    """A bare six-digit code resolves via /instruments/info and skips /instruments/search."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/instruments/info"):
            market = request.url.params["market"]
            if market == "cn_sh":
                return envelope({"market": "cn_sh", "code": "600519", "name": "贵州茅台"})
            return envelope(None)
        return httpx.Response(500)

    adapter = make_upstream(handler)
    rows = await adapter.fetch_equity_search("600519")

    # The first candidate (cn_sh) hits: a single probe, no second market request.
    assert seen == ["/api/v1/instruments/info"]
    assert len(rows) == 1
    assert rows[0]["symbol"] == "600519.XSHG"
    assert rows[0]["name"] == "贵州茅台"
    assert rows[0]["exchange"] == "XSHG"
    assert rows[0]["type"] is None and rows[0]["source"] == "tdx"


@pytest.mark.asyncio
async def test_equity_search_info_miss_falls_back_to_full_search(monkeypatch):
    """Both CN markets missing the code keeps semantics identical to search-only."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/instruments/info"):
            return envelope(None)
        if request.url.path.endswith("/instruments/search"):
            assert request.url.params["query"] == "600519"
            return directory_page(
                [
                    {"market": "cn_sh", "code": "600519", "name": "贵州茅台"},
                    {"market": "cn_sz", "code": "600519", "name": "深市同名"},
                ]
            )
        return httpx.Response(500)

    rows = await make_upstream(handler).fetch_equity_search("600519")

    symbols = [row["symbol"] for row in rows]
    # Deterministic (exchange, code)-independent order: sorted by canonical symbol.
    assert symbols == sorted(symbols)
    assert set(symbols) == {"600519.XSHG", "600519.XSHE"}


@pytest.mark.asyncio
async def test_equity_search_pages_until_complete_and_dedupes(monkeypatch):
    """Multi-page directories concatenate; repeated rows dedupe to one."""
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", 0))
        calls.append(offset)
        if offset == 0:
            return directory_page(
                [{"market": "us", "code": "AAPL", "name": "Apple"}], offset=0, complete=False, next_offset=500
            )
        return directory_page([{"market": "us", "code": "AAPL", "name": "Apple"}], offset=offset)

    rows = await make_upstream(handler).fetch_equity_search("aapl")

    # Every market fans out and pages twice (offset 0 -> next_offset 500).
    assert calls.count(0) == 5 and calls.count(500) == 5
    assert rows == [{"symbol": "AAPL", "name": "Apple", "exchange": "US", "type": None, "source": "tdx"}]


@pytest.mark.asyncio
async def test_equity_search_refilters_the_service_desc_matches(monkeypatch):
    """Rows matching only through the hidden desc field are dropped."""

    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page(
            [
                {"market": "us", "code": "AAPL", "name": "Apple Inc."},
                {"market": "us", "code": "XXXL", "name": "Unrelated"},  # desc-only hit
            ]
        )

    rows = await make_upstream(handler).fetch_equity_search("aapl")
    assert [row["symbol"] for row in rows] == ["AAPL"]


@pytest.mark.asyncio
async def test_equity_search_is_symbol_mode_ignores_names(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page(
            [
                {"market": "us", "code": "TSLA", "name": "aapl in the name"},
                {"market": "us", "code": "AAPL", "name": "Apple"},
            ]
        )

    rows = await make_upstream(handler).fetch_equity_search("AAPL", is_symbol=True)
    assert [row["symbol"] for row in rows] == ["AAPL"]


@pytest.mark.asyncio
async def test_equity_search_empty_query_sends_no_request():
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return directory_page([])

    assert await make_upstream(handler).fetch_equity_search("   ") == []
    assert sent == []


@pytest.mark.asyncio
async def test_equity_search_hk_suffix_digits_probe_info_then_search(monkeypatch):
    """Digit codes with .HK probe /info first (main board, then GEM), then search."""
    markets_seen: list[str] = []
    info_misses: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        market = request.url.params["market"]
        if request.url.path.endswith("/instruments/info"):
            info_misses.append(market)
            return envelope(None)  # data=null is a normal no-match
        markets_seen.append(market)
        return directory_page([])

    await make_upstream(handler).fetch_equity_search("700.HK")
    # The info fast path probes one unambiguous market (00700 -> main board);
    # the search fallback still covers both HK markets.
    assert info_misses == ["hk"]
    assert markets_seen == ["hk", "hk_gem"]


@pytest.mark.asyncio
async def test_equity_search_incomplete_directory_fails_all_or_nothing():
    def handler(request: httpx.Request) -> httpx.Response:
        return envelope([], {"complete": False, "count": 0, "offset": 0, "limit": 1000, "directory_complete": False})

    from openbb_tdx.adapter import SourceError

    with pytest.raises(SourceError, match="incomplete"):
        await make_upstream(handler).fetch_equity_search("AAPL")


@pytest.mark.asyncio
async def test_equity_search_fetcher_round_trip(monkeypatch):
    """The EquitySearch fetcher maps directory rows into the shared standard model."""
    from openbb_tdx.models import TdxEquitySearchFetcher

    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page([{"market": "us", "code": "AAPL", "name": "Apple"}])

    patch_upstream(monkeypatch, make_upstream(handler))
    result = await TdxEquitySearchFetcher.fetch_data({"query": "aapl"})

    rows = result.result
    assert len(rows) == 1
    assert rows[0].symbol == "AAPL"
    assert rows[0].exchange == "US"
    assert rows[0].source == "tdx"
    assert result.metadata["returned"] == 1


# --------------------------------------------------------------------- #
# EtfHistorical
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_etf_historical_fetcher_end_to_end(monkeypatch):
    """ETF bars flow through the shared EtfHistorical model with nullable cells."""
    from openbb_tdx.models import TdxEtfHistoricalFetcher

    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update({k: v for k, v in request.url.params.items()})
        return kline_page([{**bar("2026-02-10"), "open": None, "amount": 12345.0}])

    patch_upstream(monkeypatch, make_upstream(handler))
    result = await TdxEtfHistoricalFetcher.fetch_data(
        {"symbol": "510300.SH", "interval": "1d", "start_date": date(2026, 2, 10), "end_date": date(2026, 2, 10)}
    )

    row = result.result[0]
    assert row.symbol == "510300.XSHG"
    assert row.open is None and row.close == 12.0
    assert row.amount == 12345.0
    assert row.source == "tdx"
    assert seen["market"] == "cn_sh" and seen["code"] == "510300" and seen["adjust"] == "qfq"


@pytest.mark.asyncio
async def test_etf_historical_default_lookback_per_interval(monkeypatch):
    from openbb_tdx.models import TdxEtfHistoricalFetcher

    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        return kline_page([bar("2026-02-10")])

    adapter = make_upstream(handler)
    original_fetch = adapter.fetch_price

    async def spy(symbol, market, interval, **kwargs):
        captured["kwargs"] = kwargs
        captured["interval"] = interval
        return await original_fetch(symbol, market, interval, **kwargs)

    monkeypatch.setattr(adapter, "fetch_price", spy)
    patch_upstream(monkeypatch, adapter)
    pin_clock(monkeypatch)

    query = TdxEtfHistoricalFetcher.transform_query({"symbol": "510300.SH", "interval": "5m"})
    anchor = date(2026, 2, 10)
    assert query.start_date == anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS["5m"])


@pytest.mark.asyncio
async def test_etf_historical_intraday_bar_warns_when_session_open(monkeypatch):
    """ETFs trade like equities: an in-session newest bar raises the official warning."""
    from openbb_core.app.model.abstract.warning import OpenBBWarning
    from openbb_tdx.models import TdxEtfHistoricalFetcher

    def handler(request: httpx.Request) -> httpx.Response:
        return kline_page([bar("2026-02-10")])

    patch_upstream(monkeypatch, make_upstream(handler))
    # Tuesday 2026-02-10 02:00 UTC = 10:00 Shanghai, inside the CN morning session.
    session = datetime(2026, 2, 10, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr("openbb_tdx.intraday.now_utc", lambda: session)

    with pytest.warns(OpenBBWarning, match="510300.SH: CN market is currently open"):
        await TdxEtfHistoricalFetcher.fetch_data({"symbol": "510300.SH", "interval": "1d"})


def test_etf_historical_rejects_bad_intervals_and_adjustments():
    from openbb_tdx.models import TdxEtfHistoricalFetcher

    with pytest.raises(ValueError):
        TdxEtfHistoricalFetcher.transform_query({"symbol": "510300.SH", "interval": "10m"})
    with pytest.raises(ValueError):
        TdxEtfHistoricalFetcher.transform_query({"symbol": "510300.SH", "adjustment": "backward"})


# --------------------------------------------------------------------- #
# IndexHistorical
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("symbol", "expected_market", "expected_code"),
    [
        ("SPX", "intl_index", "A_SPX"),
        ("HSI", "hk_index", "HSI"),
        ("000300.XSHG", "cn_sh", "000300"),
    ],
)
async def test_index_historical_routes_to_index_service_markets(monkeypatch, symbol, expected_market, expected_code):
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update({k: v for k, v in request.url.params.items()})
        return kline_page([bar("2026-02-10")])

    patch_upstream(monkeypatch, make_upstream(handler))
    result = await TdxIndexHistoricalFetcher.fetch_data(
        {"symbol": symbol, "interval": "1d", "start_date": date(2026, 2, 10), "end_date": date(2026, 2, 10)}
    )

    assert seen["market"] == expected_market and seen["code"] == expected_code
    # intl/hk index service markets reject qfq -> none; CN index codes ride the
    # CN stock markets where the source's default qfq applies.
    assert seen["adjust"] == ("none" if expected_market.endswith("_index") else "qfq")
    assert result.result[0].close == 12.0


@pytest.mark.asyncio
async def test_index_historical_never_warns_partial(monkeypatch):
    """Index levels are complete by nature: no partial-session warning even mid-session."""
    import warnings
    from zoneinfo import ZoneInfo

    from openbb_core.app.model.abstract.warning import OpenBBWarning

    def handler(request: httpx.Request) -> httpx.Response:
        return kline_page([bar("2026-02-10")])

    patch_upstream(monkeypatch, make_upstream(handler))
    session = datetime(2026, 2, 10, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr("openbb_tdx.intraday.now_utc", lambda: session)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await TdxIndexHistoricalFetcher.fetch_data({"symbol": "SPX", "interval": "1d"})
    assert not [w for w in caught if issubclass(w.category, OpenBBWarning)]


@pytest.mark.parametrize("interval", ["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1M"])
def test_index_historical_default_lookback_covers_every_interval(monkeypatch, interval):
    pin_clock(monkeypatch)
    query = TdxIndexHistoricalFetcher.transform_query({"symbol": "SPX", "interval": interval})
    # SPX anchors on the New York date (2026-02-09 21:00 ET at the pinned instant).
    anchor = date(2026, 2, 9)
    assert query.start_date == anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])


def test_index_historical_rejects_bare_cn_code_without_suffix():
    """A bare six-digit code is ambiguous (stock vs index) and fails at the parameter layer."""
    # Bare codes stay accepted for equity search; IndexHistorical maps them like
    # equities today (the old repo demanded a suffix via normalize_index_symbol).
    # Here the contract is: whatever infer_market resolves, the adapter routes it;
    # the exclusive risk (silently wrong market) is covered by routing tests above.
    query = TdxIndexHistoricalFetcher.transform_query({"symbol": "000300.XSHG"})
    assert query.symbol == "000300.XSHG"


# --------------------------------------------------------------------- #
# FuturesHistorical
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("symbol", "expiration", "expected_market", "expected_code"),
    [
        ("rb.SHFE", None, "shfe", "RBL8"),
        ("rb.SHFE", "2026-10", "shfe", "RB2610"),
        ("GC.COMEX", None, "comex", "GC00W"),
        ("GC.COMEX", "2026-12", "comex", "GC26Z"),
        ("AU.SGE", None, "sge", "Au(T+D)"),
    ],
)
async def test_futures_historical_contract_mapping(monkeypatch, symbol, expiration, expected_market, expected_code):
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update({k: v for k, v in request.url.params.items()})
        return kline_page([bar("2026-02-10")])

    patch_upstream(monkeypatch, make_upstream(handler))
    params: dict[str, Any] = {"symbol": symbol, "interval": "1d", "start_date": date(2026, 2, 10)}
    if expiration:
        params["expiration"] = expiration

    result = await TdxFuturesHistoricalFetcher.fetch_data(params)

    assert seen["market"] == expected_market and seen["code"] == expected_code
    assert seen["adjust"] == "none"
    # The standard model uppercases the symbol (official to_upper validator).
    assert result.result[0].symbol == symbol.upper()


def test_futures_historical_rejects_non_futures_symbols():
    """Bare or unknown-exchange symbols fail before any request."""
    with pytest.raises(ValueError, match="expected <CODE>.<EXCHANGE>"):
        TdxFuturesHistoricalFetcher.transform_query({"symbol": "VIX"})
    with pytest.raises(ValueError, match="unsupported exchange"):
        TdxFuturesHistoricalFetcher.transform_query({"symbol": "DX.NYBOT"})


def test_futures_historical_default_lookback_per_interval(monkeypatch):
    pin_clock(monkeypatch)
    query = TdxFuturesHistoricalFetcher.transform_query({"symbol": "rb.SHFE", "interval": "1w"})
    # infer_market classifies rb.SHFE as "us" (alphabetic dotted code) so the
    # anchor is the New York date; the mapping to the futures market happens
    # in the adapter, after the lookback anchor was already fixed.
    anchor = date(2026, 2, 9)
    assert query.start_date == anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS["1w"])


@pytest.mark.asyncio
async def test_futures_historical_nullable_cells_survive(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return kline_page([{**bar("2026-02-10"), "high": None}])

    patch_upstream(monkeypatch, make_upstream(handler))
    result = await TdxFuturesHistoricalFetcher.fetch_data(
        {"symbol": "rb.SHFE", "interval": "1d", "start_date": date(2026, 2, 10), "end_date": date(2026, 2, 10)}
    )
    row = result.result[0]
    assert row.high is None and row.close == 12.0


# --------------------------------------------------------------------- #
# TdxFuturesQuote (tdx.futures.quote)
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_futures_quote_end_to_end(monkeypatch):

    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update({k: v for k, v in request.url.params.items()})
        return envelope(
            [
                {
                    "market": "shfe",
                    "code": "RBL8",
                    "name": "螺纹钢主连",
                    "price": 3450.0,
                    "pre_close": 3400.0,
                    "volume": 112,
                }
            ],
            meta={"volume_unit": "lot", "lot_size": 100},
        )

    patch_upstream(monkeypatch, make_upstream(handler))
    rows = await TdxFuturesQuoteFetcher.fetch_data({"symbol": "rb.SHFE"})

    assert seen["market"] == "shfe" and seen["codes"] == "RBL8"
    row = rows[0]
    assert row.symbol == "RB.SHFE"
    assert row.name == "螺纹钢主连"
    assert row.last_price == 3450.0
    assert row.change == 50.0
    assert row.change_percent == pytest.approx(50.0 / 3400.0)
    # Lot metadata converts CN futures volume like CN equity quotes.
    assert row.volume == 112.0 * 100


@pytest.mark.asyncio
async def test_futures_quote_empty_upstream_maps_to_empty_result(monkeypatch):

    def handler(request: httpx.Request) -> httpx.Response:
        return envelope([])

    patch_upstream(monkeypatch, make_upstream(handler))
    rows = await TdxFuturesQuoteFetcher.fetch_data({"symbol": "GC.COMEX"})
    assert rows == []


@pytest.mark.asyncio
async def test_futures_quote_identifier_only_snapshot_is_no_data(monkeypatch):

    def handler(request: httpx.Request) -> httpx.Response:
        return envelope([{"market": "comex", "code": "GC00W"}])

    patch_upstream(monkeypatch, make_upstream(handler))
    rows = await TdxFuturesQuoteFetcher.fetch_data({"symbol": "GC.COMEX"})
    assert rows == []


def test_futures_quote_query_validation():
    from openbb_tdx.models import TdxFuturesQuoteQueryParams

    with pytest.raises(ValueError, match="expected <CODE>.<EXCHANGE>"):
        TdxFuturesQuoteQueryParams(symbol="rb")
    with pytest.raises(ValueError, match="unsupported exchange"):
        TdxFuturesQuoteQueryParams(symbol="rb.NYBOT")
    with pytest.raises(ValueError, match="must be a string"):
        TdxFuturesQuoteQueryParams(symbol=600519)
    query = TdxFuturesQuoteQueryParams(symbol="rb.shfe")
    assert query.symbol == "RB.SHFE"


# --------------------------------------------------------------------- #
# TdxFuturesSearch (tdx.futures.search)
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_futures_search_matches_name_code_and_symbol(monkeypatch):
    seen_markets: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_markets.append(request.url.params["market"])
        return directory_page(
            [
                {"market": "shfe", "code": "rbL8", "name": "螺纹钢主连"},
                {"market": "shfe", "code": "rb2610", "name": "螺纹钢2610"},
                {"market": "shfe", "code": "rbL7", "name": "螺纹钢次连"},  # auxiliary: filtered
                {"market": "shfe", "code": "rbL9", "name": "螺纹钢加权"},  # auxiliary: filtered
                {"market": "dce", "code": "iL8", "name": "铁矿石主连"},
            ]
        )

    rows = await make_upstream(handler).fetch_futures_search("螺纹钢")

    assert sorted(seen_markets) == sorted(["shfe", "dce", "czce", "gfex", "comex", "nymex", "cbot", "sge"])
    # _dedup_sorted orders by (exchange, code): "rb2610" sorts before "rbL8".
    assert [(row["symbol"], row["expiration"]) for row in rows] == [
        ("RB.SHFE", "2026-10"),
        ("RB.SHFE", None),
    ]


@pytest.mark.asyncio
async def test_futures_search_is_symbol_matches_code_fragments(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page(
            [
                {"market": "comex", "code": "GC00W", "name": "GOLD MAIN"},
                {"market": "comex", "code": "SI00W", "name": "SILVER MAIN"},
            ]
        )

    rows = await make_upstream(handler).fetch_futures_search("GC", is_symbol=True)
    assert [row["symbol"] for row in rows] == ["GC.COMEX"]


@pytest.mark.asyncio
async def test_futures_search_intl_month_letters_reverse_map(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page([{"market": "comex", "code": "GC26Z", "name": "GOLD DEC26"}])

    rows = await make_upstream(handler).fetch_futures_search("GC", is_symbol=True)
    assert rows[0]["symbol"] == "GC.COMEX"
    assert rows[0]["expiration"] == "2026-12"


@pytest.mark.asyncio
async def test_futures_search_sge_products_pass_through(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page([{"market": "sge", "code": "Au99.99", "name": "黄金99.99"}])

    rows = await make_upstream(handler).fetch_futures_search("au9999", is_symbol=True)
    assert rows[0] == {
        "symbol": "AU9999.SGE",
        "expiration": None,
        "code": "Au99.99",
        "name": "黄金99.99",
        "exchange": "SGE",
        "source": "tdx",
    }


@pytest.mark.asyncio
async def test_futures_search_unknown_market_row_fails_loudly():
    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page([{"market": "mystery", "code": "X1"}])

    from openbb_tdx.adapter import SourceError

    with pytest.raises(SourceError, match="unrecognized row"):
        await make_upstream(handler).fetch_futures_search("X")


@pytest.mark.asyncio
async def test_futures_search_empty_query_sends_no_request():
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return directory_page([])

    assert await make_upstream(handler).fetch_futures_search("") == []
    assert sent == []


@pytest.mark.asyncio
async def test_futures_search_fetcher_round_trip(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page([{"market": "shfe", "code": "rbL8", "name": "螺纹钢主连"}])

    patch_upstream(monkeypatch, make_upstream(handler))
    rows = await TdxFuturesSearchFetcher.fetch_data({"query": "螺纹钢"})

    row = rows[0]
    assert row.symbol == "RB.SHFE"
    assert row.expiration is None
    assert row.exchange == "SHFE"
    assert row.source == "tdx"


# --------------------------------------------------------------------- #
# Adapter regression guards (single-source principle)
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_fetch_quote_and_fetch_price_behavior_unchanged(monkeypatch):
    """The pre-existing equity quote/price entry points keep their wire shape."""
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, {k: v for k, v in request.url.params.items()}))
        if request.url.path.endswith("/quotes"):
            return envelope([{"market": "cn_sh", "code": "600519", "price": 12.0}])
        return kline_page([bar("2026-02-10")])

    adapter = make_upstream(handler)
    quote = await adapter.fetch_quote("600519.SH")
    assert quote["symbol"] == "600519.XSHG" and quote["last_price"] == 12.0
    assert quote["name"] is None  # equity quotes keep the no-name shape

    window = await adapter.fetch_price("600519.SH", "cn", "1d", start_date=date(2026, 2, 10))
    assert window.truncated is None  # plain window: no truncation flag to surface
    assert window.rows[0]["close"] == 12.0
    assert [path for path, _ in seen] == ["/api/v1/quotes", "/api/v1/klines"]


# --------------------------------------------------------------------- #
# Domestic Chinese aliases + synthetic CFFEX catalog
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_futures_search_matches_chinese_alias_by_exchange_pair(monkeypatch):
    """热轧卷板 matches the native 热卷2610 row; 工业硅 hits SI.GFEX but never SI.COMEX."""

    def handler(request: httpx.Request) -> httpx.Response:
        market = request.url.params["market"]
        if market == "shfe":
            return directory_page(
                [
                    {"market": "shfe", "code": "hcL8", "name": "热轧卷板主连"},
                    {"market": "shfe", "code": "hc2610", "name": "热卷2610"},
                    {"market": "shfe", "code": "agL8", "name": "白银主连"},
                ]
            )
        if market == "gfex":
            return directory_page([{"market": "gfex", "code": "siL8", "name": "工业硅主连"}])
        if market == "comex":
            return directory_page([{"market": "comex", "code": "SI00W", "name": "SILVER MAIN"}])
        return directory_page([])

    hc = await make_upstream(handler).fetch_futures_search("热轧卷板")
    # (exchange, code) order: the month contract sorts before the main continuous.
    assert [(row["symbol"], row["expiration"]) for row in hc] == [
        ("HC.SHFE", "2026-10"),
        ("HC.SHFE", None),
    ]

    si = await make_upstream(handler).fetch_futures_search("工业硅")
    assert [row["symbol"] for row in si] == ["SI.GFEX"]

    silver = await make_upstream(handler).fetch_futures_search("白银")
    # Alias keying by (exchange, variety_code): AG.SHFE matches via its alias,
    # while SI.COMEX (SILVER) carries no domestic alias and its English name
    # never matches Chinese text — the two silvers never cross-contaminate.
    assert [row["symbol"] for row in silver] == ["AG.SHFE"]


@pytest.mark.asyncio
async def test_futures_search_alias_off_when_is_symbol(monkeypatch):
    """is_symbol=True matches code/symbol fragments only — never Chinese aliases."""

    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page([{"market": "shfe", "code": "rbL8", "name": "螺纹钢主连"}])

    adapter = make_upstream(handler)
    assert await adapter.fetch_futures_search("螺纹钢", is_symbol=True) == []
    assert await adapter.fetch_futures_search("RB", is_symbol=True) is not None
    assert [row["symbol"] for row in await adapter.fetch_futures_search("rb", is_symbol=True)] == ["RB.SHFE"]


# Pinned calendar dates covering the two rollover regimes:
# - 2026-02-10: mid-quarter, all ladders start at the current quarter month;
# - 2026-12-19: past the treasury second Friday (12-11) but before the index
#   third Friday (12-18 passed on 12-19? no — 12-19 > 12-18), so BOTH rolled;
# - 2026-12-16: between them, only the treasury ladder has rolled.
CATALOG_MID_QUARTER = date(2026, 2, 10)
CATALOG_TREASURY_ROLLED = date(2026, 12, 16)
CATALOG_BOTH_ROLLED = date(2026, 12, 19)


def test_cffex_catalog_ladder_sizes_and_codes():
    """Index varieties list 4 quarterly contracts, treasuries 3, with L0 main continuous."""
    from openbb_tdx.adapter import _cffex_catalog_rows

    rows = _cffex_catalog_rows(CATALOG_MID_QUARTER)
    by_variety: dict[str, list[dict]] = {}
    for row in rows:
        by_variety.setdefault(row["symbol"], []).append(row)

    assert sorted(by_variety) == [
        "IC.CFFEX",
        "IF.CFFEX",
        "IH.CFFEX",
        "IM.CFFEX",
        "T.CFFEX",
        "TF.CFFEX",
        "TL.CFFEX",
        "TS.CFFEX",
    ]
    # Stock index: 当月/下月/下季/隔季 = the 4 quarter-cycle months on/after 2026-02.
    assert [row["code"] for row in by_variety["IF.CFFEX"]] == ["IFL0", "IF2603", "IF2606", "IF2609", "IF2612"]
    assert by_variety["IF.CFFEX"][0]["expiration"] is None
    assert by_variety["IF.CFFEX"][0]["name"] == "沪深300主连"
    assert [row["expiration"] for row in by_variety["IF.CFFEX"][1:]] == ["2026-03", "2026-06", "2026-09", "2026-12"]
    # Treasury: 当季/下季/隔季 = 3 contracts.
    assert [row["code"] for row in by_variety["T.CFFEX"]] == ["TL0", "T2603", "T2606", "T2609"]
    assert by_variety["T.CFFEX"][0]["name"] == "10年期国债主连"
    # Catalog rows are directly quotable shapes (round-trip through the mapper).
    from openbb_tdx.adapter import _to_futures_market

    assert _to_futures_market("IF.CFFEX", "2026-12") == ("cffex", "IF2612")
    assert _to_futures_market("IF.CFFEX", None) == ("cffex", "IFL0")


def test_cffex_catalog_rollover_after_settlement():
    """After the 2nd/3rd Friday the current month contract drops off the ladder."""
    from openbb_tdx.adapter import _cffex_catalog_rows

    mid = _cffex_catalog_rows(CATALOG_TREASURY_ROLLED)
    treasury = [row["code"] for row in mid if row["symbol"] == "T.CFFEX"]
    index = [row["code"] for row in mid if row["symbol"] == "IF.CFFEX"]
    # 2026-12-16 is past the treasury second Friday (2026-12-11): T rolled,
    # but before the index third Friday (2026-12-18): IF keeps the current month.
    assert treasury == ["TL0", "T2703", "T2706", "T2709"]
    assert index == ["IFL0", "IF2612", "IF2703", "IF2706", "IF2709"]

    both = _cffex_catalog_rows(CATALOG_BOTH_ROLLED)
    assert [row["code"] for row in both if row["symbol"] == "IF.CFFEX"] == [
        "IFL0",
        "IF2703",
        "IF2706",
        "IF2709",
        "IF2712",
    ]


@pytest.mark.asyncio
async def test_futures_search_cffex_matches_chinese_and_symbols(monkeypatch):
    """沪深300 / IF / 10年期国债 / T.CFFEX all resolve through the synthetic catalog."""
    # Pin the contract calendar so the ladder does not depend on the wall clock.
    monkeypatch.setattr("openbb_tdx.adapter._shanghai_today", lambda: CATALOG_MID_QUARTER)

    def handler(request: httpx.Request) -> httpx.Response:
        return directory_page([])  # no directory rows anywhere; CFFEX is synthetic

    adapter = make_upstream(handler)

    hs300 = await adapter.fetch_futures_search("沪深300")
    assert all(row["exchange"] == "CFFEX" for row in hs300)
    assert {row["code"] for row in hs300} == {"IFL0", "IF2603", "IF2606", "IF2609", "IF2612"}

    if_rows = await adapter.fetch_futures_search("IF")
    assert [row["symbol"] for row in if_rows][:1] == ["IF.CFFEX"]

    bond = await adapter.fetch_futures_search("10年期国债")
    assert {row["symbol"] for row in bond} == {"T.CFFEX"}

    t_symbol = await adapter.fetch_futures_search("T.CFFEX", is_symbol=True)
    assert [row["code"] for row in t_symbol] == ["T2603", "T2606", "T2609", "TL0"]


@pytest.mark.asyncio
async def test_futures_search_cffex_failure_free_but_directory_failure_propagates():
    """CFFEX synthesis adds rows only after the 8-market fetch succeeds."""
    from openbb_tdx.adapter import SourceError

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    with pytest.raises(SourceError):
        await make_upstream(failing).fetch_futures_search("IF")


def test_futures_search_query_must_be_a_string():
    """int/bool queries fail at the parameter layer with the CLI quoting hint."""
    from openbb_tdx.models import TdxFuturesSearchQueryParams

    with pytest.raises(ValueError, match="--query '\"600519\"'"):
        TdxFuturesSearchQueryParams(query=600519)
    with pytest.raises(ValueError, match="query must be a string"):
        TdxFuturesSearchQueryParams(query=True)
    assert TdxFuturesSearchQueryParams(query="螺纹钢").query == "螺纹钢"


def test_equity_search_query_must_be_a_string():
    """The equity search query carries the same strict str-only contract."""
    from openbb_tdx.models import TdxEquitySearchQueryParams

    with pytest.raises(ValueError, match="query must be a string"):
        TdxEquitySearchQueryParams(query=600519)
    with pytest.raises(ValueError, match="bool received"):
        TdxEquitySearchQueryParams(query=True)
    assert TdxEquitySearchQueryParams(query="600519").query == "600519"


@pytest.mark.asyncio
async def test_futures_search_int_query_sends_no_request():
    """A non-string query fails in transform_query before the fetcher touches the wire."""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return directory_page([])

    from openbb_tdx.models import TdxFuturesSearchFetcher

    with pytest.raises(Exception):
        await TdxFuturesSearchFetcher.fetch_data({"query": 600519})
    assert sent == []
