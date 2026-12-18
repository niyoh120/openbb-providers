"""Behavioral tests for all 26 official OpenBB V5 shared fetchers backed by HiThink."""

from __future__ import annotations

from datetime import date

import httpx
import pytest
from openbb import obb
from openbb_core.app.model.abstract.error import OpenBBError
from openbb_hithink import command_scope


def _ok(data: object, request_id: str = "req-test") -> httpx.Response:
    return httpx.Response(200, json={"code": 0, "message": "success", "request_id": request_id, "data": data})


def test_equity_quote_historical_and_search():
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, dict(request.url.params)))
        path = request.url.path
        if path == "/api/a-share/prices/snapshot":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "total": 2,
                    "item": [
                        {
                            "thscode": "600519.SH",
                            "ticker": "600519",
                            "last_price": 1500.5,
                            "open_price": 1490.0,
                            "high_price": 1510.0,
                            "low_price": 1488.0,
                            "prev_price": 1495.0,
                            "volume": 2000000,
                            "turnover": 3001000000.0,
                            "price_change": 5.5,
                            "price_change_ratio_pct": 0.3679,
                        }
                    ],
                }
            )
        if path == "/api/a-share/prices/historical":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "item": [
                        {
                            "date_ms": 1735574400000,
                            "open_price": 1500.0,
                            "high_price": 1520.0,
                            "low_price": 1495.0,
                            "close_price": 1515.0,
                            "volume": 123456,
                            "turnover": 186000000.0,
                        }
                    ],
                }
            )
        if path == "/api/a-share/prices/historical-batch":
            return _ok(
                {
                    "interval": "1w",
                    "adjust": "backward",
                    "item": [
                        {
                            "thscode": "600519.SH",
                            "timestamp": 1735574400000,
                            "item": [
                                {
                                    "date_ms": 1735574400000,
                                    "open_price": 1480.0,
                                    "high_price": 1525.0,
                                    "low_price": 1470.0,
                                    "close_price": 1515.0,
                                    "volume": 500000,
                                    "turnover": 750000000.0,
                                }
                            ],
                        }
                    ],
                }
            )
        if path == "/api/meta/tickers/search":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "item": [{"thscode": "600519.SH", "ticker": "600519", "name": "贵州茅台", "asset_type": "a-share"}],
                }
            )
        return httpx.Response(404)

    with command_scope({"hithink_api_key": "test-key"}, transport=httpx.MockTransport(handler)):
        q = obb.equity.price.quote(symbol="600519.SS,000001.XSHE", provider="hithink")
        assert len(q.results) == 1
        row = q.results[0].model_dump()
        assert row["symbol"] == "600519.SH"
        assert row["last_price"] == 1500.5
        assert row["change_percent"] == pytest.approx(0.003679)
        assert row["amount"] == 3001000000.0
        assert row["source"] == "hithink"
        assert seen[0] == ("/api/a-share/prices/snapshot", {"thscodes": "600519.SH,000001.SZ"})

        h1 = obb.equity.price.historical(
            symbol="600519.SH",
            start_date="2024-12-01",
            end_date="2024-12-31",
            interval="1d",
            adjustment="unadjusted",
            provider="hithink",
        )
        assert len(h1.results) == 1
        assert h1.results[0].close == 1515.0
        assert seen[1][0] == "/api/a-share/prices/historical"
        assert seen[1][1]["adjust"] == "none"

        hw = obb.equity.price.historical(
            symbol="600519.SH",
            start_date="2024-01-01",
            end_date="2024-12-31",
            interval="1w",
            adjustment="backward",
            provider="hithink",
        )
        assert len(hw.results) == 1
        assert seen[2][0] == "/api/a-share/prices/historical-batch"
        assert seen[2][1]["interval"] == "1w"
        assert seen[2][1]["adjust"] == "backward"

        s = obb.equity.search(query="茅台", provider="hithink")
        assert len(s.results) == 1
        assert s.results[0].symbol == "600519.SH"


