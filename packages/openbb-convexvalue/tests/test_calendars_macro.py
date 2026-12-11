"""Calendars, macro indicators, risk premium and Treasury rates (FMP stable through CV).

Covered through the ``wire`` fixture (a mocked upstream recording every POST):
the <=7-day calendar segments with their page chains (a repeated page ends the
read), the wide treasury-rates table -> long yield-curve flattening with the
percent -> fraction conversion, the date-segmented indicator and treasury
series, every fetcher's field mapping, the default windows, and the
empty-result / error-payload / all-malformed contracts.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Callable

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.calendars_macro import (
    ConvexvalueEarningsCalendarFetcher,
    ConvexvalueEconomicCalendarFetcher,
    ConvexvalueEconomicIndicatorsFetcher,
    ConvexvalueRiskPremiumFetcher,
    ConvexvalueTreasuryRatesFetcher,
    ConvexvalueYieldCurveFetcher,
)
from pydantic import ValidationError

from .conftest import Wire, json_response

STABLE = "/api/data/fmp/stable"
EARNINGS_PATH = f"{STABLE}/earnings-calendar"
ECONOMIC_PATH = f"{STABLE}/economic-calendar"
RISK_PATH = f"{STABLE}/market-risk-premium"
INDICATORS_PATH = f"{STABLE}/economic-indicators"
TREASURY_PATH = f"{STABLE}/treasury-rates"

UTC_TODAY = "openbb_convexvalue.models.calendars_macro.utc_today"


def route_by_body(wire: Wire, path: str, respond: Callable[[dict[str, Any]], Any]) -> None:
    """Answer ``path`` from a function of the request's JSON body (segment/page dispatch)."""

    def handler(request: Any) -> Any:
        body = json.loads(request.content) if request.content else {}
        return json_response(respond(body))

    wire.add(path, handler)


def requests_for(wire: Wire, path: str) -> list[dict[str, Any]]:
    return [request for request in wire.requests if request["path"] == path]


def curve_row(day: str, rates: dict[str, float | None]) -> dict[str, Any]:
    """A treasury-rates wide row for *day* (percent points as FMP prints them)."""
    row: dict[str, Any] = {"date": day}
    for wide, value in rates.items():
        row[wide] = value
    return row


# --------------------------------------------------------------------------- #
# earnings calendar
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_earnings_calendar_reads_segments_and_pages(wire):
    """A 15-day window is three <=7-day segments; each segment pages until a repeated page."""
    segments = {
        "2026-01-01": [{"date": "2026-01-05", "symbol": "AAPL", "epsEstimated": 1.5}],
        "2026-01-08": [{"date": "2026-01-12", "symbol": "MSFT", "epsEstimated": 2.0}],
        "2026-01-15": [{"date": "2026-01-15", "symbol": "NVDA", "epsEstimated": 0.5}],
    }

    def respond(body: dict[str, Any]) -> list[dict[str, Any]]:
        return segments[body["from"]]

    route_by_body(wire, EARNINGS_PATH, respond)

    result = await ConvexvalueEarningsCalendarFetcher.fetch_data({"start_date": "2026-01-01", "end_date": "2026-01-15"})

    requests = requests_for(wire, EARNINGS_PATH)
    # Each segment is read once for page 0 and once more for the page that repeats it.
    assert len(requests) == 6
    assert requests[0]["body"] == {"from": "2026-01-01", "to": "2026-01-07", "page": 0}
    assert requests[1]["body"] == {"from": "2026-01-01", "to": "2026-01-07", "page": 1}
    assert requests[2]["body"] == {"from": "2026-01-08", "to": "2026-01-14", "page": 0}
    assert requests[4]["body"] == {"from": "2026-01-15", "to": "2026-01-15", "page": 0}
    assert [(record.report_date, record.symbol) for record in result.result] == [
        (date(2026, 1, 5), "AAPL"),
        (date(2026, 1, 12), "MSFT"),
        (date(2026, 1, 15), "NVDA"),
    ]
    assert result.metadata["returned"] == 3
    assert result.metadata["truncated"] is False


