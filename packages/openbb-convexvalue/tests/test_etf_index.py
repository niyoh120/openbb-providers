"""ETF suite and index directory commands (FMP stable through CV).

Coverage: endpoint routing for all nine fetchers, percentage -> fraction
normalization, the NPORT missing-period directory resolution, the three index
aliases (plus ``^``-prefixed and bare aliases) with unknown-index rejection,
local filtering/truncation of the directory snapshots, and the shared
boundaries (empty list = empty success; error payload / malformed body =
``ConvexValueError``).
"""

from __future__ import annotations

from datetime import date
from typing import Union, get_args, get_origin

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.etf_index import (
    ConvexvalueAvailableIndicesFetcher,
    ConvexvalueEtfCountriesFetcher,
    ConvexvalueEtfExposureFetcher,
    ConvexvalueEtfHoldingsFetcher,
    ConvexvalueEtfInfoFetcher,
    ConvexvalueEtfSearchFetcher,
    ConvexvalueEtfSectorsFetcher,
    ConvexvalueIndexConstituentsFetcher,
    ConvexvalueIndexSearchFetcher,
    ConvexvalueIndexSnapshotsFetcher,
    ConvexvalueIndexSnapshotsQueryParams,
    ConvexvalueNportDisclosureFetcher,
)
from pydantic import ValidationError

from .conftest import json_response

STABLE = "/api/data/fmp/stable"

INFO = {
    "symbol": "SPY",
    "name": "SPDR S&P 500 ETF Trust",
    "etfCompany": "SPDR",
    "domicile": "US",
    "website": "https://www.ssga.com",
    "description": "Seeks to track the S&P 500.",
    "inceptionDate": "1993-01-22",
    "securityCusip": "78462F103",
    "isin": "US78462F1030",
    "assetClass": "Equity",
    "navCurrency": "USD",
    "holdingsCount": "603",
    "assetsUnderManagement": "612345678901",
    "expenseRatio": "0.0945",
    "netAssetValue": "601.23",
    "avgVolume": 74000000,
    "updatedAt": "2026-12-08 22:00:00",
}

HOLDINGS = [
    {
        "symbol": "AAPL",
        "name": "Apple Inc.",
        "securityCusip": "037833100",
        "isin": "US0378331005",
        "asset": "AAPL",
        "sharesNumber": 174_000_000,
        "marketValue": 98_000_000_000,
        "weightPercentage": 6.21,
        "updatedAt": "2026-12-08 22:00:00",
    },
    {
        "symbol": "MSFT",
        "name": "Microsoft Corp",
        "securityCusip": None,
        "isin": None,
        "asset": None,
        "sharesNumber": 91_000_000,
        "marketValue": 40_000_000_000,
        "weightPercentage": 0,  # a real zero: kept as 0.0
        "updatedAt": None,
    },
]

SECTORS = [
    {"sector": "Technology", "weightPercentage": 32.5},
    {"sector": "Health Care", "weightPercentage": "13.1"},
    {"sector": "Energy", "weightPercentage": "NA"},  # missing -> row dropped
]

COUNTRIES = [
    {"country": "United States", "weightPercentage": 97.8},
    {"country": "Japan", "weightPercentage": "1.2"},
]

EXPOSURE = [
    {
        "symbol": "SPY",
        "asset": "AAPL",
        "sharesNumber": 174_000_000,
        "marketValue": 98_000_000_000,
        "weightPercentage": 6.21,
    },
    {"symbol": "QQQ", "asset": "AAPL", "sharesNumber": None, "marketValue": None, "weightPercentage": None},
]

DISCLOSURE = {
    "symbol": "AAPL",
    "name": "Apple Inc.",
    "title": "Common Stock",
    "cusip": "037833100",
    "lei": None,
    "isin": "US0378331005",
    "otherId": None,
    "isRestrictedSec": "No",
    "fairValLevel": 1,
    "isCashCollateral": None,
    "isNonCashCollateral": None,
    "isLoanByFund": None,
    "loanValue": None,
    "issuerConditional": None,
    "assetConditional": None,
    "payoffProfile": "Long",
    "assetCat": "ETF",
    "issuerCat": None,
    "invCountry": "US",
    "balance": 1000,
    "units": "SH",
    "cur_cd": "USD",
    "valUsd": 231_000,
    "pctVal": 4.25,
    "date": "2026-09-30",
    "cik": 1108524,
    "acceptedDate": "2026-11-24 18:02:33",
}

DIRECTORY_DATES = [
    {"year": 2026, "quarter": 3},
    {"year": 2026, "quarter": 2},
    {"year": 2025, "quarter": 4},
]

ETF_LIST = [
    {"symbol": "SPY", "name": "SPDR S&P 500 ETF Trust"},
    {"symbol": "spyxx", "name": None},  # a symbol matching case-insensitively with no name
    {"symbol": "IWM", "name": "iShares Russell 2000 ETF"},
    {"symbol": None, "name": "No symbol row"},  # malformed: dropped
]

