"""Behavioral tests for HiThink-exclusive ``obb.hithink.*`` routes and edge cases."""

from __future__ import annotations

import httpx
import pytest
from openbb import obb
from openbb_core.app.model.abstract.error import OpenBBError
from openbb_hithink import command_scope


def _ok(data: object, request_id: str = "req-ex") -> httpx.Response:
    return httpx.Response(200, json={"code": 0, "message": "success", "request_id": request_id, "data": data})


def test_dragon_tiger_list_switches_between_stock_and_hot_money_items():
    def handler(request: httpx.Request) -> httpx.Response:
        board = request.url.params.get("board_type", "all")
        if board == "hot_money":
            return _ok(
                {
                    "timestamp": 1735574400000,
                    "board_type": "hot_money",
                    "trade_date": "2024-12-31",
                    "count": 1,
                    "stock_count": 1,
                    "stock_items": [],
                    "hot_money_items": [{"hot_money_name": "章盟主", "net_value": 50000000}],
                }
            )
        return _ok(
            {
                "timestamp": 1735574400000,
                "board_type": board,
                "trade_date": "2024-12-31",
                "count": 1,
                "stock_count": 1,
                "stock_items": [{"thscode": "002407.SZ", "name": "多氟多", "net_value": 12000000}],
                "hot_money_items": [],
            }
        )

    with command_scope({"hithink_api_key": "test-key"}, transport=httpx.MockTransport(handler)):
        res_all = obb.hithink.a_share.dragon_tiger_list(board_type="all")
        assert len(res_all.results) == 1
        assert res_all.results[0].model_dump()["thscode"] == "002407.SZ"
        assert res_all.extra["results_metadata"]["board_type"] == "all"
        assert res_all.extra["results_metadata"]["stock_count"] == 1

        res_hm = obb.hithink.a_share.dragon_tiger_list(board_type="hot_money")
        assert len(res_hm.results) == 1
        assert res_hm.results[0].model_dump()["hot_money_name"] == "章盟主"
        assert res_hm.extra["results_metadata"]["board_type"] == "hot_money"


def test_auction_dates_limit_up_pool_trading_days_and_dumps():
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, dict(request.url.params)))
        path = request.url.path
        if path == "/api/a-share/special-data/auction-opportunity-dates":
            return _ok({"dates": ["2026-01-05", "2026-01-06"]})
        if path == "/api/a-share/special-data/limit-up-pool":
            return _ok(
                {"pagination": {"page": 1, "total": 1}, "item": [{"thscode": "603986.SH", "continue_day_cnt": 2}]}
            )
        if path == "/api/a-share/calendar/trading-days":
            return _ok({"item": [{"date_ms": 1735747200000, "date": "20250102"}]})
        if path == "/api/dump/market-dumps/daily-k/download-url":
            return _ok(
                {
                    "presigned_url": "https://s3.example.invalid/daily.parquet?sig=abc",
                    "presigned_url_expires_at": "2026-12-11T04:00:00Z",
                }
            )
        if path == "/api/news/notice/detail":
            return _ok({"seq": "seq-1", "title": "年度报告", "summary": {"notice_type": "annual", "items": []}})
        return httpx.Response(404)

    with command_scope({"hithink_api_key": "test-key"}, transport=httpx.MockTransport(handler)):
        dates = obb.hithink.a_share.auction_opportunity_dates()
        assert [r.model_dump()["date"] for r in dates.results] == ["2026-01-05", "2026-01-06"]

        pool = obb.hithink.a_share.limit_up_pool(date="2025-01-02")
        assert pool.results[0].model_dump()["thscode"] == "603986.SH"
        assert seen[1][1]["date_ms"] == "1735747200000"

        days = obb.hithink.meta.trading_days(start_date="2025-01-01", end_date="2025-01-10")
        assert days.results[0].model_dump()["date"] == "20250102"
        assert seen[2][1] == {"start_date": "20250101", "end_date": "20250110"}

        dump = obb.hithink.dumps.daily_k()
        assert dump.results[0].model_dump()["presigned_url"].startswith("https://s3.example.invalid/")
        assert dump.results[0].source == "hithink"

        notice = obb.hithink.news.notice_detail(seq="seq-1")
        assert notice.results[0].model_dump()["seq"] == "seq-1"


def test_futures_positions_contract_daily_and_parameter_guards():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/futures/positions/contract-daily":
            return _ok(
                {
                    "timestamp": 1789036800000,
                    "date": "2026-09-10",
                    "position_item": [{"thscode": "CU2601.SHF", "company_name": "中信期货", "net_position": 1200}],
                    "average_item": [{"date": "2026-09-10", "company_long_avg": 78100.0}],
                }
            )
        if path == "/api/fund/performance/returns":
            return _ok({"item": [{"thscode": "510300.SH", "year": 12.34}]})
        if path == "/api/options/prices/daily":
            return _ok({"item": [{"timestamp": 1735574400000, "close_price": 0.15}]})
        return httpx.Response(404)

    with command_scope({"hithink_api_key": "test-key"}, transport=httpx.MockTransport(handler)):
        pos = obb.hithink.futures.positions_contract_daily(thscode="CU2601.SHF", variety="CU", date="2026-09-10")
        assert len(pos.results) == 1
        assert pos.results[0].model_dump()["company_name"] == "中信期货"
        assert pos.extra["results_metadata"]["average_item"] == [{"date": "2026-09-10", "company_long_avg": 78100.0}]

        ret = obb.hithink.fund.returns(thscodes="510300.SH,159915.SZ")
        assert len(ret.results) == 1
        with pytest.raises(OpenBBError, match="thscode"):
            obb.hithink.fund.returns(thscode="510300.SH", thscodes="510300.SH")

        opt = obb.hithink.options.daily(thscode="10008001.SH", start_date="2025-01-01", end_date="2025-01-10")
        assert len(opt.results) == 1
        with pytest.raises(OpenBBError, match="together"):
            obb.hithink.options.daily(thscode="10008001.SH", start_date="2025-01-01")