@pytest.mark.anyio
async def test_earnings_calendar_maps_fields_sorts_and_dedupes(wire):
    """FMP cells map onto the standard model; a repeated (day, symbol) row and an out-of-window
    row are dropped; the kept rows sort by report date ascending with missing figures as None."""
    wire.add(
        EARNINGS_PATH,
        json_response(
            [
                {
                    "date": "2026-02-20 06:00:00",
                    "symbol": "MSFT",
                    "epsEstimated": 2.0,
                    "epsActual": 2.1,
                    "revenueEstimated": 60000000000,
                    "revenueActual": 61000000000,
                    "lastUpdated": "2026-02-21",
                },
                {"date": "2026-02-18", "symbol": "AAPL", "epsEstimated": 1.5},
                {"date": "2026-02-18", "symbol": "AAPL"},  # repeat of the row above
                {"date": "2026-02-25", "symbol": "NVDA", "epsEstimated": 0.5},  # outside the window
                {"date": "2026-02-19", "symbol": "NVDA"},  # no figure survives: figures are None
                {"symbol": "BAD"},  # no date: malformed
            ]
        ),
    )

    result = await ConvexvalueEarningsCalendarFetcher.fetch_data({"start_date": "2026-02-17", "end_date": "2026-02-21"})

    assert [(record.report_date, record.symbol) for record in result.result] == [
        (date(2026, 2, 18), "AAPL"),
        (date(2026, 2, 19), "NVDA"),
        (date(2026, 2, 20), "MSFT"),
    ]
    msft = result.result[2]
    assert msft.eps_consensus == msft.eps_estimated == 2.0
    assert msft.eps_actual == 2.1
    assert msft.revenue_estimated == 60000000000
    assert msft.revenue_actual == 61000000000
    assert msft.last_updated == date(2026, 2, 21)
    assert msft.eps_previous is None
    nvda = result.result[1]
    assert nvda.eps_consensus is None
    assert nvda.name is None
    assert result.metadata == {"returned": 3, "total": 3, "truncated": False, "source": "convexvalue"}


@pytest.mark.anyio
async def test_earnings_calendar_filters_by_symbol_and_limit(wire):
    """``symbol`` travels as the FMP class-share form and filters locally; ``limit`` truncates."""
    wire.add(
        EARNINGS_PATH,
        json_response(
            [
                {"date": "2026-03-02", "symbol": "BRK-B", "epsEstimated": 4.0},
                {"date": "2026-03-03", "symbol": "AAPL", "epsEstimated": 1.5},
            ]
        ),
    )

    result = await ConvexvalueEarningsCalendarFetcher.fetch_data(
        {"start_date": "2026-03-01", "end_date": "2026-03-05", "symbol": "brk.b", "limit": 3}
    )
    assert [record.symbol for record in result.result] == ["BRK-B"]
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_earnings_calendar_default_window_is_the_coming_week(wire, monkeypatch):
    monkeypatch.setattr(UTC_TODAY, lambda: date(2026, 8, 1))
    wire.add(EARNINGS_PATH, json_response([]))

    result = await ConvexvalueEarningsCalendarFetcher.fetch_data({})

    assert requests_for(wire, EARNINGS_PATH)[0]["body"] == {
        "from": "2026-08-01",
        "to": "2026-08-07",
        "page": 0,
    }
    assert result.result == []


@pytest.mark.anyio
async def test_earnings_calendar_empty_error_and_all_malformed(wire):
    wire.add(EARNINGS_PATH, json_response([]))
    empty = await ConvexvalueEarningsCalendarFetcher.fetch_data({"start_date": "2026-04-01", "end_date": "2026-04-10"})
    assert empty.result == []
    assert empty.metadata["truncated"] is False

    wire.add(EARNINGS_PATH, json_response({"Error Message": "Invalid API KEY. Use your API key."}))
    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueEarningsCalendarFetcher.fetch_data({"start_date": "2026-04-01", "end_date": "2026-04-10"})

    wire.add(EARNINGS_PATH, json_response([{"nope": 1}, {"also_bad": 2}]))
    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueEarningsCalendarFetcher.fetch_data({"start_date": "2026-04-01", "end_date": "2026-04-10"})


def test_earnings_calendar_rejects_a_reversed_window():
    with pytest.raises(ValidationError, match="after end_date"):
        ConvexvalueEarningsCalendarFetcher.transform_query({"start_date": "2026-05-02", "end_date": "2026-05-01"})