SP500 = [
    {"symbol": "AAPL", "name": "Apple Inc.", "sector": "Technology", "subSector": "Consumer Electronics"},
    {"symbol": "MSFT", "name": "Microsoft Corp", "sector": "Technology", "subSector": "Software"},
]

SP500_ROW_FULL = {
    **SP500[0],
    "headQuarter": "Cupertino, California",
    "dateFirstAdded": "1980-12-12",
    "cik": "320193",
    "founded": "1976-04-01",
}

INDEX_LIST = [
    {"symbol": "^GSPC", "name": "S&P 500", "exchange": "INDEX", "currency": "USD"},
    {"symbol": "VIX", "name": None, "exchange": "CBOE", "currency": None},
]

EMPTY_PAYLOADS = [
    json_response({"Error Message": "Invalid API KEY. Use your API key."}),
    json_response("an error string from the proxy"),
]


# --------------------------------------------------------------------------- #
# etf_info
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_etf_info_maps_fmp_fields(wire):
    wire.add(f"{STABLE}/etf/info", json_response([INFO]))

    result = await ConvexvalueEtfInfoFetcher.fetch_data({"symbol": "spy"})

    assert wire.requests[0]["path"] == f"{STABLE}/etf/info"
    assert wire.requests[0]["body"] == {"symbol": "SPY"}
    record = result.result[0]
    assert record.symbol == "SPY"
    assert record.name == "SPDR S&P 500 ETF Trust"
    assert record.issuer == "SPDR"
    assert record.inception_date == date(1993, 1, 22)
    assert record.holdings_count == 603  # str -> int
    assert record.aum == 612345678901
    assert record.expense_ratio == pytest.approx(0.0945)
    assert record.nav == pytest.approx(601.23)
    assert record.updated is not None and record.updated.year == 2026
    assert result.metadata == {"returned": 1, "total": 1, "truncated": False}


@pytest.mark.anyio
async def test_etf_info_multiple_symbols_pass_through(wire):
    wire.add(f"{STABLE}/etf/info", json_response([INFO, {"symbol": "IWM", "name": "iShares Russell 2000"}]))

    result = await ConvexvalueEtfInfoFetcher.fetch_data({"symbol": "SPY,IWM"})

    assert wire.requests[0]["body"] == {"symbol": "SPY,IWM"}
    assert [record.symbol for record in result.result] == ["SPY", "IWM"]


@pytest.mark.anyio
async def test_etf_info_missing_markers_read_as_none_and_zero_survives(wire):
    row = {"symbol": "SPY", "name": "SPDR", "etfCompany": "NA", "expenseRatio": "", "assetsUnderManagement": 0}
    wire.add(f"{STABLE}/etf/info", json_response([row]))

    result = await ConvexvalueEtfInfoFetcher.fetch_data({"symbol": "SPY"})

    record = result.result[0]
    assert record.issuer is None
    assert record.expense_ratio is None
    assert record.aum == 0.0  # a real 0 is a value


@pytest.mark.anyio
async def test_etf_info_rows_without_a_name_are_dropped_but_one_usable_keeps_success(wire):
    wire.add(f"{STABLE}/etf/info", json_response([INFO, {"symbol": "GHOST"}]))

    result = await ConvexvalueEtfInfoFetcher.fetch_data({"symbol": "SPY,GHOST"})

    assert [record.symbol for record in result.result] == ["SPY"]


@pytest.mark.anyio
async def test_etf_info_all_rows_malformed_raises(wire):
    wire.add(f"{STABLE}/etf/info", json_response([{"symbol": "GHOST"}]))

    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueEtfInfoFetcher.fetch_data({"symbol": "SPY"})


# --------------------------------------------------------------------------- #
# etf_holdings
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_etf_holdings_normalizes_weights_and_keeps_zero(wire):
    wire.add(f"{STABLE}/etf/holdings", json_response(HOLDINGS))

    result = await ConvexvalueEtfHoldingsFetcher.fetch_data({"symbol": "spy"})

    assert wire.requests[0]["path"] == f"{STABLE}/etf/holdings"
    assert wire.requests[0]["body"] == {"symbol": "SPY"}  # no limit sent upstream
    aapl, msft = result.result
    assert aapl.weight == pytest.approx(0.0621)
    assert aapl.name == "Apple Inc."
    assert aapl.cusip == "037833100"
    assert aapl.shares_number == 174_000_000
    assert aapl.market_value == 98_000_000_000
    assert aapl.updated_at is not None
    assert msft.weight == 0.0  # a real zero percentage stays a zero fraction
    assert msft.cusip is None
    assert msft.updated_at is None
    assert result.metadata == {"returned": 2, "total": 2, "truncated": False}


