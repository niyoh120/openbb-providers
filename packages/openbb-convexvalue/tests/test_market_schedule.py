"""Market hours and holiday calendars through CV.

Covered through the ``wire`` fixture (a mocked upstream recording every POST):
the exchange/all-exchanges endpoint selection, the timestamp handling (bool
rejected, blank string -> absent, digit strings travel as epochs), the
holiday window mapping (``start_date``/``end_date`` -> ``from``/``to``, the
reversed window rejected before any request), the field mappings and the
shared boundaries (empty list = empty success; error payload / malformed
body / rows that all fail normalization = ``ConvexValueError``).
"""

from __future__ import annotations

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.market_schedule import (
    ConvexvalueMarketHolidaysFetcher,
    ConvexvalueMarketHoursFetcher,
)
from pydantic import ValidationError

from .conftest import json_response

STABLE = "/api/data/fmp/stable"
HOURS_PATH = f"{STABLE}/exchange-market-hours"
ALL_HOURS_PATH = f"{STABLE}/all-exchange-market-hours"
HOLIDAYS_PATH = f"{STABLE}/holidays-by-exchange"


def _hours_row(exchange: str, name: str, open_flag: str | bool = True) -> dict:
    return {
        "exchange": exchange,
        "name": name,
        "openingHour": "09:30",
        "closingHour": "16:00",
        "timezone": "America/New_York",
        "isMarketOpen": open_flag,
    }


def _holiday_row(day: str, name: str, closed: str | bool = True) -> dict:
    return {
        "exchange": "NASDAQ",
        "date": day,
        "name": name,
        "isClosed": closed,
        "adjOpenTime": "NA",
        "adjCloseTime": "11:00",
    }


# --------------------------------------------------------------------------- #
# market hours (exchange-market-hours | all-exchange-market-hours)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_hours_with_an_exchange_hits_the_single_endpoint(wire):
    wire.add(HOURS_PATH, json_response([_hours_row("NASDAQ", "Nasdaq Stock Market", False)]))

    result = await ConvexvalueMarketHoursFetcher.fetch_data({"exchange": " nasdaq "})

    assert wire.requests[0]["path"] == HOURS_PATH
    assert wire.requests[0]["body"] == {"exchange": "NASDAQ"}
    record = result.result[0]
    assert record.source == "convexvalue"
    assert record.exchange == "NASDAQ"
    assert record.name == "Nasdaq Stock Market"
    assert record.opening_hour == "09:30"
    assert record.closing_hour == "16:00"
    assert record.timezone == "America/New_York"
    # a real False survives; the row is a value, not an absence
    assert record.is_market_open is False


@pytest.mark.anyio
async def test_hours_without_an_exchange_hits_the_all_endpoint_and_sorts(wire):
    wire.add(
        ALL_HOURS_PATH,
        json_response(
            [
                _hours_row("NASDAQ", "Nasdaq Stock Market"),
                _hours_row("NYSE", "New York Stock Exchange"),
                _hours_row("AMEX", "NYSE MKT"),
            ]
        ),
    )

    result = await ConvexvalueMarketHoursFetcher.fetch_data({})

    assert wire.requests[0]["path"] == ALL_HOURS_PATH
    assert wire.requests[0]["body"] == {}
    assert [record.exchange for record in result.result] == ["AMEX", "NASDAQ", "NYSE"]
    assert result.metadata["source"] == "convexvalue"


@pytest.mark.anyio
async def test_hours_int_timestamp_travels_verbatim(wire):
    wire.add(HOURS_PATH, json_response([_hours_row("NASDAQ", "Nasdaq Stock Market")]))

    await ConvexvalueMarketHoursFetcher.fetch_data({"exchange": "NASDAQ", "timestamp": 1758000000})

    assert wire.requests[0]["body"] == {"exchange": "NASDAQ", "timestamp": 1758000000}


@pytest.mark.anyio
async def test_hours_epoch_like_string_travels_as_int_and_text_verbatim(wire):
    wire.add(HOURS_PATH, json_response([]))
    wire.add(ALL_HOURS_PATH, json_response([]))

    await ConvexvalueMarketHoursFetcher.fetch_data({"timestamp": "1758000000"})
    await ConvexvalueMarketHoursFetcher.fetch_data({"timestamp": "2026-04-29T09:30"})

    assert wire.requests[0]["body"] == {"timestamp": 1758000000}
    assert wire.requests[1]["body"] == {"timestamp": "2026-04-29T09:30"}


@pytest.mark.anyio
async def test_hours_blank_timestamp_is_absent_and_bool_is_rejected(wire):
    wire.add(ALL_HOURS_PATH, json_response([]))

    await ConvexvalueMarketHoursFetcher.fetch_data({"timestamp": "   "})

    assert wire.requests[0]["body"] == {}
    with pytest.raises(ValidationError, match="timestamp"):
        ConvexvalueMarketHoursFetcher.transform_query({"timestamp": True})
    with pytest.raises(ValidationError, match="timestamp"):
        ConvexvalueMarketHoursFetcher.transform_query({"timestamp": 1.5})
    with pytest.raises(ValidationError, match="exchange"):
        ConvexvalueMarketHoursFetcher.transform_query({"exchange": True})


