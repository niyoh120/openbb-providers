"""Ownership, 13F, insider, congressional and SEC-filing commands through CV.

Covered through the ``wire`` fixture (a mocked upstream recording every POST):
endpoint and parameter selection per route, the period resolution (the latest
ended quarter for the stock-keyed reads, the CIK's ``dates`` directory for the
13F extract), the chamber merge of the congressional trades, the symbol
omission that switches every feed to its latest page, the field mappings
(percent points -> fractions, acronym keys, acceptance instants) and the
shared boundaries (empty list = empty success; error payload / malformed
body / malformed row = ``ConvexValueError``).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import httpx
import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.ownership_filings import (
    DISCOVERY_MAX_WINDOW_DAYS,
    SEC_PAGE_SIZE,
    ConvexvalueCompanyFilingsFetcher,
    ConvexvalueDiscoveryFilingsFetcher,
    ConvexvalueEquityOwnershipFetcher,
    ConvexvalueForm13FData,
    ConvexvalueForm13FFetcher,
    ConvexvalueGovernmentTradesFetcher,
    ConvexvalueInsiderTradingFetcher,
    ConvexvalueInstitutionalOwnershipFetcher,
    ConvexvalueOwnershipFilingsFetcher,
    _filing_window,
    latest_ended_quarter,
)
from pydantic import ValidationError

from .conftest import json_response

STABLE = "/api/data/fmp/stable"


def _fixed_now(monkeypatch: pytest.MonkeyPatch, year: int, quarter: int) -> None:
    """Freeze the module's latest-ended-quarter resolution for deterministic period assertions."""
    monkeypatch.setattr(
        "openbb_convexvalue.models.ownership_filings.latest_ended_quarter",
        lambda now=None: (year, quarter),
    )


def _paged(path: str, pages: dict[int, list[dict]], key: str = "page") -> httpx.Response | None:
    def handler(request: httpx.Request) -> httpx.Response:
        page = json.loads(request.content).get(key, 0)
        return json_response(pages.get(page, []))

    return None if False else None


# --------------------------------------------------------------------------- #
# 1. institutional ownership (symbol-positions-summary)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_institutional_resolves_period_and_normalizes_percent(wire, monkeypatch):
    _fixed_now(monkeypatch, 2026, 3)
    wire.add(
        f"{STABLE}/institutional-ownership/symbol-positions-summary",
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "cik": "0000320193",
                    "date": "2026-09-30",
                    "investorsHolding": 6497,
                    "ownershipPercent": 66.4934,
                    "lastOwnershipPercent": 66.5,
                    "changeInOwnershipPercentage": -0.01,
                    "putCallRatio": 0.8388,
                    "totalInvested": 2826077412896.0,
                    "numberOf13Fshares": 9255867768,
                    "changeInOwnership": -0.2452,
                }
            ]
        ),
    )

    result = await ConvexvalueInstitutionalOwnershipFetcher.fetch_data({"symbol": "aapl"})

    # both period parts missing -> the latest ended UTC quarter travels on the wire
    assert wire.requests[0]["path"] == f"{STABLE}/institutional-ownership/symbol-positions-summary"
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "year": 2026, "quarter": 3}
    record = result.result[0]
    assert record.symbol == "AAPL"
    assert record.cik == "0000320193"
    assert record.date == date(2026, 9, 30)
    assert record.investors_holding == 6497
    assert record.ownership_percent == pytest.approx(0.664934)
    assert record.last_ownership_percent == pytest.approx(0.665)
    assert record.ownership_percent_change == pytest.approx(-0.0001)
    assert record.ownership_points_change == pytest.approx(-0.2452)
    assert record.put_call_ratio == 0.8388
    assert record.number_of_13f_shares == 9255867768


@pytest.mark.anyio
async def test_institutional_explicit_period_travels_verbatim(wire):
    wire.add(f"{STABLE}/institutional-ownership/symbol-positions-summary", json_response([]))

    result = await ConvexvalueInstitutionalOwnershipFetcher.fetch_data({"symbol": "AAPL", "year": 2025, "quarter": 4})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "year": 2025, "quarter": 4}
    assert result.result == []


def test_institutional_rejects_a_half_specified_period():
    with pytest.raises(ValidationError, match="year and quarter"):
        ConvexvalueInstitutionalOwnershipFetcher.transform_query({"symbol": "AAPL", "year": 2025})
    with pytest.raises(ValidationError, match="year and quarter"):
        ConvexvalueInstitutionalOwnershipFetcher.transform_query({"symbol": "AAPL", "quarter": 2})
    with pytest.raises(ValidationError, match="quarter"):
        ConvexvalueInstitutionalOwnershipFetcher.transform_query({"symbol": "AAPL", "year": 2025, "quarter": 5})


@pytest.mark.anyio
async def test_institutional_maps_the_raw_ownership_alias_and_keeps_zero(wire, monkeypatch):
    _fixed_now(monkeypatch, 2026, 3)
    wire.add(
        f"{STABLE}/institutional-ownership/symbol-positions-summary",
        json_response(
            [
                {"symbol": "AAPL", "date": "2026-09-30", "ownership": 0.0, "lastOwnership": 0.0},
                # a percentage that will not parse is a malformed row: dropped
                {"symbol": "AAPL", "date": "2026-09-30", "ownership": "garbage"},
            ]
        ),
    )

    result = await ConvexvalueInstitutionalOwnershipFetcher.fetch_data({"symbol": "AAPL"})

    assert len(result.result) == 1
    assert result.result[0].ownership_percent == 0.0


# --------------------------------------------------------------------------- #
# 2. form 13F (institutional-ownership/extract + dates)
# --------------------------------------------------------------------------- #