# --------------------------------------------------------------------------- #
# economic calendar
# --------------------------------------------------------------------------- #


def econ_event(day: str, event: str, country: str = "United States", impact: str = "High") -> dict[str, Any]:
    return {"date": day, "event": event, "country": country, "impact": impact, "currency": "USD"}


@pytest.mark.anyio
async def test_economic_calendar_reads_segments_and_stops_at_a_repeated_page(wire):
    """The economic-calendar endpoint ignores ``page`` and answers every request with the same
    rows: the repeat ends the segment's page chain and the merge collapses the repeats."""
    events = [
        econ_event("2026-01-05 13:30:00", "CPI y/y"),
        econ_event("2026-01-12 13:30:00", "Core CPI m/m"),
    ]

    def respond(_body: dict[str, Any]) -> list[dict[str, Any]]:
        return events

    route_by_body(wire, ECONOMIC_PATH, respond)

    result = await ConvexvalueEconomicCalendarFetcher.fetch_data({"start_date": "2026-01-01", "end_date": "2026-01-15"})

    requests = requests_for(wire, ECONOMIC_PATH)
    assert len(requests) == 6  # three segments, two requests each (page 0 + the repeated page)
    assert requests[0]["body"] == {"from": "2026-01-01", "to": "2026-01-07", "page": 0}
    assert requests[2]["body"] == {"from": "2026-01-08", "to": "2026-01-14", "page": 0}
    assert requests[4]["body"] == {"from": "2026-01-15", "to": "2026-01-15", "page": 0}
    assert len(result.result) == 2
    assert result.result[0].date == datetime(2026, 1, 5, 13, 30, tzinfo=result.result[0].date.tzinfo)
    assert result.result[0].date.utcoffset() is not None  # the naive FMP stamp is read as UTC


@pytest.mark.anyio
async def test_economic_calendar_maps_fields(wire):
    """``estimate`` -> ``consensus``, ``impact`` -> ``importance``, ``changePercent`` -> fraction;
    a real ``0`` actual is data; numeric-ish texts ride through consensus/previous as given."""
    wire.add(
        ECONOMIC_PATH,
        json_response(
            [
                {
                    "date": "2026-02-18 13:30:00",
                    "event": "CPI y/y",
                    "country": "United States",
                    "impact": "High",
                    "estimate": 2.9,
                    "previous": 3.0,
                    "actual": 0,
                    "change": -0.1,
                    "changePercent": -3.33,
                    "currency": "USD",
                    "unit": "%",
                },
                {
                    "date": "2026-02-19",
                    "event": "Holiday",
                    "country": "Japan",
                    "impact": None,
                    "estimate": "N/A",
                    "previous": "",
                },
            ]
        ),
    )

    result = await ConvexvalueEconomicCalendarFetcher.fetch_data({"start_date": "2026-02-18", "end_date": "2026-02-19"})

    cpi = result.result[0]
    assert cpi.importance == "High"
    assert cpi.consensus == 2.9
    assert cpi.previous == 3.0
    assert cpi.actual == 0  # a real 0 is a value, never a missing cell
    assert cpi.change == -0.1
    assert cpi.change_percent == pytest.approx(-0.0333)
    assert cpi.source == "convexvalue"
    holiday = result.result[1]
    assert holiday.importance is None
    assert holiday.consensus is None
    assert holiday.previous is None
    assert holiday.date == datetime(2026, 2, 19, 0, 0, tzinfo=holiday.date.tzinfo)


@pytest.mark.anyio
async def test_economic_calendar_country_and_impact_filters(wire):
    """``country`` rides upstream and filters locally (case-insensitive); ``impact`` filters locally."""
    wire.add(
        ECONOMIC_PATH,
        json_response(
            [
                econ_event("2026-03-02 13:30:00", "CPI y/y", country="United States", impact="High"),
                econ_event("2026-03-02 09:00:00", "Flash PMI", country="Euro Area", impact="Medium"),
                econ_event("2026-03-03 13:30:00", "Core CPI m/m", country="United States", impact="Medium"),
            ]
        ),
    )

    result = await ConvexvalueEconomicCalendarFetcher.fetch_data(
        {"start_date": "2026-03-01", "end_date": "2026-03-05", "country": "united states", "impact": "high"}
    )

    assert [record.event for record in result.result] == ["CPI y/y"]
    body = requests_for(wire, ECONOMIC_PATH)[0]["body"]
    assert body["country"] == "united states"
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_economic_calendar_default_window_is_the_last_week(wire, monkeypatch):
    monkeypatch.setattr(UTC_TODAY, lambda: date(2026, 8, 1))
    wire.add(ECONOMIC_PATH, json_response([]))

    result = await ConvexvalueEconomicCalendarFetcher.fetch_data({})

    assert requests_for(wire, ECONOMIC_PATH)[0]["body"]["from"] == "2026-07-26"
    assert requests_for(wire, ECONOMIC_PATH)[0]["body"]["to"] == "2026-08-01"
    assert result.result == []


