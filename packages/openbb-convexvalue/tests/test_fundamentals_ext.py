"""Fundamentals extension: 5 fetchers over the FMP stable endpoints (mocked CV wire).

Covered for every fetcher: annual/quarter/TTM endpoint selection and ``*TTM`` suffix stripping,
the four ``statement_type`` endpoint mappings, geographic/business-line segment expansion, empty-list
empty success, upstream error objects and malformed non-array payloads raising ``ConvexValueError``,
zero preservation, and the wire symbol form (``brk.b`` -> ``BRK-B``).
"""

from __future__ import annotations

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.fundamentals_ext import (
    ConvexvalueFinancialRatiosFetcher,
    ConvexvalueKeyMetricsFetcher,
    ConvexvalueReportedFinancialsFetcher,
    ConvexvalueRevenueBusinessLineFetcher,
    ConvexvalueRevenueGeographicFetcher,
)

from .conftest import json_response

RATIOS_PATH = "/api/data/fmp/stable/ratios"
RATIOS_TTM_PATH = "/api/data/fmp/stable/ratios-ttm"
KEY_METRICS_PATH = "/api/data/fmp/stable/key-metrics"
KEY_METRICS_TTM_PATH = "/api/data/fmp/stable/key-metrics-ttm"
REPORTED_PATHS = {
    "income": "/api/data/fmp/stable/income-statement-as-reported",
    "balance": "/api/data/fmp/stable/balance-sheet-statement-as-reported",
    "cash": "/api/data/fmp/stable/cash-flow-statement-as-reported",
    "full": "/api/data/fmp/stable/financial-statement-full-as-reported",
}
GEO_PATH = "/api/data/fmp/stable/revenue-geographic-segmentation"
PRODUCT_PATH = "/api/data/fmp/stable/revenue-product-segmentation"


# ---------------------------------------------------------------------------
# Financial ratios
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_ratios_annual_sends_period_and_limit_and_normalizes(wire):
    wire.add(
        RATIOS_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "date": "2025-09-30",
                    "period": "FY",
                    "calendarYear": 2025,
                    "reportedCurrency": "USD",
                    "currentRatio": 1.5,
                    "netIncomePerEBT": 0.8,
                    "debtToAssets": 0.3,
                },
                {
                    "symbol": "AAPL",
                    "date": "2024-09-30",
                    "period": "FY",
                    "calendarYear": 2024,
                    "reportedCurrency": "USD",
                    "currentRatio": 0,
                },
            ]
        ),
    )

    result = await ConvexvalueFinancialRatiosFetcher.fetch_data({"symbol": "aapl", "period": "annual", "limit": 5})

    assert wire.requests[0]["path"] == RATIOS_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "annual", "limit": 5}
    newest, oldest = result.result
    assert (newest.symbol, str(newest.period_ending), newest.fiscal_period, newest.fiscal_year) == (
        "AAPL",
        "2025-09-30",
        "FY",
        2025,
    )
    assert newest.current_ratio == 1.5
    assert newest.net_income_per_ebt == 0.8
    # a real zero stays 0.0; the reported currency travels under its own field
    assert oldest.current_ratio == 0.0
    assert oldest.reported_currency == "USD"
    assert result.metadata["returned"] == 2
    assert result.metadata["source"] == "convexvalue"


@pytest.mark.anyio
async def test_ratios_quarter_uses_same_endpoint_with_quarter_period(wire):
    wire.add(RATIOS_PATH, json_response([]))

    result = await ConvexvalueFinancialRatiosFetcher.fetch_data({"symbol": "AAPL", "period": "quarter"})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "quarter", "limit": 5}
    assert result.result == []
    assert result.metadata["truncated"] is False


@pytest.mark.anyio
async def test_ratios_ttm_reads_ttm_endpoint_and_strips_suffix(wire):
    wire.add(
        RATIOS_TTM_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "currentRatioTTM": 1.5,
                    "netIncomePerEBTTTM": 0.8,
                    "priceToSalesRatioTTM": 0,
                    "dateTTM": None,
                    "periodTTM": None,
                    "calendarYearTTM": None,
                    "reportedCurrencyTTM": "USD",
                }
            ]
        ),
    )

    result = await ConvexvalueFinancialRatiosFetcher.fetch_data({"symbol": "AAPL", "period": "ttm"})

    assert wire.requests[0]["path"] == RATIOS_TTM_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "limit": 5}
    row = result.result[0]
    assert row.fiscal_period == "TTM"
    assert row.period_ending is None  # the TTM endpoint prints no period end
    assert row.current_ratio == 1.5
    assert row.net_income_per_ebt == 0.8
    assert row.price_to_sales_ratio == 0.0  # a real zero stays a float zero
    assert row.reported_currency == "USD"