def _wire_dates(wire, periods: list[dict]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return json_response(periods)

    wire.add(f"{STABLE}/institutional-ownership/dates", handler)


EXTRACT_ROW = {
    "acceptedDate": "2026-11-16",
    "cik": "0001067983",
    "name": "BERKSHIRE HATHAWAY INC",
    "date": "2026-09-30",
    "filingDate": "2026-11-16",
    "finalLink": "https://sec/60471.xml",
    "link": "https://sec/index.htm",
    "nameOfIssuer": "NVR INC",
    "putCallShare": "",
    "securityCusip": "62944T105",
    "shares": 11112,
    "sharesType": "SH",
    "symbol": "NVR",
    "titleOfClass": "COM",
    "value": 68387582,
}


@pytest.mark.anyio
async def test_form13f_without_period_reads_the_dates_directory_first(wire):
    _wire_dates(wire, [{"year": 2026, "quarter": 3, "date": "2026-09-30"}, {"year": 2026, "quarter": 2}])
    wire.add(f"{STABLE}/institutional-ownership/extract", json_response([EXTRACT_ROW]))

    result = await ConvexvalueForm13FFetcher.fetch_data({"cik": "1067983"})

    # the missing period is resolved through the CIK's dates directory: its latest entry
    assert wire.requests[0]["path"] == f"{STABLE}/institutional-ownership/dates"
    assert wire.requests[0]["body"] == {"cik": "1067983"}
    assert wire.requests[1]["path"] == f"{STABLE}/institutional-ownership/extract"
    assert wire.requests[1]["body"] == {"cik": "1067983", "year": 2026, "quarter": 3, "page": 0, "limit": 30}
    record = result.result[0]
    assert record.period_ending == date(2026, 9, 30)
    assert record.issuer == "NVR INC"
    assert record.cusip == "62944T105"
    assert record.asset_class == "COM"
    assert record.principal_amount == 11112
    assert record.value == 68387582
    assert record.security_type == "SH"
    assert record.option_type is None  # an empty putCallShare is plain shares
    assert record.symbol == "NVR"
    assert record.filing_date == date(2026, 11, 16)
    assert record.accepted_date == datetime(2026, 11, 16, tzinfo=timezone.utc)
    assert record.filing_url == "https://sec/index.htm"
    assert record.document_url == "https://sec/60471.xml"
    assert record.institution_cik == "0001067983"
    assert record.institution_name == "BERKSHIRE HATHAWAY INC"


@pytest.mark.anyio
async def test_form13f_resolves_a_lone_year_through_the_dates_directory(wire):
    _wire_dates(wire, [{"year": 2026, "quarter": 2}, {"year": 2025, "quarter": 4}])
    wire.add(f"{STABLE}/institutional-ownership/extract", json_response([]))

    result = await ConvexvalueForm13FFetcher.fetch_data({"cik": "1067983", "year": 2025})

    # the lone year keeps its quarters: the directory's latest 2025 entry wins
    assert wire.requests[1]["body"]["year"] == 2025
    assert wire.requests[1]["body"]["quarter"] == 4
    assert result.result == []


@pytest.mark.anyio
async def test_form13f_explicit_period_skips_the_directory(wire):
    wire.add(f"{STABLE}/institutional-ownership/extract", json_response([EXTRACT_ROW]))

    await ConvexvalueForm13FFetcher.fetch_data({"cik": "1067983", "year": 2026, "quarter": 2})

    assert [request["path"] for request in wire.requests] == [f"{STABLE}/institutional-ownership/extract"]
    assert wire.requests[0]["body"] == {"cik": "1067983", "year": 2026, "quarter": 2, "page": 0, "limit": 30}


@pytest.mark.anyio
async def test_form13f_call_option_of_the_same_ticker_is_its_own_row(wire):
    _wire_dates(wire, [{"year": 2026, "quarter": 3}])
    wire.add(
        f"{STABLE}/institutional-ownership/extract",
        json_response(
            [
                {**EXTRACT_ROW, "titleOfClass": "COM", "shares": 100, "value": 200},
                {
                    **EXTRACT_ROW,
                    "titleOfClass": "CALL",
                    "putCallShare": "Call",
                    "shares": 300,
                    "value": 50,
                },
            ]
        ),
    )

    result = await ConvexvalueForm13FFetcher.fetch_data({"cik": "1067983", "year": 2026, "quarter": 3})

    assert [(row.option_type, row.value) for row in result.result] == [(None, 200), ("call", 50)]


@pytest.mark.anyio
async def test_form13f_empty_dates_directory_is_an_error(wire):
    _wire_dates(wire, [])

    with pytest.raises(ConvexValueError, match="no filing period"):
        await ConvexvalueForm13FFetcher.fetch_data({"cik": "1067983"})
    # the failed lookup never reaches the extract endpoint
    assert [request["path"] for request in wire.requests] == [f"{STABLE}/institutional-ownership/dates"]


def test_form13f_requires_symbol_or_cik():
    with pytest.raises(ValidationError, match="symbol or cik"):
        ConvexvalueForm13FFetcher.transform_query({})
    with pytest.raises(ValidationError, match="mutually exclusive"):
        ConvexvalueForm13FFetcher.transform_query({"symbol": "A", "cik": "1"})
    with pytest.raises(ValidationError, match="date and year/quarter"):
        ConvexvalueForm13FFetcher.transform_query({"cik": "1", "date": "2026-09-30", "year": 2026})
    with pytest.raises(ValidationError, match="year and quarter"):
        ConvexvalueForm13FFetcher.transform_query({"symbol": "A", "year": 2026})


def test_form13f_data_accepts_the_standard_required_set():
    record = ConvexvalueForm13FData.model_validate(
        {
            "date": "2023-09-30",
            "nameOfIssuer": "CHORD",
            "securityCusip": "674215207",
            "titleOfClass": "COM",
            "shares": 13280,
            "value": 2152290,
            "sharesType": "PRN",
            "putCallShare": "Put",
        }
    )
    assert record.security_type == "PRN"
    assert record.option_type == "put"
    with pytest.raises(ValidationError):
        ConvexvalueForm13FData.model_validate({"nameOfIssuer": "X"})  # no period / cusip / shares / value


# --------------------------------------------------------------------------- #
# 3. insider trading (insider-trading/search | latest)
# --------------------------------------------------------------------------- #


def _insider_row(symbol: str, cik: str, name: str, filed: str, tx: str, ttype: str = "S-Sale") -> dict:
    return {
        "symbol": symbol,
        "companyCik": "0000320193",
        "reportingCik": cik,
        "reportingName": name,
        "filingDate": filed,
        "transactionDate": tx,
        "transactionType": ttype,
        "securitiesTransacted": 100,
        "securitiesOwned": 1000,
        "price": 10.0,
        "securityName": "Common Stock",
        "directOrIndirect": "D",
        "typeOfOwner": "officer",
        "acquisitionOrDisposition": "D",
        "formType": "4",
        "url": f"https://sec/{filed}/{cik}",
    }


@pytest.mark.anyio
async def test_insider_with_symbol_hits_search_and_maps_the_row(wire):
    wire.add(
        f"{STABLE}/insider-trading/search",
        json_response([_insider_row("WHF", "0001050047", "BOLDUC JOHN", "2026-06-05", "2026-06-05", "P-Purchase")]),
    )

    result = await ConvexvalueInsiderTradingFetcher.fetch_data({"symbol": "whf", "transaction_type": "P-Purchase"})

    assert wire.requests[0]["path"] == f"{STABLE}/insider-trading/search"
    assert wire.requests[0]["body"] == {"symbol": "WHF", "transactionType": "P-Purchase", "page": 0, "limit": 100}
    record = result.result[0]
    assert record.symbol == "WHF"
    assert record.filing_date == date(2026, 6, 5)
    assert record.transaction_date == date(2026, 6, 5)
    assert record.owner_cik == "0001050047"
    assert record.company_cik == "0000320193"
    assert record.owner_name == "BOLDUC JOHN"
    assert record.transaction_type == "P-Purchase"
    assert record.filing_url == "https://sec/2026-06-05/0001050047"
    assert record.form_type == "4"
    assert record.security_type == "Common Stock"
    assert record.ownership_type == "D"


@pytest.mark.anyio
async def test_insider_with_reporting_cik_hits_search(wire):
    row = _insider_row("X", "7", "N", "2026-11-01", "2026-11-01")
    wire.add(f"{STABLE}/insider-trading/search", json_response([row]))

    result = await ConvexvalueInsiderTradingFetcher.fetch_data({"reporting_cik": "0001494730"})

    assert wire.requests[0]["body"] == {"reportingCik": "0001494730", "page": 0, "limit": 100}
    assert result.result[0].owner_cik == "7"


@pytest.mark.anyio
async def test_insider_without_symbol_hits_latest(wire):
    wire.add(
        f"{STABLE}/insider-trading/latest",
        json_response([_insider_row("WHF", "1", "A", "2026-06-05", "2026-06-05")]),
    )

    result = await ConvexvalueInsiderTradingFetcher.fetch_data({})

    assert wire.requests[0]["path"] == f"{STABLE}/insider-trading/latest"
    assert wire.requests[0]["body"] == {"page": 0, "limit": 100}
    assert result.metadata["endpoint"] == "insider-trading/latest"
    assert result.result[0].symbol == "WHF"


@pytest.mark.anyio
async def test_insider_sorts_filing_date_desc_and_limits(wire):
    rows = [
        _insider_row("A", "1", "A", "2026-06-01", "2026-06-01"),
        _insider_row("B", "2", "B", "2026-06-03", "2026-06-02"),
        _insider_row("C", "3", "C", "2026-06-02", "2026-06-03"),
    ]
    wire.add(f"{STABLE}/insider-trading/latest", json_response(rows))

    result = await ConvexvalueInsiderTradingFetcher.fetch_data({"limit": 2})

    assert [row.filing_date for row in result.result] == [date(2026, 6, 3), date(2026, 6, 2)]
    assert result.metadata["total"] == 3
    assert result.metadata["truncated"] is True


@pytest.mark.anyio
async def test_insider_pages_until_a_short_page(wire):
    def handler(request: httpx.Request) -> httpx.Response:
        page = json.loads(request.content).get("page", 0)
        if page == 0:
            return json_response([_insider_row("A", str(i), f"N{i}", "2026-06-01", "2026-06-01") for i in range(100)])
        if page == 1:
            return json_response([_insider_row("A", "999", "TAIL", "2026-05-31", "2026-05-31")])
        return json_response([])

    wire.add(f"{STABLE}/insider-trading/latest", handler)

    result = await ConvexvalueInsiderTradingFetcher.fetch_data({})

    assert len(wire.requests) == 2
    assert wire.requests[1]["body"]["page"] == 1
    assert result.metadata["total"] == 101


@pytest.mark.anyio
async def test_insider_a_row_without_a_filing_date_sorts_last(wire):
    row = _insider_row("A", "1", "A", "2026-06-01", "2026-06-01")
    undated = {**_insider_row("B", "2", "B", "2026-06-02", "2026-06-02"), "filingDate": ""}
    wire.add(f"{STABLE}/insider-trading/latest", json_response([row, undated]))

    result = await ConvexvalueInsiderTradingFetcher.fetch_data({})

    assert result.result[-1].owner_cik == "2"


# --------------------------------------------------------------------------- #
# 4. government trades (senate/house trades & latest)
# --------------------------------------------------------------------------- #


def _trade_row(chamber: str, symbol: str, tx: str, disc: str, i: int = 0, gains: str = "False") -> dict:
    return {
        "symbol": symbol,
        "transactionDate": tx,
        "disclosureDate": disc,
        "type": "Purchase",
        "amount": "$1,001 - $15,000",
        "assetDescription": f"{symbol} - Common Stock",
        "assetType": "Stock",
        "capitalGainsOver200USD": gains,
        "owner": "Self",
        "office": f"Senator {i}",
        "lastName": f"Senator {i}",
        "firstName": "A",
        "district": "WV",
        "link": f"https://{chamber}/{i}",
        # the house feed prints a null senateID (its disclosures carry no senate id)
        "senateID": None if chamber == "house" else f"S{i}",
        "comment": "",
    }


def _wire_chambers(wire, senate_pages: dict[int, list], house_pages: dict[int, list] | None = None) -> None:
    def senate_handler(request: httpx.Request) -> httpx.Response:
        page = json.loads(request.content).get("page", 0)
        return json_response(senate_pages.get(page, []))

    wire.add(f"{STABLE}/senate-latest", senate_handler)
    if house_pages is None:
        wire.add(f"{STABLE}/house-latest", senate_handler)
    else:
        wire.add(f"{STABLE}/house-latest", lambda r: _house_latest(r, house_pages))

    wire.add(f"{STABLE}/senate-trades", senate_handler)
    if house_pages is not None:

        def house_handler(request: httpx.Request) -> httpx.Response:
            page = json.loads(request.content).get("page", 0)
            return json_response(house_pages.get(page, []))

        wire.add(f"{STABLE}/house-trades", house_handler)


def _house_latest(request: httpx.Request, pages: dict[int, list]) -> httpx.Response:
    page = json.loads(request.content).get("page", 0)
    return json_response(pages.get(page, []))


@pytest.mark.anyio
async def test_government_trades_with_symbol_routes_to_each_chamber_trades(wire):
    wire.add(f"{STABLE}/senate-trades", json_response([_trade_row("senate", "AAPL", "2026-04-17", "2026-05-07")]))
    wire.add(f"{STABLE}/house-trades", json_response([_trade_row("house", "AAPL", "2025-02-07", "2026-06-04")]))

    result = await ConvexvalueGovernmentTradesFetcher.fetch_data({"symbol": "aapl", "chamber": "all"})

    assert [request["path"] for request in wire.requests] == [
        f"{STABLE}/senate-trades",
        f"{STABLE}/house-trades",
    ]
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "page": 0, "limit": 100}
    assert [(row.chamber, row.symbol) for row in result.result] == [("senate", "AAPL"), ("house", "AAPL")]