@pytest.mark.anyio
async def test_economic_calendar_empty_error_and_all_malformed(wire):
    wire.add(ECONOMIC_PATH, json_response([]))
    empty = await ConvexvalueEconomicCalendarFetcher.fetch_data({"start_date": "2026-04-01", "end_date": "2026-04-10"})
    assert empty.result == []

    wire.add(ECONOMIC_PATH, json_response("an error string from the proxy"))
    with pytest.raises(ConvexValueError, match="error payload"):
        await ConvexvalueEconomicCalendarFetcher.fetch_data({"start_date": "2026-04-01", "end_date": "2026-04-10"})

    wire.add(ECONOMIC_PATH, json_response([{"event": "undated"}, {"also": "no date"}]))
    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueEconomicCalendarFetcher.fetch_data({"start_date": "2026-04-01", "end_date": "2026-04-10"})


# --------------------------------------------------------------------------- #
# risk premium
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_risk_premium_maps_filters_and_keeps_zero(wire):
    """One snapshot request; country filters case-insensitively; a real ``0`` country premium is
    data while a negative or garbage total premium reads as None (the standard fields are
    PositiveFloat / NonNegativeFloat); a row without a country is malformed."""
    wire.add(
        RISK_PATH,
        json_response(
            [
                {
                    "country": "United States",
                    "continent": "North America",
                    "totalEquityRiskPremium": 4.6,
                    "countryRiskPremium": 0,
                },
                {"country": "Brazil", "continent": "South America", "totalEquityRiskPremium": 6.2},
                {"country": "Japan", "continent": "Asia", "totalEquityRiskPremium": -1.0, "countryRiskPremium": "N/A"},
                {"continent": "Nowhere", "totalEquityRiskPremium": 1.0},  # no country: malformed
            ]
        ),
    )

    result = await ConvexvalueRiskPremiumFetcher.fetch_data({"country": "BRAZIL"})

    assert requests_for(wire, RISK_PATH)[0]["body"] == {}
    assert len(result.result) == 1
    row = result.result[0]
    assert row.country == "Brazil"
    assert row.continent == "South America"
    assert row.total_equity_risk_premium == 6.2
    assert row.country_risk_premium is None
    assert result.metadata == {"returned": 1, "total": 1, "truncated": False, "source": "convexvalue"}

    # Without the filter every valid row comes back, sorted by country, with the zero kept.
    full = await ConvexvalueRiskPremiumFetcher.fetch_data({})
    assert [record.country for record in full.result] == ["Brazil", "Japan", "United States"]
    us = full.result[2]
    assert us.country_risk_premium == 0
    japan = full.result[1]
    assert japan.total_equity_risk_premium is None  # a negative total would fail PositiveFloat
    assert japan.country_risk_premium is None

    limited = await ConvexvalueRiskPremiumFetcher.fetch_data({"limit": 1})
    assert [record.country for record in limited.result] == ["Brazil"]
    assert limited.metadata["truncated"] is True


@pytest.mark.anyio
async def test_risk_premium_empty_and_errors(wire):
    wire.add(RISK_PATH, json_response([]))
    empty = await ConvexvalueRiskPremiumFetcher.fetch_data({})
    assert empty.result == []

    wire.add(RISK_PATH, json_response([{"Error Message": "Invalid API KEY"}]))
    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueRiskPremiumFetcher.fetch_data({})

    wire.add(RISK_PATH, json_response([{"continent": "no country"}]))
    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueRiskPremiumFetcher.fetch_data({})


# --------------------------------------------------------------------------- #
# economic indicators
# --------------------------------------------------------------------------- #


