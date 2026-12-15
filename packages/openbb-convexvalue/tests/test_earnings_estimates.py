"""Historical EPS, earnings-call transcripts and analyst estimates (FMP stable through CV).

Covered through the ``wire`` fixture (a mocked upstream recording every POST):
the ``earnings`` mapping/disclosure filter/paging, the transcript's direct vs.
directory resolution and malformed-answer errors, the 22-field
``analyst-estimates`` alias mapping, and the empty/error-payload contracts of
the shared reader.
"""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models import earnings_estimates
from openbb_convexvalue.models.earnings_estimates import (
    ConvexvalueAnalystEstimatesFetcher,
    ConvexvalueAnalystEstimatesQueryParams,
    ConvexvalueEarningsTranscriptFetcher,
    ConvexvalueForwardEbitdaEstimatesFetcher,
    ConvexvalueForwardEpsEstimatesFetcher,
    ConvexvalueForwardSalesEstimatesFetcher,
    ConvexvalueHistoricalEpsFetcher,
    ConvexvalueHistoricalEpsQueryParams,
)
from pydantic import ValidationError

from .conftest import json_response

EPS_PATH = "/api/data/fmp/stable/earnings"
TRANSCRIPT_PATH = "/api/data/fmp/stable/earning-call-transcript"
TRANSCRIPT_DATES_PATH = "/api/data/fmp/stable/earning-call-transcript-dates"
ESTIMATES_PATH = "/api/data/fmp/stable/analyst-estimates"


def test_historical_eps_query_defaults():
    query = ConvexvalueHistoricalEpsQueryParams.model_validate({"symbol": "aapl"})
    assert query.symbol == "AAPL"
    assert query.limit is None
    with pytest.raises(ValidationError):
        ConvexvalueHistoricalEpsQueryParams.model_validate({"symbol": "AAPL", "limit": 0})


@pytest.mark.anyio
async def test_historical_eps_maps_fields_filters_and_sorts(wire, monkeypatch):
    monkeypatch.setattr("openbb_convexvalue.models.earnings_estimates._utc_today", lambda: date(2026, 8, 1))
    # Future date (calendar), estimates-only and a garbage figure are dropped; EPS 0 and a
    # lastUpdated-only row are disclosures; a valid revenue keeps a row with a garbage EPS.
    wire.add(
        EPS_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "date": "2026-07-31 16:00:00",
                    "epsActual": 1.65,
                    "epsEstimated": 1.6,
                    "revenueActual": 95_400_000_000,
                    "revenueEstimated": 94_000_000_000,
                    "lastUpdated": "2026-08-02",
                },
                {"symbol": "AAPL", "date": "2026-10-29", "epsEstimated": 1.7},  # estimates only: calendar
                {"symbol": "AAPL", "date": "2026-11-15", "epsActual": 9.9},  # future report date
                {"symbol": "AAPL", "date": "2026-05-01", "epsActual": 0, "epsEstimated": 1.0},  # 0 is a value
                {
                    "symbol": "AAPL",
                    "date": "2026-02-01",
                    "epsActual": "garbage",
                    "revenueActual": 88_000_000_000,
                },  # kept on the revenue
                {"symbol": "AAPL", "date": "2026-04-30 00:00:00", "revenueActual": 1},  # a disclosure via revenue
            ]
        ),
    )

    result = await ConvexvalueHistoricalEpsFetcher.fetch_data({"symbol": "aapl"})

    request = wire.requests[0]
    assert request["path"] == EPS_PATH
    assert request["body"] == {"symbol": "AAPL", "page": 0, "limit": 100}
    rows = result.result
    assert [row.date for row in rows] == [
        date(2026, 7, 31),
        date(2026, 5, 1),
        date(2026, 4, 30),
        date(2026, 2, 1),
    ]  # newest first, no explicit limit
    assert rows[0].eps_actual == 1.65
    assert rows[0].eps_estimated == 1.6
    assert rows[0].revenue_actual == 95_400_000_000
    assert rows[0].revenue_estimated == 94_000_000_000
    assert rows[0].updated == date(2026, 8, 2)
    assert rows[1].eps_actual == 0  # a real 0 survives
    assert rows[2].eps_actual is None and rows[2].revenue_actual == 1
    assert rows[3].eps_actual is None and rows[3].revenue_actual == 88_000_000_000
    assert result.metadata["returned"] == 4
    assert result.metadata["truncated"] is False