@pytest.mark.anyio
async def test_etf_holdings_limit_truncates_locally_in_upstream_order(wire):
    wire.add(f"{STABLE}/etf/holdings", json_response(HOLDINGS))

    result = await ConvexvalueEtfHoldingsFetcher.fetch_data({"symbol": "SPY", "limit": 1})

    assert [record.symbol for record in result.result] == ["AAPL"]  # upstream order, not weight sorted
    assert result.metadata["truncated"] is True


# --------------------------------------------------------------------------- #
# etf_sectors / etf_countries
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_etf_sectors_percent_to_fraction_with_queried_symbol(wire):
    wire.add(f"{STABLE}/etf/sector-weightings", json_response([SECTORS[0]]))

    result = await ConvexvalueEtfSectorsFetcher.fetch_data({"symbol": "spy"})

    assert wire.requests[0]["path"] == f"{STABLE}/etf/sector-weightings"
    assert wire.requests[0]["body"] == {"symbol": "SPY"}
    record = result.result[0]
    assert record.symbol == "SPY"
    assert record.sector == "Technology"
    assert record.weight == pytest.approx(0.325)


@pytest.mark.anyio
async def test_etf_sectors_drops_rows_without_sector_or_weight(wire):
    wire.add(f"{STABLE}/etf/sector-weightings", json_response(SECTORS))

    result = await ConvexvalueEtfSectorsFetcher.fetch_data({"symbol": "SPY"})

    assert [(record.sector, record.weight) for record in result.result] == [
        ("Technology", pytest.approx(0.325)),
        ("Health Care", pytest.approx(0.131)),
    ]


@pytest.mark.anyio
async def test_etf_countries_percent_to_fraction(wire):
    wire.add(f"{STABLE}/etf/country-weightings", json_response(COUNTRIES))

    result = await ConvexvalueEtfCountriesFetcher.fetch_data({"symbol": "spy"})

    assert wire.requests[0]["path"] == f"{STABLE}/etf/country-weightings"
    us, jp = result.result
    assert us.symbol == "SPY"
    assert us.weight == pytest.approx(0.978)
    assert jp.weight == pytest.approx(0.012)


# --------------------------------------------------------------------------- #
# etf_equity_exposure
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_etf_exposure_maps_reverse_holding_and_sorts_by_weight(wire):
    qqq_weightless = {**EXPOSURE[1], "weightPercentage": "1.5"}
    wire.add(f"{STABLE}/etf/asset-exposure", json_response([EXPOSURE[1], qqq_weightless, EXPOSURE[0]]))

    result = await ConvexvalueEtfExposureFetcher.fetch_data({"symbol": "aapl", "limit": 1})

    assert wire.requests[0]["path"] == f"{STABLE}/etf/asset-exposure"
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    # largest weight first, truncated to the limit
    assert [record.etf_symbol for record in result.result] == ["SPY"]
    record = result.result[0]
    assert record.equity_symbol == "AAPL"
    assert record.weight == pytest.approx(0.0621)
    assert record.market_value == 98_000_000_000
    assert record.shares == 174_000_000
    assert result.metadata["truncated"] is True


@pytest.mark.anyio
async def test_etf_exposure_missing_weight_sorts_last_and_reads_none(wire):
    wire.add(f"{STABLE}/etf/asset-exposure", json_response(EXPOSURE))

    result = await ConvexvalueEtfExposureFetcher.fetch_data({"symbol": "AAPL"})

    assert [record.etf_symbol for record in result.result] == ["SPY", "QQQ"]
    assert result.result[1].weight is None
    assert result.result[1].shares is None


# --------------------------------------------------------------------------- #
# nport_disclosure
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_nport_with_year_and_quarter_reads_the_body_directly(wire):
    wire.add(f"{STABLE}/funds/disclosure", json_response([DISCLOSURE]))

    result = await ConvexvalueNportDisclosureFetcher.fetch_data({"symbol": "SPY", "year": 2026, "quarter": 3})

    assert len(wire.requests) == 1  # fully specified: the body endpoint only
    assert wire.requests[0]["path"] == f"{STABLE}/funds/disclosure"
    assert wire.requests[0]["body"] == {"symbol": "SPY", "year": 2026, "quarter": 3}
    record = result.result[0]
    assert record.symbol == "AAPL"
    assert record.name == "Apple Inc."
    assert record.weight == pytest.approx(0.0425)  # pctVal percent -> fraction
    assert record.value == 231_000
    assert record.fair_value_level == 1
    assert record.asset_category == "ETF"
    assert record.country == "US"
    assert record.currency == "USD"
    assert record.as_of == date(2026, 9, 30)
    assert record.fund_cik == "1108524"  # int -> str
    assert record.accepted_date is not None and record.accepted_date.year == 2026


@pytest.mark.anyio
async def test_nport_cik_symbol_travels_as_cik(wire):
    wire.add(f"{STABLE}/funds/disclosure", json_response([DISCLOSURE]))

    await ConvexvalueNportDisclosureFetcher.fetch_data({"symbol": "1108524", "year": 2026, "quarter": 3})

    assert wire.requests[0]["body"] == {"cik": "1108524", "year": 2026, "quarter": 3}