def indicator_row(day: str, value: Any, name: str = "CPI") -> dict[str, Any]:
    return {"name": name, "date": day, "value": value}


@pytest.mark.anyio
async def test_economic_indicators_without_dates_reads_the_latest_stretch(wire):
    """No dates: one request carrying the series ``name``; observations are de-duplicated,
    sorted ascending, the US country is stamped, and missing/garbage values read as None."""
    wire.add(
        INDICATORS_PATH,
        json_response(
            [
                indicator_row("2026-06-01", 322.1),
                indicator_row("2026-07-01", 0),  # a real 0 is a value
                indicator_row("2026-07-01", 999.0),  # repeat of the day above
                indicator_row("2026-08-01", "NaN"),  # not finite: None
                {"date": "2026-09-01", "value": 1.0},  # no series name: malformed
            ]
        ),
    )

    result = await ConvexvalueEconomicIndicatorsFetcher.fetch_data({"symbol": " CPI "})

    assert requests_for(wire, INDICATORS_PATH)[0]["body"] == {"name": "CPI"}
    assert [(record.date, record.value) for record in result.result] == [
        (date(2026, 6, 1), 322.1),
        (date(2026, 7, 1), 0.0),
        (date(2026, 8, 1), None),
    ]
    first = result.result[0]
    assert first.symbol == "CPI"
    assert first.country == "US"
    assert result.metadata == {"returned": 3, "total": 3, "truncated": False, "source": "convexvalue"}


@pytest.mark.anyio
async def test_economic_indicators_window_segments_and_local_bounds(wire):
    """A 380-day window is two <=360-day segments; rows outside the requested window drop."""
    segments = {
        "2025-01-01": [indicator_row("2025-06-30", 320.0), indicator_row("2025-07-01", 320.5)],
        "2025-12-27": [
            indicator_row("2026-01-14", 321.0),
            indicator_row("2026-02-01", 322.0),  # upstream overrun: outside the window
        ],
    }

    def respond(body: dict[str, Any]) -> list[dict[str, Any]]:
        return segments[body["from"]]

    route_by_body(wire, INDICATORS_PATH, respond)

    result = await ConvexvalueEconomicIndicatorsFetcher.fetch_data(
        {"symbol": "CPI", "start_date": "2025-01-01", "end_date": "2026-01-15"}
    )

    requests = requests_for(wire, INDICATORS_PATH)
    assert len(requests) == 2
    assert requests[0]["body"] == {"name": "CPI", "from": "2025-01-01", "to": "2025-12-26"}
    assert requests[1]["body"] == {"name": "CPI", "from": "2025-12-27", "to": "2026-01-15"}
    assert [record.date for record in result.result] == [
        date(2025, 6, 30),
        date(2025, 7, 1),
        date(2026, 1, 14),
    ]


@pytest.mark.anyio
async def test_economic_indicators_parameter_validation_before_any_request(wire):
    with pytest.raises(ValidationError, match="frequency"):
        ConvexvalueEconomicIndicatorsFetcher.transform_query({"symbol": "CPI", "frequency": "month"})
    with pytest.raises(ValidationError, match="US"):
        ConvexvalueEconomicIndicatorsFetcher.transform_query({"symbol": "CPI", "country": "China"})
    with pytest.raises(ValidationError, match="symbol"):
        ConvexvalueEconomicIndicatorsFetcher.transform_query({"symbol": "  "})
    assert wire.requests == []


@pytest.mark.anyio
async def test_economic_indicators_empty_and_errors(wire):
    wire.add(INDICATORS_PATH, json_response([]))
    empty = await ConvexvalueEconomicIndicatorsFetcher.fetch_data({"symbol": "CPI"})
    assert empty.result == []

    wire.add(INDICATORS_PATH, json_response({"status": "ERROR", "errorMessage": "quota exceeded"}))
    with pytest.raises(ConvexValueError, match="quota exceeded"):
        await ConvexvalueEconomicIndicatorsFetcher.fetch_data({"symbol": "CPI"})

    wire.add(INDICATORS_PATH, json_response([{"name": "CPI", "no_date": True}]))
    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueEconomicIndicatorsFetcher.fetch_data({"symbol": "CPI"})


