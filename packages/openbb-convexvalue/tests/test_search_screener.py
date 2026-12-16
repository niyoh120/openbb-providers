"""Equity search (keyword + directory modes) and the FMP company screener.

The wire covers: the keyword endpoints (`search-symbol` / `search-name`) with
the blank-keyword skip and the upstream page cap, the `stock-list` directory
(filter -> symbol/name sort -> offset/limit window), the screener's selective
body mapping (only set filters travel) and the row cleaning, and the shared
boundaries (an empty list is an empty success; an error payload or a malformed
body raises `ConvexValueError`).
"""

from __future__ import annotations

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.search_screener import (
    SEARCH_PAGE_SIZE,
    ConvexvalueEquityScreenerFetcher,
    ConvexvalueEquitySearchFetcher,
)
from pydantic import ValidationError

from .conftest import json_response

STABLE = "/api/data/fmp/stable"

SEARCH_ROWS = [
    {"symbol": "AAPL", "companyName": "Apple Inc."},
    {"symbol": "AAPL-B", "name": "Apple Beta Corp."},
    {"symbol": "APLE", "companyName": None},
]

DIRECTORY_ROWS = [
    {"symbol": "msft", "companyName": "Microsoft"},
    {"symbol": "ZVZZT", "name": "Test Company"},
    {"symbol": "AAPL", "name": "Apple Inc."},
    {"symbol": "aple", "name": "Apple Hospitality REIT"},
    {"symbol": "NVDA", "companyName": "NVIDIA"},
    {"symbol": "AMZN", "companyName": "Amazon"},
]

SCREENER_ROW = {
    "symbol": "AAPL",
    "companyName": "Apple Inc.",
    "marketCap": "2960000000000",
    "sector": "Technology",
    "industry": "Consumer Electronics",
    "beta": "1.24",
    "price": 200.5,
    "lastAnnualDividend": "0.96",
    "volume": 52_000_000,
    "exchange": "NASDAQ Global Select",
    "exchangeShortName": "NASDAQ",
    "country": "US",
    "isEtf": False,
    "isFund": "false",
    "isActivelyTrading": True,
}

SCREENER_MISSING_ROW = {
    "symbol": "XXX",
    "companyName": "Missing Values Inc.",
    "marketCap": "N/A",
    "beta": "",
    "volume": None,
    "isEtf": "N/A",
}


# --------------------------------------------------------------------------- #
# search mode (search-symbol / search-name)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_symbol_search_hits_search_symbol_and_maps_names(wire):
    wire.add(f"{STABLE}/search-symbol", json_response(SEARCH_ROWS))

    result = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "aapl", "is_symbol": True})

    request = wire.requests[0]
    assert request["path"] == f"{STABLE}/search-symbol"
    assert request["body"] == {"query": "aapl", "limit": SEARCH_PAGE_SIZE}
    first, second, third = result.result
    assert first.symbol == "AAPL" and first.name == "Apple Inc."
    assert second.symbol == "AAPL-B" and second.name == "Apple Beta Corp."
    assert third.symbol == "APLE" and third.name is None
    # a page below the upstream cap reports its exact total
    assert result.metadata["total"] == 3
    assert result.metadata["upstream_cap"] is None
    assert result.metadata["returned"] == 3
    assert result.metadata["truncated"] is False


@pytest.mark.anyio
async def test_name_search_hits_search_name_with_exchange(wire):
    wire.add(f"{STABLE}/search-name", json_response(SEARCH_ROWS))

    await ConvexvalueEquitySearchFetcher.fetch_data({"query": "apple", "exchange": "NASDAQ"})

    request = wire.requests[0]
    assert request["path"] == f"{STABLE}/search-name"
    assert request["body"] == {"query": "apple", "exchange": "NASDAQ", "limit": SEARCH_PAGE_SIZE}


@pytest.mark.anyio
async def test_search_searches_page_with_offset_and_limit(wire):
    wire.add(f"{STABLE}/search-name", json_response(SEARCH_ROWS))

    result = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "apple", "offset": 1, "limit": 1})

    assert [row.symbol for row in result.result] == ["AAPL-B"]
    assert result.metadata == {
        "offset": 1,
        "limit": 1,
        "returned": 1,
        "total": 3,
        "truncated": True,
        "upstream_cap": None,
    }


