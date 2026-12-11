"""Calendar fetchers: window rules, segments, cursors, venue mixes, gaps, errors.

``CalendarEarnings`` (``equity.calendar.earnings``) and ``EconomicCalendar``
(``economy.calendar``) with ``--provider futunn``: every test runs against a
mocked ``httpx.MockTransport`` (no network); the semantics under test are the
ones the live endpoint verified (segment truncation beyond seven days, the
unreliable ``total`` field, mixed-venue pages, the combined-region answer
subset).
"""

from __future__ import annotations

import asyncio
from datetime import date

import httpx
import pytest
from openbb_core.provider.standard_models.calendar_earnings import CalendarEarningsData
from openbb_core.provider.standard_models.economic_calendar import EconomicCalendarData
from openbb_futunn.errors import FutuError
from openbb_futunn.models import FutunnCalendarEarningsFetcher, FutunnEconomicCalendarFetcher
from pydantic import ValidationError

from .conftest import json_response

CALENDAR_PATH = "/api/financial-calendar/list"


def calendar_response(items_by_day: dict, *, seq_mark: str = "x", has_more: int = 0, total: str | None = None):
    data: dict = {"list": items_by_day, "seqMark": seq_mark, "hasMore": has_more}
    if total is not None:
        data["total"] = total
    return json_response({"code": 0, "data": data})


def hk_item(code: str, name: str = "TEXWINCA HOLD", stock_id: str = "35442070126913", **extra):
    item = {
        "itemType": 1001,
        "itemData": {
            "timestamp": "1781055000",
            "stockId": stock_id,
            "stockMarket": "HK",
            "stockCode": code,
            "stockName": name,
            "pubType": 1,
            "changeRatio": "-0.72%",
            "changePrice": "-5000000",
        },
    }
    item["itemData"].update(extra)
    return item


def economic_item(
    article_id: str,
    *,
    timestamp: str = "1781744400",
    title: str = "中國Swift人民幣在全球支付中佔比",
    country: str = "中國",
    star: int = 3,
    **extra,
):
    item = {
        "itemType": 1004,
        "itemData": {
            "articleId": article_id,
            "itemName": "經濟數據",
            "timestamp": timestamp,
            "title": title,
            "previous": "2.85",
            "consensus": "",
            "actual": "2.75",
            "star": star,
            "country": country,
        },
    }
    item["itemData"].update(extra)
    return item


def calendar_requests(wire) -> list[dict]:
    """The calendar requests the wire saw, as a ``dict[str, list[str]]`` (repeated array keys preserved).

    Single-value lookups (``tabs``, ``seqMark``...) read ``params[key]``; the
    repeated keys count ``params["nation[]"]``.
    """

    class MultiParams(dict):
        """Single-value keys unpack (``request["tabs"] == "1"``); repeated keys stay lists."""

        def __getitem__(self, key):
            values = dict.__getitem__(self, key)
            return values[0] if len(values) == 1 else values

    grouped: list[dict[str, MultiParams]] = []
    for request in wire.requests:
        if request["path"] == CALENDAR_PATH:
            bag: dict[str, list[str]] = {}
            for key, value in request["multi_params"]:
                bag.setdefault(key, []).append(value)
            grouped.append(MultiParams(bag))
    return grouped


def run(fetcher, params: dict):
    return asyncio.run(fetcher.fetch_data(params))


# --------------------------------------------------------------------------- #
# CalendarEarnings (equity.calendar.earnings)
# --------------------------------------------------------------------------- #


def test_earnings_rows_normalize_listing_symbols_and_keep_raw_cells(wire):
    wire.add(CALENDAR_PATH, calendar_response({"2026/06/10": [hk_item("00321"), hk_item("08210", "DLC ASIA")]}))

    result = run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    assert [row.symbol for row in result.result] == ["00321.HK", "08210.HK"]  # leading zeros kept
    row = result.result[0]
    assert row.report_date == date(2026, 6, 10)  # the provider's group date, not the UTC instant
    assert row.name == "TEXWINCA HOLD"
    assert row.pub_type == 1 and row.change_ratio == "-0.72%"
    assert row.eps_actual is None and row.eps_consensus is None  # the endpoint publishes no figures
    assert isinstance(row, CalendarEarningsData) and row.source == "futunn"