@pytest.mark.anyio
async def test_government_trades_chamber_all_merges_and_sorts_by_date(wire):
    _wire_chambers(
        wire,
        senate_pages={0: [_trade_row("senate", "A", "2026-04-17", "2026-05-07", 0)]},
        house_pages={0: [_trade_row("house", "B", "2026-06-01", "2026-06-04", 1)]},
    )

    result = await ConvexvalueGovernmentTradesFetcher.fetch_data({"symbol": "X", "chamber": "all", "limit": 10})

    # merged, sorted newest transaction first
    assert [(row.chamber, row.symbol, row.date) for row in result.result] == [
        ("house", "B", date(2026, 6, 1)),
        ("senate", "A", date(2026, 4, 17)),
    ]
    assert result.metadata["chamber"] == "all"
    assert result.result[0].representative == "Senator 1"
    assert result.result[0].transaction_type == "Purchase"
    assert result.result[0].amount == "$1,001 - $15,000"


@pytest.mark.anyio
async def test_government_trades_without_symbol_reads_both_latest_feeds(wire):
    _wire_chambers(
        wire,
        senate_pages={0: [_trade_row("senate", "NVDA", "2026-05-08", "2026-06-02", 7, gains="True")]},
        house_pages={0: [_trade_row("house", "AAPL", "2025-02-07", "2026-06-04", 8)]},
    )

    result = await ConvexvalueGovernmentTradesFetcher.fetch_data({})

    assert [request["path"] for request in wire.requests] == [
        f"{STABLE}/senate-latest",
        f"{STABLE}/house-latest",
    ]
    # the cross-market request size is the feeds' own 250-row page
    assert wire.requests[0]["body"] == {"page": 0, "limit": 250}
    assert wire.requests[1]["body"] == {"page": 0, "limit": 250}
    assert [row.chamber for row in result.result] == ["senate", "house"]
    assert result.result[0].senate_id == "S7"
    assert result.result[0].capital_gains_over_200_usd is True
    assert result.result[1].senate_id is None
    assert result.result[1].capital_gains_over_200_usd is False