@pytest.mark.anyio
async def test_hours_missing_flag_and_missing_hours_read_null(wire):
    row = _hours_row("SIX", "SIX Swiss Exchange", open_flag="NA")
    row["openingHour"] = ""
    wire.add(HOURS_PATH, json_response([row]))

    result = await ConvexvalueMarketHoursFetcher.fetch_data({"exchange": "SIX"})

    assert result.result[0].is_market_open is None
    assert result.result[0].opening_hour is None


def test_hours_whitespace_only_exchange_is_absent_not_a_name():
    query = ConvexvalueMarketHoursFetcher.transform_query({"exchange": "   "})
    assert query.exchange is None


def test_exchange_rejects_int_bool_with_the_quoting_hint_and_zero_requests(wire):
    """Strict str-only exchange (see ``strict_text``): the CLI's typed bare
    token must be quoted, never stringified — on either market-schedule read."""
    for fetcher in (ConvexvalueMarketHoursFetcher, ConvexvalueMarketHolidaysFetcher):
        for bad in (1067983, 5, True, False):
            with pytest.raises(ValidationError, match="quote pure digits"):
                fetcher.transform_query({"exchange": bad})
    assert wire.requests == []


# --------------------------------------------------------------------------- #
# market holidays (holidays-by-exchange)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_holidays_maps_the_row_and_sorts_by_date(wire):
    wire.add(
        HOLIDAYS_PATH,
        json_response(
            [
                _holiday_row("2026-12-25", "Christmas Day"),
                _holiday_row("2026-01-01", "New Year's Day"),
                _holiday_row("2026-07-03", "Early close", closed=False),
            ]
        ),
    )

    result = await ConvexvalueMarketHolidaysFetcher.fetch_data({"exchange": "nasdaq"})

    assert wire.requests[0]["path"] == HOLIDAYS_PATH
    assert wire.requests[0]["body"] == {"exchange": "NASDAQ"}
    assert [record.name for record in result.result] == ["New Year's Day", "Early close", "Christmas Day"]
    new_year = result.result[0]
    assert new_year.source == "convexvalue"
    assert new_year.exchange == "NASDAQ"
    assert new_year.is_closed is True
    assert new_year.adj_close_time == "11:00"
    assert new_year.adj_open_time is None  # "NA" reads as null
    early_close = result.result[1]
    assert early_close.is_closed is False  # a real False survives


@pytest.mark.anyio
async def test_holidays_window_travels_as_from_to_and_limit_truncates(wire):
    rows = [_holiday_row(f"2026-0{month}-15", f"Holiday {month}") for month in range(1, 7)]
    wire.add(HOLIDAYS_PATH, json_response(rows))

    result = await ConvexvalueMarketHolidaysFetcher.fetch_data(
        {
            "exchange": "NASDAQ",
            "start_date": "2026-01-01",
            "end_date": "2026-06-30",
            "limit": 3,
        }
    )

    assert wire.requests[0]["body"] == {"exchange": "NASDAQ", "from": "2026-01-01", "to": "2026-06-30"}
    assert [record.name for record in result.result] == ["Holiday 1", "Holiday 2", "Holiday 3"]
    assert result.metadata["total"] == 6
    assert result.metadata["truncated"] is True


def test_holidays_rejects_a_reversed_window_before_any_request():
    with pytest.raises(ValidationError, match="after end_date"):
        ConvexvalueMarketHolidaysFetcher.transform_query(
            {
                "exchange": "NASDAQ",
                "start_date": "2026-06-30",
                "end_date": "2026-01-01",
            }
        )


def test_holidays_requires_a_non_blank_exchange():
    with pytest.raises(ValidationError, match="exchange"):
        ConvexvalueMarketHolidaysFetcher.transform_query({})
    with pytest.raises(ValidationError, match="exchange"):
        ConvexvalueMarketHolidaysFetcher.transform_query({"exchange": "  "})


# --------------------------------------------------------------------------- #
# shared boundaries: empty success / error payload / all-malformed
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_hours_empty_error_and_all_malformed(wire):
    wire.add(HOURS_PATH, json_response([]))
    empty = await ConvexvalueMarketHoursFetcher.fetch_data({"exchange": "NASDAQ"})
    assert empty.result == []

    wire.add(HOURS_PATH, json_response({"Error Message": "Invalid API KEY. Use your API key."}))
    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueMarketHoursFetcher.fetch_data({"exchange": "NASDAQ"})

    wire.add(HOURS_PATH, json_response([{"isMarketOpen": {"deep": True}}]))
    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueMarketHoursFetcher.fetch_data({"exchange": "NASDAQ"})


@pytest.mark.anyio
async def test_holidays_empty_error_and_malformed_body(wire):
    wire.add(HOLIDAYS_PATH, json_response([]))
    empty = await ConvexvalueMarketHolidaysFetcher.fetch_data({"exchange": "NASDAQ"})
    assert empty.result == []

    wire.add(HOLIDAYS_PATH, json_response({"Error Message": "Invalid API KEY. Use your API key."}))
    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueMarketHolidaysFetcher.fetch_data({"exchange": "NASDAQ"})

    wire.add(HOLIDAYS_PATH, json_response({"unexpected": "object"}))
    with pytest.raises(ConvexValueError, match="non-array"):
        await ConvexvalueMarketHolidaysFetcher.fetch_data({"exchange": "NASDAQ"})
