"""Statements and statement-growth fetchers over the ConvexValue FMP proxy.

Covers all six fetchers on the mocked ``wire`` transport: endpoint and body
contract per ``period`` (annual/quarter/ttm), ``BRK.B -> BRK-B`` symbol
mapping, ``period_ending``-descending sort with local ``limit`` truncation and
``returned/total/truncated`` metadata, true-empty-list success, TTM suffix
stripping with ``fiscal_period="TTM"``, the growth payloads' ``Activites``
key fixes, real-zero preservation, placeholder/non-finite cleaning, and FMP
error envelopes/non-array payloads failing with ``ConvexValueError``.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.statements import (
    ConvexvalueBalanceGrowthFetcher,
    ConvexvalueBalanceSheetFetcher,
    ConvexvalueCashFlowFetcher,
    ConvexvalueCashGrowthFetcher,
    ConvexvalueIncomeGrowthFetcher,
    ConvexvalueIncomeStatementFetcher,
)
from pydantic import ValidationError

from .conftest import json_response

INCOME_PATH = "/api/data/fmp/stable/income-statement"
INCOME_TTM_PATH = "/api/data/fmp/stable/income-statement-ttm"
BALANCE_PATH = "/api/data/fmp/stable/balance-sheet-statement"
BALANCE_TTM_PATH = "/api/data/fmp/stable/balance-sheet-statement-ttm"
CASH_PATH = "/api/data/fmp/stable/cash-flow-statement"
CASH_TTM_PATH = "/api/data/fmp/stable/cash-flow-statement-ttm"
INCOME_GROWTH_PATH = "/api/data/fmp/stable/income-statement-growth"
BALANCE_GROWTH_PATH = "/api/data/fmp/stable/balance-sheet-statement-growth"
CASH_GROWTH_PATH = "/api/data/fmp/stable/cash-flow-statement-growth"


def income_row(**overrides: Any) -> dict[str, Any]:
    """A legitimate FMP income-statement row."""
    row: dict[str, Any] = {
        "symbol": "AAPL",
        "date": "2024-09-30",
        "period": "FY",
        "calendarYear": 2024,
        "reportedCurrency": "USD",
        "cik": "0000320193",
        "fillingDate": "2024-11-01",
        "acceptedDate": "2024-11-01 18:04:20",
        "revenue": 391035000000,
        "costOfRevenue": 210352000000,
        "grossProfit": 180683000000,
        "researchAndDevelopmentExpenses": 31370000000,
        "operatingExpenses": None,
        "operatingIncome": 123216000000,
        "ebit": 123216000000,
        "ebitda": 134662000000,
        "incomeBeforeTax": 123851000000,
        "incomeTaxExpense": 29749000000,
        "netIncome": 93736000000,
        "eps": 6.11,
        "epsDiluted": 6.08,
        "weightedAverageShsOut": 15343750000,
        "weightedAverageShsOutDil": 15436000000,
        "link": "https://www.wisesheets.io/annual-aapl",
    }
    row.update(overrides)
    return row


def balance_row(**overrides: Any) -> dict[str, Any]:
    """A legitimate FMP balance-sheet row."""
    row: dict[str, Any] = {
        "symbol": "AAPL",
        "date": "2024-09-30",
        "period": "FY",
        "calendarYear": 2024,
        "reportedCurrency": "USD",
        "accountPayables": 68960000000,
        "accountsReceivables": 0,
        "totalNonCurrentAssets": 0,
        "totalAssets": 364980000000,
        "totalStockholdersEquity": 56950000000,
        "totalEquity": 57728000000,
        "totalLiabilitiesAndTotalEquity": 364980000000,
        "netDebt": 96673000000,
    }
    row.update(overrides)
    return row


def cash_row(**overrides: Any) -> dict[str, Any]:
    """A legitimate FMP cash-flow row."""
    row: dict[str, Any] = {
        "symbol": "AAPL",
        "date": "2024-09-30",
        "period": "FY",
        "calendarYear": 2024,
        "reportedCurrency": "USD",
        "netIncome": 93736000000,
        "netCashProvidedByOperatingActivities": 118254000000,
        "netCashProvidedByInvestingActivities": -29000000,
        "netCashProvidedByFinancingActivities": -10000000,
        "capitalExpenditure": -9447000000,
        "freeCashFlow": 108807000000,
    }
    row.update(overrides)
    return row


def income_growth_row(**overrides: Any) -> dict[str, Any]:
    """A legitimate FMP income-statement-growth row."""
    row: dict[str, Any] = {
        "symbol": "AAPL",
        "date": "2024-09-30",
        "period": "FY",
        "calendarYear": 2024,
        "reportedCurrency": "USD",
        "growthRevenue": 0.0502,
        "growthEBIT": 0.0984,
        "growthEPS": 0.1012,
        "growthNetIncome": 0.0657,
    }
    row.update(overrides)
    return row


def balance_growth_row(**overrides: Any) -> dict[str, Any]:
    """A legitimate FMP balance-sheet-statement-growth row (typo keys included)."""
    row: dict[str, Any] = {
        "symbol": "AAPL",
        "date": "2024-09-30",
        "period": "FY",
        "calendarYear": 2024,
        "reportedCurrency": "EUR",
        "growthTotalAssets": 0.0341,
        "growthOthertotalStockholdersEquity": 0.0023,
        "growthPrepaids": -0.12,
        "growthAccumulatedOtherComprehensiveIncomeLoss": 0.05,
    }
    row.update(overrides)
    return row


def cash_growth_row(**overrides: Any) -> dict[str, Any]:
    """A legitimate FMP cash-flow-statement-growth row (the upstream ``Activites`` spellings)."""
    row: dict[str, Any] = {
        "symbol": "AAPL",
        "date": "2024-09-30",
        "period": "FY",
        "calendarYear": 2024,
        "reportedCurrency": "USD",
        "growthNetCashProvidedByOperatingActivites": 0.0657,
        "growthNetCashUsedForInvestingActivites": -0.8,
        "growthNetCashUsedProvidedByFinancingActivites": -0.12,
        "growthOtherFinancingActivites": -0.5,
        "growthAcquisitionsNet": 0.4,
        "growthDebtRepayment": -0.1,
        "growthNetChangeInCash": 0.3,
        "growthFreeCashFlow": 0.11,
    }
    row.update(overrides)
    return row


# --------------------------------------------------------------------------- #
# Income statement
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_income_statement_annual_defaults_endpoint_and_params(wire):
    wire.add(INCOME_PATH, json_response([income_row()]))

    result = await ConvexvalueIncomeStatementFetcher.fetch_data({"symbol": "aapl"})

    assert len(wire.requests) == 1
    assert wire.requests[0]["path"] == INCOME_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "annual", "limit": 5}
    row = result.result[0]
    assert row.period_ending == date(2024, 9, 30)
    assert row.fiscal_period == "FY"
    assert row.fiscal_year == 2024
    assert row.reported_currency == "USD"
    assert row.revenue == 391035000000
    assert row.total_operating_income == 123216000000  # operatingIncome -> total_operating_income
    assert row.total_pre_tax_income == 123851000000  # incomeBeforeTax -> total_pre_tax_income
    assert row.consolidated_net_income == 93736000000  # netIncome -> consolidated_net_income
    assert row.basic_earnings_per_share == 6.11  # eps -> basic_earnings_per_share
    assert row.diluted_earnings_per_share == 6.08  # epsDiluted -> diluted_earnings_per_share
    assert row.gross_profit == 180683000000
    assert row.research_and_development_expense == 31370000000  # Expenses -> singular field
    assert row.filing_date == date(2024, 11, 1)  # FMP's fillingDate typo maps onto filing_date
    assert row.accepted_date.date() == date(2024, 11, 1)
    assert row.link == "https://www.wisesheets.io/annual-aapl"  # unknown column kept as extra
    assert result.metadata == {"returned": 1, "total": 1, "truncated": False, "source": "convexvalue"}


@pytest.mark.anyio
async def test_income_statement_quarter_sends_quarter(wire):
    wire.add(INCOME_PATH, json_response([income_row(period="Q4", date="2024-09-28")]))

    await ConvexvalueIncomeStatementFetcher.fetch_data({"symbol": "AAPL", "period": "quarter"})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "quarter", "limit": 5}


@pytest.mark.anyio
async def test_income_statement_ttm_reads_ttm_endpoint_and_stamps_fiscal_period(wire):
    wire.add(
        INCOME_TTM_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "date": "2025-03-29",
                    "revenueTTM": 400300000000,
                    "epsTTM": 6.57,
                    "netIncomeTTM": 100000000000,
                }
            ]
        ),
    )

    result = await ConvexvalueIncomeStatementFetcher.fetch_data({"symbol": "AAPL", "period": "ttm"})

    assert wire.requests[0]["path"] == INCOME_TTM_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "limit": 5}  # no period upstream
    row = result.result[0]
    assert row.fiscal_period == "TTM"  # stamped: upstream sent no period key
    assert row.revenue == 400300000000  # revenueTTM -> revenue
    assert row.basic_earnings_per_share == 6.57  # epsTTM -> eps
    assert row.consolidated_net_income == 100000000000  # netIncomeTTM -> consolidated_net_income


@pytest.mark.anyio
async def test_income_statement_ttm_keeps_upstream_period_when_present(wire):
    wire.add(INCOME_TTM_PATH, json_response([{"symbol": "AAPL", "date": "2025-03-29", "period": "TTM"}]))

    result = await ConvexvalueIncomeStatementFetcher.fetch_data({"symbol": "AAPL", "period": "ttm"})

    assert result.result[0].fiscal_period == "TTM"  # upstream's own value survives untouched


@pytest.mark.anyio
async def test_income_statement_class_symbol_maps_dotted_ticker(wire):
    wire.add(INCOME_PATH, json_response([income_row()]))

    await ConvexvalueIncomeStatementFetcher.fetch_data({"symbol": "BRK.B"})

    assert wire.requests[0]["body"]["symbol"] == "BRK-B"


# --------------------------------------------------------------------------- #
# Shared sort/truncate/empty/error contract (parameterized over all six)
# --------------------------------------------------------------------------- #

ROW_FACTORIES = {
    "income": income_row,
    "balance": balance_row,
    "cash": cash_row,
    "income-growth": income_growth_row,
    "balance-growth": balance_growth_row,
    "cash-growth": cash_growth_row,
}
FETCHERS = {
    "income": ConvexvalueIncomeStatementFetcher,
    "balance": ConvexvalueBalanceSheetFetcher,
    "cash": ConvexvalueCashFlowFetcher,
    "income-growth": ConvexvalueIncomeGrowthFetcher,
    "balance-growth": ConvexvalueBalanceGrowthFetcher,
    "cash-growth": ConvexvalueCashGrowthFetcher,
}
STATEMENT_PATHS = {
    "income": INCOME_PATH,
    "balance": BALANCE_PATH,
    "cash": CASH_PATH,
}
GROWTH_PATHS = {
    "income-growth": INCOME_GROWTH_PATH,
    "balance-growth": BALANCE_GROWTH_PATH,
    "cash-growth": CASH_GROWTH_PATH,
}


@pytest.mark.anyio
@pytest.mark.parametrize("kind", list(FETCHERS))
async def test_sorted_desc_truncated_with_metadata(wire, kind):
    rows = [
        ROW_FACTORIES[kind](date="2023-09-30", calendarYear=2023),
        ROW_FACTORIES[kind](date="2025-09-30", calendarYear=2025),
        ROW_FACTORIES[kind](date="2024-09-30", calendarYear=2024),
    ]
    path = STATEMENT_PATHS.get(kind) or GROWTH_PATHS[kind]
    wire.add(path, json_response(rows))

    result = await FETCHERS[kind].fetch_data({"symbol": "AAPL", "limit": 2})

    assert [row.period_ending for row in result.result] == [
        date(2025, 9, 30),
        date(2024, 9, 30),
    ]  # newest first, truncated after sorting
    metadata = dict(result.metadata)
    metadata.pop("source", None)
    assert metadata == {"returned": 2, "total": 3, "truncated": True}


@pytest.mark.anyio
@pytest.mark.parametrize("kind", list(FETCHERS))
async def test_empty_list_is_an_empty_success(wire, kind):
    path = STATEMENT_PATHS.get(kind) or GROWTH_PATHS[kind]
    wire.add(path, json_response([]))

    result = await FETCHERS[kind].fetch_data({"symbol": "AAPL"})

    assert result.result == []
    assert len(wire.requests) == 1
    metadata = dict(result.metadata)
    metadata.pop("source", None)
    assert metadata == {"returned": 0, "total": 0, "truncated": False}


@pytest.mark.anyio
@pytest.mark.parametrize("kind", list(FETCHERS))
async def test_error_object_is_a_failure(wire, kind):
    path = STATEMENT_PATHS.get(kind) or GROWTH_PATHS[kind]
    wire.add(path, json_response({"Error Message": "Invalid API KEY"}))

    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await FETCHERS[kind].fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
@pytest.mark.parametrize("kind", list(FETCHERS))
async def test_non_array_payload_is_a_failure(wire, kind):
    """A JSON object that carries data shapes (a non-array payload) is a malformed answer."""
    path = STATEMENT_PATHS.get(kind) or GROWTH_PATHS[kind]
    wire.add(path, json_response({"unexpected": "shape"}))

    with pytest.raises(ConvexValueError, match="non-array payload"):
        await FETCHERS[kind].fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
@pytest.mark.parametrize("kind", list(FETCHERS))
async def test_bare_string_payload_is_an_error_failure(wire, kind):
    """A bare JSON string is classified as an upstream error envelope by the shared helper."""
    path = STATEMENT_PATHS.get(kind) or GROWTH_PATHS[kind]
    wire.add(path, json_response("upstream exploded"))

    with pytest.raises(ConvexValueError, match="upstream exploded"):
        await FETCHERS[kind].fetch_data({"symbol": "AAPL"})


def test_limit_is_validated_before_any_request(wire):
    for kind, fetcher in FETCHERS.items():
        with pytest.raises(ValidationError):
            fetcher.transform_query({"symbol": "AAPL", "limit": 0})
        with pytest.raises(ValidationError):
            fetcher.transform_query({"symbol": "AAPL", "limit": -1})
    assert wire.requests == []


# --------------------------------------------------------------------------- #
# Balance sheet
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_balance_sheet_maps_head_and_metric_columns(wire):
    wire.add(BALANCE_PATH, json_response([balance_row()]))

    result = await ConvexvalueBalanceSheetFetcher.fetch_data({"symbol": "AAPL", "limit": None})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "annual"}  # limit=None stays home
    row = result.result[0]
    assert row.period_ending == date(2024, 9, 30)
    assert row.account_payables == 68960000000
    assert row.accounts_receivables == 0  # a real zero is data
    assert row.non_current_assets == 0  # totalNonCurrentAssets -> non_current_assets
    assert row.total_assets == 364980000000
    assert row.total_stockholders_equity == 56950000000
    assert row.total_equity == 57728000000
    assert row.total_liabilities_and_total_equity == 364980000000
    assert row.net_debt == 96673000000
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_balance_sheet_ttm_reads_ttm_endpoint(wire):
    wire.add(
        BALANCE_TTM_PATH,
        json_response([{"symbol": "AAPL", "date": "2025-06-28", "totalAssetsTTM": 370000000000}]),
    )

    result = await ConvexvalueBalanceSheetFetcher.fetch_data({"symbol": "AAPL", "period": "ttm"})

    assert wire.requests[0]["path"] == BALANCE_TTM_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "limit": 5}
    row = result.result[0]
    assert row.fiscal_period == "TTM"
    assert row.total_assets == 370000000000


# --------------------------------------------------------------------------- #
# Cash flow statement
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_cash_flow_maps_mechanical_snake_case(wire):
    wire.add(CASH_PATH, json_response([cash_row()]))

    result = await ConvexvalueCashFlowFetcher.fetch_data({"symbol": "AAPL", "period": "quarter"})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "quarter", "limit": 5}
    row = result.result[0]
    assert row.fiscal_period == "FY"
    assert row.net_income == 93736000000
    assert row.net_cash_provided_by_operating_activities == 118254000000
    assert row.net_cash_provided_by_investing_activities == -29000000
    assert row.net_cash_provided_by_financing_activities == -10000000
    assert row.capital_expenditure == -9447000000
    assert row.free_cash_flow == 108807000000


@pytest.mark.anyio
async def test_cash_flow_ttm_reads_ttm_endpoint(wire):
    wire.add(
        CASH_TTM_PATH,
        json_response([{"symbol": "AAPL", "date": "2025-06-28", "freeCashFlowTTM": 110000000000}]),
    )

    result = await ConvexvalueCashFlowFetcher.fetch_data({"symbol": "AAPL", "period": "ttm"})

    assert wire.requests[0]["path"] == CASH_TTM_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "limit": 5}
    assert result.result[0].fiscal_period == "TTM"
    assert result.result[0].free_cash_flow == 110000000000


# --------------------------------------------------------------------------- #
# Growth fetchers
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_income_growth_maps_standard_growth_names(wire):
    wire.add(INCOME_GROWTH_PATH, json_response([income_growth_row()]))

    result = await ConvexvalueIncomeGrowthFetcher.fetch_data({"symbol": "AAPL"})

    assert wire.requests[0]["path"] == INCOME_GROWTH_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "annual"}  # limit never travels upstream
    row = result.result[0]
    assert row.growth_revenue == 0.0502
    assert row.growth_ebit == 0.0984
    assert row.growth_basic_earnings_per_share == 0.1012  # growthEPS -> growth_basic_earnings_per_share
    assert row.growth_consolidated_net_income == 0.0657  # growthNetIncome -> growth_consolidated_net_income
    assert row.reported_currency == "USD"


@pytest.mark.anyio
async def test_balance_growth_maps_the_upstream_typos(wire):
    wire.add(BALANCE_GROWTH_PATH, json_response([balance_growth_row()]))

    result = await ConvexvalueBalanceGrowthFetcher.fetch_data({"symbol": "AAPL", "period": "quarter"})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "quarter"}
    row = result.result[0]
    assert row.growth_total_assets == 0.0341
    assert row.growth_other_total_shareholders_equity == 0.0023  # growthOthertotalStockholdersEquity
    assert row.growth_prepaid_expenses == -0.12  # growthPrepaids -> growth_prepaid_expenses
    assert row.growth_accumulated_other_comprehensive_income == 0.05  # ...IncomeLoss -> no-loss field
    assert row.reported_currency == "EUR"


@pytest.mark.anyio
async def test_cash_growth_fixes_activites_and_maps_compact_names(wire):
    wire.add(CASH_GROWTH_PATH, json_response([cash_growth_row()]))

    result = await ConvexvalueCashGrowthFetcher.fetch_data({"symbol": "AAPL"})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "annual"}
    row = result.result[0]
    assert row.growth_net_cash_from_operating_activities == 0.0657  # Activites spelling fixed
    assert row.growth_net_cash_from_investing_activities == -0.8
    assert row.growth_net_cash_from_financing_activities == -0.12
    assert row.growth_other_financing_activities == -0.5
    assert row.growth_acquisitions == 0.4  # growthAcquisitionsNet -> growth_acquisitions
    assert row.growth_repayment_of_debt == -0.1  # growthDebtRepayment -> growth_repayment_of_debt
    assert row.growth_net_change_in_cash_and_equivalents == 0.3  # growthNetChangeInCash -> ...
    assert row.growth_free_cash_flow == 0.11


# --------------------------------------------------------------------------- #
# Cell cleaning
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_placeholders_and_non_finite_values_become_none(wire):
    row = income_row(
        costOfRevenue="n/a",
        grossProfit="-",
        operatingExpenses=float("nan"),
        ebit=float("inf"),
        ebitda=float("-inf"),
        weightedAverageShsOut=10**400,  # overflows float(): a missing value, never a crash
    )
    wire.add(INCOME_PATH, json_response([row]))

    result = await ConvexvalueIncomeStatementFetcher.fetch_data({"symbol": "AAPL"})

    row_out = result.result[0]
    assert row_out.cost_of_revenue is None
    assert row_out.gross_profit is None
    assert row_out.total_operating_expenses is None
    assert row_out.ebit is None
    assert row_out.ebitda is None
    assert row_out.weighted_average_basic_shares_outstanding is None
    assert row_out.revenue == 391035000000  # healthy cells survive


@pytest.mark.anyio
async def test_numeric_strings_and_real_zero_are_kept(wire):
    row = income_row(revenue="391035000000", costOfRevenue=0, researchAndDevelopmentExpenses="0.0")
    wire.add(INCOME_PATH, json_response([row]))

    result = await ConvexvalueIncomeStatementFetcher.fetch_data({"symbol": "AAPL"})

    row_out = result.result[0]
    assert row_out.revenue == 391035000000
    assert row_out.cost_of_revenue == 0
    assert row_out.research_and_development_expense == 0


@pytest.mark.anyio
async def test_malformed_row_is_a_named_failure(wire):
    wire.add(INCOME_PATH, json_response([income_row(date="not-a-date")]))

    with pytest.raises(ConvexValueError, match="failed validation"):
        await ConvexvalueIncomeStatementFetcher.fetch_data({"symbol": "AAPL"})


# --------------------------------------------------------------------------- #
# Standard-model compatibility
# --------------------------------------------------------------------------- #


def test_data_models_strictly_extend_the_official_standard_models():
    from openbb_convexvalue.models.statements import (
        ConvexvalueBalanceGrowthData,
        ConvexvalueBalanceSheetData,
        ConvexvalueCashFlowData,
        ConvexvalueCashGrowthData,
        ConvexvalueIncomeGrowthData,
        ConvexvalueIncomeStatementData,
    )
    from openbb_core.provider.standard_models.balance_sheet import BalanceSheetData
    from openbb_core.provider.standard_models.balance_sheet_growth import BalanceSheetGrowthData
    from openbb_core.provider.standard_models.cash_flow import CashFlowStatementData
    from openbb_core.provider.standard_models.cash_flow_growth import CashFlowStatementGrowthData
    from openbb_core.provider.standard_models.income_statement import IncomeStatementData
    from openbb_core.provider.standard_models.income_statement_growth import IncomeStatementGrowthData

    pairs = {
        ConvexvalueIncomeStatementData: IncomeStatementData,
        ConvexvalueBalanceSheetData: BalanceSheetData,
        ConvexvalueCashFlowData: CashFlowStatementData,
        ConvexvalueIncomeGrowthData: IncomeStatementGrowthData,
        ConvexvalueBalanceGrowthData: BalanceSheetGrowthData,
        ConvexvalueCashGrowthData: CashFlowStatementGrowthData,
    }
    for concrete, standard in pairs.items():
        assert issubclass(concrete, standard)
        for name, field in standard.model_fields.items():
            assert concrete.model_fields[name].is_required() == field.is_required(), concrete.__name__
        assert "period_ending" in concrete.model_fields


def test_query_models_strictly_extend_the_official_standard_models():
    from openbb_convexvalue.models.statements import (
        ConvexvalueBalanceGrowthQueryParams,
        ConvexvalueBalanceSheetQueryParams,
        ConvexvalueCashFlowQueryParams,
        ConvexvalueCashGrowthQueryParams,
        ConvexvalueIncomeGrowthQueryParams,
        ConvexvalueIncomeStatementQueryParams,
    )
    from openbb_core.provider.standard_models.balance_sheet import BalanceSheetQueryParams
    from openbb_core.provider.standard_models.balance_sheet_growth import BalanceSheetGrowthQueryParams
    from openbb_core.provider.standard_models.cash_flow import CashFlowStatementQueryParams
    from openbb_core.provider.standard_models.cash_flow_growth import CashFlowStatementGrowthQueryParams
    from openbb_core.provider.standard_models.income_statement import IncomeStatementQueryParams
    from openbb_core.provider.standard_models.income_statement_growth import IncomeStatementGrowthQueryParams

    pairs = {
        ConvexvalueIncomeStatementQueryParams: IncomeStatementQueryParams,
        ConvexvalueBalanceSheetQueryParams: BalanceSheetQueryParams,
        ConvexvalueCashFlowQueryParams: CashFlowStatementQueryParams,
        ConvexvalueIncomeGrowthQueryParams: IncomeStatementGrowthQueryParams,
        ConvexvalueBalanceGrowthQueryParams: BalanceSheetGrowthQueryParams,
        ConvexvalueCashGrowthQueryParams: CashFlowStatementGrowthQueryParams,
    }
    for concrete, standard in pairs.items():
        assert issubclass(concrete, standard)
        assert concrete(symbol="AAPL").limit == 5  # default limit = 5 on every command


def test_growth_queries_reject_ttm_period():
    with pytest.raises(ValidationError):
        ConvexvalueIncomeGrowthFetcher.transform_query({"symbol": "AAPL", "period": "ttm"})
    with pytest.raises(ValidationError):
        ConvexvalueBalanceGrowthFetcher.transform_query({"symbol": "AAPL", "period": "ttm"})
    with pytest.raises(ValidationError):
        ConvexvalueCashGrowthFetcher.transform_query({"symbol": "AAPL", "period": "ttm"})