@pytest.mark.anyio
async def test_nport_without_period_reads_the_directory_then_the_latest(wire):
    wire.add(f"{STABLE}/funds/disclosure-dates", json_response(DIRECTORY_DATES))
    wire.add(f"{STABLE}/funds/disclosure", json_response([DISCLOSURE]))

    result = await ConvexvalueNportDisclosureFetcher.fetch_data({"symbol": "SPY"})

    assert [request["path"] for request in wire.requests] == [
        f"{STABLE}/funds/disclosure-dates",
        f"{STABLE}/funds/disclosure",
    ]
    assert wire.requests[0]["body"] == {"symbol": "SPY"}
    assert wire.requests[1]["body"] == {"symbol": "SPY", "year": 2026, "quarter": 3}  # latest entry
    assert result.result[0].weight == pytest.approx(0.0425)


@pytest.mark.anyio
async def test_nport_year_only_takes_that_years_latest_quarter(wire):
    wire.add(f"{STABLE}/funds/disclosure-dates", json_response(DIRECTORY_DATES))
    wire.add(f"{STABLE}/funds/disclosure", json_response([DISCLOSURE]))

    await ConvexvalueNportDisclosureFetcher.fetch_data({"symbol": "SPY", "year": 2025})

    assert wire.requests[1]["body"] == {"symbol": "SPY", "year": 2025, "quarter": 4}


@pytest.mark.anyio
async def test_nport_quarter_only_takes_the_latest_year_with_it(wire):
    wire.add(
        f"{STABLE}/funds/disclosure-dates",
        json_response([{"year": 2026, "quarter": 1}, {"year": 2025, "quarter": 1}]),
    )
    wire.add(f"{STABLE}/funds/disclosure", json_response([DISCLOSURE]))

    await ConvexvalueNportDisclosureFetcher.fetch_data({"symbol": "SPY", "quarter": 1})

    assert wire.requests[1]["body"] == {"symbol": "SPY", "year": 2026, "quarter": 1}


@pytest.mark.anyio
async def test_nport_no_directory_match_is_an_empty_success(wire):
    wire.add(f"{STABLE}/funds/disclosure-dates", json_response(DIRECTORY_DATES))

    result = await ConvexvalueNportDisclosureFetcher.fetch_data({"symbol": "SPY", "year": 1999})

    assert len(wire.requests) == 1  # the body endpoint is never asked
    assert result.result == []
    assert result.metadata["returned"] == 0


@pytest.mark.anyio
async def test_nport_empty_directory_is_an_empty_success(wire):
    wire.add(f"{STABLE}/funds/disclosure-dates", json_response([]))

    result = await ConvexvalueNportDisclosureFetcher.fetch_data({"symbol": "SPY"})

    assert result.result == []


@pytest.mark.anyio
async def test_nport_malformed_directory_raises(wire):
    wire.add(
        f"{STABLE}/funds/disclosure-dates",
        json_response([{"year": "not-a-year", "quarter": None}, {"filed": True}]),
    )

    with pytest.raises(ConvexValueError, match="no valid period entry"):
        await ConvexvalueNportDisclosureFetcher.fetch_data({"symbol": "SPY"})


@pytest.mark.anyio
async def test_nport_directory_mixed_entries_take_the_valid_latest(wire):
    wire.add(
        f"{STABLE}/funds/disclosure-dates",
        json_response([{"year": 2026.5, "quarter": 3}, {"year": True, "quarter": 1}, {"year": 2026, "quarter": "2"}]),
    )
    wire.add(f"{STABLE}/funds/disclosure", json_response([DISCLOSURE]))

    await ConvexvalueNportDisclosureFetcher.fetch_data({"symbol": "SPY"})

    assert wire.requests[1]["body"] == {"symbol": "SPY", "year": 2026, "quarter": 2}


@pytest.mark.anyio
async def test_nport_limit_truncates_after_weight_sort(wire):
    lighter = {**DISCLOSURE, "symbol": "MSFT", "pctVal": 2.0}
    wire.add(f"{STABLE}/funds/disclosure", json_response([lighter, DISCLOSURE]))

    params = {"symbol": "SPY", "year": 2026, "quarter": 3, "limit": 1}
    result = await ConvexvalueNportDisclosureFetcher.fetch_data(params)

    assert [record.symbol for record in result.result] == ["AAPL"]  # heavier holding first
    assert result.metadata["truncated"] is True


# --------------------------------------------------------------------------- #
# etf_search (directory)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_etf_search_empty_query_returns_whole_directory_sorted(wire):
    wire.add(f"{STABLE}/etf-list", json_response(ETF_LIST))

    result = await ConvexvalueEtfSearchFetcher.fetch_data({})

    assert wire.requests[0]["path"] == f"{STABLE}/etf-list"
    assert wire.requests[0]["body"] == {}  # no params travel upstream
    assert [record.symbol for record in result.result] == ["IWM", "SPY", "spyxx"]  # symbol sort, casing kept
    assert result.result[0].name == "iShares Russell 2000 ETF"
    assert result.result[2].name is None