@pytest.mark.anyio
async def test_search_full_page_has_an_unknown_total(wire):
    """A page at the upstream cap may continue beyond the cap: the total is
    unknown (`total=None`) and the cap is reported."""
    full_page = [{"symbol": f"S{i}", "name": f"Stock {i}"} for i in range(SEARCH_PAGE_SIZE)]
    wire.add(f"{STABLE}/search-name", json_response(full_page))

    result = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "stock", "limit": 3})

    assert result.metadata["total"] is None
    assert result.metadata["upstream_cap"] == SEARCH_PAGE_SIZE
    assert result.metadata["returned"] == 3
    assert len(result.result) == 3


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["search", "directory"])
async def test_blank_keyword(wire, mode):
    """The keyword endpoints answer the whole directory for a blank keyword:
    only the search mode skips the request; directory still reads the snapshot."""
    wire.add(f"{STABLE}/stock-list", json_response([]))

    result = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "  ", "mode": mode, "limit": 5})

    if mode == "search":
        assert wire.requests == []  # no request dispatched
        assert result.result == []
        assert result.metadata["total"] is None
    else:
        assert len(wire.requests) == 1
        assert result.result == []
        assert result.metadata["total"] == 0


# --------------------------------------------------------------------------- #
# directory mode (stock-list snapshot: filter -> sort -> page)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_directory_blank_keyword_returns_every_row_sorted(wire):
    wire.add(f"{STABLE}/stock-list", json_response(DIRECTORY_ROWS))

    result = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "", "mode": "directory"})

    request = wire.requests[0]
    assert request["path"] == f"{STABLE}/stock-list"
    assert request["body"] == {}  # the whole snapshot is asked once
    # sorted by symbol then name, case-insensitively (symbol reads upper-case)
    assert [row.symbol for row in result.result] == ["AAPL", "AMZN", "aple", "msft", "NVDA", "ZVZZT"]
    assert result.result[3].name == "Microsoft"
    assert result.metadata == {
        "offset": 0,
        "limit": None,
        "returned": 6,
        "total": 6,
        "truncated": False,
    }


@pytest.mark.anyio
async def test_directory_symbol_filter_matches_the_prefix(wire):
    """`is_symbol=True` keeps the symbol prefixes, case-insensitively: an
    exact match is the full prefix of itself."""
    wire.add(f"{STABLE}/stock-list", json_response(DIRECTORY_ROWS))

    result = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "a", "mode": "directory", "is_symbol": True})

    assert [row.symbol for row in result.result] == ["AAPL", "AMZN", "aple"]
    assert result.metadata["total"] == 3

    exact = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "aapl", "mode": "directory", "is_symbol": True})

    assert [row.symbol for row in exact.result] == ["AAPL"]


@pytest.mark.anyio
async def test_directory_substring_filter_matches_symbol_or_name(wire):
    """`is_symbol=False` keeps the case-insensitive substring matches on the
    symbol or the name; the sort key is the symbol, then the name."""
    wire.add(f"{STABLE}/stock-list", json_response(DIRECTORY_ROWS))

    result = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "apple", "mode": "directory"})

    # "aple" matches as a symbol substring; "AAPL" and "aple" match by name
    assert [row.symbol for row in result.result] == ["AAPL", "aple"]
    assert result.result[0].name == "Apple Inc."


@pytest.mark.anyio
async def test_directory_pagination_slices_the_sorted_rows(wire):
    wire.add(f"{STABLE}/stock-list", json_response(DIRECTORY_ROWS))

    result = await ConvexvalueEquitySearchFetcher.fetch_data(
        {"query": "", "mode": "directory", "offset": 4, "limit": 3}
    )

    # the sorted snapshot is [AAPL, AMZN, aple, msft, NVDA, ZVZZT]: the window
    # starts at index 4 and reads to the end (limit past the end is harmless)
    assert [row.symbol for row in result.result] == ["NVDA", "ZVZZT"]
    assert result.metadata == {
        "offset": 4,
        "limit": 3,
        "returned": 2,
        "total": 6,
        "truncated": False,
    }


