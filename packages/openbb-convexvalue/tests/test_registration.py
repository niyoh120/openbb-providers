"""Registration and the POST routes (official CLI / server batch entry point).

The model-based route set is resolved from the installed entry points, so the
full route table is asserted by the end-to-end CLI check; here the invariants
that hold from the source tree are checked.
"""

from __future__ import annotations

import openbb_convexvalue
import pytest
from openbb_convexvalue.models.option_query import ConvexvalueOptionsQueryQueryParams
from openbb_convexvalue.models.option_screener import ConvexvalueOptionsScreenerQueryParams
from openbb_convexvalue.routes import query, router, screen

from .conftest import json_response


def test_provider_registers_the_shared_and_cv_only_models():
    assert openbb_convexvalue.provider.name == "convexvalue"
    assert openbb_convexvalue.provider.credentials == ["convexvalue_api_key", "convexvalue_api_base_url"]
    assert set(openbb_convexvalue.provider.fetcher_dict) == {
        # shared standard models: options & news
        "OptionsChains",
        "CompanyNews",
        "WorldNews",
        # shared standard models: financial statements & growth
        "IncomeStatement",
        "BalanceSheet",
        "CashFlowStatement",
        "IncomeStatementGrowth",
        "BalanceSheetGrowth",
        "CashFlowStatementGrowth",
        # shared standard models: ratios, metrics, reported & revenue segments
        "FinancialRatios",
        "KeyMetrics",
        "ReportedFinancials",
        "RevenueGeographic",
        "RevenueBusinessLine",
        # shared standard models: earnings & analyst estimates
        "HistoricalEps",
        "EarningsCallTranscript",
        "AnalystEstimates",
        # shared standard models: company reference & share statistics
        "EquityInfo",
        "EquityPeers",
        "KeyExecutives",
        "ExecutiveCompensation",
        "HistoricalEmployees",
        "HistoricalMarketCap",
        "ShareStatistics",
        # shared standard models: ownership, insider, government & filings
        "InstitutionalOwnership",
        "Form13FHR",
        "InsiderTrading",
        "GovernmentTrades",
        "CompanyFilings",
        # shared standard models: calendars, macro & fixed income
        "CalendarEarnings",
        "EconomicCalendar",
        "RiskPremium",
        "EconomicIndicators",
        "TreasuryRates",
        "YieldCurve",
        # shared standard models: ETF & index
        "EtfInfo",
        "EtfHoldings",
        "EtfSectors",
        "EtfCountries",
        "EtfEquityExposure",
        "NportDisclosure",
        "EtfSearch",
        "IndexConstituents",
        "AvailableIndices",
        # shared standard models: search & screener
        "EquitySearch",
        "EquityScreener",
        # CV-only commands (convexvalue.{options,news,equity,ownership}.*)
        "ConvexvalueOptionBars",
        "ConvexvalueOptionDaily",
        "ConvexvalueOptionQuery",
        "ConvexvalueOptionScreen",
        "ConvexvalueNewsPressReleases",
        "ConvexvalueNewsForex",
        "ConvexvalueNewsCrypto",
        "ConvexvalueNewsArticles",
        "ConvexvalueEquityLookup",
        "ConvexvalueOwnershipHolders",
        "ConvexvalueOwnershipFilings",
    }


def test_route_shape():
    # Model-based routes register only once the entry points are installed, so
    # this asserts the invariant in both states: query and screen are POST
    # (their bodies carry SQL / structured filters past GET parameter
    # validation), reads are GET.
    from openbb_core.app.route_iter import iter_api_routes

    routes = {route.path: route.methods for route in iter_api_routes(router.api_router)}
    assert routes["/options/query"] == {"POST"}
    assert routes["/options/screen"] == {"POST"}
    post_routes = {"/options/query", "/options/screen"}
    assert all(methods == {"GET"} for path, methods in routes.items() if path not in post_routes)
    # The CV-only namespaces are mounted under the provider root.
    cv_only = {
        "/options/historical",
        "/options/open_close",
        "/options/query",
        "/options/screen",
        "/news/press_releases",
        "/news/forex",
        "/news/crypto",
        "/news/articles",
        "/equity/lookup",
        "/ownership/holders",
        "/ownership/filings",
    }
    assert cv_only <= set(routes)


@pytest.mark.anyio
async def test_post_screen_route_accepts_the_structured_body(wire):
    wire.add(
        "/api/data/screen",
        json_response({"columns": ["ticker"], "rows": [["O:SPY260918C00600000"]], "row_count": 1}),
    )
    params = ConvexvalueOptionsScreenerQueryParams(
        underlying_symbol="SPY",
        extra_filters=[{"field": "open_interest", "op": "gte", "value": 4}],
        columns=["ticker"],
    )

    result = await screen(params)

    assert result.provider == "convexvalue"
    assert result.results[0].ticker == "O:SPY260918C00600000"
    assert result.extra["results_metadata"]["row_count"] == 1
    assert wire.requests[0]["body"]["filters"] == [
        {"field": "underlying_ticker", "op": "eq", "value": "SPY"},
        {"field": "open_interest", "op": "gte", "value": 4},
    ]


@pytest.mark.anyio
async def test_post_query_route_accepts_sql_with_commas_and_semicolon(wire):
    wire.add(
        "/api/data/query",
        json_response(
            {
                "rows": [{"underlying_ticker": "SPY", "total_oi": 1_230_000}],
                "row_count": 1,
                "truncated": False,
                "elapsed_ms": 12,
            }
        ),
    )
    sql = "SELECT underlying_ticker, SUM(open_interest) AS total_oi FROM options_snapshots GROUP BY 1;"

    result = await query(ConvexvalueOptionsQueryQueryParams(sql=sql, max_rows=5))

    assert result.provider == "convexvalue"
    # Dynamic columns survive: the row's raw SQL output columns are the record.
    assert result.results[0].underlying_ticker == "SPY"
    assert result.results[0].total_oi == 1_230_000
    assert result.extra["results_metadata"]["row_count"] == 1
    # The upstream body carries the SQL verbatim, commas and trailing semicolon included.
    assert wire.requests[0]["path"] == "/api/data/query"
    assert wire.requests[0]["body"] == {"sql": sql, "max_rows": 5}