@pytest.mark.anyio
async def test_etf_search_filters_on_symbol_case_insensitively(wire):
    wire.add(f"{STABLE}/etf-list", json_response(ETF_LIST))

    result = await ConvexvalueEtfSearchFetcher.fetch_data({"query": "spy"})

    assert [record.symbol for record in result.result] == ["SPY", "spyxx"]


@pytest.mark.anyio
async def test_etf_search_filters_on_name_case_insensitively(wire):
    wire.add(f"{STABLE}/etf-list", json_response(ETF_LIST))

    result = await ConvexvalueEtfSearchFetcher.fetch_data({"query": "Russell 2000"})

    assert [record.symbol for record in result.result] == ["IWM"]


@pytest.mark.anyio
async def test_etf_search_no_match_is_an_empty_success(wire):
    wire.add(f"{STABLE}/etf-list", json_response(ETF_LIST))

    result = await ConvexvalueEtfSearchFetcher.fetch_data({"query": "no-such-etf"})

    assert result.result == []
    assert result.metadata == {"returned": 0, "total": 0, "truncated": False}


@pytest.mark.anyio
async def test_etf_search_limit_truncates_after_sort(wire):
    wire.add(f"{STABLE}/etf-list", json_response(ETF_LIST))

    result = await ConvexvalueEtfSearchFetcher.fetch_data({"limit": 1})

    assert [record.symbol for record in result.result] == ["IWM"]
    assert result.metadata["truncated"] is True


# --------------------------------------------------------------------------- #
# index_constituents
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_index_constituents_sp500_maps_fmp_fields(wire):
    wire.add(f"{STABLE}/sp500-constituent", json_response([SP500_ROW_FULL, SP500[1]]))

    result = await ConvexvalueIndexConstituentsFetcher.fetch_data({"symbol": "sp500"})

    assert wire.requests[0]["path"] == f"{STABLE}/sp500-constituent"
    assert wire.requests[0]["body"] == {}
    record = result.result[0]
    assert record.symbol == "AAPL"
    assert record.name == "Apple Inc."
    assert record.sector == "Technology"
    assert record.industry == "Consumer Electronics"  # subSector
    assert record.headquarter == "Cupertino, California"
    assert record.date_added == date(1980, 12, 12)
    assert record.cik == "320193"
    assert record.founded == "1976-04-01"  # non-ISO text survives as the string


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("symbol", "endpoint"),
    [
        ("sp500", "sp500-constituent"),
        ("gspc", "sp500-constituent"),
        ("^gspc", "sp500-constituent"),
        ("nasdaq", "nasdaq-constituent"),
        ("ndx", "nasdaq-constituent"),
        ("nasdaq100", "nasdaq-constituent"),
        ("^ndx", "nasdaq-constituent"),
        ("dowjones", "dowjones-constituent"),
        ("dji", "dowjones-constituent"),
        ("^dji", "dowjones-constituent"),
    ],
)
async def test_index_constituents_alias_routing(wire, symbol, endpoint):
    wire.add(f"{STABLE}/{endpoint}", json_response(SP500))

    result = await ConvexvalueIndexConstituentsFetcher.fetch_data({"symbol": symbol})

    assert wire.requests[0]["path"] == f"{STABLE}/{endpoint}"
    assert [record.symbol for record in result.result] == ["AAPL", "MSFT"]


def test_index_constituents_unknown_symbol_rejected_at_parameter_layer():
    for bad in ("ftse100", "^SPX", "russell", ""):
        with pytest.raises(ValueError, match="alias of sp500"):
            ConvexvalueIndexConstituentsFetcher.transform_query({"symbol": bad})


# --------------------------------------------------------------------------- #
# available_indices
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_available_indices_maps_and_sorts_by_symbol(wire):
    vxx_first = [{"symbol": "VXX", "name": "VIX Short-Term"}, *INDEX_LIST]
    wire.add(f"{STABLE}/index-list", json_response(vxx_first))

    result = await ConvexvalueAvailableIndicesFetcher.fetch_data({})

    assert wire.requests[0]["path"] == f"{STABLE}/index-list"
    assert wire.requests[0]["body"] == {}
    assert [record.symbol for record in result.result] == ["VIX", "VXX", "^GSPC"]  # ASCII symbol sort
    vix = result.result[0]
    assert vix.name is None
    assert vix.exchange == "CBOE"
    assert vix.currency is None
    gspc = result.result[2]
    assert gspc.name == "S&P 500"
    assert gspc.currency == "USD"
    assert result.result[1].name == "VIX Short-Term"