@pytest.mark.anyio
async def test_directory_offset_past_the_end_is_an_empty_window(wire):
    wire.add(f"{STABLE}/stock-list", json_response(DIRECTORY_ROWS))

    result = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "", "mode": "directory", "offset": 99})

    assert result.result == []
    assert result.metadata["returned"] == 0
    assert result.metadata["total"] == 6


@pytest.mark.anyio
async def test_directory_no_match_is_an_empty_success(wire):
    wire.add(f"{STABLE}/stock-list", json_response(DIRECTORY_ROWS))

    result = await ConvexvalueEquitySearchFetcher.fetch_data({"query": "zzz-nothing", "mode": "directory"})

    assert result.result == []
    assert result.metadata["total"] == 0


# --------------------------------------------------------------------------- #
# screener (company-screener)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_screener_default_query_sends_only_the_limit(wire):
    wire.add(f"{STABLE}/company-screener", json_response([SCREENER_ROW]))

    result = await ConvexvalueEquityScreenerFetcher.fetch_data({})

    assert wire.requests[0]["path"] == f"{STABLE}/company-screener"
    assert wire.requests[0]["body"] == {"limit": 100}
    record = result.result[0]
    assert record.symbol == "AAPL"
    assert record.name == "Apple Inc."
    assert record.market_cap == 2_960_000_000_000
    assert record.sector == "Technology"
    assert record.industry == "Consumer Electronics"
    assert record.beta == 1.24
    assert record.price == 200.5
    assert record.last_annual_dividend == 0.96
    assert record.volume == 52_000_000
    assert record.exchange == "NASDAQ Global Select"
    assert record.exchange_short_name == "NASDAQ"
    assert record.country == "US"
    assert record.is_etf is False
    assert record.is_fund is False  # the "false" string parses
    assert record.is_actively_trading is True
    assert result.metadata["total"] == 1


@pytest.mark.anyio
async def test_screener_maps_all_filters_to_the_fmp_names(wire):
    wire.add(f"{STABLE}/company-screener", json_response([]))

    await ConvexvalueEquityScreenerFetcher.fetch_data(
        {
            "mktcap_min": 1_000_000_000,
            "mktcap_max": 100_000_000_000,
            "price_min": 5.0,
            "price_max": 500.0,
            "beta_min": 0.5,
            "beta_max": 2.0,
            "volume_min": 10_000,
            "volume_max": 10_000_000,
            "dividend_min": 0.1,
            "dividend_max": 10.0,
            "sector": "Technology",
            "industry": "Consumer Electronics",
            "country": "US",
            "exchange": "NASDAQ",
            "is_etf": False,
            "is_fund": True,
            "is_actively_trading": True,
            "limit": 25,
        }
    )

    assert wire.requests[0]["body"] == {
        "marketCapMoreThan": 1_000_000_000,
        "marketCapLowerThan": 100_000_000_000,
        "priceMoreThan": 5.0,
        "priceLowerThan": 500.0,
        "betaMoreThan": 0.5,
        "betaLowerThan": 2.0,
        "volumeMoreThan": 10_000,
        "volumeLowerThan": 10_000_000,
        "dividendMoreThan": 0.1,
        "dividendLowerThan": 10.0,
        "sector": "Technology",
        "industry": "Consumer Electronics",
        "country": "US",
        "exchange": "NASDAQ",
        "isEtf": False,
        "isFund": True,
        "isActivelyTrading": True,
        "limit": 25,
    }


@pytest.mark.anyio
async def test_screener_partial_filters_only_send_the_set_ones(wire):
    """A real `0` / `False` is a filter; the unset or blank ones stay out of the
    body, so another provider's same-named command fields never leak in."""
    wire.add(f"{STABLE}/company-screener", json_response([]))

    await ConvexvalueEquityScreenerFetcher.fetch_data({"mktcap_min": 0, "is_actively_trading": False, "sector": ""})

    assert wire.requests[0]["body"] == {
        "marketCapMoreThan": 0,
        "isActivelyTrading": False,
        "limit": 100,  # the default limit still scopes the answer
    }


@pytest.mark.anyio
async def test_screener_row_missing_values_read_as_none(wire):
    wire.add(f"{STABLE}/company-screener", json_response([SCREENER_ROW, SCREENER_MISSING_ROW]))

    result = await ConvexvalueEquityScreenerFetcher.fetch_data({})

    missing = result.result[1]
    assert missing.symbol == "XXX"
    assert missing.name == "Missing Values Inc."
    assert missing.market_cap is None
    assert missing.beta is None
    assert missing.volume is None
    assert missing.is_etf is None
    # unset fields default to None without failing the row
    assert missing.price is None and missing.country is None