@pytest.mark.anyio
async def test_government_trades_single_chamber_reads_only_that_feed(wire):
    _wire_chambers(wire, senate_pages={0: [_trade_row("senate", "NVDA", "2026-05-08", "2026-06-02", 7)]})

    result = await ConvexvalueGovernmentTradesFetcher.fetch_data({"chamber": "senate"})

    assert [request["path"] for request in wire.requests] == [f"{STABLE}/senate-latest"]
    assert [row.chamber for row in result.result] == ["senate"]


@pytest.mark.anyio
async def test_government_trades_dedupes_a_page_boundary_repeat(wire):
    row = _trade_row("senate", "NVDA", "2026-05-08", "2026-06-02", 7)
    _wire_chambers(wire, senate_pages={0: [row], 1: [dict(row)]})

    result = await ConvexvalueGovernmentTradesFetcher.fetch_data({"chamber": "senate"})

    assert len(result.result) == 1


@pytest.mark.anyio
async def test_government_trades_limit_applies_once_to_the_merge(wire):
    _wire_chambers(
        wire,
        senate_pages={0: [_trade_row("senate", f"S{i}", "2026-04-01", "2026-05-01", i) for i in range(4)]},
        house_pages={0: [_trade_row("house", f"H{i}", "2026-05-01", "2026-06-01", i) for i in range(4)]},
    )

    result = await ConvexvalueGovernmentTradesFetcher.fetch_data({"chamber": "all", "limit": 3})

    assert len(result.result) == 3
    assert result.metadata["total"] == 8
    assert result.metadata["truncated"] is True
    # newest first: the house page's trades (transaction 2026-05-01) lead
    assert all(row.chamber == "house" for row in result.result)


# --------------------------------------------------------------------------- #
# 5. company filings (sec-filings-*)
# --------------------------------------------------------------------------- #


def _sec_row(accepted: str, filed: str, form: str = "8-K", symbol: str = "AAPL") -> dict:
    return {
        "symbol": symbol,
        "cik": "0000320193",
        "filingDate": filed,
        "acceptedDate": accepted,
        "formType": form,
        "hasFinancials": False,
        "link": f"https://sec/{form}/index.htm",
        "finalLink": f"https://sec/{form}/doc.htm",
    }


@pytest.mark.anyio
async def test_company_filings_with_symbol_default_window_and_mapping(wire, monkeypatch):
    monkeypatch.setattr("openbb_convexvalue.models.ownership_filings.utc_today", lambda: date(2026, 12, 11))
    wire.add(
        f"{STABLE}/sec-filings-search/symbol",
        json_response([_sec_row("2026-12-01 22:47:48", "2026-12-02 00:00:00")]),
    )

    result = await ConvexvalueCompanyFilingsFetcher.fetch_data({"symbol": "aapl"})

    # default window: the last 90 closed days ending today
    assert wire.requests[0]["path"] == f"{STABLE}/sec-filings-search/symbol"
    assert wire.requests[0]["body"]["symbol"] == "AAPL"
    assert wire.requests[0]["body"]["from"] == "2026-09-13"
    assert wire.requests[0]["body"]["to"] == "2026-12-11"
    assert wire.requests[0]["body"]["limit"] == 100
    record = result.result[0]
    assert record.filing_date == date(2026, 12, 2)
    assert record.report_type == "8-K"
    assert record.report_url == "https://sec/8-K/doc.htm"
    assert record.accepted_date == date(2026, 12, 1)
    assert record.accepted_at == datetime(2026, 12, 1, 22, 47, 48, tzinfo=timezone.utc)
    assert record.cik == "0000320193"
    assert record.link == "https://sec/8-K/index.htm"
    assert result.metadata["endpoint"] == "sec-filings-search/symbol"


@pytest.mark.anyio
async def test_company_filings_explicit_window_travels_verbatim(wire):
    wire.add(f"{STABLE}/sec-filings-search/symbol", json_response([]))

    await ConvexvalueCompanyFilingsFetcher.fetch_data(
        {"symbol": "AAPL", "start_date": "2026-05-01", "end_date": "2026-05-30"}
    )

    assert wire.requests[0]["body"]["from"] == "2026-05-01"
    assert wire.requests[0]["body"]["to"] == "2026-05-30"


@pytest.mark.anyio
async def test_company_filings_form_type_uses_the_market_feed(wire, monkeypatch):
    monkeypatch.setattr("openbb_convexvalue.models.ownership_filings.utc_today", lambda: date(2026, 12, 11))
    wire.add(
        f"{STABLE}/sec-filings-search/form-type",
        json_response([_sec_row("2026-12-01 10:00:00", "2026-12-02", form="10-K")]),
    )

    result = await ConvexvalueCompanyFilingsFetcher.fetch_data({"form_type": "10-K"})

    assert wire.requests[0]["path"] == f"{STABLE}/sec-filings-search/form-type"
    assert wire.requests[0]["body"] == {
        "formType": "10-K",
        "from": "2026-09-13",
        "to": "2026-12-11",
        "page": 0,
        "limit": 200,
    }
    assert result.metadata["endpoint"] == "sec-filings-search/form-type"
    assert result.result[0].report_type == "10-K"


@pytest.mark.anyio
async def test_company_filings_no_selector_reads_the_8k_feed(wire, monkeypatch):
    monkeypatch.setattr("openbb_convexvalue.models.ownership_filings.utc_today", lambda: date(2026, 12, 11))
    wire.add(f"{STABLE}/sec-filings-8k", json_response([_sec_row("2026-12-01 10:00:00", "2026-12-02")]))

    result = await ConvexvalueCompanyFilingsFetcher.fetch_data({})

    assert wire.requests[0]["path"] == f"{STABLE}/sec-filings-8k"
    assert result.metadata["endpoint"] == "sec-filings-8k"


@pytest.mark.anyio
async def test_company_filings_drops_rows_outside_the_window(wire, monkeypatch):
    monkeypatch.setattr("openbb_convexvalue.models.ownership_filings.utc_today", lambda: date(2026, 12, 11))
    wire.add(
        f"{STABLE}/sec-filings-search/symbol",
        json_response(
            [
                _sec_row("2026-12-01 10:00:00", "2026-12-02"),
                _sec_row("2020-01-01 10:00:00", "2020-01-02"),  # upstream overrun
                _sec_row("garbage", "2026-12-02"),  # no acceptance day: cannot answer the period
            ]
        ),
    )

    result = await ConvexvalueCompanyFilingsFetcher.fetch_data({"symbol": "AAPL"})

    assert len(result.result) == 1


def test_company_filings_rejects_a_reversed_window():
    with pytest.raises(ValidationError, match="is after"):
        ConvexvalueCompanyFilingsFetcher.transform_query(
            {"symbol": "AAPL", "start_date": "2026-05-30", "end_date": "2026-05-01"}
        )