@pytest.mark.anyio
async def test_ratios_symbol_is_converted_to_the_wire_form(wire):
    wire.add(RATIOS_PATH, json_response([]))
    await ConvexvalueFinancialRatiosFetcher.fetch_data({"symbol": "brk.b"})
    assert wire.requests[0]["body"]["symbol"] == "BRK-B"


@pytest.mark.anyio
async def test_ratios_error_object_raises_convex_value_error(wire):
    wire.add(RATIOS_PATH, json_response({"Error Message": "Invalid API KEY"}))
    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueFinancialRatiosFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_ratios_malformed_non_array_payload_raises(wire):
    wire.add(RATIOS_PATH, json_response({"unexpected": "object"}))
    with pytest.raises(ConvexValueError, match="non-array"):
        await ConvexvalueFinancialRatiosFetcher.fetch_data({"symbol": "AAPL"})


# ---------------------------------------------------------------------------
# Key metrics
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_key_metrics_annual_keeps_symbol_and_clean_values(wire):
    wire.add(
        KEY_METRICS_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "date": "2025-09-30",
                    "period": "FY",
                    "calendarYear": 2025,
                    "reportedCurrency": "USD",
                    "marketCap": 3_000_000_000_000,
                    "currentRatio": 0,
                    "researchAndDevelopementToRevenue": 0.07,  # the upstream misspelling
                    "evToEbitda": None,
                }
            ]
        ),
    )

    result = await ConvexvalueKeyMetricsFetcher.fetch_data({"symbol": "AAPL", "period": "annual", "limit": 3})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "annual"}
    row = result.result[0]
    assert row.symbol == "AAPL"  # the standard model requires symbol
    assert str(row.period_ending) == "2025-09-30"
    assert row.market_cap == 3_000_000_000_000
    assert row.current_ratio == 0.0
    assert row.research_and_development_to_revenue == 0.07  # mapped from the misspelled key
    assert row.ev_to_ebitda is None
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_key_metrics_symbol_falls_back_to_query_when_row_lacks_one(wire):
    wire.add(KEY_METRICS_PATH, json_response([{"date": "2025-09-30", "period": "FY", "marketCap": 1}]))

    result = await ConvexvalueKeyMetricsFetcher.fetch_data({"symbol": "msft"})

    assert result.result[0].symbol == "MSFT"


@pytest.mark.anyio
async def test_key_metrics_ttm_reads_ttm_endpoint_and_strips_suffix(wire):
    wire.add(
        KEY_METRICS_TTM_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "marketCapTTM": 3_000_000_000_000,
                    "currentRatioTTM": 0,
                    "researchAndDevelopementToRevenueTTM": 0.07,
                    "dateTTM": None,
                    "periodTTM": None,
                    "calendarYearTTM": None,
                }
            ]
        ),
    )

    result = await ConvexvalueKeyMetricsFetcher.fetch_data({"symbol": "AAPL", "period": "ttm"})

    assert wire.requests[0]["path"] == KEY_METRICS_TTM_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    row = result.result[0]
    assert row.fiscal_period == "TTM"
    assert row.period_ending is None
    assert row.market_cap == 3_000_000_000_000
    assert row.current_ratio == 0.0
    assert row.research_and_development_to_revenue == 0.07


@pytest.mark.anyio
async def test_key_metrics_empty_list_is_empty_success_and_error_raises(wire):
    wire.add(KEY_METRICS_PATH, json_response([]))
    result = await ConvexvalueKeyMetricsFetcher.fetch_data({"symbol": "AAPL"})
    assert result.result == []

    wire.add(KEY_METRICS_PATH, json_response({"Error Message": "No data found"}))
    with pytest.raises(ConvexValueError, match="No data found"):
        await ConvexvalueKeyMetricsFetcher.fetch_data({"symbol": "AAPL"})


# ---------------------------------------------------------------------------
# As-reported financials
# ---------------------------------------------------------------------------


def _reported_row(**data):
    row = {
        "symbol": "AAPL",
        "date": "2025-09-30 00:00:00",
        "period": "FY",
        "fiscalYear": 2025,
        "reportedCurrency": "USD",
        "cik": "0000320193",
        "data": {"Assets": 100, "Liabilities": 0, "ProfitFlag": False, "Note": None},
    }
    row["data"].update(data)
    return row


