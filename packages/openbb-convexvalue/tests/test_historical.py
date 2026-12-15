"""Equity/ETF/index historical prices (the ten FMP chart endpoints through CV).

Coverage: interval/adjustment -> endpoint mapping for all 7 intervals and 3
adjustments (exact POST path and body per call), the intraday ``nonadjusted``
flag, default lookback anchoring (explicit ``end_date`` vs New York today),
segmentation boundaries (exact call counts with contiguous non-overlapping
ranges and the cap-safe budgets), de-duplication and ascending order, multi-symbol
fan-out with intraday ``symbol`` stamping, ``changePercent`` -> fraction
normalization with a real ``0`` kept, adj-key mapping, missing-cell -> ``None``,
dropped undated rows and the zero-dated-rows error, empty upstream, error
envelope, non-array body, malformed row, blank/non-string symbol rejection with
zero requests, reversed window rejection, the partial-bar warning (monkeypatched
clock) and metadata == ``{"returned": n}``.
"""

from __future__ import annotations

import warnings
from datetime import date, datetime, timedelta, timezone

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.historical import (
    DEFAULT_LOOKBACK_DAYS,
    EOD_SEGMENT_DAYS,
    INTRADAY_BARS_PER_DAY,
    INTRADAY_ENDPOINT_BY_INTERVAL,
    INTRADAY_SEGMENT_DAYS,
    ConvexvalueEquityHistoricalFetcher,
    ConvexvalueEquityHistoricalQueryParams,
    ConvexvalueEtfHistoricalFetcher,
    ConvexvalueEtfHistoricalQueryParams,
    ConvexvalueIndexHistoricalFetcher,
    ConvexvalueIndexHistoricalQueryParams,
    warn_if_last_bar_partial,
)
from openbb_core.app.model.abstract.warning import OpenBBWarning
from pydantic import ValidationError

from .conftest import json_response

STABLE = "/api/data/fmp/stable"

# 2026-04-13 was a Monday, 2026-04-14 a Tuesday: safe anchors for window tests.
START = "2026-04-13"
END = "2026-04-14"

#: Observed upstream per-call row maxima (live-probed explorer contract).
PROBED_ROW_MAXIMA = {"1m": 1170, "5m": 624, "15m": 832, "30m": 273, "1h": 438, "4h": 247}


def eod_row(day: str, close: float = 10.0, **extra: object) -> dict:
    row = {
        "symbol": "AAPL",
        "date": day,
        "open": 9.0,
        "high": 13.0,
        "low": 8.0,
        "close": close,
        "volume": 112,
        "change": 1.0,
        "changePercent": 6.21,
        "vwap": 9.5,
    }
    row.update(extra)
    return row


def intraday_row(stamp: str, close: float = 10.0) -> dict:
    return {"date": stamp, "open": 9.0, "high": 13.0, "low": 8.0, "close": close, "volume": 33}


def adj_row(day: str, close: float = 10.0) -> dict:
    return {
        "symbol": "AAPL",
        "date": day,
        "adjOpen": 8.8,
        "adjHigh": 12.8,
        "adjLow": 7.8,
        "adjClose": close,
        "volume": 112,
    }


def freeze_now(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    """Pin the package clock (``historical.now_utc``) so sessions are deterministic."""
    monkeypatch.setattr("openbb_convexvalue.models.historical.now_utc", lambda: moment)


# --------------------------------------------------------------------------- #
# endpoint mapping
# --------------------------------------------------------------------------- #


def test_query_params_allow_multiple_comma_separated_symbols():
    """F2: core's router filter only fans out a comma list when the schema extra declares it."""
    for cls in (
        ConvexvalueEquityHistoricalQueryParams,
        ConvexvalueEtfHistoricalQueryParams,
        ConvexvalueIndexHistoricalQueryParams,
    ):
        assert cls.__json_schema_extra__["symbol"] == {"multiple_items_allowed": True}


@pytest.mark.anyio
async def test_daily_adjustment_maps_to_the_three_eod_endpoints(wire):
    for adjustment, endpoint in (
        ("splits_only", f"{STABLE}/historical-price-eod/full"),
        ("splits_and_dividends", f"{STABLE}/historical-price-eod/dividend-adjusted"),
        ("unadjusted", f"{STABLE}/historical-price-eod/non-split-adjusted"),
    ):
        wire.requests.clear()
        wire.add(endpoint, json_response([eod_row(END)]))
        result = await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "adjustment": adjustment, "start_date": START, "end_date": END}
        )
        assert len(wire.requests) == 1
        assert wire.requests[0]["path"] == endpoint
        assert wire.requests[0]["body"] == {"symbol": "AAPL", "from": START, "to": END}
        assert result.metadata == {"returned": 1}