@pytest.mark.anyio
async def test_available_indices_limit_truncates_after_sort(wire):
    wire.add(f"{STABLE}/index-list", json_response(INDEX_LIST))

    result = await ConvexvalueAvailableIndicesFetcher.fetch_data({"limit": 1})

    assert [record.symbol for record in result.result] == ["VIX"]
    assert result.metadata["truncated"] is True


# --------------------------------------------------------------------------- #
# shared boundaries: empty success / error payload / malformed body
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fetcher", "endpoint", "params"),
    [
        (ConvexvalueEtfInfoFetcher, "etf/info", {"symbol": "SPY"}),
        (ConvexvalueEtfHoldingsFetcher, "etf/holdings", {"symbol": "SPY"}),
        (ConvexvalueEtfSectorsFetcher, "etf/sector-weightings", {"symbol": "SPY"}),
        (ConvexvalueEtfCountriesFetcher, "etf/country-weightings", {"symbol": "SPY"}),
        (ConvexvalueEtfExposureFetcher, "etf/asset-exposure", {"symbol": "AAPL"}),
        (ConvexvalueNportDisclosureFetcher, "funds/disclosure", {"symbol": "SPY", "year": 2026, "quarter": 3}),
        (ConvexvalueEtfSearchFetcher, "etf-list", {}),
        (ConvexvalueIndexConstituentsFetcher, "sp500-constituent", {"symbol": "sp500"}),
        (ConvexvalueAvailableIndicesFetcher, "index-list", {}),
    ],
)
async def test_empty_list_is_an_empty_success(wire, fetcher, endpoint, params):
    wire.add(f"{STABLE}/{endpoint}", json_response([]))

    result = await fetcher.fetch_data(params)

    assert result.result == []
    assert len(wire.requests) == 1
    assert result.metadata["returned"] == 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fetcher", "endpoint", "params"),
    [
        (ConvexvalueEtfInfoFetcher, "etf/info", {"symbol": "SPY"}),
        (ConvexvalueEtfHoldingsFetcher, "etf/holdings", {"symbol": "SPY"}),
        (ConvexvalueEtfSectorsFetcher, "etf/sector-weightings", {"symbol": "SPY"}),
        (ConvexvalueEtfCountriesFetcher, "etf/country-weightings", {"symbol": "SPY"}),
        (ConvexvalueEtfExposureFetcher, "etf/asset-exposure", {"symbol": "AAPL"}),
        (ConvexvalueNportDisclosureFetcher, "funds/disclosure", {"symbol": "SPY", "year": 2026, "quarter": 3}),
        (ConvexvalueEtfSearchFetcher, "etf-list", {}),
        (ConvexvalueIndexConstituentsFetcher, "sp500-constituent", {"symbol": "sp500"}),
        (ConvexvalueAvailableIndicesFetcher, "index-list", {}),
    ],
)
@pytest.mark.parametrize("payload", EMPTY_PAYLOADS)
async def test_error_payloads_raise_convex_value_error(wire, fetcher, endpoint, params, payload):
    wire.add(f"{STABLE}/{endpoint}", payload)

    with pytest.raises(ConvexValueError):
        await fetcher.fetch_data(params)

    assert len(wire.requests) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fetcher", "endpoint", "params"),
    [
        (ConvexvalueEtfInfoFetcher, "etf/info", {"symbol": "SPY"}),
        (ConvexvalueEtfHoldingsFetcher, "etf/holdings", {"symbol": "SPY"}),
        (ConvexvalueEtfSectorsFetcher, "etf/sector-weightings", {"symbol": "SPY"}),
        (ConvexvalueEtfCountriesFetcher, "etf/country-weightings", {"symbol": "SPY"}),
        (ConvexvalueEtfExposureFetcher, "etf/asset-exposure", {"symbol": "AAPL"}),
        (ConvexvalueNportDisclosureFetcher, "funds/disclosure", {"symbol": "SPY", "year": 2026, "quarter": 3}),
        (ConvexvalueEtfSearchFetcher, "etf-list", {}),
        (ConvexvalueIndexConstituentsFetcher, "sp500-constituent", {"symbol": "sp500"}),
        (ConvexvalueAvailableIndicesFetcher, "index-list", {}),
        (ConvexvalueIndexSnapshotsFetcher, "batch-index-quotes", {}),
        (ConvexvalueIndexSearchFetcher, "index-list", {}),
    ],
)
async def test_malformed_non_list_bodies_raise_convex_value_error(wire, fetcher, endpoint, params):
    wire.add(f"{STABLE}/{endpoint}", json_response({"unexpected": "object"}))

    with pytest.raises(ConvexValueError, match="non-array"):
        await fetcher.fetch_data(params)