@pytest.mark.anyio
async def test_screener_zeroes_are_values(wire):
    row = {
        "symbol": "ZERO",
        "companyName": "Zero Corp.",
        "beta": 0,
        "price": 0,
        "volume": 0,
        "lastAnnualDividend": 0.0,
        "isEtf": False,
    }
    wire.add(f"{STABLE}/company-screener", json_response([row]))

    record = (await ConvexvalueEquityScreenerFetcher.fetch_data({})).result[0]

    assert record.beta == 0.0
    assert record.price == 0.0
    assert record.volume == 0
    assert record.last_annual_dividend == 0.0
    assert record.is_etf is False


@pytest.mark.anyio
async def test_screener_limit_is_kept_in_metadata(wire):
    wire.add(f"{STABLE}/company-screener", json_response([SCREENER_ROW]))

    result = await ConvexvalueEquityScreenerFetcher.fetch_data({"limit": 10})

    assert result.metadata == {"returned": 1, "total": 1, "truncated": False}


# --------------------------------------------------------------------------- #
# shared boundaries: empty success, error payloads, malformed bodies
# --------------------------------------------------------------------------- #

_SEARCH_ROUTES = [
    ("search-symbol", {"query": "aapl", "is_symbol": True}),
    ("search-name", {"query": "aapl"}),
    ("stock-list", {"query": "", "mode": "directory"}),
]


@pytest.mark.anyio
@pytest.mark.parametrize(("path", "params"), _SEARCH_ROUTES)
async def test_search_empty_list_is_an_empty_success(wire, path, params):
    wire.add(f"{STABLE}/{path}", json_response([]))

    result = await ConvexvalueEquitySearchFetcher.fetch_data(params)

    assert result.result == []
    assert len(wire.requests) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(("path", "params"), _SEARCH_ROUTES)
async def test_search_error_payload_raises(wire, path, params):
    wire.add(f"{STABLE}/{path}", json_response({"Error Message": "Invalid API KEY. Use your API key."}))

    with pytest.raises(ConvexValueError):
        await ConvexvalueEquitySearchFetcher.fetch_data(params)

    assert len(wire.requests) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(("path", "params"), _SEARCH_ROUTES)
async def test_search_malformed_body_raises(wire, path, params):
    """A non-array body (or an error object inside the array) is a failed
    request, never a silently empty answer."""
    wire.add(f"{STABLE}/{path}", json_response({"not": "a list"}))

    with pytest.raises(ConvexValueError):
        await ConvexvalueEquitySearchFetcher.fetch_data(params)

    assert len(wire.requests) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "payload",
    [
        json_response([]),  # an empty list is a legal empty success
        json_response({"Error Message": "Invalid API KEY. Use your API key."}),
        json_response("an error string from the proxy"),
        json_response({"not": "a list"}),
    ],
)
async def test_screener_boundaries(wire, payload):
    wire.add(f"{STABLE}/company-screener", payload)

    if payload.content == b"[]":
        result = await ConvexvalueEquityScreenerFetcher.fetch_data({})
        assert result.result == []
        assert result.metadata["total"] == 0
    else:
        with pytest.raises(ConvexValueError):
            await ConvexvalueEquityScreenerFetcher.fetch_data({})
    assert len(wire.requests) == 1


def test_search_rejects_invalid_offset():
    with pytest.raises(ValidationError):
        ConvexvalueEquitySearchFetcher.transform_query({"offset": -1})


def test_search_rejects_invalid_limit():
    with pytest.raises(ValidationError):
        ConvexvalueEquitySearchFetcher.transform_query({"limit": 0})


def test_equity_search_query_rejects_int_bool_with_zero_requests(wire):
    """Strict str-only keyword: the CLI's ast.literal_eval types a bare
    pure-digit token, which must be quoted, never stringified."""
    for bad in (600519, 5, True, False):
        with pytest.raises(ValidationError, match="quote pure digits"):
            ConvexvalueEquitySearchFetcher.transform_query({"query": bad})
    assert wire.requests == []