@pytest.mark.anyio
async def test_every_intraday_interval_resolves_to_its_chart_endpoint(wire):
    for interval, endpoint in INTRADAY_ENDPOINT_BY_INTERVAL.items():
        wire.requests.clear()
        wire.add(f"{STABLE}/{endpoint}", json_response([intraday_row(f"{END} 09:30:00")]))
        result = await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": interval, "start_date": START, "end_date": END}
        )
        assert wire.requests[0]["path"] == f"{STABLE}/{endpoint}"
        assert wire.requests[0]["body"] == {
            "symbol": "AAPL",
            "from": START,
            "to": END,
            "nonadjusted": False,
        }
        assert result.metadata == {"returned": 1}


@pytest.mark.anyio
async def test_intraday_nonadjusted_flag_follows_the_adjustment(wire):
    wire.add(f"{STABLE}/historical-chart/5min", json_response([intraday_row(f"{END} 09:30:00")]))

    for adjustment, expected in (("splits_only", False), ("splits_and_dividends", False), ("unadjusted", True)):
        wire.requests.clear()
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {
                "symbol": "AAPL",
                "interval": "5m",
                "adjustment": adjustment,
                "start_date": START,
                "end_date": END,
            }
        )
        assert wire.requests[0]["body"]["nonadjusted"] is expected


@pytest.mark.anyio
async def test_unknown_intervals_are_rejected_before_any_request(wire):
    for bad in ("60m", "1w", "1M", "10m"):
        with pytest.raises(ValidationError):
            ConvexvalueEquityHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": bad})
    assert wire.requests == []


# --------------------------------------------------------------------------- #
# default lookback
# --------------------------------------------------------------------------- #


def test_default_lookback_counts_back_from_the_explicit_end_date():
    query = ConvexvalueEquityHistoricalFetcher.transform_query({"symbol": "AAPL", "interval": "5m", "end_date": END})
    assert query.start_date == date(2026, 4, 4)  # 2026-04-14 - 10 days


@pytest.mark.anyio
async def test_default_lookback_counts_back_from_new_york_today(wire, monkeypatch):
    # 2026-04-14 15:00 ET == 19:00 UTC (EDT): the New York date decides. The
    # fixture's last bar stays in the past so no partial-bar warning fires here
    # (that contract has its own focused test below).
    freeze_now(monkeypatch, datetime(2026, 4, 14, 19, 0, tzinfo=timezone.utc))
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row("2026-04-01")]))

    result = await ConvexvalueEquityHistoricalFetcher.fetch_data({"symbol": "AAPL", "interval": "1d"})

    body = wire.requests[0]["body"]
    assert body["from"] == "2026-01-14"  # 2026-04-14 - 90 days
    assert body["to"] == "2026-04-14"
    assert result.metadata == {"returned": 1}


@pytest.mark.anyio
async def test_default_lookback_every_interval_uses_its_documented_budget():
    for interval, days in DEFAULT_LOOKBACK_DAYS.items():
        query = ConvexvalueEquityHistoricalFetcher.transform_query(
            {"symbol": "AAPL", "interval": interval, "end_date": END}
        )
        assert query.start_date == date(2026, 4, 14) - timedelta(days=days)


def test_unparseable_end_date_skips_the_default_so_pydantic_reports_it():
    with pytest.raises(ValidationError):
        ConvexvalueEquityHistoricalFetcher.transform_query({"symbol": "AAPL", "end_date": "not-a-date"})


# --------------------------------------------------------------------------- #
# segmentation
# --------------------------------------------------------------------------- #