@pytest.mark.anyio
async def test_index_constituents_historical_mode(wire):
    wire.add(
        f"{STABLE}/historical-sp500-constituent",
        json_response(
            [
                {
                    "dateAdded": "September 23, 2024",
                    "addedSecurity": "Palantir Technologies",
                    "removedTicker": "AAL",
                    "removedSecurity": "American Airlines Group",
                    "date": "2024-09-23",
                    "symbol": "PLTR",
                    "reason": "Market capitalization change.",
                },
                {
                    "dateAdded": "",
                    "addedSecurity": "",
                    "removedTicker": "OLD",
                    "removedSecurity": "Old Corp",
                    "date": "2025-01-15",
                    "symbol": "",
                    "reason": "Acquired.",
                },
            ]
        ),
    )

    result = await ConvexvalueIndexConstituentsFetcher.fetch_data({"symbol": "^GSPC", "historical": True})

    assert wire.requests[0]["path"] == f"{STABLE}/historical-sp500-constituent"
    assert [row.date for row in result.result] == [date(2025, 1, 15), date(2024, 9, 23)]
    assert result.result[0].symbol is None
    assert result.result[0].removed_symbol == "OLD"
    assert result.result[1].symbol == "PLTR"
    assert result.result[1].date_added == "September 23, 2024"


@pytest.mark.anyio
async def test_index_constituents_historical_added_ticker_backfills_symbol(wire):
    """FMP historical rows may name the addition only on ``addedTicker`` (no
    ``symbol`` key): the added ticker must survive, never be dropped as
    malformed."""
    wire.add(
        f"{STABLE}/historical-nasdaq-constituent",
        json_response(
            [
                {
                    "addedTicker": "NEW",
                    "addedSecurity": "New Corp",
                    "removedTicker": "OUT",
                    "removedSecurity": "Out Corp",
                    "date": "2025-03-03",
                    "dateAdded": "2024-06-01",
                    "reason": "Rebalance.",
                }
            ]
        ),
    )

    result = await ConvexvalueIndexConstituentsFetcher.fetch_data({"symbol": "ndx", "historical": True})

    assert len(result.result) == 1
    assert result.result[0].symbol == "NEW"
    assert result.result[0].removed_symbol == "OUT"
    assert result.result[0].date_added == date(2024, 6, 1)
    assert result.result[0].date == date(2025, 3, 3)  # the change day, distinct from date_added


def test_index_snapshots_region_is_a_plain_string_not_none():
    """The snapshots query keeps the standard model's required ``region`` (a
    str with default "us"): ``region=None`` never joins the merged route's
    region union (no NoneType choice for the shared command)."""
    annotation = ConvexvalueIndexSnapshotsQueryParams.model_fields["region"].annotation
    if get_origin(annotation) is Union:
        assert type(None) not in get_args(annotation)
    assert ConvexvalueIndexSnapshotsQueryParams(symbol="^GSPC").region == "us"


def test_index_snapshots_symbol_multiple_items_allowed_schema_extra():
    """The static-asset builder reads ``__json_schema_extra__`` to let the router
    accept ``symbol=["^GSPC", "^NDX"]`` (joined to a comma string before the
    provider sees it); without the tag the SDK list input is rejected."""
    assert ConvexvalueIndexSnapshotsQueryParams.__json_schema_extra__ == {"symbol": {"multiple_items_allowed": True}}


@pytest.mark.parametrize(
    "bad_symbol",
    ["", "   ", "^GSPC, ,^NDX", 123, True],
)
def test_index_snapshots_bad_symbol_rejected_before_any_request(bad_symbol, wire):
    """Blank, empty-item and non-string ``symbol`` values fail at the parameter
    layer with zero upstream requests — never as a silently unfiltered fetch."""
    with pytest.raises(ValidationError):
        ConvexvalueIndexSnapshotsQueryParams(symbol=bad_symbol)
    assert wire.requests == []


@pytest.mark.anyio
async def test_index_snapshots_multi_symbol_filter_normalizes_and_filters(wire):
    wire.add(
        f"{STABLE}/batch-index-quotes",
        json_response(
            [
                {
                    "symbol": "^NDX",
                    "name": "NASDAQ 100",
                    "price": 20000.5,
                },
                {
                    "symbol": "^GSPC",
                    "name": "S&P 500",
                    "price": 5800.0,
                },
                {
                    "symbol": "^DJI",
                    "name": "Dow Jones",
                    "price": 42000.0,
                },
            ]
        ),
    )

    result = await ConvexvalueIndexSnapshotsFetcher.fetch_data({"symbol": "^ndx, ^gspc"})

    assert len(wire.requests) == 1  # one upstream read regardless of the item count
    assert [row.symbol for row in result.result] == ["^GSPC", "^NDX"]  # both kept, sorted