def test_equity_fundamentals_corporate_actions_filings_and_ipo():
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, dict(request.url.params)))
        path = request.url.path
        if path == "/api/a-share/financials/income-statements":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "item": [
                        {
                            "thscode": "600519.SH",
                            "fiscal_year": 2024,
                            "fiscal_period": "FY",
                            "period_end_ms": 1735574400000,
                            "operating_income": 174144000000.0,
                            "operating_costs": 13000000000.0,
                            "net_profit": 93000000000.0,
                            "parent_holder_net_profit": 86000000000.0,
                        }
                    ],
                }
            )
        if path == "/api/a-share/financials/balance-sheets":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "item": [
                        {
                            "thscode": "600519.SH",
                            "fiscal_year": 2024,
                            "fiscal_period": "FY",
                            "period_end_ms": 1735574400000,
                            "assets_total": 250000000000.0,
                            "cash": 130000000000.0,
                        }
                    ],
                }
            )
        if path == "/api/a-share/financials/cash-flow-statements":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "item": [
                        {
                            "thscode": "600519.SH",
                            "fiscal_year": 2024,
                            "fiscal_period": "FY",
                            "period_end_ms": 1735574400000,
                            "act_cash_flow_net": 92000000000.0,
                        }
                    ],
                }
            )
        if path == "/api/a-share/financials/indicators":
            return _ok(
                {
                    "thscode": "300033.SZ",
                    "report": "2025-1",
                    "abilities": [
                        {
                            "ability": "profitability",
                            "indicators": [
                                {"index_id": "sale_gross_margin", "value": "89.12000000"},
                                {"index_id": "index_weighted_avg_roe", "value": None},
                            ],
                        }
                    ],
                }
            )
        if path == "/api/a-share/valuations/snapshot":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "total": 1,
                    "item": [
                        {
                            "thscode": "600519.SH",
                            "pe_ttm": 21.35,
                            "pe_mrq": 20.88,
                            "pb_mrq": 7.15,
                            "ps_ttm": 10.32,
                            "pcf_ttm": 19.77,
                        }
                    ],
                }
            )
        if path == "/api/a-share/corporate-actions/adjustment-factors":
            return _ok(
                {
                    "thscode": "600519.SH",
                    "item": [
                        {"ex_date_ms": 1766073600000, "dividend_per_share": 23.957, "per_share_bonus": 0},
                        {"ex_date_ms": 1437062400000, "dividend_per_share": 0, "per_share_bonus": 0.1},
                    ],
                }
            )
        if path == "/api/news/notice/list":
            return _ok(
                {
                    "next_ctime": "1735574400",
                    "items": [
                        {
                            "seq": "seq-1",
                            "title": "年度报告",
                            "date": "2025-04-01",
                            "pc_url": "https://notice.example/1",
                            "type": "定期报告",
                        }
                    ],
                }
            )
        if path == "/api/a-share/ipo/calendar-list":
            return _ok(
                {
                    "market": "sh_sz",
                    "status": "upcoming",
                    "item": [
                        {
                            "thscode": "688999.SH",
                            "name": "示例新股",
                            "subscription_date": "2026-05-01",
                            "listing_date": None,
                        }
                    ],
                }
            )
        if path == "/api/hk-share/ipo/calendar-list":
            return _ok(
                {
                    "status": "subscribable",
                    "item": [{"issue_code": "HK0001", "subscription_date": "2026-05-02"}],
                }
            )
        return httpx.Response(404)

    with command_scope({"hithink_api_key": "test-key"}, transport=httpx.MockTransport(handler)):
        inc = obb.equity.fundamental.income(symbol="600519.SH", limit=3, provider="hithink")
        assert inc.results[0].model_dump()["revenue"] == 174144000000.0
        assert seen[-1][1] == {"thscode": "600519.SH", "period": "annual", "limit": "3"}

        # Date-range mode omits limit even if caller only supplies start_date/end_date
        bal = obb.equity.fundamental.balance(
            symbol="600519.SH",
            period="quarterly",
            start_date="2024-01-01",
            end_date="2024-12-31",
            provider="hithink",
        )
        assert bal.results[0].model_dump()["total_assets"] == 250000000000.0
        assert "limit" not in seen[-1][1] and "start" in seen[-1][1]

        cf = obb.equity.fundamental.cash(symbol="600519.SH", provider="hithink")
        assert cf.results[0].model_dump()["act_cash_flow_net"] == 92000000000.0

        # Half-open range is rejected before HTTP
        with pytest.raises(OpenBBError, match="together"):
            obb.equity.fundamental.income(symbol="600519.SH", start_date="2024-01-01", provider="hithink")

        ratios = obb.equity.fundamental.ratios(symbol="300033.SZ", report="2025-1", provider="hithink")
        rdict = ratios.results[0].model_dump()
        assert rdict["sale_gross_margin"] == 89.12
        assert rdict["index_weighted_avg_roe"] is None
        assert rdict["fiscal_period"] == "Q1"

        metrics = obb.equity.fundamental.metrics(symbol="600519.SH", provider="hithink")
        assert metrics.results[0].model_dump()["pe_ratio"] == 21.35

        divs = obb.equity.fundamental.dividends(symbol="600519.SH", provider="hithink")
        assert len(divs.results) == 1
        assert divs.results[0].amount == 23.957

        splits = obb.equity.fundamental.historical_splits(symbol="600519.SH", provider="hithink")
        assert len(splits.results) == 1
        assert splits.results[0].split_ratio == "1.1:1"

        filings = obb.equity.fundamental.filings(symbol="600519.SH", provider="hithink")
        assert filings.results[0].report_url == "https://notice.example/1"
        assert filings.extra["results_metadata"]["next_ctime"] == "1735574400"

        ipo_a = obb.equity.calendar.ipo(market="sh_sz", status="upcoming", provider="hithink")
        assert ipo_a.results[0].symbol == "688999.SH"
        assert ipo_a.results[0].ipo_date == date(2026, 5, 1)

        ipo_hk = obb.equity.calendar.ipo(market="hk", status="subscribable", provider="hithink")
        assert ipo_hk.results[0].symbol == "HK0001"

        with pytest.raises(OpenBBError, match="HK IPO"):
            obb.equity.calendar.ipo(market="hk", status="upcoming", provider="hithink")