# --------------------------------------------------------------------------- #
# treasury rates
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_treasury_rates_segments_dedupe_and_convert_percent_to_fraction(wire):
    """A 150-day window is two <=90-day segments; percent points arrive as fractions; the shared
    segment-boundary day is one observation; rows outside the window drop; sort is date ascending."""
    segments = {
        "2026-01-01": [
            curve_row("2026-03-31", {"month1": 4.3, "month3": 0, "year30": "5.1"}),
            curve_row("2026-04-01", {"month1": 4.35}),  # the boundary day answered by both segments
        ],
        "2026-04-01": [
            curve_row("2026-04-01", {"month1": 4.35}),
            curve_row("2026-05-28", {"month1": None, "year10": 4.5}),
            curve_row("2026-06-15", {"month1": 4.4}),  # outside the window
        ],
    }

    def respond(body: dict[str, Any]) -> list[dict[str, Any]]:
        return segments[body["from"]]

    route_by_body(wire, TREASURY_PATH, respond)

    result = await ConvexvalueTreasuryRatesFetcher.fetch_data({"start_date": "2026-01-01", "end_date": "2026-05-30"})

    requests = requests_for(wire, TREASURY_PATH)
    assert len(requests) == 2
    assert requests[0]["body"] == {"from": "2026-01-01", "to": "2026-03-31"}
    assert requests[1]["body"] == {"from": "2026-04-01", "to": "2026-05-30"}
    assert [record.date for record in result.result] == [
        date(2026, 3, 31),
        date(2026, 4, 1),
        date(2026, 5, 28),
    ]
    first = result.result[0]
    assert first.month_1 == pytest.approx(0.043)
    assert first.month_3 == 0.0  # a real 0 converts to 0.0, never None
    assert first.year_30 == pytest.approx(0.051)
    assert first.month_2 is None
    last = result.result[2]
    assert last.month_1 is None
    assert last.year_10 == pytest.approx(0.045)


@pytest.mark.anyio
async def test_treasury_rates_default_window_is_90_days(wire, monkeypatch):
    monkeypatch.setattr(UTC_TODAY, lambda: date(2026, 8, 1))
    wire.add(TREASURY_PATH, json_response([curve_row("2026-07-31", {"month1": 4.2})]))

    result = await ConvexvalueTreasuryRatesFetcher.fetch_data({})

    requests = requests_for(wire, TREASURY_PATH)
    assert len(requests) == 1
    assert requests[0]["body"] == {"from": "2026-05-04", "to": "2026-08-01"}
    assert result.result[0].month_1 == pytest.approx(0.042)


@pytest.mark.anyio
async def test_treasury_rates_empty_error_and_reversed_window(wire):
    wire.add(TREASURY_PATH, json_response([]))
    empty = await ConvexvalueTreasuryRatesFetcher.fetch_data({"start_date": "2026-01-01", "end_date": "2026-02-01"})
    assert empty.result == []

    wire.add(TREASURY_PATH, json_response({"Error Message": "Invalid API KEY"}))
    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueTreasuryRatesFetcher.fetch_data({"start_date": "2026-01-01", "end_date": "2026-02-01"})

    with pytest.raises(ValidationError, match="after end_date"):
        ConvexvalueTreasuryRatesFetcher.transform_query({"start_date": "2026-02-02", "end_date": "2026-02-01"})


# --------------------------------------------------------------------------- #
# yield curve
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_yield_curve_without_date_takes_the_latest_day_and_flattens(wire):
    """No date: one snapshot request; the newest wide row becomes the long table in maturity
    order with fractions and the computed maturity in years."""
    wire.add(
        TREASURY_PATH,
        json_response(
            [
                curve_row("2026-06-10", {"month1": 4.1, "month6": 4.3, "year10": 4.4}),
                curve_row("2026-06-11", {"month1": 4.2, "month6": 4.35, "year10": 4.45, "year30": None}),
            ]
        ),
    )

    result = await ConvexvalueYieldCurveFetcher.fetch_data({})

    assert requests_for(wire, TREASURY_PATH)[0]["body"] == {}
    assert len(result.result) == 12
    assert [record.maturity for record in result.result] == [
        "month_1",
        "month_2",
        "month_3",
        "month_6",
        "year_1",
        "year_2",
        "year_3",
        "year_5",
        "year_7",
        "year_10",
        "year_20",
        "year_30",
    ]
    assert all(record.date == date(2026, 6, 11) for record in result.result)
    by_maturity = {record.maturity: record for record in result.result}
    assert by_maturity["month_1"].rate == pytest.approx(0.042)
    assert by_maturity["month_6"].rate == pytest.approx(0.0435)
    assert by_maturity["year_10"].rate == pytest.approx(0.0445)
    assert by_maturity["year_30"].rate is None
    assert by_maturity["month_6"].maturity_years == pytest.approx(0.5)
    assert by_maturity["year_10"].maturity_years == 10.0