# --------------------------------------------------------------------------- #
# discovery window cap, page budget & dropped metadata (M1/S3)
# --------------------------------------------------------------------------- #


def _discovery_row_raw(accepted: str, filed: str, form: str = "10-Q", symbol: str = "AAPL") -> dict:
    return {
        "symbol": symbol,
        "cik": "0000320193",
        "filingDate": filed,
        "acceptedDate": accepted,
        "formType": form,
        "hasFinancials": True,
        "link": f"https://sec/{symbol}",
        "finalLink": f"https://sec/{symbol}.htm",
    }


def test_discovery_window_cap_rejects_wide_and_future_windows(monkeypatch):
    """The 90-day cap holds on the resolved window: an explicit span past it and
    a lone past start_date > 90 days before today are rejected before any request;
    a lone future start_date reads an empty (reversed) window and is rejected too;
    the default omitted window (end - start == 89 days) stays valid."""
    monkeypatch.setattr("openbb_convexvalue.models.ownership_filings.utc_today", lambda: date(2026, 12, 11))
    # explicit range > 90 days
    with pytest.raises(ValidationError, match="capped at"):
        ConvexvalueDiscoveryFilingsFetcher.transform_query({"start_date": "2026-01-01", "end_date": "2026-12-11"})
    # lone past start_date more than 90 days before today
    with pytest.raises(ValidationError, match="capped at"):
        ConvexvalueDiscoveryFilingsFetcher.transform_query({"start_date": "2026-01-01"})
    # lone future start_date: end resolves to today, the window reverses
    with pytest.raises(ValidationError, match="is after"):
        ConvexvalueDiscoveryFilingsFetcher.transform_query({"start_date": "2027-01-01"})
    # exactly 90 days is fine
    query = ConvexvalueDiscoveryFilingsFetcher.transform_query({"start_date": "2026-09-12", "end_date": "2026-12-11"})
    assert (query.end_date - query.start_date).days == DISCOVERY_MAX_WINDOW_DAYS
    # the default omitted window (dates stay None on the query, resolved in the
    # fetcher) is the last 90 closed days ending today: 89 days wide
    default_query = ConvexvalueDiscoveryFilingsFetcher.transform_query({})
    start, end = _filing_window(default_query)
    assert (end - start).days == 89
    assert end == date(2026, 12, 11)


@pytest.mark.anyio
async def test_discovery_page_budget_stops_a_non_converging_feed(wire):
    """A feed that answers only full SEC_PAGE_SIZE pages forever must stop as a
    ConvexValueError mentioning the page budget, after MAX_AUTO_PAGES + 1 reads."""

    def handler(_request: httpx.Request) -> httpx.Response:
        # every page answers full: neither ``need`` nor a short page ever stops the chain
        return json_response([_discovery_row_raw("2026-04-10 10:00:00", "2026-04-10") for _ in range(SEC_PAGE_SIZE)])

    wire.add(f"{STABLE}/sec-filings-financials", handler)

    with pytest.raises(ConvexValueError, match="page budget"):
        await ConvexvalueDiscoveryFilingsFetcher.fetch_data({"start_date": "2026-04-01", "end_date": "2026-04-15"})

    assert len(wire.requests) == 101  # MAX_AUTO_PAGES + 1 pages read, then the budget fails


@pytest.mark.anyio
async def test_discovery_metadata_reports_dropped_rows(wire, monkeypatch):
    """Malformed rows and out-of-window rows both count into metadata['dropped'].
    The upstream limit truncates before the window filter, so neither the malformed
    row nor the overrun row survives into the result while both are reported."""
    monkeypatch.setattr("openbb_convexvalue.models.ownership_filings.utc_today", lambda: date(2026, 12, 11))
    wire.add(
        f"{STABLE}/sec-filings-financials",
        json_response(
            [
                _discovery_row_raw("2026-12-01 10:00:00", "2026-12-02"),
                _discovery_row_raw("garbage", "2026-12-02"),  # malformed acceptance stamp: dropped
                _discovery_row_raw("2020-01-01 10:00:00", "2020-01-02"),  # outside the window: dropped
            ]
        ),
    )

    result = await ConvexvalueDiscoveryFilingsFetcher.fetch_data({})

    assert len(result.result) == 1
    assert result.metadata["dropped"] == 2
    assert result.metadata["total"] == 1


# --------------------------------------------------------------------------- #
# insider & holders symbol handling (M2/M3)
# --------------------------------------------------------------------------- #


def test_insider_and_holders_tolerate_none_symbol_and_reject_blank():
    """The optional-symbol reads override the standard model's to_upper (which
    would crash ``None.upper()``): the insider read keeps None as its own
    latest-feed sentinel, blank/whitespace is a parameter error and a ticker
    upper-cases. The holders read keeps the standard model's required symbol:
    None is caught by its own type check (a ValidationError), never an
    AttributeError."""
    assert ConvexvalueInsiderTradingFetcher.transform_query({}).symbol is None
    assert ConvexvalueInsiderTradingFetcher.transform_query({"symbol": " aapl "}).symbol == "AAPL"
    with pytest.raises(ValidationError, match="symbol must contain a ticker"):
        ConvexvalueInsiderTradingFetcher.transform_query({"symbol": ""})
    with pytest.raises(ValidationError, match="symbol must contain a ticker"):
        ConvexvalueInsiderTradingFetcher.transform_query({"symbol": "   "})
    with pytest.raises(ValidationError):
        ConvexvalueEquityOwnershipFetcher.transform_query({"symbol": None})
    with pytest.raises(ValidationError, match="symbol must contain a ticker"):
        ConvexvalueEquityOwnershipFetcher.transform_query({"symbol": " "})


def test_insider_statistics_requires_symbol_and_rejects_search_filters():
    with pytest.raises(ValidationError, match="symbol is required"):
        ConvexvalueInsiderTradingFetcher.transform_query({"statistics": True})
    with pytest.raises(ValidationError, match="takes no transaction_type"):
        ConvexvalueInsiderTradingFetcher.transform_query(
            {"symbol": "AAPL", "statistics": True, "transaction_type": "P-Purchase"}
        )
    with pytest.raises(ValidationError, match="takes no reporting_cik"):
        ConvexvalueInsiderTradingFetcher.transform_query({"symbol": "AAPL", "statistics": True, "reporting_cik": "1"})
    with pytest.raises(ValidationError, match="takes no page"):
        ConvexvalueInsiderTradingFetcher.transform_query({"symbol": "AAPL", "statistics": True, "page": 2})
    # statistics with the symbol alone stays valid
    assert ConvexvalueInsiderTradingFetcher.transform_query({"symbol": "AAPL", "statistics": True}).statistics is True


# --------------------------------------------------------------------------- #
# 6. ownership holders (extract-analytics/holder)
# --------------------------------------------------------------------------- #