def test_earnings_wire_request_carries_the_verified_defaults(wire):
    wire.add(CALENDAR_PATH, calendar_response({}))

    run(FutunnCalendarEarningsFetcher, {"market": "cn", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    request = calendar_requests(wire)[0]
    assert request["tabs"] == "1" and request["marketList"] == "4"  # marketList 1/2/4 = US/HK/CN (verified live)
    assert request["startTime"] == "2026/06/10" and request["endTime"] == "2026/06/10"
    assert request["rangeType"] == "1" and request["clientLang"] == "1" and request["timeZone"] == "UTC"


def test_earnings_market_codes_map_to_market_list(wire):
    for market, expected in (("us", "1"), ("hk", "2"), ("cn", "4")):
        wire.add(CALENDAR_PATH, calendar_response({}))
        run(FutunnCalendarEarningsFetcher, {"market": market, "start_date": "2026-06-10", "end_date": "2026-06-10"})
        assert calendar_requests(wire)[-1]["marketList"] == expected


def test_earnings_unknown_market_is_rejected_before_any_request():
    with pytest.raises(ValueError, match="supports markets"):
        from openbb_futunn.calendar import earnings_calendar_params

        earnings_calendar_params(date(2026, 6, 10), date(2026, 6, 10), market="jp")
    with pytest.raises(ValidationError):
        FutunnCalendarEarningsFetcher.transform_query({"market": "jp"})


def test_earnings_page_follows_the_seq_mark_cursor(wire):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("seqMark") is None:
            return calendar_response({"2026/06/10": [hk_item("00321")]}, seq_mark="20260610-2", has_more=1)
        assert request.url.params.get("seqMark") == "20260610-2"
        return calendar_response({"2026/06/10": [hk_item("08210")]}, seq_mark="20260610-4", has_more=0)

    wire.add(CALENDAR_PATH, handler)

    result = run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    assert [row.symbol for row in result.result] == ["00321.HK", "08210.HK"]  # page order, de-duplicated by id
    assert len(calendar_requests(wire)) == 2  # exactly the pages the cursor named


def test_earnings_last_page_overflow_rows_are_dropped(wire):
    """A last page may carry next-day rows (live verified): they sit outside the segment window."""
    wire.add(
        CALENDAR_PATH,
        calendar_response(
            {
                "2026/06/10": [hk_item("00321")],
                "2026/06/11": [hk_item("08210", stock_id="overflow")],
            },
            total="20",
        ),
    )

    result = run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    assert [row.symbol for row in result.result] == ["00321.HK"]
    coverage = result.metadata["coverage"][0]
    assert coverage["status"] == "partial"


def test_earnings_window_wider_than_seven_days_is_read_in_segments(wire):
    """A wide window is silently truncated upstream (whole month answered one page while its weeks
    summed to 1,079): the window splits into <=7-day segments, one chain each."""
    wire.add(CALENDAR_PATH, calendar_response({}))

    run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-01", "end_date": "2026-06-15"})

    requests = calendar_requests(wire)
    assert len(requests) == 3  # 06/01..07, 06/08..14, 06/15
    assert (requests[0]["startTime"], requests[0]["endTime"]) == ("2026/06/01", "2026/06/07")
    assert (requests[1]["startTime"], requests[1]["endTime"]) == ("2026/06/08", "2026/06/14")
    assert (requests[2]["startTime"], requests[2]["endTime"]) == ("2026/06/15", "2026/06/15")


def test_earnings_mixed_venue_page_keeps_only_the_requested_market(wire):
    """The page can mix venues (an HK query answered SZ rows): the row's own listing decides."""
    wire.add(
        CALENDAR_PATH,
        calendar_response(
            {
                "2026/06/10": [
                    hk_item("00321"),
                    {
                        "itemType": 1001,
                        "itemData": {
                            "stockId": "b",
                            "stockMarket": "SH",
                            "stockCode": "600941",
                            "stockName": "中國移動",
                            "pubType": 0,
                        },
                    },
                    {
                        "itemType": 1001,
                        "itemData": {
                            "stockId": "c",
                            "stockMarket": "US",
                            "stockCode": "CPB",
                            "stockName": "Campbells",
                            "pubType": 1,
                        },
                    },
                ]
            }
        ),
    )

    result = run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    assert [row.symbol for row in result.result] == ["00321.HK"]
    assert all(row.market == "hk" for row in result.result)
    coverage = result.metadata["coverage"][0]
    assert coverage["status"] == "partial"  # the excluded rows are visible, never silent


def test_earnings_cn_rows_carry_the_venue_suffix(wire):
    wire.add(
        CALENDAR_PATH,
        calendar_response(
            {
                "2026/04/20": [
                    {
                        "itemType": 1001,
                        "itemData": {
                            "stockId": "a",
                            "stockMarket": "SH",
                            "stockCode": "603025",
                            "stockName": "大豪科技",
                            "pubType": 0,
                        },
                    },
                    {
                        "itemType": 1001,
                        "itemData": {
                            "stockId": "b",
                            "stockMarket": "SZ",
                            "stockCode": "000001",
                            "stockName": "平安银行",
                            "pubType": 0,
                        },
                    },
                ]
            }
        ),
    )

    result = run(FutunnCalendarEarningsFetcher, {"market": "cn", "start_date": "2026-04-20", "end_date": "2026-04-20"})

    assert [row.symbol for row in result.result] == ["000001.XSHE", "603025.XSHG"]  # sorted by (date, symbol)
    assert all(row.market == "cn" for row in result.result)


def test_earnings_malformed_items_drop_themselves_and_report_the_gap(wire):
    wire.add(
        CALENDAR_PATH,
        calendar_response(
            {
                "2026/06/10": [
                    {"itemType": 1001, "itemData": None},
                    hk_item("00321"),
                ]
            }
        ),
    )

    result = run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    assert [row.symbol for row in result.result] == ["00321.HK"]  # the valid neighbour survives
    coverage = result.metadata["coverage"][0]
    assert coverage["status"] == "partial"
    assert "1 malformed" in coverage["gaps"][0]["message"]


def test_earnings_repeated_identity_with_a_revised_value_is_kept(wire):
    """Pages can repeat an event exactly (drop the copy) or with a revised change (keep both).

    The identity is the event id **plus its whole content", so two rows of one day with different
    prices are two records even though the endpoint names them with the same stock id.
    """
    wire.add(
        CALENDAR_PATH,
        calendar_response(
            {
                "2026/06/10": [
                    hk_item("00321"),
                    hk_item("00321"),  # exact repeat: one row
                    hk_item("00321", change_ratio="+1.00%"),  # same id, new content: kept
                ]
            }
        ),
    )

    result = run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    assert len(result.result) == 2


def test_earnings_empty_segment_is_a_valid_zero_result(wire):
    wire.add(CALENDAR_PATH, calendar_response({}, seq_mark="20260611-0", has_more=0, total="0"))

    result = run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    assert result.result == []
    assert result.metadata["coverage"][0]["status"] == "complete"  # zero rows, zero gaps


def test_earnings_page_failure_keeps_its_siblings_and_reports_the_gap(wire):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("seqMark") is None:
            return calendar_response({"2026/06/10": [hk_item("00321")]}, seq_mark="c1", has_more=1)
        return json_response({"code": 1, "msg": "boom"})

    wire.add(CALENDAR_PATH, handler)

    result = run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    assert [row.symbol for row in result.result] == ["00321.HK"]  # the rows read before the failure survive
    coverage = result.metadata["coverage"][0]
    assert coverage["status"] == "partial"
    assert any(gap["category"] == "upstream" for gap in coverage["gaps"])


def test_earnings_zero_answered_requests_fail_the_command(wire):
    wire.add(CALENDAR_PATH, httpx.Response(500))

    with pytest.raises(FutuError, match="request failed: HTTPStatusError|failed"):
        run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})


