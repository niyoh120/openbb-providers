"""Company reference commands: the 7 standard models + the CV-only lookup.

Each fetcher is one FMP ``fmp/stable`` read through the CV proxy: field
mapping and missing-value cleaning, the lookup's four endpoints with its
exactly-one validation, the market-cap segmentation and default window, the
employee date filtering, and the shared boundaries (empty list = empty
success; error payload / malformed body = ``ConvexValueError``).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.company_reference import (
    MARKET_CAP_DEFAULT_DAYS,
    MARKET_CAP_SEGMENT_DAYS,
    ConvexvalueEquityInfoFetcher,
    ConvexvalueEquityLookupFetcher,
    ConvexvalueEquityPeersFetcher,
    ConvexvalueExecutiveCompensationFetcher,
    ConvexvalueHistoricalEmployeesFetcher,
    ConvexvalueHistoricalMarketCapFetcher,
    ConvexvalueKeyExecutivesFetcher,
    ConvexvalueShareStatisticsFetcher,
)
from openbb_convexvalue.window import utc_today
from pydantic import ValidationError

from .conftest import json_response

STABLE = "/api/data/fmp/stable"

PROFILE = {
    "symbol": "AAPL",
    "companyName": "Apple Inc.",
    "cik": "0000320193",
    "cusip": "037833100",
    "isin": "US0378331005",
    "exchange": "NASDAQ",
    "exchangeFullName": "NASDAQ Global Select",
    "currency": "USD",
    "website": "https://www.apple.com",
    "phone": "408-996-1010",
    "address": "One Apple Park Way",
    "city": "Cupertino",
    "state": "CA",
    "zip": "95014",
    "country": "US",
    "fullTimeEmployees": "164000",
    "sector": "Technology",
    "industry": "Consumer Electronics",
    "ceo": "Timothy Donald Cook",
    "description": "Designs smartphones.",
    "ipoDate": "1980-12-12",
    "price": "200.5",
    "beta": "1.24",
    "marketCap": "2960000000000",
    "isEtf": False,
    "isActivelyTrading": True,
    "isAdr": "false",
    "isFund": False,
    "image": "https://example.invalid/logo.png",
    "zeroField": "0",
}

PEERS = [
    {"symbol": "MSFT", "companyName": "Microsoft", "price": 415.0, "mktCap": 3080000000000},
    {"symbol": "GOOGL", "companyName": "Alphabet", "price": 175.0, "mktCap": 2180000000000},
    {"symbol": "DELL", "companyName": None, "price": 120.0, "mktCap": None},
]

EXECUTIVES = [
    {"title": "CEO", "name": "Tim Cook", "pay": 16425, "currencyPay": "USD", "gender": "M", "yearBorn": 1960},
    {"title": "CFO", "name": "Luca Maestri", "pay": None, "currencyPay": None, "gender": None, "yearBorn": None},
]

COMPENSATION = {
    "symbol": "AAPL",
    "cik": 320193,
    "companyName": "Apple Inc.",
    "filingDate": "2025-01-09",
    "acceptedDate": "2025-01-09 18:01:15",
    "nameAndPosition": "Tim Cook Chief Executive Officer",
    "year": 2024,
    "salary": 3000000,
    "bonus": 0,
    "stockAward": 45000000,
    "optionAward": None,
    "incentivePlanCompensation": None,
    "allOtherCompensation": 1393688,
    "total": 74609831,
    "url": None,
    "link": "https://www.sec.gov/Archives/edgar/data/320193/x",
}

EMPLOYEES = [
    {
        "periodOfReport": "2024-09-28",
        "filingDate": "2024-11-01",
        "employeeCount": 164000,
        "companyName": "Apple Inc.",
        "formType": "10-K",
        "source": "https://www.sec.gov/Archives/aapl-20240928.htm",
        "acceptedDate": "2024-11-01 18:02:00",
        "cik": 320193,
    },
    {
        "periodOfReport": "2023-09-30",
        "filingDate": "2023-11-03",
        "employeeCount": 161000,
        "companyName": "Apple Inc.",
        "formType": "10-K",
        "source": "https://www.sec.gov/Archives/aapl-20230930.htm",
        "acceptedDate": "2023-11-03 18:01:00",
        "cik": 320193,
    },
    {
        "periodOfReport": "2022-09-24",
        "filingDate": "2022-10-28",
        "employeeCount": 154000,
        "companyName": "Apple Inc.",
        "formType": "10-K",
        "source": "https://www.sec.gov/Archives/aapl-20220924.htm",
        "acceptedDate": "2022-10-28 18:01:00",
        "cik": 320193,
    },
    # A malformed row (no period, no count): dropped, never a failure.
    {"filingDate": None, "employeeCount": None},
]

MARKET_CAP_ROWS = [
    {"date": "2026-05-30", "symbol": "AAPL", "marketCap": 3.2e12},
    {"date": "2026-05-01", "symbol": "AAPL", "marketCap": 3.0e12},
    # Malformed (no date) and out-of-window rows: dropped.
    {"date": None, "symbol": "AAPL", "marketCap": 1.0},
    {"date": "2020-01-01", "symbol": "AAPL", "marketCap": 1.3e12},
    {"date": "2026-05-01", "symbol": "AAPL", "marketCap": 3.0e12},  # duplicate day
]

SHARES_FLOAT = {
    "symbol": "AAPL",
    "date": "2026-05-02",
    "freeFloat": 99.88,
    "floatShares": 15074371592,
    "outstandingShares": 15096602457,
    "source": "https://www.sec.gov/Archives/x",
}

SEARCH_ROW = {
    "symbol": "AAPL",
    "companyName": "Apple Inc.",
    "cik": "0000320193",
    "cusip": "037833100",
    "isin": "US0378331005",
    "exchange": "NASDAQ",
    "exchangeFullName": "NASDAQ Global Select",
    "currency": "USD",
    "marketCap": 2960000000000,
    "price": 200.5,
    "beta": 1.24,
    "exchangeShortName": "NASDAQ",
}

EMPTY_PAYLOADS = [
    json_response([]),
    json_response({"Error Message": "Invalid API KEY. Use your API key."}),
    json_response("an error string from the proxy"),
]


# --------------------------------------------------------------------------- #
# equity_info
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_equity_info_maps_fmp_profile_fields(wire):
    wire.add(f"{STABLE}/profile", json_response([PROFILE]))

    result = await ConvexvalueEquityInfoFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == f"{STABLE}/profile"
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    record = result.result[0]
    # standard EquityInfo fields through the alias map
    assert record.symbol == "AAPL"
    assert record.name == "Apple Inc."
    assert record.stock_exchange == "NASDAQ"
    assert record.company_url == "https://www.apple.com"
    assert record.business_phone_no == "408-996-1010"
    assert record.hq_address1 == "One Apple Park Way"
    assert record.hq_address_city == "Cupertino"
    assert record.hq_address_postal_code == "95014"
    assert record.hq_state == "CA"
    assert record.hq_country == "US"
    assert record.employees == 164000  # str -> int
    assert record.industry_category == "Consumer Electronics"
    assert record.long_description == "Designs smartphones."
    assert record.first_stock_price_date == date(1980, 12, 12)
    # extras declared on the CV subclass
    assert record.price == 200.5
    assert record.beta == 1.24
    assert record.market_cap == 2960000000000
    assert record.is_etf is False
    assert record.is_actively_trading is True
    assert record.is_adr is False
    assert record.is_fund is False
    # a real "0" string survives as 0 (never read as missing)
    assert record.model_dump().get("zeroField") == "0"
    assert result.metadata == {"returned": 1, "total": 1, "truncated": False}


@pytest.mark.anyio
async def test_equity_info_missing_markers_read_as_none(wire):
    row = {
        "symbol": "AAPL",
        "companyName": "NA",
        "description": "",
        "fullTimeEmployees": "N/A",
        "ipoDate": "N/A",
        "isEtf": "N/A",
    }
    wire.add(f"{STABLE}/profile", json_response([row]))

    result = await ConvexvalueEquityInfoFetcher.fetch_data({"symbol": "AAPL"})

    record = result.result[0]
    assert record.name is None
    assert record.long_description is None
    assert record.employees is None
    assert record.first_stock_price_date is None
    assert record.is_etf is None


# --------------------------------------------------------------------------- #
# equity_peers
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_equity_peers_one_row_per_symbol_sorted_by_market_cap(wire):
    wire.add(f"{STABLE}/stock-peers", json_response(PEERS))

    result = await ConvexvalueEquityPeersFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == f"{STABLE}/stock-peers"
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    # one row per peer symbol (the standard model shape), largest cap first
    assert [row.symbol for row in result.result] == ["MSFT", "GOOGL", "DELL"]
    assert result.result[0].market_cap == 3080000000000
    assert result.result[0].name == "Microsoft"
    # the peer without a cap sorts last without failing the command
    assert result.result[-1].symbol == "DELL"
    assert result.result[-1].market_cap is None


# --------------------------------------------------------------------------- #
# key_executives
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_key_executives_maps_title_and_name(wire):
    wire.add(f"{STABLE}/key-executives", json_response(EXECUTIVES))

    result = await ConvexvalueKeyExecutivesFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == f"{STABLE}/key-executives"
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    ceo, cfo = result.result
    assert (ceo.title, ceo.name) == ("CEO", "Tim Cook")
    assert ceo.pay == 16425
    assert ceo.currency_pay == "USD"
    assert ceo.year_born == 1960
    assert (cfo.title, cfo.name) == ("CFO", "Luca Maestri")
    assert cfo.pay is None


# --------------------------------------------------------------------------- #
# executive_compensation
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_executive_compensation_maps_all_fields(wire):
    wire.add(f"{STABLE}/governance-executive-compensation", json_response([COMPENSATION]))

    result = await ConvexvalueExecutiveCompensationFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == f"{STABLE}/governance-executive-compensation"
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    record = result.result[0]
    assert record.symbol == "AAPL"
    assert record.cik == "320193"  # int -> str, leading zeros never invented
    assert record.company_name == "Apple Inc."
    assert record.executive == "Tim Cook Chief Executive Officer"
    assert record.name_and_position == "Tim Cook Chief Executive Officer"
    assert record.filing_date == date(2025, 1, 9)
    assert record.accepted_date is not None and record.accepted_date.year == 2025
    assert record.year == 2024
    assert record.salary == 3_000_000
    assert record.bonus == 0  # a real 0 survives
    assert record.stock_award == 45_000_000
    assert record.option_award is None
    assert record.total == 74_609_831
    assert record.url == COMPENSATION["link"]
    # newest year first
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_executive_compensation_sorts_newest_year_first(wire):
    newer = {**COMPENSATION, "year": 2025, "nameAndPosition": "Second Officer"}
    wire.add(f"{STABLE}/governance-executive-compensation", json_response([COMPENSATION, newer]))

    result = await ConvexvalueExecutiveCompensationFetcher.fetch_data({"symbol": "AAPL"})

    assert [record.year for record in result.result] == [2025, 2024]
    assert result.result[0].name_and_position == "Second Officer"


# --------------------------------------------------------------------------- #
# historical_employees
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_historical_employees_maps_rows_and_sorts_descending(wire):
    wire.add(f"{STABLE}/historical-employee-count", json_response(EMPLOYEES))

    result = await ConvexvalueHistoricalEmployeesFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == f"{STABLE}/historical-employee-count"
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    assert [row.date for row in result.result] == [
        date(2024, 9, 28),
        date(2023, 9, 30),
        date(2022, 9, 24),
    ]
    assert [row.employees for row in result.result] == [164000, 161000, 154000]
    assert result.result[0].company_name == "Apple Inc."
    assert result.result[0].source == "10-K"  # formType
    assert result.result[0].url == EMPLOYEES[0]["source"]
    assert result.result[0].filing_date == date(2024, 11, 1)
    assert result.result[0].cik == "320193"
    assert result.metadata == {"returned": 3, "total": 3, "truncated": False}


@pytest.mark.anyio
async def test_historical_employees_filters_by_start_and_end_date(wire):
    wire.add(f"{STABLE}/historical-employee-count", json_response(EMPLOYEES))

    result = await ConvexvalueHistoricalEmployeesFetcher.fetch_data(
        {"symbol": "AAPL", "start_date": "2023-01-01", "end_date": "2024-01-01"}
    )

    assert [row.date for row in result.result] == [date(2023, 9, 30)]
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_historical_employees_filters_by_start_date_only(wire):
    wire.add(f"{STABLE}/historical-employee-count", json_response(EMPLOYEES))

    result = await ConvexvalueHistoricalEmployeesFetcher.fetch_data({"symbol": "AAPL", "start_date": "2023-09-30"})

    assert [row.date for row in result.result] == [date(2024, 9, 28), date(2023, 9, 30)]


def test_historical_employees_rejects_a_reversed_window():
    with pytest.raises(ValidationError, match="is after"):
        ConvexvalueHistoricalEmployeesFetcher.transform_query(
            {"symbol": "AAPL", "start_date": "2024-01-01", "end_date": "2023-01-01"}
        )


# --------------------------------------------------------------------------- #
# historical_market_cap
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_market_cap_default_window_is_last_365_days(wire):
    wire.add(f"{STABLE}/historical-market-capitalization", json_response(MARKET_CAP_ROWS))
    today = utc_today()

    result = await ConvexvalueHistoricalMarketCapFetcher.fetch_data({"symbol": "aapl"})

    body = wire.requests[0]["body"]
    expected_start = today - timedelta(days=MARKET_CAP_DEFAULT_DAYS - 1)
    assert body["symbol"] == "AAPL"
    assert body["from"] == expected_start.isoformat()
    assert body["to"] == today.isoformat()
    assert (today - date.fromisoformat(body["from"])).days == MARKET_CAP_DEFAULT_DAYS - 1
    # out-of-window and duplicated days are dropped; newest first
    assert [row.date for row in result.result] == [date(2026, 5, 30), date(2026, 5, 1)]
    assert result.result[0].market_cap == 3.2e12
    assert result.result[0].symbol == "AAPL"


@pytest.mark.anyio
async def test_market_cap_explicit_window_travels_verbatim(wire):
    wire.add(f"{STABLE}/historical-market-capitalization", json_response(MARKET_CAP_ROWS))

    await ConvexvalueHistoricalMarketCapFetcher.fetch_data(
        {"symbol": "AAPL", "start_date": "2026-05-01", "end_date": "2026-05-30"}
    )

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "from": "2026-05-01", "to": "2026-05-30"}


@pytest.mark.anyio
async def test_market_cap_segments_long_windows(wire):
    """A window longer than one 1,825-day segment is read as contiguous
    segments; the shared boundary day is de-duplicated."""
    start = date(2020, 1, 1)
    end = start + timedelta(days=MARKET_CAP_SEGMENT_DAYS * 2)
    segment = [
        {"date": start.isoformat(), "symbol": "AAPL", "marketCap": 1.3e12},
        {"date": "2020-01-02", "symbol": "AAPL", "marketCap": 1.31e12},
    ]

    def handler(_request):
        return json_response(segment)

    wire.add(f"{STABLE}/historical-market-capitalization", handler)

    result = await ConvexvalueHistoricalMarketCapFetcher.fetch_data(
        {"symbol": "AAPL", "start_date": start.isoformat(), "end_date": end.isoformat()}
    )

    requests = wire.requests
    assert len(requests) == 3  # ceil((2*1825+1)/1825) segments
    first_from = date.fromisoformat(requests[0]["body"]["from"])
    assert first_from == start
    # contiguous segments, each bounded by 1,825 days
    for earlier, later in zip(requests, requests[1:], strict=False):
        earlier_to = date.fromisoformat(earlier["body"]["to"])
        later_from = date.fromisoformat(later["body"]["from"])
        assert (later_from - earlier_to).days == 1
        assert (earlier_to - date.fromisoformat(earlier["body"]["from"])).days < MARKET_CAP_SEGMENT_DAYS
    last_to = date.fromisoformat(requests[-1]["body"]["to"])
    assert last_to == end
    # the same boundary day answered by two segments appears once
    days = [row.date for row in result.result]
    assert len(days) == len(set(days))


def test_market_cap_rejects_a_reversed_window():
    with pytest.raises(ValidationError, match="is after"):
        ConvexvalueHistoricalMarketCapFetcher.transform_query(
            {"symbol": "AAPL", "start_date": "2026-05-30", "end_date": "2026-05-01"}
        )


# --------------------------------------------------------------------------- #
# share_statistics
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_share_statistics_maps_shares_float(wire):
    wire.add(f"{STABLE}/shares-float", json_response([SHARES_FLOAT]))

    result = await ConvexvalueShareStatisticsFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == f"{STABLE}/shares-float"
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    record = result.result[0]
    assert record.symbol == "AAPL"
    assert record.date == date(2026, 5, 2)
    assert record.free_float == 99.88
    assert record.float_shares == 15074371592
    assert record.outstanding_shares == 15096602457
    assert record.source == SHARES_FLOAT["source"]


# --------------------------------------------------------------------------- #
# lookup: four endpoints, exactly-one validation
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("params", "endpoint", "body"),
    [
        ({"cik": "0000320193"}, "search-cik", {"cik": "0000320193"}),
        ({"cusip": "037833100"}, "search-cusip", {"cusip": "037833100"}),
        ({"isin": "US0378331005"}, "search-isin", {"isin": "US0378331005"}),
        # the symbol lookup converts to the FMP spelling (BRK.B -> BRK-B)
        ({"symbol": "brk.b"}, "search-exchange-variants", {"symbol": "BRK-B"}),
    ],
)
async def test_lookup_hits_the_matching_endpoint(wire, params, endpoint, body):
    wire.add(f"{STABLE}/{endpoint}", json_response([SEARCH_ROW]))

    result = await ConvexvalueEquityLookupFetcher.fetch_data(params)

    assert len(wire.requests) == 1
    assert wire.requests[0]["path"] == f"{STABLE}/{endpoint}"
    assert wire.requests[0]["body"] == body
    record = result.result[0]
    assert record.symbol == "AAPL"
    assert record.name == "Apple Inc."
    assert record.cik == "0000320193"
    assert record.cusip == "037833100"
    assert record.isin == "US0378331005"
    assert record.stock_exchange == "NASDAQ"
    assert record.exchange_full_name == "NASDAQ Global Select"
    assert record.market_cap == 2960000000000
    assert record.price == 200.5
    assert record.beta == 1.24


@pytest.mark.anyio
async def test_lookup_respects_the_limit(wire):
    rows = [{**SEARCH_ROW, "symbol": f"S{i}"} for i in range(5)]
    wire.add(f"{STABLE}/search-cusip", json_response(rows))

    result = await ConvexvalueEquityLookupFetcher.fetch_data({"cusip": "037833100", "limit": 2})

    assert [row.symbol for row in result.result] == ["S0", "S1"]
    assert result.metadata["truncated"] is True


def test_lookup_requires_exactly_one_identifier():
    with pytest.raises(ValidationError, match="exactly one"):
        ConvexvalueEquityLookupFetcher.transform_query({})
    with pytest.raises(ValidationError, match="exactly one"):
        ConvexvalueEquityLookupFetcher.transform_query({"cik": "1", "cusip": "2"})
    with pytest.raises(ValidationError, match="exactly one"):
        ConvexvalueEquityLookupFetcher.transform_query({"cik": "1", "isin": "2", "symbol": "A"})


# --------------------------------------------------------------------------- #
# shared boundaries: empty success / error payload / malformed body
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fetcher", "endpoint", "params"),
    [
        (ConvexvalueEquityInfoFetcher, "profile", {"symbol": "AAPL"}),
        (ConvexvalueEquityPeersFetcher, "stock-peers", {"symbol": "AAPL"}),
        (ConvexvalueKeyExecutivesFetcher, "key-executives", {"symbol": "AAPL"}),
        (ConvexvalueExecutiveCompensationFetcher, "governance-executive-compensation", {"symbol": "AAPL"}),
        (ConvexvalueHistoricalEmployeesFetcher, "historical-employee-count", {"symbol": "AAPL"}),
        (ConvexvalueHistoricalMarketCapFetcher, "historical-market-capitalization", {"symbol": "AAPL"}),
        (ConvexvalueShareStatisticsFetcher, "shares-float", {"symbol": "AAPL"}),
        (ConvexvalueEquityLookupFetcher, "search-cusip", {"cusip": "037833100"}),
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
        (ConvexvalueEquityInfoFetcher, "profile", {"symbol": "AAPL"}),
        (ConvexvalueEquityPeersFetcher, "stock-peers", {"symbol": "AAPL"}),
        (ConvexvalueKeyExecutivesFetcher, "key-executives", {"symbol": "AAPL"}),
        (ConvexvalueExecutiveCompensationFetcher, "governance-executive-compensation", {"symbol": "AAPL"}),
        (ConvexvalueHistoricalEmployeesFetcher, "historical-employee-count", {"symbol": "AAPL"}),
        (ConvexvalueHistoricalMarketCapFetcher, "historical-market-capitalization", {"symbol": "AAPL"}),
        (ConvexvalueShareStatisticsFetcher, "shares-float", {"symbol": "AAPL"}),
        (ConvexvalueEquityLookupFetcher, "search-cusip", {"cusip": "037833100"}),
    ],
)
@pytest.mark.parametrize("payload", EMPTY_PAYLOADS[1:])
async def test_error_payloads_raise_convex_value_error(wire, fetcher, endpoint, params, payload):
    wire.add(f"{STABLE}/{endpoint}", payload)

    with pytest.raises(ConvexValueError):
        await fetcher.fetch_data(params)

    assert len(wire.requests) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fetcher", "endpoint", "params"),
    [
        (ConvexvalueEquityInfoFetcher, "profile", {"symbol": "AAPL"}),
        (ConvexvalueEquityPeersFetcher, "stock-peers", {"symbol": "AAPL"}),
        (ConvexvalueKeyExecutivesFetcher, "key-executives", {"symbol": "AAPL"}),
        (ConvexvalueExecutiveCompensationFetcher, "governance-executive-compensation", {"symbol": "AAPL"}),
        (ConvexvalueHistoricalEmployeesFetcher, "historical-employee-count", {"symbol": "AAPL"}),
        (ConvexvalueHistoricalMarketCapFetcher, "historical-market-capitalization", {"symbol": "AAPL"}),
        (ConvexvalueShareStatisticsFetcher, "shares-float", {"symbol": "AAPL"}),
        (ConvexvalueEquityLookupFetcher, "search-cusip", {"cusip": "037833100"}),
    ],
)
async def test_malformed_non_list_bodies_raise_convex_value_error(wire, fetcher, endpoint, params):
    wire.add(f"{STABLE}/{endpoint}", json_response({"unexpected": "object"}))

    with pytest.raises(ConvexValueError, match="non-array"):
        await fetcher.fetch_data(params)


@pytest.mark.anyio
async def test_malformed_rows_inside_a_list_raise_convex_value_error(wire):
    wire.add(f"{STABLE}/shares-float", json_response([SHARES_FLOAT, "not-a-row"]))

    with pytest.raises(ConvexValueError, match="malformed row"):
        await ConvexvalueShareStatisticsFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_require_credentials_is_false_for_every_fetcher():
    fetchers = (
        ConvexvalueEquityInfoFetcher,
        ConvexvalueEquityPeersFetcher,
        ConvexvalueKeyExecutivesFetcher,
        ConvexvalueExecutiveCompensationFetcher,
        ConvexvalueHistoricalEmployeesFetcher,
        ConvexvalueHistoricalMarketCapFetcher,
        ConvexvalueShareStatisticsFetcher,
        ConvexvalueEquityLookupFetcher,
    )
    assert all(fetcher.require_credentials is False for fetcher in fetchers)


def test_equity_lookup_identifiers_reject_int_bool_with_zero_requests(wire):
    """Strict str-only CIK/CUSIP/ISIN/symbol (see ``strict_text``): stringifying
    an int would drop a CIK/CUSIP's leading zeros, so a bare CLI token must be
    quoted instead."""
    for field in ("cik", "cusip", "isin", "symbol"):
        for bad in (1067983, 37833100, True, False):
            with pytest.raises(ValidationError, match="quote pure digits"):
                ConvexvalueEquityLookupFetcher.transform_query({field: bad})
    assert ConvexvalueEquityLookupFetcher.transform_query({"cik": "0001067983"}).cik == "0001067983"
    assert wire.requests == []