def test_every_segment_budget_stays_strictly_below_the_probed_row_maximum():
    """The cap-safety invariant: worst-case bars per segment < the probed per-call maximum.

    Bars only print on trading days, so the realistic worst case is the maximum number
    of NYSE weekdays inside a segment window (~5 of every 7 calendar days, computed
    exactly for the interval budget), with the unreachable every-calendar-day ceiling
    kept as a second bound.
    """
    for interval, days in INTRADAY_SEGMENT_DAYS.items():
        trading_days = _max_weekdays_in_window(days)
        assert trading_days * INTRADAY_BARS_PER_DAY[interval] < PROBED_ROW_MAXIMA[interval], (
            interval,
            trading_days * INTRADAY_BARS_PER_DAY[interval],
        )
        # Second bound: even a (unreachable) bar on every calendar day stays under the cap.
        assert days * INTRADAY_BARS_PER_DAY[interval] < PROBED_ROW_MAXIMA[interval], (interval, days)
    # The daily budget is far under the 5000-row EOD cap (~252 trading days/year).
    assert EOD_SEGMENT_DAYS * 252 / 365 < 5000


def _max_weekdays_in_window(calendar_days: int) -> int:
    """Most weekdays a contiguous window of *calendar_days* days can hold (worst alignment).

    ``full_weeks`` contribute 5 weekdays each; the remainder can straddle at most
    ``min(remainder, 5)`` weekdays when the window starts on a Saturday.
    """
    full_weeks, remainder = divmod(calendar_days, 7)
    return full_weeks * 5 + min(remainder, 5)


@pytest.mark.anyio
async def test_long_daily_window_issues_contiguous_non_overlapping_segments(wire):
    # 2016-01-01..2026-04-14 is ~3760 calendar days: exactly two segments under the
    # production EOD budget (3650 days), which keeps every call far below the
    # upstream 5000-row cap. Contiguity and ascending order are the contract.
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row(END)]))

    result = await ConvexvalueEquityHistoricalFetcher.fetch_data(
        {
            "symbol": "AAPL",
            "interval": "1d",
            "start_date": "2016-01-01",
            "end_date": END,
        }
    )
    spans = [(call["body"]["from"], call["body"]["to"]) for call in wire.requests]
    assert len(spans) == 2
    assert spans[0][0] == "2016-01-01"
    assert spans[-1][1] == END
    for (_, left_end), (right_start, _) in zip(spans, spans[1:]):
        assert date.fromisoformat(right_start) == date.fromisoformat(left_end) + timedelta(days=1)
    assert [row.date for row in result.result] == sorted(row.date for row in result.result)


@pytest.mark.anyio
async def test_intraday_window_is_split_into_one_call_per_segment(wire):
    # The 1m budget is 2 calendar days: 2026-04-10..2026-04-14 (5 days) -> 3 segments.
    start, end = date(2026, 4, 10), date(2026, 4, 14)
    wire.add(f"{STABLE}/historical-chart/1min", json_response([intraday_row("2026-04-13 09:30:00")]))

    result = await ConvexvalueEquityHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1m", "start_date": start, "end_date": end}
    )

    spans = [
        (date.fromisoformat(call["body"]["from"]), date.fromisoformat(call["body"]["to"])) for call in wire.requests
    ]
    assert len(wire.requests) == 3
    assert spans[0][0] == start
    assert spans[-1][1] == end
    assert all(left <= right for left, right in spans)  # non-overlapping, contiguous
    for (_, left_end), (right_start, _) in zip(spans, spans[1:]):
        assert right_start == left_end + timedelta(days=1)
    # Oldest-first read, ascending result.
    assert [call["body"]["from"] for call in wire.requests] == sorted(call["body"]["from"] for call in wire.requests)
    assert result.metadata == {"returned": 1}


# --------------------------------------------------------------------------- #
# normalization
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_change_percent_normalizes_and_a_real_zero_survives(wire):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row(END, changePercent=0)]))

    row = (
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
        )
    ).result[0]

    assert row.change_percent == 0.0  # not None: a real zero is data
    assert row.change == 1.0
    assert row.vwap == 9.5
    assert row.source == "convexvalue"