def _holder_row(i: int = 0, **overrides: object) -> dict:
    row = {
        "date": "2026-09-30",
        "cik": f"{1000000000 + i:010d}",
        "filingDate": "2026-11-13" if i % 2 else "2026-11-14",
        "investorName": f"HOLDER {i}",
        "symbol": "AAPL",
        "securityName": "APPLE INC",
        "typeOfSecurity": "COM",
        "securityCusip": "037833100",
        "sharesType": "SH",
        "putCallShare": "Share",
        "investmentDiscretion": "SOLE",
        "industryTitle": "ELECTRONIC COMPUTERS",
        "weight": 11.12,
        "lastWeight": 12.0,
        "changeInWeight": -0.88,
        "changeInWeightPercentage": -7.33,
        "marketValue": 200000000,
        "sharesNumber": 1000 - i,
        "ownership": 0.0,
        "isNew": False,
        "isSoldOut": False,
    }
    row.update(overrides)
    return row


@pytest.mark.anyio
async def test_holders_hits_the_analytics_feed_with_the_period(wire):
    wire.add(f"{STABLE}/institutional-ownership/extract-analytics/holder", json_response([_holder_row(0)]))

    result = await ConvexvalueEquityOwnershipFetcher.fetch_data({"symbol": "AAPL", "year": 2026, "quarter": 3})

    assert wire.requests[0]["path"] == f"{STABLE}/institutional-ownership/extract-analytics/holder"
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "year": 2026, "quarter": 3, "page": 0, "limit": 100}
    record = result.result[0]
    assert record.investor_name == "HOLDER 0"
    assert record.date == date(2026, 9, 30)
    assert record.period_ending == date(2026, 9, 30)
    assert record.filing_date == date(2026, 11, 14)
    assert record.weight == pytest.approx(0.1112)
    assert record.security_cusip == "037833100"
    assert record.security_type == "COM"
    assert record.sic_industry == "ELECTRONIC COMPUTERS"
    assert record.shares_number == 1000
    assert record.is_new is False


@pytest.mark.anyio
async def test_holders_defaults_to_the_latest_ended_quarter(wire, monkeypatch):
    _fixed_now(monkeypatch, 2026, 3)
    wire.add(f"{STABLE}/institutional-ownership/extract-analytics/holder", json_response([_holder_row(1)]))

    result = await ConvexvalueEquityOwnershipFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["body"]["year"] == 2026
    assert wire.requests[0]["body"]["quarter"] == 3
    assert result.result[0].filing_date == date(2026, 11, 13)


@pytest.mark.anyio
async def test_holders_zero_ownership_is_a_value(wire):
    wire.add(f"{STABLE}/institutional-ownership/extract-analytics/holder", json_response([_holder_row(0)]))

    result = await ConvexvalueEquityOwnershipFetcher.fetch_data({"symbol": "AAPL", "year": 2026, "quarter": 3})

    assert result.result[0].ownership == 0.0


@pytest.mark.anyio
async def test_holders_pages_to_the_short_page_and_limits(wire):
    def handler(request: httpx.Request) -> httpx.Response:
        page = json.loads(request.content).get("page", 0)
        if page == 0:
            return json_response([_holder_row(i) for i in range(100)])
        if page == 1:
            return json_response([_holder_row(1000 + i) for i in range(3)])
        return json_response([])

    wire.add(f"{STABLE}/institutional-ownership/extract-analytics/holder", handler)

    result = await ConvexvalueEquityOwnershipFetcher.fetch_data({"symbol": "AAPL", "year": 2026, "quarter": 3})

    assert len(wire.requests) == 2
    assert result.metadata["total"] == 103
    # sorted by filing date desc: the 11-14 rows lead, an 11-13 row follows
    assert result.result[0].filing_date == date(2026, 11, 14)
    assert date(2026, 11, 13) in {row.filing_date for row in result.result}


@pytest.mark.anyio
async def test_holders_malformed_rows_are_dropped(wire):
    wire.add(
        f"{STABLE}/institutional-ownership/extract-analytics/holder",
        json_response(
            [
                _holder_row(0),
                {"date": "2026-09-30"},  # names no holder (no CIK, no name)
                {"cik": "1"},  # names no reporting period
            ]
        ),
    )

    result = await ConvexvalueEquityOwnershipFetcher.fetch_data({"symbol": "AAPL", "year": 2026, "quarter": 3})

    assert len(result.result) == 1
    assert result.result[0].investor_name == "HOLDER 0"


def test_holders_rejects_a_half_specified_period():
    with pytest.raises(ValidationError, match="year and quarter"):
        ConvexvalueEquityOwnershipFetcher.transform_query({"symbol": "AAPL", "year": 2026})


@pytest.mark.anyio
async def test_insider_statistics_routes_sorts_and_requires_symbol(wire):
    wire.add(
        f"{STABLE}/insider-trading/statistics",
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "cik": "0000320193",
                    "year": 2025,
                    "quarter": 4,
                    "acquiredTransactions": 2,
                    "disposedTransactions": 5,
                    "acquiredDisposedRatio": 0.4,
                    "totalAcquired": 1000,
                    "totalDisposed": 5000,
                    "averageAcquired": 500.0,
                    "averageDisposed": 1000.0,
                    "totalPurchases": 1,
                    "totalSales": 4,
                },
                {
                    "symbol": "AAPL",
                    "cik": "0000320193",
                    "year": 2026,
                    "quarter": 1,
                    "acquiredTransactions": 3,
                    "disposedTransactions": 1,
                    "acquiredDisposedRatio": 3.0,
                    "totalAcquired": 3000,
                    "totalDisposed": 500,
                    "averageAcquired": 1000.0,
                    "averageDisposed": 500.0,
                    "totalPurchases": 2,
                    "totalSales": 1,
                },
            ]
        ),
    )

    result = await ConvexvalueInsiderTradingFetcher.fetch_data({"symbol": "aapl", "statistics": True, "limit": 1})

    assert len(wire.requests) == 1
    assert wire.requests[0]["path"] == f"{STABLE}/insider-trading/statistics"
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    assert len(result.result) == 1
    row = result.result[0]
    assert (row.year, row.quarter) == (2026, 1)
    assert row.company_cik == "0000320193"
    assert row.transactions_ratio == pytest.approx(3.0)
    assert row.total_purchases == 2
    assert result.metadata["endpoint"] == "insider-trading/statistics"
    assert result.metadata["truncated"] is True

    with pytest.raises(ValidationError, match="symbol is required"):
        ConvexvalueInsiderTradingFetcher.transform_query({"statistics": True})


@pytest.mark.anyio
async def test_company_filings_cik_overrides_symbol_and_preserves_leading_zeros(wire):
    wire.add(
        f"{STABLE}/sec-filings-search/cik",
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "cik": "0000320193",
                    "filingDate": "2026-04-10",
                    "acceptedDate": "2026-04-10 16:05:00",
                    "formType": "10-Q",
                    "link": "https://sec.invalid/index",
                    "finalLink": "https://sec.invalid/doc.htm",
                }
            ]
        ),
    )

    result = await ConvexvalueCompanyFilingsFetcher.fetch_data(
        {"symbol": "MSFT", "cik": "0000320193", "start_date": "2026-04-01", "end_date": "2026-04-15"}
    )

    assert wire.requests[0]["path"] == f"{STABLE}/sec-filings-search/cik"
    assert wire.requests[0]["body"]["cik"] == "0000320193"
    assert "symbol" not in wire.requests[0]["body"]
    assert result.result[0].cik == "0000320193"
    assert result.metadata["endpoint"] == "sec-filings-search/cik"