@pytest.mark.anyio
@pytest.mark.parametrize("statement_type", ["income", "balance", "cash", "full"])
async def test_reported_maps_each_statement_type_to_its_endpoint(wire, statement_type):
    path = REPORTED_PATHS[statement_type]
    wire.add(path, json_response([_reported_row()]))

    result = await ConvexvalueReportedFinancialsFetcher.fetch_data(
        {"symbol": "AAPL", "statement_type": statement_type, "period": "annual"}
    )

    assert wire.requests[0]["path"] == path
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "annual"}
    row = result.result[0]
    # the required header fields validate from the (datetime-stamped) date
    assert str(row.period_ending) == "2025-09-30"
    assert row.fiscal_period == "FY"
    assert row.fiscal_year == 2025
    assert row.reported_currency == "USD"
    assert row.symbol == "AAPL"
    # dynamic columns keep their printed types: 0 stays int 0, False stays False, null stays None
    assert row.Assets == 100
    assert row.Liabilities == 0
    assert row.ProfitFlag is False
    assert row.Note is None
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_reported_header_wins_over_dynamic_column_under_a_standard_name(wire):
    row = _reported_row(periodEnding="garbage", symbol="IMPOSTOR")
    wire.add(REPORTED_PATHS["balance"], json_response([row]))

    result = await ConvexvalueReportedFinancialsFetcher.fetch_data({"symbol": "AAPL", "statement_type": "balance"})
    row = result.result[0]
    assert str(row.period_ending) == "2025-09-30"  # from the header, never the dynamic column
    assert row.symbol == "AAPL"
    # the dynamic columns survive under their printed names (an identity-named column is consumed)
    assert row.model_dump()["periodEnding"] == "garbage"
    assert row.model_dump()["Assets"] == 100


@pytest.mark.anyio
async def test_reported_defaults_to_balance_and_truncates_locally(wire):
    wire.add(REPORTED_PATHS["balance"], json_response([_reported_row(), _reported_row(date="2024-09-30")]))

    result = await ConvexvalueReportedFinancialsFetcher.fetch_data({"symbol": "AAPL", "limit": 1})

    assert wire.requests[0]["path"] == REPORTED_PATHS["balance"]
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "annual"}
    assert len(result.result) == 1
    assert result.metadata["truncated"] is True


@pytest.mark.anyio
async def test_reported_empty_is_empty_success_and_non_array_raises(wire):
    wire.add(REPORTED_PATHS["income"], json_response([]))
    result = await ConvexvalueReportedFinancialsFetcher.fetch_data({"symbol": "AAPL", "statement_type": "income"})
    assert result.result == []

    wire.add(REPORTED_PATHS["income"], json_response([{"date": "2025-09-30"}]))  # no fiscal_period
    with pytest.raises(Exception):  # noqa: B017,PT011 — the required fiscal_period fails validation
        await ConvexvalueReportedFinancialsFetcher.fetch_data({"symbol": "AAPL", "statement_type": "income"})


@pytest.mark.anyio
async def test_reported_error_object_raises_convex_value_error(wire):
    wire.add(REPORTED_PATHS["full"], json_response({"Error Message": "statement unavailable"}))
    with pytest.raises(ConvexValueError, match="statement unavailable"):
        await ConvexvalueReportedFinancialsFetcher.fetch_data({"symbol": "AAPL", "statement_type": "full"})


# ---------------------------------------------------------------------------
# Revenue geographic
# ---------------------------------------------------------------------------


def _segment_row(data, symbol="AAPL", date="2025-09-30", period="FY", fiscal_year=2025, filing_date=None):
    row = {"symbol": symbol, "date": date, "period": period, "fiscalYear": fiscal_year, "data": data}
    if filing_date:
        row["filingDate"] = filing_date
    return row


@pytest.mark.anyio
async def test_geographic_expands_one_row_per_region(wire):
    wire.add(
        GEO_PATH,
        json_response(
            [
                _segment_row(
                    {"AMERICAS Segment": 100, "EUROPE Segment": None, "ASIA Segment": 0},
                    filing_date="2025-10-31",
                ),
                _segment_row({"AMERICAS Segment": 90}, date="2024-09-30", fiscal_year=2024),
            ]
        ),
    )

    result = await ConvexvalueRevenueGeographicFetcher.fetch_data(
        {"symbol": "AAPL", "period": "annual", "structure": "flat", "limit": 10}
    )

    assert wire.requests[0]["path"] == GEO_PATH
    assert wire.requests[0]["body"] == {
        "symbol": "AAPL",
        "period": "annual",
        "structure": "flat",
    }
    # one record per (period, region); null revenue skipped, zero kept, "Segment" suffix removed
    assert len(result.result) == 3
    americas = result.result[0]
    assert (americas.region, americas.revenue) == ("AMERICAS", 100)
    assert str(americas.period_ending) == "2025-09-30"
    assert str(americas.filing_date) == "2025-10-31"
    assert americas.symbol == "AAPL"
    asia = [row for row in result.result if row.region == "ASIA"][0]
    assert asia.revenue == 0
    # newest period first, revenue desc within a period
    assert [(str(row.period_ending), row.region, row.revenue) for row in result.result] == [
        ("2025-09-30", "AMERICAS", 100),
        ("2025-09-30", "ASIA", 0),
        ("2024-09-30", "AMERICAS", 90),
    ]