def test_index_etf_futures_and_news_shared_routes():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/a-share-index/catalog/ths-index-list":
            return _ok({"timestamp": 1735574400000, "item": [{"thscode": "886042.TI", "name": "白酒概念"}]})
        if path == "/api/a-share-index/constituents/ths-stock-list":
            return _ok({"timestamp": 1735574400000, "item": [{"thscode": "600519.SH", "name": "贵州茅台"}]})
        if path == "/api/a-share-index/prices/snapshot":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "item": [{"thscode": "000300.SH", "last_price": 3900.0, "price_change_ratio_pct": 1.25}],
                }
            )
        if path == "/api/a-share-index/prices/historical":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "item": [{"date_ms": 1735574400000, "open_price": 3880.0, "close_price": 3900.0, "volume": 1000}],
                }
            )
        if path == "/api/meta/tickers/search":
            return _ok({"item": [{"thscode": "510300.SH", "name": "沪深300ETF"}]})
        if path == "/api/fund/profile/detail":
            return _ok(
                {
                    "item": [
                        {
                            "thscode": "510300.SH",
                            "fund_name": "华泰柏瑞沪深300ETF",
                            "mgmt_name": "华泰柏瑞",
                            "estab_date": 1336060800000,
                        }
                    ]
                }
            )
        if path == "/api/fund/market/historical":
            return _ok(
                {
                    "item": [
                        {
                            "date_ms": 1735574400000,
                            "open_price": 3.9,
                            "high_price": 4.0,
                            "low_price": 3.88,
                            "close_price": 3.95,
                            "volume": 9999,
                        }
                    ]
                }
            )
        if path == "/api/fund/portfolio/holdings":
            return _ok({"item": [{"thscode": "600519.SH", "stock_name": "贵州茅台", "hold_ratio": 5.2}]})
        if path == "/api/fund/portfolio/industry-allocation":
            return _ok({"item": [{"report_period": "2026Q2", "industry_name": "金融", "ratio_pct": 18.6}]})
        if path == "/api/futures/varieties/list":
            return _ok({"item": [{"variety_code": "CU", "main_contract_thscode": "CU2601.SHF", "name": "沪铜"}]})
        if path == "/api/futures/contracts/detail":
            return _ok({"thscode": "CU2601.SHF", "name": "沪铜2601", "variety_code": "CU"})
        if path == "/api/futures/prices/daily":
            return _ok(
                {
                    "item": [
                        {
                            "timestamp": 1735574400000,
                            "open_price": 78000.0,
                            "high_price": 78400.0,
                            "low_price": 77800.0,
                            "close_price": 78200.0,
                            "volume": 120000,
                            "open_interest": 150000,
                        }
                    ]
                }
            )
        if path == "/api/news/stock/timeline-list":
            return _ok(
                {
                    "has_more": True,
                    "offset": "cursor-2",
                    "items": [
                        {
                            "id": "n1",
                            "title": "公司动态",
                            "jump_url": "https://news.example/n1",
                            "publish_time_ms": 1735603200000,
                            "summary": "摘要",
                        }
                    ],
                }
            )
        if path == "/api/news/flash/list":
            return _ok(
                {
                    "items": [
                        {
                            "id": "f1",
                            "seq": "9001",
                            "title": "快讯标题",
                            "encoded_url": "https://news.example/f1.shtml",
                            "create_time_ms": 1735603200000,
                        }
                    ]
                }
            )
        return httpx.Response(404)

    with command_scope({"hithink_api_key": "test-key"}, transport=httpx.MockTransport(handler)):
        assert obb.index.available(tag="cn_concept", provider="hithink").results[0].symbol == "886042.TI"
        assert obb.index.constituents(symbol="886042.TI", provider="hithink").results[0].symbol == "600519.SH"
        snap = obb.index.snapshots(symbol="000300.SH", provider="hithink").results[0]
        assert snap.price == 3900.0
        assert snap.change_percent == pytest.approx(0.0125)
        assert obb.index.price.historical(symbol="000300.SH", provider="hithink").results[0].close == 3900.0

        assert obb.etf.search(query="300", provider="hithink").results[0].symbol == "510300.SH"
        assert obb.etf.info(symbol="510300.SH", provider="hithink").results[0].issuer == "华泰柏瑞"
        assert obb.etf.historical(symbol="510300.SH", provider="hithink").results[0].close == 3.95
        assert obb.etf.holdings(symbol="510300.SH", provider="hithink").results[0].model_dump()["weight"] == 5.2
        assert obb.etf.sectors(symbol="510300.SH", provider="hithink").results[0].sector == "金融"

        assert obb.derivatives.futures.instruments(provider="hithink").results[0].symbol == "CU2601.SHF"
        assert obb.derivatives.futures.info(symbol="CU2601.SHF", provider="hithink").results[0].symbol == "CU2601.SHF"
        fut_hist = obb.derivatives.futures.historical(symbol="CU2601.SHF", provider="hithink")
        assert fut_hist.results[0].close == 78200.0
        with pytest.raises(OpenBBError, match="together"):
            obb.derivatives.futures.historical(symbol="CU2601.SHF", start_date="2025-01-01", provider="hithink")

        cn = obb.news.company(symbol="300033.SZ", provider="hithink")
        assert cn.results[0].title == "公司动态"
        assert cn.extra["results_metadata"]["offset"] == "cursor-2"

        # Non-string offset is rejected cleanly for hithink
        with pytest.raises(OpenBBError, match="cursor string"):
            obb.news.company(symbol="300033.SZ", offset=0, provider="hithink")

        wn = obb.news.world(tag_id=21103, provider="hithink")
        assert wn.results[0].title == "快讯标题"
        assert wn.extra["results_metadata"]["next_seq"] == "9001"
        with pytest.raises(OpenBBError, match="decimal"):
            obb.news.world(seq="abc", provider="hithink")


def test_search_queries_must_be_strings():
    """int/bool search queries fail at the parameter layer with the CLI quoting hint."""
    from openbb_hithink.models.equity import HithinkEquitySearchQueryParams
    from openbb_hithink.models.etf import HithinkEtfSearchQueryParams
    from openbb_hithink.models.hithink_meta import HithinkTickersSearchQueryParams
    from openbb_hithink.symbols import QUERY_HINT

    for params, field in ((HithinkEquitySearchQueryParams, "query"), (HithinkEtfSearchQueryParams, "query")):
        with pytest.raises(ValueError, match=f"{field} must be a string"):
            params(**{field: 600519})
        with pytest.raises(ValueError, match=QUERY_HINT):
            params(**{field: True})
        assert params(**{field: "600519"}).query == "600519"

    with pytest.raises(ValueError, match="q must be a string"):
        HithinkTickersSearchQueryParams(q=600519)
    with pytest.raises(ValueError, match="bool received"):
        HithinkTickersSearchQueryParams(q=True)
    assert HithinkTickersSearchQueryParams(q="600519").q == "600519"