@pytest.mark.anyio
async def test_historical_eps_limit_truncates_after_the_full_read(wire):
    rows = [{"symbol": "AAPL", "date": f"2026-0{month + 1}-15", "epsActual": month} for month in range(1, 9)]
    wire.add(EPS_PATH, json_response(rows))

    result = await ConvexvalueHistoricalEpsFetcher.fetch_data({"symbol": "AAPL", "limit": 2})

    assert [row.eps_actual for row in result.result] == [8.0, 7.0]
    assert result.metadata == {"source": "convexvalue", "returned": 2, "total": 8, "truncated": True}


@pytest.mark.anyio
async def test_historical_eps_pages_until_a_short_page(wire):
    full = [{"symbol": "AAPL", "date": "2026-01-15", "epsActual": 1.0} for _ in range(100)]
    tail = [{"symbol": "AAPL", "date": "2025-12-15", "epsActual": 2.0}]

    def pages(request: httpx.Request) -> httpx.Response:
        page = json.loads(request.content).get("page", 0)
        return json_response(full if page == 0 else tail)

    wire.add(EPS_PATH, pages)

    result = await ConvexvalueHistoricalEpsFetcher.fetch_data({"symbol": "AAPL"})

    assert len(wire.requests) == 2
    assert [request["body"]["page"] for request in wire.requests] == [0, 1]
    assert result.metadata["total"] == 101


@pytest.mark.anyio
async def test_historical_eps_empty_result_is_an_empty_success(wire):
    wire.add(EPS_PATH, json_response([]))

    result = await ConvexvalueHistoricalEpsFetcher.fetch_data({"symbol": "AAPL"})

    assert result.result == []
    assert result.metadata == {"source": "convexvalue", "returned": 0, "total": 0, "truncated": False}


@pytest.mark.anyio
async def test_historical_eps_error_payload_raises(wire):
    wire.add(EPS_PATH, json_response({"Error Message": "Invalid API KEY"}))

    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueHistoricalEpsFetcher.fetch_data({"symbol": "AAPL"})


# --------------------------------------------------------------------------- #
# transcript
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_transcript_with_year_and_quarter_reads_the_body_directly(wire):
    wire.add(
        TRANSCRIPT_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "year": 2026,
                    "period": "Q3",
                    "date": "2026-07-30",
                    "content": "Operator: Good afternoon.",
                }
            ]
        ),
    )

    result = await ConvexvalueEarningsTranscriptFetcher.fetch_data({"symbol": "AAPL", "year": 2026, "quarter": 3})

    assert len(wire.requests) == 1  # fully specified: the body endpoint only
    assert wire.requests[0]["path"] == TRANSCRIPT_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "year": 2026, "quarter": 3}
    record = result.result[0]
    assert record.symbol == "AAPL"
    assert record.year == 2026
    assert record.quarter == "Q3"
    assert record.date == date(2026, 7, 30)
    assert record.content == "Operator: Good afternoon."
    assert result.metadata == {"source": "convexvalue", "returned": 1, "total": 1, "truncated": False}