@pytest.mark.anyio
async def test_adjusted_shapes_map_the_adj_keys(wire):
    wire.add(f"{STABLE}/historical-price-eod/dividend-adjusted", json_response([adj_row(END)]))
    div = (
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {
                "symbol": "AAPL",
                "interval": "1d",
                "adjustment": "splits_and_dividends",
                "start_date": START,
                "end_date": END,
            }
        )
    ).result[0]
    wire.requests.clear()
    wire.add(f"{STABLE}/historical-price-eod/non-split-adjusted", json_response([adj_row(END)]))
    unadj = (
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "adjustment": "unadjusted", "start_date": START, "end_date": END}
        )
    ).result[0]

    for row in (div, unadj):
        assert (row.open, row.high, row.low, row.close) == (8.8, 12.8, 7.8, 10.0)
        assert row.vwap is None and row.change_percent is None  # shape has no such columns
        assert row.source == "convexvalue"


@pytest.mark.anyio
async def test_intraday_row_stamps_symbol_and_keeps_naive_local_time(wire):
    wire.add(f"{STABLE}/historical-chart/1hour", json_response([intraday_row("2026-04-13 09:30:00")]))

    row = (
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "BRK.B", "interval": "1h", "start_date": START, "end_date": END}
        )
    ).result[0]

    assert wire.requests[0]["body"]["symbol"] == "BRK-B"  # class shares normalize via to_fmp_symbol
    assert row.symbol == "BRK-B"
    assert row.date == datetime(2026, 4, 13, 9, 30)
    assert row.date.tzinfo is None  # naive America/New_York local time, no conversion


@pytest.mark.anyio
async def test_missing_cells_read_as_none_and_undated_rows_are_dropped(wire):
    wire.add(
        f"{STABLE}/historical-price-eod/full",
        json_response(
            [
                eod_row(END, volume=None, vwap="NA", change="NaN"),
                {"symbol": "AAPL", "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5},  # no date: dropped
                {"symbol": "AAPL", "date": "garbage", "open": 1.0},  # unparseable date: dropped
            ]
        ),
    )

    rows = (
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
        )
    ).result

    assert len(rows) == 1
    assert rows[0].volume is None
    assert rows[0].vwap is None
    assert rows[0].change is None


@pytest.mark.anyio
async def test_missing_or_nonfinite_ohlc_cell_keeps_the_row_with_none(wire):
    """F1 regression: a row with one missing/non-finite OHLC cell must survive as ``null``
    (equity and ETF alike), keeping the other cells — not fail the whole command."""
    wire.add(
        f"{STABLE}/historical-price-eod/full",
        json_response(
            [
                eod_row(START, close="NaN"),  # non-finite close -> None, the rest intact
                {**eod_row(END, close=12.0), "open": None, "high": None, "low": None},  # null cells -> None
            ]
        ),
    )

    equity = await ConvexvalueEquityHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
    )

    assert equity.metadata == {"returned": 2}
    assert (equity.result[0].close, equity.result[0].open, equity.result[0].high, equity.result[0].low) == (
        None,
        9.0,
        13.0,
        8.0,
    )
    assert (equity.result[1].open, equity.result[1].close) == (None, 12.0)

    wire.requests.clear()
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row(END, close=None)]))

    etf = await ConvexvalueEtfHistoricalFetcher.fetch_data(
        {"symbol": "SPY", "interval": "1d", "start_date": START, "end_date": END}
    )

    assert etf.metadata == {"returned": 1}
    assert etf.result[0].close is None
    assert (etf.result[0].open, etf.result[0].high, etf.result[0].low) == (9.0, 13.0, 8.0)