@pytest.mark.anyio
async def test_discovery_filings_financials_and_form_type_routing(wire):
    wire.add(
        f"{STABLE}/sec-filings-financials",
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "cik": "0000320193",
                    "filingDate": "2026-04-10",
                    "acceptedDate": "2026-04-10",
                    "formType": "10-Q",
                    "hasFinancials": True,
                    "link": "https://sec.invalid/aapl",
                    "finalLink": "https://sec.invalid/aapl.htm",
                },
                {
                    "symbol": "MSFT",
                    "cik": "0000789019",
                    "filingDate": "2026-04-12",
                    "acceptedDate": "2026-04-12 17:30:00",
                    "formType": "10-K",
                    "hasFinancials": True,
                    "link": "https://sec.invalid/msft",
                    "finalLink": "https://sec.invalid/msft.htm",
                },
            ]
        ),
    )
    wire.add(
        f"{STABLE}/sec-filings-search/form-type",
        json_response(
            [
                {
                    "symbol": "NVDA",
                    "cik": "0001045810",
                    "filingDate": "2026-04-11",
                    "acceptedDate": "2026-04-11 12:00:00",
                    "formType": "8-K",
                    "link": "https://sec.invalid/nvda",
                }
            ]
        ),
    )

    financials = await ConvexvalueDiscoveryFilingsFetcher.fetch_data(
        {"start_date": "2026-04-01", "end_date": "2026-04-15"}
    )
    assert wire.requests[0]["path"] == f"{STABLE}/sec-filings-financials"
    assert [row.symbol for row in financials.result] == ["MSFT", "AAPL"]
    assert financials.result[1].accepted_date == datetime(2026, 4, 10, 0, 0, tzinfo=timezone.utc)
    assert financials.result[0].final_link == "https://sec.invalid/msft.htm"

    by_form = await ConvexvalueDiscoveryFilingsFetcher.fetch_data(
        {"form_type": "8-K", "start_date": "2026-04-01", "end_date": "2026-04-15"}
    )
    assert wire.requests[1]["path"] == f"{STABLE}/sec-filings-search/form-type"
    assert wire.requests[1]["body"]["formType"] == "8-K"
    assert [row.symbol for row in by_form.result] == ["NVDA"]

    with pytest.raises(ValidationError, match="is after"):
        ConvexvalueDiscoveryFilingsFetcher.transform_query({"start_date": "2026-04-15", "end_date": "2026-04-01"})


# --------------------------------------------------------------------------- #
# 7. ownership filings (institutional-ownership/latest)
# --------------------------------------------------------------------------- #


FILING_ROW = {
    "acceptedDate": "2026-11-27 14:32:31",
    "cik": "0001717977",
    "date": "2026-09-30",
    "filingDate": "2026-11-27 00:00:00",
    "finalLink": "https://sec/x.xml",
    "formType": "13F-HR",
    "link": "https://sec/i.htm",
    "name": "AMS CAPITAL LTDA",
}


@pytest.mark.anyio
async def test_ownership_filings_without_symbol_reads_the_latest_feed(wire):
    wire.add(f"{STABLE}/institutional-ownership/latest", json_response([FILING_ROW]))

    result = await ConvexvalueOwnershipFilingsFetcher.fetch_data({})

    assert wire.requests[0]["path"] == f"{STABLE}/institutional-ownership/latest"
    assert wire.requests[0]["body"] == {"page": 0, "limit": 100}
    record = result.result[0]
    assert record.cik == "0001717977"
    assert record.name == "AMS CAPITAL LTDA"
    assert record.symbol is None
    assert record.report_type == "13F-HR"
    assert record.filing_date == date(2026, 11, 27)
    assert record.period_ending == date(2026, 9, 30)
    assert record.accepted_at == datetime(2026, 11, 27, 14, 32, 31, tzinfo=timezone.utc)
    assert record.report_url == "https://sec/x.xml"
    assert record.filing_url == "https://sec/i.htm"


@pytest.mark.anyio
async def test_ownership_filings_with_symbol_passes_it_through(wire):
    wire.add(f"{STABLE}/institutional-ownership/latest", json_response([FILING_ROW]))

    result = await ConvexvalueOwnershipFilingsFetcher.fetch_data({"symbol": "ams", "page": 1, "limit": 10})

    assert wire.requests[0]["body"] == {"symbol": "AMS", "page": 1, "limit": 100}
    assert result.metadata["page"] == 1


@pytest.mark.anyio
async def test_ownership_filings_sorts_newest_filing_first(wire):
    newer = {**FILING_ROW, "cik": "0000000002", "name": "B FUND", "filingDate": "2026-11-28 00:00:00"}
    wire.add(f"{STABLE}/institutional-ownership/latest", json_response([FILING_ROW, newer]))

    result = await ConvexvalueOwnershipFilingsFetcher.fetch_data({})

    assert [record.name for record in result.result] == ["B FUND", "AMS CAPITAL LTDA"]


@pytest.mark.anyio
async def test_ownership_filings_limit_truncates(wire):
    rows = [
        {**FILING_ROW, "cik": f"{i + 1:010d}", "name": f"F{i}", "filingDate": f"2026-11-{i + 1:02d} 00:00:00"}
        for i in range(5)
    ]
    wire.add(f"{STABLE}/institutional-ownership/latest", json_response(rows))

    result = await ConvexvalueOwnershipFilingsFetcher.fetch_data({"limit": 2})

    assert len(result.result) == 2
    assert result.result[0].name == "F4"
    assert result.metadata["truncated"] is True


# --------------------------------------------------------------------------- #
# shared boundaries: empty success / error payload / malformed body / rows
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("fetcher", "path", "params"),
    [
        (
            ConvexvalueInstitutionalOwnershipFetcher,
            "institutional-ownership/symbol-positions-summary",
            {"symbol": "AAPL"},
        ),
        (ConvexvalueForm13FFetcher, "institutional-ownership/extract", {"cik": "1067983", "year": 2026, "quarter": 3}),
        (ConvexvalueInsiderTradingFetcher, "insider-trading/latest", {}),
        (ConvexvalueGovernmentTradesFetcher, "senate-latest", {"chamber": "senate"}),
        (ConvexvalueCompanyFilingsFetcher, "sec-filings-8k", {}),
        (ConvexvalueDiscoveryFilingsFetcher, "sec-filings-financials", {}),
        (
            ConvexvalueEquityOwnershipFetcher,
            "institutional-ownership/extract-analytics/holder",
            {"symbol": "AAPL", "year": 2026, "quarter": 3},
        ),
        (ConvexvalueOwnershipFilingsFetcher, "institutional-ownership/latest", {}),
    ],
)
@pytest.mark.anyio
async def test_empty_list_is_an_empty_success(wire, fetcher, path, params):
    wire.add(f"{STABLE}/{path}", json_response([]))

    result = await fetcher.fetch_data(params)

    assert result.result == []
    assert len(wire.requests) == 1