@pytest.mark.anyio
async def test_transcript_without_year_and_quarter_reads_the_directory_then_the_body(wire):
    wire.add(
        TRANSCRIPT_DATES_PATH,
        json_response(
            [
                {"date": "2026-11-02", "fiscalYear": 2026, "quarter": 4},
                {"date": "2026-07-30", "fiscalYear": 2026, "quarter": 3},
                {"date": "2025-10-30", "fiscalYear": 2025, "quarter": 4},
            ]
        ),
    )
    wire.add(
        TRANSCRIPT_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "year": 2026,
                    "period": "Q4",
                    "date": "2026-11-02",
                    "content": "Operator: Welcome.",
                }
            ]
        ),
    )

    result = await ConvexvalueEarningsTranscriptFetcher.fetch_data({"symbol": "AAPL"})

    assert [request["path"] for request in wire.requests] == [TRANSCRIPT_DATES_PATH, TRANSCRIPT_PATH]
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    assert wire.requests[1]["body"] == {"symbol": "AAPL", "year": 2026, "quarter": 4}  # the latest entry
    assert result.result[0].quarter == "Q4"


@pytest.mark.anyio
async def test_transcript_with_year_only_takes_that_years_latest_quarter(wire):
    wire.add(
        TRANSCRIPT_DATES_PATH,
        json_response(
            [
                {"date": "2026-11-02", "fiscalYear": 2026, "quarter": 4},
                {"date": "2026-07-30", "fiscalYear": 2026, "quarter": 3},
                {"date": "2025-10-30", "fiscalYear": 2025, "quarter": 4},
            ]
        ),
    )
    wire.add(TRANSCRIPT_PATH, json_response([{"symbol": "AAPL", "date": "2025-10-30", "content": "call"}]))

    result = await ConvexvalueEarningsTranscriptFetcher.fetch_data({"symbol": "AAPL", "year": 2025})

    assert wire.requests[1]["body"] == {"symbol": "AAPL", "year": 2025, "quarter": 4}
    assert result.result[0].quarter == "Q4"  # the period as filed (alias ``period`` -> ``quarter``)


@pytest.mark.anyio
async def test_transcript_no_directory_match_is_an_empty_success(wire):
    wire.add(
        TRANSCRIPT_DATES_PATH,
        json_response(
            [
                {"date": "2026-11-02", "fiscalYear": 2026, "quarter": 4},
                {"date": "2026-07-30", "fiscalYear": 2026, "quarter": 3},
            ]
        ),
    )

    result = await ConvexvalueEarningsTranscriptFetcher.fetch_data({"symbol": "AAPL", "year": 2031})

    assert result.result == []
    assert [request["path"] for request in wire.requests] == [TRANSCRIPT_DATES_PATH]  # the body is never asked


@pytest.mark.anyio
async def test_transcript_empty_directory_is_an_empty_success(wire):
    wire.add(TRANSCRIPT_DATES_PATH, json_response([]))

    result = await ConvexvalueEarningsTranscriptFetcher.fetch_data({"symbol": "AAPL"})

    assert result.result == []
    assert len(wire.requests) == 1


@pytest.mark.anyio
async def test_transcript_malformed_directory_raises(wire):
    wire.add(
        TRANSCRIPT_DATES_PATH,
        json_response(
            [
                {"fiscalYear": "2026", "quarter": 4},  # a numeric string names no period
                {"fiscalYear": True, "quarter": 3},  # a bool names no period
            ]
        ),
    )

    with pytest.raises(ConvexValueError, match="no valid period entry"):
        await ConvexvalueEarningsTranscriptFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_transcript_direct_read_keeps_only_usable_rows(wire):
    wire.add(
        TRANSCRIPT_PATH,
        json_response(
            [
                {"symbol": "AAPL", "date": "2026-07-30", "content": "Operator: Good afternoon."},
                {"symbol": "AAPL", "date": "2026-07-30", "content": "   "},  # blank text: dropped
                {"symbol": "AAPL", "content": "no date"},  # missing date: dropped
            ]
        ),
    )

    result = await ConvexvalueEarningsTranscriptFetcher.fetch_data({"symbol": "AAPL", "year": 2026, "quarter": 3})

    assert len(result.result) == 1
    assert result.result[0].content == "Operator: Good afternoon."