@pytest.mark.anyio
async def test_rows_yielding_zero_dated_records_raise(wire):
    wire.add(
        f"{STABLE}/historical-price-eod/full",
        json_response([{"symbol": "AAPL", "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5}]),
    )

    with pytest.raises(ConvexValueError, match="no dated row"):
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
        )


@pytest.mark.anyio
async def test_duplicate_rows_dedupe_and_the_answer_stays_ascending(wire):
    def handler(_request):
        # Newest-first pages that overlap: the shared boundary day appears twice.
        return json_response([eod_row(END, close=11.0), eod_row(START, close=9.0)])

    wire.add(f"{STABLE}/historical-price-eod/full", handler)

    result = await ConvexvalueEquityHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
    )

    days = [row.date for row in result.result]
    assert days == [date(2026, 4, 13), date(2026, 4, 14)]  # ascending, first occurrence kept
    assert result.metadata == {"returned": 2}


@pytest.mark.anyio
async def test_multi_symbol_fans_out_one_segmented_read_per_symbol(wire):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row(END)]))

    result = await ConvexvalueEquityHistoricalFetcher.fetch_data(
        {"symbol": "AAPL,SPY", "interval": "1d", "start_date": START, "end_date": END}
    )

    assert [call["body"]["symbol"] for call in wire.requests] == ["AAPL", "SPY"]
    assert {row.symbol for row in result.result} == {"AAPL", "SPY"}
    assert result.metadata == {"returned": 2}


@pytest.mark.anyio
async def test_intraday_multi_symbol_stamps_each_rows_symbol(wire):
    wire.add(f"{STABLE}/historical-chart/5min", json_response([intraday_row("2026-04-13 09:30:00")]))

    rows = (
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL,SPY", "interval": "5m", "start_date": START, "end_date": END}
        )
    ).result

    assert [row.symbol for row in rows] == ["AAPL", "SPY"]


# --------------------------------------------------------------------------- #
# contracts: empty / errors / validation
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_empty_upstream_is_an_empty_success(wire):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([]))

    result = await ConvexvalueEquityHistoricalFetcher.fetch_data(
        {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
    )

    assert result.result == []
    assert result.metadata == {"returned": 0}


@pytest.mark.anyio
async def test_error_envelope_raises(wire):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response({"Error Message": "Invalid API KEY."}))

    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
        )


@pytest.mark.anyio
async def test_non_array_body_raises(wire):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response({"oops": 1}))

    with pytest.raises(ConvexValueError, match="non-array payload"):
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
        )


@pytest.mark.anyio
async def test_malformed_rows_raise(wire):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response(["a string row", 42]))

    with pytest.raises(ConvexValueError, match="malformed row"):
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
        )


def test_blank_none_bool_and_int_symbols_are_rejected_with_zero_requests(wire):
    for bad in (None, "", "   ", True, False, 5, ["AAPL"]):
        with pytest.raises(ValidationError):
            ConvexvalueEquityHistoricalFetcher.transform_query({"symbol": bad})
    with pytest.raises(ValidationError):
        ConvexvalueEtfHistoricalFetcher.transform_query({"symbol": " "})
    with pytest.raises(ValidationError):
        ConvexvalueIndexHistoricalFetcher.transform_query({"symbol": 7})
    assert wire.requests == []


def test_comma_list_with_a_blank_item_is_rejected():
    with pytest.raises(ValidationError, match="blank"):
        ConvexvalueEquityHistoricalFetcher.transform_query({"symbol": "AAPL, ,SPY"})


def test_reversed_window_is_rejected_before_any_request():
    with pytest.raises(ValidationError, match="comes after"):
        ConvexvalueEquityHistoricalFetcher.transform_query({"symbol": "AAPL", "start_date": END, "end_date": START})
    with pytest.raises(ValidationError, match="comes after"):
        ConvexvalueEtfHistoricalFetcher.transform_query({"symbol": "SPY", "start_date": END, "end_date": START})
    with pytest.raises(ValidationError, match="comes after"):
        ConvexvalueIndexHistoricalFetcher.transform_query({"symbol": "^GSPC", "start_date": END, "end_date": START})


def test_adjustment_none_resolves_to_splits_only():
    assert ConvexvalueEquityHistoricalFetcher.transform_query({"symbol": "AAPL"}).adjustment == "splits_only"
    assert ConvexvalueEtfHistoricalFetcher.transform_query({"symbol": "SPY"}).adjustment == "splits_only"
    assert ConvexvalueIndexHistoricalFetcher.transform_query({"symbol": "^GSPC"}).adjustment == "splits_only"


def test_unsupported_adjustment_value_is_rejected():
    for bad in ("backward", "none", "splits"):
        with pytest.raises(ValidationError):
            ConvexvalueEquityHistoricalFetcher.transform_query({"symbol": "AAPL", "adjustment": bad})