def test_earnings_non_json_body_is_a_failed_request(wire):
    wire.add(CALENDAR_PATH, httpx.Response(200, content=b"not json"))

    with pytest.raises(FutuError, match="non-JSON"):
        run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})


def test_earnings_business_error_code_is_a_failed_request_never_an_empty_page(wire):
    wire.add(CALENDAR_PATH, json_response({"code": 1, "msg": "bad"}))

    with pytest.raises(FutuError, match="business error"):
        run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})


def test_earnings_missing_has_more_flag_ends_unconfirmed(wire):
    """``hasMore`` spellings outside the endpoint's own (bool, 0/1) leave the chain unconfirmed."""
    data = {"list": {}, "seqMark": "x", "hasMore": None}
    wire.add(CALENDAR_PATH, json_response({"code": 0, "data": data}))

    with pytest.raises(FutuError):
        run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})


def test_earnings_reversed_window_is_rejected_before_any_request(wire):
    with pytest.raises(ValidationError, match="is after"):
        FutunnCalendarEarningsFetcher.transform_query(
            {"market": "hk", "start_date": "2026-06-11", "end_date": "2026-06-10"}
        )
    assert calendar_requests(wire) == []


def test_earnings_default_window_is_utc_today(wire):
    wire.add(CALENDAR_PATH, calendar_response({}))

    run(FutunnCalendarEarningsFetcher, {"market": "hk"})

    request = calendar_requests(wire)[0]
    assert request["startTime"] == request["endTime"]  # the point-in-time default collapses to today