@pytest.mark.anyio
async def test_index_snapshots_normalizes_percent_and_filters_locally(wire):
    wire.add(
        f"{STABLE}/batch-index-quotes",
        json_response(
            [
                {
                    "symbol": "^NDX",
                    "name": "NASDAQ 100",
                    "price": 20000.5,
                    "change": 200.0,
                    "changePercentage": 1.01,
                    "dayHigh": 20100.0,
                    "dayLow": 19800.0,
                    "open": 19850.0,
                    "previousClose": 19800.5,
                    "volume": 1000,
                    "exchange": "INDEX",
                },
                {
                    "symbol": "^GSPC",
                    "name": "S&P 500",
                    "price": 5800.0,
                    "change": 0.0,
                    "changePercentage": 0.0,
                    "volume": 500,
                },
            ]
        ),
    )

    all_rows = await ConvexvalueIndexSnapshotsFetcher.fetch_data({})
    assert wire.requests[0]["body"] == {"short": False}
    assert [row.symbol for row in all_rows.result] == ["^GSPC", "^NDX"]
    assert all_rows.result[0].change_percent == 0.0
    assert all_rows.result[1].change_percent == pytest.approx(0.0101)
    assert all_rows.result[1].high == 20100.0

    filtered = await ConvexvalueIndexSnapshotsFetcher.fetch_data({"symbol": "^ndx"})
    assert [row.symbol for row in filtered.result] == ["^NDX"]

    empty_hit = await ConvexvalueIndexSnapshotsFetcher.fetch_data({"symbol": "^MISSING"})
    assert empty_hit.result == []


@pytest.mark.anyio
async def test_index_search_filters_by_symbol_or_name(wire):
    wire.add(
        f"{STABLE}/index-list",
        json_response(
            [
                {"symbol": "^GSPC", "name": "S&P 500", "exchange": "SNP", "currency": "USD"},
                {"symbol": "^NDX", "name": "NASDAQ 100", "exchange": "NASDAQ", "currency": "USD"},
                {"symbol": "^NONAME", "name": "", "exchange": "INDEX", "currency": "USD"},
            ]
        ),
    )

    by_name = await ConvexvalueIndexSearchFetcher.fetch_data({"query": "nasdaq"})
    assert [row.symbol for row in by_name.result] == ["^NDX"]

    by_symbol = await ConvexvalueIndexSearchFetcher.fetch_data({"query": "gspc", "is_symbol": True})
    assert [row.symbol for row in by_symbol.result] == ["^GSPC"]

    full = await ConvexvalueIndexSearchFetcher.fetch_data({"query": "", "limit": 3})
    assert [row.symbol for row in full.result] == ["^GSPC", "^NDX", "^NONAME"]
    assert full.result[2].name == "^NONAME"


@pytest.mark.anyio
async def test_malformed_rows_inside_a_list_raise_convex_value_error(wire):
    wire.add(f"{STABLE}/etf/holdings", json_response([HOLDINGS[0], "not-a-row"]))

    with pytest.raises(ConvexValueError, match="malformed row"):
        await ConvexvalueEtfHoldingsFetcher.fetch_data({"symbol": "SPY"})


@pytest.mark.anyio
async def test_weights_that_will_not_parse_fail_loudly_when_nothing_usable_remains(wire):
    wire.add(f"{STABLE}/etf/sector-weightings", json_response([{"sector": "Energy", "weightPercentage": "garbage"}]))

    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueEtfSectorsFetcher.fetch_data({"symbol": "SPY"})


def test_require_credentials_is_false_for_every_fetcher():
    fetchers = (
        ConvexvalueEtfInfoFetcher,
        ConvexvalueEtfHoldingsFetcher,
        ConvexvalueEtfSectorsFetcher,
        ConvexvalueEtfCountriesFetcher,
        ConvexvalueEtfExposureFetcher,
        ConvexvalueNportDisclosureFetcher,
        ConvexvalueEtfSearchFetcher,
        ConvexvalueIndexConstituentsFetcher,
        ConvexvalueAvailableIndicesFetcher,
        ConvexvalueIndexSnapshotsFetcher,
        ConvexvalueIndexSearchFetcher,
    )
    assert all(fetcher.require_credentials is False for fetcher in fetchers)


def test_nport_query_validates_quarter_range():
    with pytest.raises(ValidationError):
        ConvexvalueNportDisclosureFetcher.transform_query({"symbol": "SPY", "quarter": 5})
    with pytest.raises(ValidationError):
        ConvexvalueNportDisclosureFetcher.transform_query({"symbol": "SPY", "quarter": 0})


def test_directory_queries_validate_limit():
    with pytest.raises(ValidationError):
        ConvexvalueEtfHoldingsFetcher.transform_query({"symbol": "SPY", "limit": 0})
    with pytest.raises(ValidationError):
        ConvexvalueAvailableIndicesFetcher.transform_query({"limit": -1})


def test_etf_search_query_rejects_int_bool_before_any_request(wire):
    """Strict str-only keyword (see ``strict_text``): a typed bare CLI token
    must be quoted, never stringified."""
    from openbb_convexvalue.models.etf_index import ConvexvalueEtfSearchFetcher as _EtfSearchFetcher

    for bad in (1108524, 5, True, False):
        with pytest.raises(ValidationError, match="quote pure digits"):
            _EtfSearchFetcher.transform_query({"query": bad})
    assert wire.requests == []