@pytest.mark.parametrize(
    ("fetcher", "path", "params"),
    [
        (
            ConvexvalueInstitutionalOwnershipFetcher,
            "institutional-ownership/symbol-positions-summary",
            {"symbol": "AAPL"},
        ),
        (ConvexvalueForm13FFetcher, "institutional-ownership/extract", {"cik": "1067983", "year": 2026, "quarter": 3}),
        (ConvexvalueInsiderTradingFetcher, "insider-trading/latest", {}),
        (ConvexvalueGovernmentTradesFetcher, "senate-latest", {"chamber": "senate"}),
        (ConvexvalueCompanyFilingsFetcher, "sec-filings-8k", {}),
        (ConvexvalueDiscoveryFilingsFetcher, "sec-filings-financials", {}),
        (
            ConvexvalueEquityOwnershipFetcher,
            "institutional-ownership/extract-analytics/holder",
            {"symbol": "AAPL", "year": 2026, "quarter": 3},
        ),
        (ConvexvalueOwnershipFilingsFetcher, "institutional-ownership/latest", {}),
    ],
)
@pytest.mark.anyio
async def test_error_payloads_raise_convex_value_error(wire, fetcher, path, params):
    wire.add(f"{STABLE}/{path}", json_response({"Error Message": "Invalid API KEY. Use your API key."}))

    with pytest.raises(ConvexValueError):
        await fetcher.fetch_data(params)

    assert len(wire.requests) == 1


@pytest.mark.parametrize(
    ("fetcher", "path", "params"),
    [
        (
            ConvexvalueInstitutionalOwnershipFetcher,
            "institutional-ownership/symbol-positions-summary",
            {"symbol": "AAPL"},
        ),
        (ConvexvalueForm13FFetcher, "institutional-ownership/extract", {"cik": "1067983", "year": 2026, "quarter": 3}),
        (ConvexvalueInsiderTradingFetcher, "insider-trading/latest", {}),
        (ConvexvalueGovernmentTradesFetcher, "senate-latest", {"chamber": "senate"}),
        (ConvexvalueCompanyFilingsFetcher, "sec-filings-8k", {}),
        (ConvexvalueDiscoveryFilingsFetcher, "sec-filings-financials", {}),
        (
            ConvexvalueEquityOwnershipFetcher,
            "institutional-ownership/extract-analytics/holder",
            {"symbol": "AAPL", "year": 2026, "quarter": 3},
        ),
        (ConvexvalueOwnershipFilingsFetcher, "institutional-ownership/latest", {}),
    ],
)
@pytest.mark.anyio
async def test_malformed_non_list_bodies_raise_convex_value_error(wire, fetcher, path, params):
    wire.add(f"{STABLE}/{path}", json_response({"unexpected": "object"}))

    with pytest.raises(ConvexValueError, match="non-array"):
        await fetcher.fetch_data(params)


@pytest.mark.anyio
async def test_error_object_inside_a_list_raises_convex_value_error(wire):
    wire.add(f"{STABLE}/senate-latest", json_response([{"Error Message": "upstream"}]))

    with pytest.raises(ConvexValueError):
        await ConvexvalueGovernmentTradesFetcher.fetch_data({})


@pytest.mark.anyio
async def test_non_dict_rows_inside_a_list_raise_convex_value_error(wire):
    wire.add(f"{STABLE}/insider-trading/latest", json_response(["not-a-row"]))

    with pytest.raises(ConvexValueError, match="malformed row"):
        await ConvexvalueInsiderTradingFetcher.fetch_data({})


def test_latest_ended_quarter_boundaries():
    utc = timezone.utc
    assert latest_ended_quarter(datetime(2026, 11, 30, tzinfo=utc)) == (2026, 3)
    assert latest_ended_quarter(datetime(2026, 10, 1, tzinfo=utc)) == (2026, 3)
    assert latest_ended_quarter(datetime(2026, 9, 30, 23, 59, tzinfo=utc)) == (2026, 2)
    assert latest_ended_quarter(datetime(2026, 1, 1, tzinfo=utc)) == (2025, 4)
    # Dec 31 is still inside Q4: the last ended quarter is Q3
    assert latest_ended_quarter(datetime(2026, 12, 31, 23, 59, tzinfo=utc)) == (2026, 3)
    assert latest_ended_quarter(datetime(2026, 4, 1, tzinfo=utc)) == (2026, 1)
    assert latest_ended_quarter(datetime(2026, 3, 31, 23, 59, tzinfo=utc)) == (2025, 4)


def test_require_credentials_is_false_for_every_fetcher():
    fetchers = (
        ConvexvalueInstitutionalOwnershipFetcher,
        ConvexvalueForm13FFetcher,
        ConvexvalueInsiderTradingFetcher,
        ConvexvalueGovernmentTradesFetcher,
        ConvexvalueCompanyFilingsFetcher,
        ConvexvalueDiscoveryFilingsFetcher,
        ConvexvalueEquityOwnershipFetcher,
        ConvexvalueOwnershipFilingsFetcher,
    )
    assert all(fetcher.require_credentials is False for fetcher in fetchers)


# --------------------------------------------------------------------------- #
# the strict str-only identifier contract (the CLI's ast.literal_eval types
# bare pure-digit tokens; they must be quoted, never stringified) — the
# standard models' to_upper would crash a bare int with a raw AttributeError.
# --------------------------------------------------------------------------- #


def test_strict_str_only_identifiers_reject_int_bool_before_any_request(wire):
    """Every ownership/filings query's text/identifier field: an int or bool
    is a parameter error carrying the CLI quoting hint (0 upstream calls);
    strings (and the optional reads' absent markers) still validate."""
    cases = [
        (ConvexvalueForm13FFetcher, "symbol"),
        (ConvexvalueForm13FFetcher, "cik"),
        (ConvexvalueGovernmentTradesFetcher, "symbol"),
        (ConvexvalueCompanyFilingsFetcher, "symbol"),
        (ConvexvalueCompanyFilingsFetcher, "cik"),
        (ConvexvalueEquityOwnershipFetcher, "symbol"),
        (ConvexvalueInsiderTradingFetcher, "symbol"),
        (ConvexvalueOwnershipFilingsFetcher, "symbol"),
        (ConvexvalueInstitutionalOwnershipFetcher, "symbol"),
    ]
    for fetcher, field in cases:
        for bad in (1067983, 5, True, False):
            with pytest.raises(ValidationError, match="quote pure digits"):
                fetcher.transform_query({field: bad})
    # the optional symbol reads keep their absent markers
    assert ConvexvalueGovernmentTradesFetcher.transform_query({}).symbol is None
    assert ConvexvalueGovernmentTradesFetcher.transform_query({"symbol": "  "}).symbol is None
    assert ConvexvalueInsiderTradingFetcher.transform_query({}).symbol is None
    assert ConvexvalueOwnershipFilingsFetcher.transform_query({}).symbol is None
    assert wire.requests == []


def test_strict_str_only_cik_keeps_leading_zeros_and_rejects_int_coercion(wire):
    """The Form 13F read: a quoted pure-digit CIK travels as given and an
    unquoted one is refused — never a silent int -> str coercion that would
    drop the leading zeros."""
    query = ConvexvalueForm13FFetcher.transform_query({"cik": "0001067983"})
    assert query.cik == "0001067983"
    with pytest.raises(ValidationError, match="quote pure digits"):
        ConvexvalueForm13FFetcher.transform_query({"cik": 1067983})
    assert wire.requests == []