@pytest.mark.anyio
async def test_yield_curve_requested_date_searches_backwards(wire):
    """A slice holding only days after the requested date proves nothing about older days: the
    search reads the next older <=30-day slice, whose latest observation becomes the curve."""

    def respond(body: dict[str, Any]) -> list[dict[str, Any]]:
        if body["from"] == "2026-05-17":
            return [curve_row("2026-06-20", {"month1": 4.5})]  # only days after the request
        return [curve_row("2026-05-08", {"month1": 4.0, "year10": 4.1}), curve_row("2026-05-15", {"month1": 4.1})]

    route_by_body(wire, TREASURY_PATH, respond)

    result = await ConvexvalueYieldCurveFetcher.fetch_data({"date": "2026-06-15"})

    requests = requests_for(wire, TREASURY_PATH)
    assert len(requests) == 2
    assert requests[0]["body"] == {"from": "2026-05-17", "to": "2026-06-15"}
    assert requests[1]["body"] == {"from": "2026-04-17", "to": "2026-05-16"}
    assert {record.date for record in result.result} == {date(2026, 5, 15)}
    month_1 = next(record for record in result.result if record.maturity == "month_1")
    assert month_1.rate == pytest.approx(0.041)


@pytest.mark.anyio
async def test_yield_curve_multiple_dates_answer_one_curve_each(wire):
    curves = {
        date(2026, 6, 3): curve_row("2026-06-03", {"month1": 4.2}),
        date(2026, 5, 20): curve_row("2026-05-20", {"month1": 4.0}),
        date(2026, 4, 1): curve_row("2026-04-01", {"month1": 3.9}),
    }

    def respond(body: dict[str, Any]) -> list[dict[str, Any]]:
        lo, hi = date.fromisoformat(body["from"]), date.fromisoformat(body["to"])
        return [row for observed, row in curves.items() if lo <= observed <= hi]

    route_by_body(wire, TREASURY_PATH, respond)

    result = await ConvexvalueYieldCurveFetcher.fetch_data({"date": "2026-06-05,2026-05-20,2026-04-01"})

    days = sorted({record.date for record in result.result})
    assert days == [date(2026, 4, 1), date(2026, 5, 20), date(2026, 6, 3)]
    rates = {record.date: record.rate for record in result.result if record.maturity == "month_1"}
    assert rates == {
        date(2026, 4, 1): pytest.approx(0.039),
        date(2026, 5, 20): pytest.approx(0.04),
        date(2026, 6, 3): pytest.approx(0.042),
    }


@pytest.mark.anyio
async def test_yield_curve_empty_and_errors(wire):
    wire.add(TREASURY_PATH, json_response([]))
    empty = await ConvexvalueYieldCurveFetcher.fetch_data({})
    assert empty.result == []

    wire.add(TREASURY_PATH, json_response({"Error Message": "quota exceeded"}))
    with pytest.raises(ConvexValueError, match="quota exceeded"):
        await ConvexvalueYieldCurveFetcher.fetch_data({})

    # A requested date with no observation inside the 90-day search span is an empty success.
    wire.add(TREASURY_PATH, json_response([]))
    none_found = await ConvexvalueYieldCurveFetcher.fetch_data({"date": "2026-06-15"})
    assert none_found.result == []

    with pytest.raises(ValidationError):
        ConvexvalueYieldCurveFetcher.transform_query({"date": "not-a-date"})


def test_yield_curve_meta_and_curves_round_trip():
    """The model type is the official subclass (``rate`` added, ``maturity_years`` computed)."""
    from openbb_core.provider.standard_models.yield_curve import YieldCurveData

    assert issubclass(ConvexvalueYieldCurveFetcher.return_type.__args__[0], YieldCurveData)