@pytest.mark.anyio
async def test_geographic_hierarchical_structure_flattens_nested_trees(wire):
    wire.add(
        GEO_PATH,
        json_response([_segment_row({"United States": {"California": 40, "Texas": 10}, "EUROPE Segment": 5})]),
    )

    result = await ConvexvalueRevenueGeographicFetcher.fetch_data(
        {"symbol": "AAPL", "period": "annual", "structure": "hierarchical"}
    )

    assert wire.requests[0]["body"]["structure"] == "hierarchical"
    paths = {row.region: row.revenue for row in result.result}
    assert paths["United States - California"] == 40
    assert paths["United States - Texas"] == 10
    assert paths["EUROPE"] == 5


@pytest.mark.anyio
async def test_geographic_quarter_period_and_empty_success(wire):
    wire.add(GEO_PATH, json_response([]))
    result = await ConvexvalueRevenueGeographicFetcher.fetch_data({"symbol": "AAPL", "period": "quarter"})
    assert wire.requests[0]["body"]["period"] == "quarter"
    assert result.result == []

    wire.add(GEO_PATH, json_response([_segment_row({})]))  # a period legitimately reporting no segment
    result = await ConvexvalueRevenueGeographicFetcher.fetch_data({"symbol": "AAPL"})
    assert result.result == []


@pytest.mark.anyio
async def test_geographic_all_malformed_rows_raise(wire):
    wire.add(GEO_PATH, json_response([{"symbol": "AAPL", "date": "not-a-date", "data": {"US": 1}}]))
    with pytest.raises(ConvexValueError, match="no usable records"):
        await ConvexvalueRevenueGeographicFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_geographic_error_object_and_non_array_raise(wire):
    wire.add(GEO_PATH, json_response({"Error Message": "no segments"}))
    with pytest.raises(ConvexValueError, match="no segments"):
        await ConvexvalueRevenueGeographicFetcher.fetch_data({"symbol": "AAPL"})

    wire.add(GEO_PATH, json_response("unexpected-string"))
    with pytest.raises(ConvexValueError):
        await ConvexvalueRevenueGeographicFetcher.fetch_data({"symbol": "AAPL"})


# ---------------------------------------------------------------------------
# Revenue business line
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_business_line_expands_one_row_per_line_and_keeps_zero(wire):
    wire.add(
        PRODUCT_PATH,
        json_response([_segment_row({"iPhone": 200, "Mac": 0, "Wearables": None})]),
    )

    result = await ConvexvalueRevenueBusinessLineFetcher.fetch_data({"symbol": "AAPL", "period": "quarter"})

    assert wire.requests[0]["path"] == PRODUCT_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "quarter"}
    lines = {row.business_line: row.revenue for row in result.result}
    assert lines == {"iPhone": 200, "Mac": 0}
    row = result.result[0]
    assert row.fiscal_period == "FY"
    assert str(row.period_ending) == "2025-09-30"


@pytest.mark.anyio
async def test_business_line_empty_is_empty_success_and_error_raises(wire):
    wire.add(PRODUCT_PATH, json_response([]))
    result = await ConvexvalueRevenueBusinessLineFetcher.fetch_data({"symbol": "AAPL"})
    assert result.result == []

    wire.add(PRODUCT_PATH, json_response({"Error Message": "no products"}))
    with pytest.raises(ConvexValueError, match="no products"):
        await ConvexvalueRevenueBusinessLineFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_business_line_all_segments_dropped_is_a_failed_request(wire):
    wire.add(PRODUCT_PATH, json_response([_segment_row({"iPhone": "not-a-number"})]))
    with pytest.raises(ConvexValueError, match="no usable records"):
        await ConvexvalueRevenueBusinessLineFetcher.fetch_data({"symbol": "AAPL"})