@pytest.mark.anyio
async def test_transcript_direct_read_all_rows_unusable_raises(wire):
    wire.add(TRANSCRIPT_PATH, json_response([{"symbol": "AAPL", "date": "2026-07-30", "content": ""}]))

    with pytest.raises(ConvexValueError, match="no usable transcript"):
        await ConvexvalueEarningsTranscriptFetcher.fetch_data({"symbol": "AAPL", "year": 2026, "quarter": 3})


@pytest.mark.anyio
async def test_transcript_error_payload_raises(wire):
    wire.add(TRANSCRIPT_PATH, json_response({"Error Message": "No transcript found"}))

    with pytest.raises(ConvexValueError, match="No transcript found"):
        await ConvexvalueEarningsTranscriptFetcher.fetch_data({"symbol": "AAPL", "year": 2026, "quarter": 3})


# --------------------------------------------------------------------------- #
# analyst estimates
# --------------------------------------------------------------------------- #

FULL_ESTIMATES_ROW = {
    "symbol": "AAPL",
    "date": "2026-09-30",
    "revenueLow": 100_000_000_000,
    "revenueHigh": 110_000_000_000,
    "revenueAvg": 105_000_000_000,
    "sgaExpenseLow": 14_000_000_000,
    "sgaExpenseHigh": 15_000_000_000,
    "sgaExpenseAvg": 14_500_000_000,
    "ebitdaLow": 34_000_000_000,
    "ebitdaHigh": 35_000_000_000,
    "ebitdaAvg": 34_500_000_000,
    "ebitLow": 32_000_000_000,
    "ebitHigh": 33_000_000_000,
    "ebitAvg": 32_500_000_000,
    "netIncomeLow": 24_000_000_000,
    "netIncomeHigh": 25_000_000_000,
    "netIncomeAvg": 24_500_000_000,
    "epsLow": 1.5,
    "epsHigh": 1.7,
    "epsAvg": 1.6,
    "numAnalystsRevenue": 38,
    "numAnalystsEps": 41,
}


def test_analyst_estimates_query_defaults():
    query = ConvexvalueAnalystEstimatesQueryParams.model_validate({"symbol": "aapl"})
    assert query.symbol == "AAPL"
    assert query.period == "annual"
    assert query.limit == 30
    with pytest.raises(ValidationError):
        ConvexvalueAnalystEstimatesQueryParams.model_validate({"symbol": "AAPL", "period": "ttm"})
    with pytest.raises(ValidationError):
        ConvexvalueAnalystEstimatesQueryParams.model_validate({"symbol": "AAPL", "limit": 0})


@pytest.mark.anyio
async def test_analyst_estimates_maps_all_22_fields(wire):
    wire.add(ESTIMATES_PATH, json_response([FULL_ESTIMATES_ROW]))

    result = await ConvexvalueAnalystEstimatesFetcher.fetch_data({"symbol": "aapl"})

    request = wire.requests[0]
    assert request["path"] == ESTIMATES_PATH
    assert request["body"] == {"symbol": "AAPL", "period": "annual", "limit": 30}
    row = result.result[0]
    assert row.symbol == "AAPL"
    assert row.date == date(2026, 9, 30)
    assert row.estimated_revenue_low == 100_000_000_000
    assert row.estimated_revenue_high == 110_000_000_000
    assert row.estimated_revenue_avg == 105_000_000_000
    assert row.estimated_sga_expense_low == 14_000_000_000
    assert row.estimated_sga_expense_high == 15_000_000_000
    assert row.estimated_sga_expense_avg == 14_500_000_000
    assert row.estimated_ebitda_low == 34_000_000_000
    assert row.estimated_ebitda_high == 35_000_000_000
    assert row.estimated_ebitda_avg == 34_500_000_000
    assert row.estimated_ebit_low == 32_000_000_000
    assert row.estimated_ebit_high == 33_000_000_000
    assert row.estimated_ebit_avg == 32_500_000_000
    assert row.estimated_net_income_low == 24_000_000_000
    assert row.estimated_net_income_high == 25_000_000_000
    assert row.estimated_net_income_avg == 24_500_000_000
    assert row.estimated_eps_low == 1.5
    assert row.estimated_eps_high == 1.7
    assert row.estimated_eps_avg == 1.6
    assert row.number_analyst_estimated_revenue == 38
    assert row.number_analysts_estimated_eps == 41