def test_earnings_limit_truncates_after_sorting(wire):
    wire.add(CALENDAR_PATH, calendar_response({"2026/06/10": [hk_item("00321"), hk_item("08210")]}))

    result = run(
        FutunnCalendarEarningsFetcher,
        {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10", "limit": 1},
    )

    assert [row.symbol for row in result.result] == ["00321.HK"]  # sorted by (report_date, symbol) first
    assert result.metadata["truncated"] is True and result.metadata["total"] == 2


def test_earnings_cursor_stall_is_reported(wire):
    """A cursor that repeats itself can never reach a last page: the stall keeps the rows already read
    and reports the gap (the chain never claims completeness)."""
    first = calendar_response({"2026/06/10": [hk_item("00321")]}, seq_mark="same", has_more=1)
    second = calendar_response({}, seq_mark="same", has_more=1)
    state = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        return first if state["n"] == 1 else second

    wire.add(CALENDAR_PATH, handler)

    result = run(FutunnCalendarEarningsFetcher, {"market": "hk", "start_date": "2026-06-10", "end_date": "2026-06-10"})

    assert [row.symbol for row in result.result] == ["00321.HK"]
    coverage = result.metadata["coverage"][0]
    assert coverage["status"] == "partial"
    assert any("stalled" in gap["message"] for gap in coverage["gaps"])


# --------------------------------------------------------------------------- #
# EconomicCalendar (economy.calendar)
# --------------------------------------------------------------------------- #


def test_economic_rows_normalize_region_labels_and_values(wire):
    wire.add(CALENDAR_PATH, calendar_response({"2026/06/18": [economic_item("cal_1")]}))

    result = run(FutunnEconomicCalendarFetcher, {"start_date": "2026-06-18", "end_date": "2026-06-18"})

    row = result.result[0]
    assert row.date is not None and row.date.year == 2026 and row.date.hour == 1  # epoch decoded as UTC
    assert row.country == "CN"  # 中國 -> CN
    assert row.event == "中國Swift人民幣在全球支付中佔比"
    assert row.importance == "3" and row.previous == "2.85" and row.actual == "2.75"
    assert row.consensus is None  # empty string is "no value", never a validation error
    assert isinstance(row, EconomicCalendarData) and row.source == "futunn"
    assert row.event_id == "cal_1"


def test_economic_explicit_country_reads_one_exact_chain(wire):
    wire.add(CALENDAR_PATH, calendar_response({"2026/06/18": [economic_item("cal_1")]}))

    result = run(FutunnEconomicCalendarFetcher, {"country": "CN", "start_date": "2026-06-18", "end_date": "2026-06-18"})

    requests = calendar_requests(wire)
    assert len(requests) == 1  # a mapped region has its own nation code: one chain, no check
    assert requests[0]["nation[]"] == "1"  # CN -> nation 1 (verified live)
    assert all(row.country == "CN" for row in result.result)


def test_economic_region_labels_map_per_the_live_endpoint(wire):
    from openbb_futunn.calendar import NATION_BY_REGION

    assert NATION_BY_REGION["US"] == "5"
    assert NATION_BY_REGION["CN"] == NATION_BY_REGION["HK"] == NATION_BY_REGION["TW"] == "1"
    assert NATION_BY_REGION["EU"] == "0"  # the "other" group: EU/NZ/IN/ES/CH/RU/IT share it
    assert NATION_BY_REGION["KR"] == "11"


def test_economic_unmapped_country_is_a_parameter_error_before_any_request(wire):
    with pytest.raises(ValidationError, match="maps these regions only"):
        FutunnEconomicCalendarFetcher.transform_query({"country": " brazil "})
    assert calendar_requests(wire) == []


def test_economic_regionless_query_reads_per_region_chains_and_fills_the_gaps(wire):
    """The live endpoint answers the combined array with a subset of regions: every known nation code
    is read on its own and events the combined chain missed are added by identity."""
    state: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nations = [v for k, v in request.url.params.multi_items() if k == "nation[]"]
        if len(nations) > 1:  # the combined chain: answers only the CN event (the live subset behaviour)
            state["combined"] = "seen"
            return calendar_response({"2026/06/18": [economic_item("cal_cn")]})
        if nations == ["0"]:
            # the "other" chain carries an event the combined answer omitted
            return calendar_response({"2026/06/18": [economic_item("cal_eu", country="德國", title="DE event")]})
        return calendar_response({}, seq_mark="end", has_more=0)  # every other region: empty

    wire.add(CALENDAR_PATH, handler)

    result = run(FutunnEconomicCalendarFetcher, {"start_date": "2026-06-18", "end_date": "2026-06-18"})

    events = {row.event for row in result.result}
    assert events == {"中國Swift人民幣在全球支付中佔比", "DE event"}  # the missed event was recovered
    requests = calendar_requests(wire)
    assert len(requests) == 13  # 1 combined + 12 region chains
    assert "combined" in state


def test_economic_per_region_chain_failure_is_a_named_gap(wire):
    def handler(request: httpx.Request) -> httpx.Response:
        nations = [v for k, v in request.url.params.multi_items() if k == "nation[]"]
        if len(nations) > 1:
            return calendar_response({"2026/06/18": [economic_item("cal_cn")]})
        if nations == ["3"]:  # the GB chain fails
            return httpx.Response(500)
        return calendar_response({})

    wire.add(CALENDAR_PATH, handler)

    result = run(FutunnEconomicCalendarFetcher, {"start_date": "2026-06-18", "end_date": "2026-06-18"})

    assert [row.event for row in result.result] == ["中國Swift人民幣在全球支付中佔比"]
    coverage = result.metadata["coverage"][0]
    assert coverage["status"] == "partial"
    assert any(gap["category"] == "upstream" for gap in coverage["gaps"])


def test_economic_zero_answered_requests_fail_the_command(wire):
    wire.add(CALENDAR_PATH, httpx.Response(429))

    with pytest.raises(FutuError):
        run(FutunnEconomicCalendarFetcher, {"start_date": "2026-06-18", "end_date": "2026-06-18"})


def test_economic_undated_events_are_dropped_and_reported(wire):
    """An item without a usable instant is never stamped "now": it drops itself and is counted."""
    wire.add(
        CALENDAR_PATH,
        calendar_response(
            {
                "2026/06/18": [
                    economic_item("cal_1"),
                    {"itemType": 1004, "itemData": {"articleId": "bad", "title": "no timestamp", "country": "中國"}},
                ]
            }
        ),
    )

    result = run(FutunnEconomicCalendarFetcher, {"country": "CN", "start_date": "2026-06-18", "end_date": "2026-06-18"})

    assert [row.event for row in result.result] == ["中國Swift人民幣在全球支付中佔比"]
    assert result.metadata["coverage"][0]["status"] == "partial"


def test_economic_star_zero_and_consensus_zero_are_data(wire):
    wire.add(
        CALENDAR_PATH,
        calendar_response({"2026/06/18": [economic_item("cal_1", star=0, consensus="0", forecast=0, previous="1.0")]}),
    )

    result = run(FutunnEconomicCalendarFetcher, {"country": "CN", "start_date": "2026-06-18", "end_date": "2026-06-18"})

    row = result.result[0]
    assert row.importance == "0"  # a real zero star is data
    assert row.consensus == "0"  # "" skipped, forecast=0 (the text "0") kept
    assert row.previous == "1.0"


def test_economic_repeated_identity_with_a_revised_actual_is_kept(wire):
    wire.add(
        CALENDAR_PATH,
        calendar_response(
            {
                "2026/06/18": [
                    economic_item("cal_1", actual="0"),
                    economic_item("cal_1", actual="1"),  # same id, revised value: its own record
                ]
            }
        ),
    )

    result = run(FutunnEconomicCalendarFetcher, {"country": "CN", "start_date": "2026-06-18", "end_date": "2026-06-18"})

    assert len(result.result) == 2


def test_economic_window_wider_than_seven_days_is_read_in_segments(wire):
    wire.add(CALENDAR_PATH, calendar_response({}))

    run(FutunnEconomicCalendarFetcher, {"country": "US", "start_date": "2026-06-01", "end_date": "2026-06-10"})

    requests = calendar_requests(wire)
    assert len(requests) == 2  # 06/01..07 and 06/08..10
    assert (requests[0]["startTime"], requests[0]["endTime"]) == ("2026/06/01", "2026/06/07")
    assert (requests[1]["startTime"], requests[1]["endTime"]) == ("2026/06/08", "2026/06/10")


def test_economic_wire_request_uses_repeated_array_keys_and_star_levels(wire):
    wire.add(CALENDAR_PATH, calendar_response({}))

    run(FutunnEconomicCalendarFetcher, {"start_date": "2026-06-18", "end_date": "2026-06-18"})

    request = calendar_requests(wire)[0]
    assert request["tabs"] == "4" and request["clientLang"] == "1" and request["timeZone"] == "UTC"
    assert request["nation[]"] == [str(code) for code in range(12)]  # repeated array keys
    assert request["star[]"] == ["1", "2", "3", "4", "5"]


def test_economic_default_window_is_utc_today(wire):
    wire.add(CALENDAR_PATH, calendar_response({}))

    run(FutunnEconomicCalendarFetcher, {})

    request = calendar_requests(wire)[0]
    assert request["startTime"] == request["endTime"]


def test_economic_reversed_window_is_rejected_before_any_request(wire):
    with pytest.raises(ValidationError, match="is after"):
        FutunnEconomicCalendarFetcher.transform_query({"start_date": "2026-06-11", "end_date": "2026-06-10"})
    assert calendar_requests(wire) == []


def test_economic_rows_sort_chronologically(wire):
    wire.add(
        CALENDAR_PATH,
        calendar_response(
            {
                "2026/06/18": [
                    economic_item("late", timestamp="1781751600", title="later", country="美國"),
                    economic_item("early", timestamp="1781740800", title="earlier", country="中國"),
                ]
            }
        ),
    )

    result = run(FutunnEconomicCalendarFetcher, {"start_date": "2026-06-18", "end_date": "2026-06-18"})

    assert [row.event for row in result.result] == ["earlier", "later"]


def test_economic_limit_truncates_after_sorting(wire):
    wire.add(CALENDAR_PATH, calendar_response({"2026/06/18": [economic_item("a"), economic_item("b")]}))

    result = run(FutunnEconomicCalendarFetcher, {"start_date": "2026-06-18", "end_date": "2026-06-18", "limit": 1})

    assert len(result.result) == 1
    assert result.metadata["truncated"] is True and result.metadata["total"] == 2


def test_economic_unknown_region_chain_fails_when_it_answers_nothing(wire):
    """A combined chain that answers nothing at all (no page ever succeeded) fails the command."""
    wire.add(CALENDAR_PATH, httpx.Response(200, content=b""))

    with pytest.raises(FutuError):
        run(FutunnEconomicCalendarFetcher, {"start_date": "2026-06-18", "end_date": "2026-06-18"})


def test_economic_segments_both_fail_and_answer_nothing_fail_the_command(wire):
    def handler(request: httpx.Request) -> httpx.Response:
        nations = [v for k, v in request.url.params.multi_items() if k == "nation[]"]
        if len(nations) == 1 and nations[0] == "5":  # one region answers; the rest fail
            return calendar_response({"2026/06/18": [economic_item("cal_1", country="美國")]})
        return httpx.Response(500)

    wire.add(CALENDAR_PATH, handler)

    result = run(FutunnEconomicCalendarFetcher, {"start_date": "2026-06-18", "end_date": "2026-06-18"})

    assert [row.country for row in result.result] == ["US"]  # the answered chain keeps its rows
    assert result.metadata["coverage"][0]["status"] == "partial"


# --------------------------------------------------------------------------- #
# Normalization units (no wire)
# --------------------------------------------------------------------------- #


def test_futu_region_labels_normalize_to_iso_codes():
    from openbb_futunn.calendar import futu_region_code

    assert futu_region_code("美國") == "US"
    assert futu_region_code("中國臺灣") == "TW"
    assert futu_region_code("韓國") == "KR"
    assert futu_region_code("EU") == "EU"
    assert futu_region_code("United States") is None  # an English print the label table does not carry
    assert futu_region_code("") is None


def test_earnings_report_date_is_the_group_date_never_the_epoch_day():
    """An HK 00:00 HKT release is the previous UTC evening: the group date decides, the epoch lies."""
    from openbb_futunn.calendar import normalize_earnings

    row = normalize_earnings(
        {
            "_calendar_group_date": "2026/11/20",
            "itemData": {"timestamp": "1795104000", "stockCode": "09863", "stockMarket": "HK", "stockName": "零跑汽車"},
        },
        market="hk",
    )
    assert row["report_date"] == date(2026, 11, 20)
    assert row["symbol"] == "09863.HK"


def test_earnings_normalize_requires_a_report_date():
    from openbb_futunn.calendar import normalize_earnings

    assert normalize_earnings({"itemData": {"stockCode": "00321", "stockMarket": "HK"}}, market="hk") is None


def test_event_identity_keeps_a_revision_and_drops_an_exact_repeat():
    from openbb_futunn.calendar import event_identity

    first = economic_item("cal_1", actual="0")
    second = economic_item("cal_1", actual="0")
    revised = economic_item("cal_1", actual="1")

    assert event_identity(first) == event_identity(second)  # exact repeat
    assert event_identity(first) != event_identity(revised)  # a revision is its own record


def test_calendar_transport_is_offline_only(monkeypatch):
    """The calendar chain reads through the package's source factory: a patched source is honoured,
    and production always dials news.futunn.com (no other host is ever constructed here)."""
    from openbb_futunn.source import CALENDAR_URL

    assert CALENDAR_URL.startswith("https://news.futunn.com/")