# --------------------------------------------------------------------------- #
# partial-bar warning & metadata contract
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_last_partial_bar_warns_during_the_regular_session(wire, monkeypatch):
    # 2026-04-14 10:30 ET == 14:30 UTC (EDT): market open.
    freeze_now(monkeypatch, datetime(2026, 4, 14, 14, 30, tzinfo=timezone.utc))
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row(END)]))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
        )

    assert any(issubclass(w.category, OpenBBWarning) and "partial-session" in str(w.message) for w in caught)
    assert result.metadata == {"returned": 1}  # the warning is the official channel


@pytest.mark.anyio
async def test_no_warning_after_hours_or_for_an_older_last_bar(wire, monkeypatch):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row(END)]))

    # After the close (17:00 ET == 21:00 UTC): no warning.
    freeze_now(monkeypatch, datetime(2026, 4, 14, 21, 0, tzinfo=timezone.utc))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
        )
    assert not any(issubclass(w.category, OpenBBWarning) for w in caught)

    # During the session but with an older last bar: no warning.
    freeze_now(monkeypatch, datetime(2026, 4, 14, 14, 30, tzinfo=timezone.utc))
    wire.requests.clear()
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row(START)]))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await ConvexvalueEquityHistoricalFetcher.fetch_data(
            {"symbol": "AAPL", "interval": "1d", "start_date": START, "end_date": END}
        )
    assert not any(issubclass(w.category, OpenBBWarning) for w in caught)


def test_warn_helper_is_a_noop_for_an_empty_sequence():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        warn_if_last_bar_partial("AAPL", [])
    assert not caught


# --------------------------------------------------------------------------- #
# ETF & index fetchers share the contract
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_etf_historical_answers_through_the_same_endpoints(wire):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row(END, volume=100)]))

    result = await ConvexvalueEtfHistoricalFetcher.fetch_data(
        {"symbol": "spy", "interval": "1d", "start_date": START, "end_date": END}
    )

    assert wire.requests[0]["body"] == {"symbol": "SPY", "from": START, "to": END}
    row = result.result[0]
    assert row.symbol == "SPY"
    assert row.volume == 100  # the relaxed nullable int keeps the row when absent too
    assert row.source == "convexvalue"
    assert result.metadata == {"returned": 1}


@pytest.mark.anyio
async def test_etf_row_without_volume_survives(wire):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([eod_row(END, volume=None)]))

    row = (
        await ConvexvalueEtfHistoricalFetcher.fetch_data(
            {"symbol": "SPY", "interval": "1d", "start_date": START, "end_date": END}
        )
    ).result[0]

    assert row.volume is None


@pytest.mark.anyio
async def test_index_historical_answers_and_carries_the_extras(wire):
    wire.add(f"{STABLE}/historical-price-eod/full", json_response([{**eod_row(END), "symbol": "^GSPC"}]))

    result = await ConvexvalueIndexHistoricalFetcher.fetch_data(
        {"symbol": "^gspc", "interval": "1d", "start_date": START, "end_date": END}
    )

    assert wire.requests[0]["body"]["symbol"] == "^GSPC"
    row = result.result[0]
    assert row.symbol == "^GSPC"
    assert row.vwap == 9.5
    assert row.change_percent == pytest.approx(0.0621)
    assert row.source == "convexvalue"
    assert result.metadata == {"returned": 1}


@pytest.mark.anyio
async def test_index_intraday_maps_symbol_and_interval(wire):
    wire.add(f"{STABLE}/historical-chart/4hour", json_response([intraday_row("2026-04-13 09:30:00")]))

    rows = (
        await ConvexvalueIndexHistoricalFetcher.fetch_data(
            {"symbol": "^GSPC", "interval": "4h", "start_date": START, "end_date": END}
        )
    ).result

    assert wire.requests[0]["path"] == f"{STABLE}/historical-chart/4hour"
    assert wire.requests[0]["body"] == {"symbol": "^GSPC", "from": START, "to": END, "nonadjusted": False}
    assert rows[0].symbol == "^GSPC"