@pytest.mark.anyio
async def test_analyst_estimates_cleans_figures_keeps_zero_sorts_by_date(wire):
    full_row = {k: v for k, v in FULL_ESTIMATES_ROW.items() if k not in {"symbol", "date"}}
    wire.add(
        ESTIMATES_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "date": "2027-09-30",
                    "revenueAvg": "N/A",  # missing -> None
                    "epsAvg": 0.0,  # a real 0 kept
                    "numAnalystsEps": None,
                },
                {"symbol": "AAPL", "date": "2026-09-30 00:00:00", **full_row},
            ]
        ),
    )

    result = await ConvexvalueAnalystEstimatesFetcher.fetch_data({"symbol": "AAPL"})

    assert [row.date for row in result.result] == [date(2027, 9, 30), date(2026, 9, 30)]
    assert result.result[0].estimated_revenue_avg is None
    assert result.result[0].estimated_eps_avg == 0.0
    assert result.result[0].number_analysts_estimated_eps is None
    assert result.result[1].estimated_eps_avg == 1.6


@pytest.mark.anyio
async def test_analyst_estimates_accepts_estimated_prefixed_keys(wire):
    wire.add(
        ESTIMATES_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "date": "2026-09-30",
                    "estimatedRevenueAvg": 105_000_000_000,
                    "estimatedEbitdaLow": 34_000_000_000,
                    "estimatedEpsAvg": 1.6,
                    "numAnalystsRevenue": 38,
                }
            ]
        ),
    )

    result = await ConvexvalueAnalystEstimatesFetcher.fetch_data({"symbol": "AAPL"})

    row = result.result[0]
    assert row.estimated_revenue_avg == 105_000_000_000
    assert row.estimated_ebitda_low == 34_000_000_000
    assert row.estimated_eps_avg == 1.6
    assert row.number_analyst_estimated_revenue == 38
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_analyst_estimates_limit_passes_upstream_and_truncates_locally(wire):
    wire.add(
        ESTIMATES_PATH,
        json_response(
            [
                {"symbol": "AAPL", "date": "2026-09-30", "epsAvg": 1.0},
                {"symbol": "AAPL", "date": "2025-09-30", "epsAvg": 2.0},
            ]
        ),
    )

    result = await ConvexvalueAnalystEstimatesFetcher.fetch_data({"symbol": "AAPL", "period": "quarter", "limit": 1})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "quarter", "limit": 1}
    assert [row.estimated_eps_avg for row in result.result] == [1.0]
    assert result.metadata["truncated"] is True


@pytest.mark.anyio
async def test_analyst_estimates_empty_result_is_an_empty_success(wire):
    wire.add(ESTIMATES_PATH, json_response([]))

    result = await ConvexvalueAnalystEstimatesFetcher.fetch_data({"symbol": "AAPL"})

    assert result.result == []
    assert result.metadata["returned"] == 0


@pytest.mark.anyio
async def test_analyst_estimates_error_payload_and_malformed_rows_raise(wire):
    wire.add(ESTIMATES_PATH, json_response({"Error Message": "Invalid API KEY"}))
    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueAnalystEstimatesFetcher.fetch_data({"symbol": "AAPL"})

    wire.add(ESTIMATES_PATH, json_response([{"date": "not a date", "symbol": "AAPL"}]))
    with pytest.raises(ConvexValueError, match="no row with a usable date"):
        await ConvexvalueAnalystEstimatesFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_historical_eps_class_symbol_mapping_brk_b(wire):
    wire.add(EPS_PATH, json_response([]))

    await ConvexvalueHistoricalEpsFetcher.fetch_data({"symbol": "BRK.B"})

    assert wire.requests[0]["body"] == {"symbol": "BRK-B", "page": 0, "limit": 100}


@pytest.mark.anyio
async def test_forward_estimates_filter_future_periods_and_map_fields(wire, monkeypatch):
    monkeypatch.setattr(earnings_estimates, "_utc_today", lambda: date(2026, 6, 1))
    sample = [
        {
            "symbol": "AAPL",
            "date": "2025-09-27",
            "epsLow": 6.0,
            "epsHigh": 6.5,
            "epsAvg": 6.25,
            "ebitdaLow": 120_000,
            "ebitdaHigh": 130_000,
            "ebitdaAvg": 125_000,
            "revenueLow": 380_000,
            "revenueHigh": 400_000,
            "revenueAvg": 390_000,
            "numAnalystsEps": 20,
            "numAnalystsRevenue": 18,
        },
        {
            "symbol": "AAPL",
            "date": "2027-09-25",
            "epsLow": 8.0,
            "epsHigh": 9.0,
            "epsAvg": 8.5,
            "ebitdaLow": 150_000,
            "ebitdaHigh": 170_000,
            "ebitdaAvg": 160_000,
            "revenueLow": 450_000,
            "revenueHigh": 480_000,
            "revenueAvg": 465_000,
            "numAnalystsEps": 25,
            "numAnalystsRevenue": 22,
        },
        {
            "symbol": "AAPL",
            "date": "2026-09-26",
            "epsLow": 7.0,
            "epsHigh": 7.6,
            "epsAvg": 7.3,
            "ebitdaLow": 135_000,
            "ebitdaHigh": 145_000,
            "ebitdaAvg": 140_000,
            "revenueLow": 410_000,
            "revenueHigh": 430_000,
            "revenueAvg": 420_000,
            "numAnalystsEps": 30,
            "numAnalystsRevenue": 28,
        },
    ]
    wire.add(ESTIMATES_PATH, json_response(sample))

    eps = await ConvexvalueForwardEpsEstimatesFetcher.fetch_data({"symbol": "aapl"})
    assert [row.date for row in eps.result] == [date(2026, 9, 26), date(2027, 9, 25)]
    assert eps.result[0].mean == pytest.approx(7.3)
    assert eps.result[0].number_of_analysts == 30

    ebitda = await ConvexvalueForwardEbitdaEstimatesFetcher.fetch_data({"symbol": "AAPL", "include_historical": True})
    assert [row.period_ending for row in ebitda.result] == [date(2025, 9, 27), date(2026, 9, 26), date(2027, 9, 25)]
    assert ebitda.result[1].mean == 140_000

    sales = await ConvexvalueForwardSalesEstimatesFetcher.fetch_data({"symbol": "AAPL", "limit": 1})
    assert [row.date for row in sales.result] == [date(2026, 9, 26)]
    assert sales.result[0].mean == 420_000
    assert sales.result[0].number_of_analysts == 28
    assert sales.metadata["truncated"] is True


@pytest.mark.anyio
async def test_forward_estimates_multi_symbol_and_validation(wire, monkeypatch):
    monkeypatch.setattr(earnings_estimates, "_utc_today", lambda: date(2026, 6, 1))

    def handler(request: httpx.Request) -> httpx.Response:
        sym = json.loads(request.content)["symbol"]
        return json_response([{"symbol": sym, "date": "2026-12-31", "epsAvg": 1.0 if sym == "MSFT" else 2.0}])

    wire.add(ESTIMATES_PATH, handler)

    result = await ConvexvalueForwardEpsEstimatesFetcher.fetch_data({"symbol": "msft, aapl"})
    assert [row.symbol for row in result.result] == ["MSFT", "AAPL"]

    with pytest.raises(ValidationError):
        ConvexvalueForwardEpsEstimatesFetcher.transform_query({"symbol": "   "})
