"""Deep ownership, 13F analytics and fund disclosures through CV.

Covered through the ``wire`` fixture (a mocked upstream recording every POST):
endpoint and parameter selection per route, the period resolution (the latest
ended quarter for the industry analytics), the percent -> fraction
conversions (``7.48`` -> ``0.0748`` while ``0`` stays ``0.0``), the CIK /
CUSIP leading-zero preservation, the local sorts and limits, and the shared
boundaries (empty list = empty success; error payload / malformed body /
rows that all fail normalization = ``ConvexValueError``).
"""

from __future__ import annotations

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.ownership_analytics import (
    ConvexvalueBeneficialOwnershipFetcher,
    ConvexvalueFundHoldersFetcher,
    ConvexvalueFundHoldersSearchFetcher,
    ConvexvalueHolderIndustryBreakdownFetcher,
    ConvexvalueHolderPerformanceFetcher,
    ConvexvalueIndustrySummaryFetcher,
)
from pydantic import ValidationError

from .conftest import json_response

STABLE = "/api/data/fmp/stable"

BENEFICIAL_ROW = {
    "cik": "0000320193",
    "symbol": "AAPL",
    "filingDate": "2026-04-29",
    "acceptedDate": "2026-04-29",
    "cusip": "037833100",
    "nameOfReportingPerson": "Vanguard Capital Management",
    "citizenshipOrPlaceOfOrganization": "PENNSYLVANIA",
    "soleVotingPower": "0",
    "sharedVotingPower": "0",
    "soleDispositivePower": "0",
    "sharedDispositivePower": "0",
    "amountBeneficiallyOwned": "1099168953",
    "percentOfClass": "7.48",
    "typeOfReportingPerson": "IA",
    "url": "https://www.sec.gov/Archives/edgar/data/320193/000109916826000123.json",
}


def _performance_row(day: str, cik: str = "0001067983", investor: str = "Berkshire Hathaway") -> dict:
    return {
        "date": day,
        "cik": cik,
        "investorName": investor,
        "portfolioSize": "1224",
        "securitiesAdded": "7",
        "securitiesRemoved": "3",
        "marketValue": "509364987.71",
        "previousMarketValue": "500000000",
        "changeInMarketValue": "9364987.71",
        "changeInMarketValuePercentage": "1.87",
        "averageHoldingPeriod": "12",
        "averageHoldingPeriodTop10": "14",
        "averageHoldingPeriodTop20": "15",
        "turnover": "3",
        "turnoverAlternateSell": "2",
        "turnoverAlternateBuy": "4",
        "performance": "14.43",
        "performancePercentage": "12.86",
        "lastPerformance": "1.4",
        "changeInPerformance": "13.03",
        "performance1year": "17.89",
        "performancePercentage1year": "15.4",
        "performance3year": "46.95",
        "performancePercentage3year": "40.84",
        "performance5year": "98.98",
        "performancePercentage5year": "82.66",
        "performanceSinceInception": "240",
        "performanceSinceInceptionPercentage": "215",
    }


def _breakdown_row(industry: str, weight: str, cik: str = "0001067983") -> dict:
    return {
        "date": "2026-09-30",
        "cik": cik,
        "investorName": "Berkshire Hathaway",
        "industryTitle": industry,
        "weight": weight,
        "lastWeight": "24.14",
        "changeInWeight": "0.96",
        "changeInWeightPercentage": "4.14",
        "performance": "14.43",
        "performancePercentage": "12.86",
        "lastPerformance": "1.4",
        "changeInPerformance": "13.03",
    }


# --------------------------------------------------------------------------- #
# 1. beneficial ownership (acquisition-of-beneficial-ownership)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_beneficial_ownership_maps_the_row_and_preserves_identifiers(wire):
    wire.add(f"{STABLE}/acquisition-of-beneficial-ownership", json_response([BENEFICIAL_ROW]))

    result = await ConvexvalueBeneficialOwnershipFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == f"{STABLE}/acquisition-of-beneficial-ownership"
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    record = result.result[0]
    assert record.source == "convexvalue"
    assert record.cik == "0000320193"
    assert record.cusip == "037833100"
    assert record.name_of_reporting_person == "Vanguard Capital Management"
    assert record.amount_beneficially_owned == 1099168953
    assert record.sole_voting_power == 0
    assert record.percent_of_class == pytest.approx(0.0748)
    assert record.filing_date is not None and record.filing_date.isoformat() == "2026-04-29"
    assert result.metadata["source"] == "convexvalue"


@pytest.mark.anyio
async def test_beneficial_ownership_sorts_by_filing_date_and_limits(wire):
    rows = [
        {**BENEFICIAL_ROW, "filingDate": "2026-01-15", "nameOfReportingPerson": "early"},
        {**BENEFICIAL_ROW, "filingDate": "2026-06-02", "nameOfReportingPerson": "late"},
        {**BENEFICIAL_ROW, "filingDate": "2026-03-08", "nameOfReportingPerson": "middle"},
    ]
    wire.add(f"{STABLE}/acquisition-of-beneficial-ownership", json_response(rows))

    result = await ConvexvalueBeneficialOwnershipFetcher.fetch_data({"symbol": "AAPL", "limit": 2})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "limit": 2}
    assert [record.name_of_reporting_person for record in result.result] == ["late", "middle"]
    assert result.metadata["total"] == 3
    assert result.metadata["truncated"] is True


def test_beneficial_ownership_requires_a_symbol():
    with pytest.raises(ValidationError, match="symbol"):
        ConvexvalueBeneficialOwnershipFetcher.transform_query({"symbol": "  "})
    with pytest.raises(ValidationError, match="limit"):
        ConvexvalueBeneficialOwnershipFetcher.transform_query({"symbol": "AAPL", "limit": 0})


@pytest.mark.anyio
async def test_beneficial_ownership_missing_percent_and_zero_counts(wire):
    row = {
        **BENEFICIAL_ROW,
        "percentOfClass": "NA",
        "soleVotingPower": 0,
        "amountBeneficiallyOwned": "",
        "acceptedDate": None,
    }
    wire.add(f"{STABLE}/acquisition-of-beneficial-ownership", json_response([row]))

    result = await ConvexvalueBeneficialOwnershipFetcher.fetch_data({"symbol": "AAPL"})

    record = result.result[0]
    assert record.percent_of_class is None
    assert record.sole_voting_power == 0
    assert record.amount_beneficially_owned is None
    assert record.accepted_date is None


# --------------------------------------------------------------------------- #
# 2. holder performance (holder-performance-summary)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_holder_performance_sends_cik_and_page_and_normalizes_percentages(wire):
    wire.add(
        f"{STABLE}/institutional-ownership/holder-performance-summary",
        json_response([_performance_row("2026-06-30")]),
    )

    result = await ConvexvalueHolderPerformanceFetcher.fetch_data({"cik": "0001067983", "page": 1})

    assert wire.requests[0]["path"] == f"{STABLE}/institutional-ownership/holder-performance-summary"
    assert wire.requests[0]["body"] == {"cik": "0001067983", "page": 1}
    record = result.result[0]
    assert record.source == "convexvalue"
    assert record.cik == "0001067983"
    assert record.investor_name == "Berkshire Hathaway"
    assert record.portfolio_size == 1224
    # every *Percentage and turnover* print normalizes points -> fraction
    assert record.change_in_market_value_percent == pytest.approx(0.0187)
    assert record.turnover == pytest.approx(0.03)
    assert record.turnover_alternate_sell == pytest.approx(0.02)
    assert record.turnover_alternate_buy == pytest.approx(0.04)
    assert record.performance_percent == pytest.approx(0.1286)
    assert record.performance_percent_1_year == pytest.approx(0.154)
    assert record.performance_percent_3_year == pytest.approx(0.4084)
    assert record.performance_percent_5_year == pytest.approx(0.8266)
    assert record.performance_percent_since_inception == pytest.approx(2.15)
    # the raw performance figures pass through as published
    assert record.performance == pytest.approx(14.43)
    assert record.performance_1_year == pytest.approx(17.89)
    assert result.metadata["page"] == 1


@pytest.mark.anyio
async def test_holder_performance_zero_percentage_stays_zero_and_sorts_desc(wire):
    row = _performance_row("2026-06-30")
    row["turnover"] = 0
    row["performancePercentage"] = "0"
    rows = [
        row,
        _performance_row("2025-12-31", investor="older"),
        _performance_row("2025-06-30", investor="undated"),
    ]
    rows[2]["date"] = None  # an absent period sorts last
    wire.add(f"{STABLE}/institutional-ownership/holder-performance-summary", json_response(rows))

    result = await ConvexvalueHolderPerformanceFetcher.fetch_data({"cik": "1067983"})

    # cik travels as given (leading zeros are a caller's choice), undated sorts last
    assert wire.requests[0]["body"] == {"cik": "1067983"}
    assert [record.investor_name for record in result.result] == ["Berkshire Hathaway", "older", "undated"]
    assert result.result[0].turnover == 0.0
    assert result.result[0].performance_percent == 0.0
    assert result.metadata["truncated"] is False


def test_holder_performance_rejects_blank_bool_int_cik_and_negative_page():
    """The strict str-only CIK: a bare CLI int must be quoted (a stringified
    int would drop the leading zeros), never silently coerced."""
    with pytest.raises(ValidationError, match="cik"):
        ConvexvalueHolderPerformanceFetcher.transform_query({"cik": "  "})
    with pytest.raises(ValidationError, match="quote pure digits"):
        ConvexvalueHolderPerformanceFetcher.transform_query({"cik": 1067983})
    with pytest.raises(ValidationError, match="cik"):
        ConvexvalueHolderPerformanceFetcher.transform_query({"cik": True})
    with pytest.raises(ValidationError, match="page"):
        ConvexvalueHolderPerformanceFetcher.transform_query({"cik": "1067983", "page": -1})


# --------------------------------------------------------------------------- #
# 3. holder industry breakdown (holder-industry-breakdown)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_holder_industry_breakdown_defaults_to_the_latest_ended_quarter(wire, monkeypatch):
    monkeypatch.setattr(
        "openbb_convexvalue.models.ownership_analytics.latest_ended_quarter",
        lambda now=None: (2026, 3),
    )
    wire.add(
        f"{STABLE}/institutional-ownership/holder-industry-breakdown",
        json_response([_breakdown_row("Consumer Finance", "25.10")]),
    )

    result = await ConvexvalueHolderIndustryBreakdownFetcher.fetch_data({"cik": "0001067983"})

    assert wire.requests[0]["body"] == {"cik": "0001067983", "year": 2026, "quarter": 3}
    record = result.result[0]
    assert record.industry_title == "Consumer Finance"
    assert record.weight == pytest.approx(0.251)
    assert record.weight_previous == pytest.approx(0.2414)
    assert record.change_in_weight == pytest.approx(0.0096)
    assert record.change_in_weight_percent == pytest.approx(0.0414)
    assert record.performance_percent == pytest.approx(0.1286)


@pytest.mark.anyio
async def test_holder_industry_breakdown_explicit_period_sorts_by_weight_and_limits(wire):
    wire.add(
        f"{STABLE}/institutional-ownership/holder-industry-breakdown",
        json_response(
            [
                _breakdown_row("Banks", "15.01"),
                _breakdown_row("Consumer Finance", "25.10"),
                _breakdown_row("Capital Markets", "19.99"),
            ]
        ),
    )

    result = await ConvexvalueHolderIndustryBreakdownFetcher.fetch_data(
        {"cik": "0001067983", "year": 2025, "quarter": 4, "limit": 2}
    )

    assert wire.requests[0]["body"] == {"cik": "0001067983", "year": 2025, "quarter": 4}
    assert [record.industry_title for record in result.result] == ["Consumer Finance", "Capital Markets"]
    assert result.metadata["truncated"] is True


def test_holder_industry_breakdown_rejects_a_half_specified_period():
    with pytest.raises(ValidationError, match="year and quarter"):
        ConvexvalueHolderIndustryBreakdownFetcher.transform_query({"cik": "0001067983", "year": 2025})
    with pytest.raises(ValidationError, match="year and quarter"):
        ConvexvalueHolderIndustryBreakdownFetcher.transform_query({"cik": "0001067983", "quarter": 2})
    with pytest.raises(ValidationError, match="greater than or equal"):
        ConvexvalueHolderIndustryBreakdownFetcher.transform_query({"cik": "0001067983", "year": 1990, "quarter": 2})


# --------------------------------------------------------------------------- #
# 4. industry summary (industry-summary)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_industry_summary_defaults_to_the_latest_ended_quarter(wire, monkeypatch):
    monkeypatch.setattr(
        "openbb_convexvalue.models.ownership_analytics.latest_ended_quarter",
        lambda now=None: (2026, 3),
    )
    wire.add(
        f"{STABLE}/institutional-ownership/industry-summary",
        json_response([{"industryTitle": "Banks", "industryValue": 5483869261251.85, "date": "2026-09-30"}]),
    )

    result = await ConvexvalueIndustrySummaryFetcher.fetch_data({})

    assert wire.requests[0]["body"] == {"year": 2026, "quarter": 3}
    record = result.result[0]
    assert record.source == "convexvalue"
    assert record.industry_title == "Banks"
    assert record.industry_value == pytest.approx(5483869261251.85)
    assert record.date is not None and record.date.isoformat() == "2026-09-30"


@pytest.mark.anyio
async def test_industry_summary_sorts_by_value_desc_and_limits(wire):
    wire.add(
        f"{STABLE}/institutional-ownership/industry-summary",
        json_response(
            [
                {"industryTitle": "Banks", "industryValue": "5483869261251.85", "date": "2026-09-30"},
                {"industryTitle": "Software", "industryValue": "9913132947256.72", "date": "2026-09-30"},
                {"industryTitle": "No Value", "industryValue": "NA", "date": "2026-09-30"},
            ]
        ),
    )

    result = await ConvexvalueIndustrySummaryFetcher.fetch_data({"year": 2026, "quarter": 3, "limit": 1})

    assert [record.industry_title for record in result.result] == ["Software"]
    assert result.metadata["total"] == 3
    assert result.metadata["truncated"] is True


def test_industry_summary_rejects_a_half_specified_period():
    with pytest.raises(ValidationError, match="year and quarter"):
        ConvexvalueIndustrySummaryFetcher.transform_query({"quarter": 3})


# --------------------------------------------------------------------------- #
# 5. fund holders (funds/disclosure-holders-latest)
# --------------------------------------------------------------------------- #


def _fund_holder_row(holder: str, shares: str, cusip: str = "037833100") -> dict:
    return {
        "cik": "0000022587",
        "holder": holder,
        "securityCusip": cusip,
        "shares": shares,
        "dateReported": "2026-09-30",
        "change": "0",
        "weightPercent": "3.4",
    }


@pytest.mark.anyio
async def test_fund_holders_maps_the_row_and_sorts_by_shares(wire):
    rows = [
        _fund_holder_row("Vanguard Group", "1200000", cusip="00829B108"),
        _fund_holder_row("BlackRock", "05000000"),
        _fund_holder_row("State Street", "900000"),
    ]
    wire.add(f"{STABLE}/funds/disclosure-holders-latest", json_response(rows))

    result = await ConvexvalueFundHoldersFetcher.fetch_data({"symbol": "aaapl_x"})

    assert wire.requests[0]["path"] == f"{STABLE}/funds/disclosure-holders-latest"
    assert wire.requests[0]["body"] == {"symbol": "AAAPL_X"}
    assert [record.holder for record in result.result] == ["BlackRock", "Vanguard Group", "State Street"]
    record = result.result[1]
    assert record.source == "convexvalue"
    assert record.cik == "0000022587"
    assert record.security_cusip == "00829B108"
    assert record.shares == pytest.approx(1200000)
    assert record.change == 0.0
    assert record.weight_percent == pytest.approx(0.034)
    assert record.date_reported is not None and record.date_reported.isoformat() == "2026-09-30"


@pytest.mark.anyio
async def test_fund_holders_limit_truncates_after_the_share_sort(wire):
    wire.add(
        f"{STABLE}/funds/disclosure-holders-latest",
        json_response(
            [
                _fund_holder_row("Vanguard Group", "1200000"),
                _fund_holder_row("BlackRock", "5000000"),
                _fund_holder_row("State Street", "900000"),
            ]
        ),
    )

    result = await ConvexvalueFundHoldersFetcher.fetch_data({"symbol": "AAPL", "limit": 1})

    assert [record.holder for record in result.result] == ["BlackRock"]
    assert result.metadata["truncated"] is True


def test_fund_holders_requires_a_symbol():
    with pytest.raises(ValidationError, match="symbol"):
        ConvexvalueFundHoldersFetcher.transform_query({"symbol": ""})


# --------------------------------------------------------------------------- #
# 6. fund holders search (funds/disclosure-holders-search)
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_fund_holders_search_maps_the_directory_row(wire):
    wire.add(
        f"{STABLE}/funds/disclosure-holders-search",
        json_response(
            [
                {
                    "symbol": "VFIAX",
                    "cik": "0001395655",
                    "classId": "C000012345",
                    "seriesId": "S000012345",
                    "entityName": "Vanguard World Fund",
                    "entityOrgType": "N-2",
                    "seriesName": "Vanguard 500 Index Fund",
                    "className": "Admiral Shares",
                    "reportingFileNumber": "811-03564",
                    "address": "100 Vanguard Blvd",
                    "city": "Malvern",
                    "zipCode": "19355",
                    "state": "PA",
                }
            ]
        ),
    )

    result = await ConvexvalueFundHoldersSearchFetcher.fetch_data({"name": " Vanguard 500 "})

    assert wire.requests[0]["path"] == f"{STABLE}/funds/disclosure-holders-search"
    assert wire.requests[0]["body"] == {"name": "Vanguard 500"}
    record = result.result[0]
    assert record.source == "convexvalue"
    assert record.entity_name == "Vanguard World Fund"
    assert record.series_name == "Vanguard 500 Index Fund"
    assert record.class_name == "Admiral Shares"
    assert record.class_id == "C000012345"
    assert record.series_id == "S000012345"
    assert record.reporting_file_number == "811-03564"
    assert record.cik == "0001395655"
    assert record.zip_code == "19355"
    assert record.city == "Malvern"
    assert record.state == "PA"


@pytest.mark.anyio
async def test_fund_holders_search_truncates_locally(wire):
    rows = [
        {"symbol": "VFIAX", "entityName": "Vanguard World Fund"},
        {"symbol": "VSIGX", "entityName": "Vanguard Intermediate-Term Bond Index Fund"},
    ]
    wire.add(f"{STABLE}/funds/disclosure-holders-search", json_response(rows))

    result = await ConvexvalueFundHoldersSearchFetcher.fetch_data({"name": "Vanguard", "limit": 1})

    assert len(result.result) == 1
    assert result.metadata["total"] == 2
    assert result.metadata["truncated"] is True


def test_fund_holders_search_requires_a_name():
    with pytest.raises(ValidationError, match="name"):
        ConvexvalueFundHoldersSearchFetcher.transform_query({"name": "   "})


# --------------------------------------------------------------------------- #
# shared boundaries: empty success / error payload / all-malformed
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "fetcher,endpoint,params",
    [
        (ConvexvalueBeneficialOwnershipFetcher, "acquisition-of-beneficial-ownership", {"symbol": "AAPL"}),
        (
            ConvexvalueHolderPerformanceFetcher,
            "institutional-ownership/holder-performance-summary",
            {"cik": "0001067983"},
        ),
        (
            ConvexvalueHolderIndustryBreakdownFetcher,
            "institutional-ownership/holder-industry-breakdown",
            {"cik": "0001067983", "year": 2026, "quarter": 3},
        ),
        (
            ConvexvalueIndustrySummaryFetcher,
            "institutional-ownership/industry-summary",
            {"year": 2026, "quarter": 3},
        ),
        (ConvexvalueFundHoldersFetcher, "funds/disclosure-holders-latest", {"symbol": "AAPL"}),
        (ConvexvalueFundHoldersSearchFetcher, "funds/disclosure-holders-search", {"name": "Vanguard"}),
    ],
)
@pytest.mark.anyio
async def test_empty_upstream_list_is_an_empty_success(wire, fetcher, endpoint, params):
    wire.add(f"{STABLE}/{endpoint}", json_response([]))

    result = await fetcher.fetch_data(params)

    assert result.result == []
    assert result.metadata["truncated"] is False


@pytest.mark.parametrize(
    "fetcher,endpoint,params",
    [
        (ConvexvalueBeneficialOwnershipFetcher, "acquisition-of-beneficial-ownership", {"symbol": "AAPL"}),
        (
            ConvexvalueHolderPerformanceFetcher,
            "institutional-ownership/holder-performance-summary",
            {"cik": "0001067983"},
        ),
        (
            ConvexvalueHolderIndustryBreakdownFetcher,
            "institutional-ownership/holder-industry-breakdown",
            {"cik": "0001067983", "year": 2026, "quarter": 3},
        ),
        (
            ConvexvalueIndustrySummaryFetcher,
            "institutional-ownership/industry-summary",
            {"year": 2026, "quarter": 3},
        ),
        (ConvexvalueFundHoldersFetcher, "funds/disclosure-holders-latest", {"symbol": "AAPL"}),
        (ConvexvalueFundHoldersSearchFetcher, "funds/disclosure-holders-search", {"name": "Vanguard"}),
    ],
)
@pytest.mark.anyio
async def test_error_payloads_raise_convex_value_error(wire, fetcher, endpoint, params):
    wire.add(f"{STABLE}/{endpoint}", json_response({"Error Message": "Invalid API KEY. Use your API key."}))

    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await fetcher.fetch_data(params)


@pytest.mark.parametrize(
    "fetcher,endpoint,params",
    [
        (ConvexvalueBeneficialOwnershipFetcher, "acquisition-of-beneficial-ownership", {"symbol": "AAPL"}),
        (
            ConvexvalueHolderPerformanceFetcher,
            "institutional-ownership/holder-performance-summary",
            {"cik": "0001067983"},
        ),
        (
            ConvexvalueHolderIndustryBreakdownFetcher,
            "institutional-ownership/holder-industry-breakdown",
            {"cik": "0001067983", "year": 2026, "quarter": 3},
        ),
        (
            ConvexvalueIndustrySummaryFetcher,
            "institutional-ownership/industry-summary",
            {"year": 2026, "quarter": 3},
        ),
        (ConvexvalueFundHoldersFetcher, "funds/disclosure-holders-latest", {"symbol": "AAPL"}),
        (ConvexvalueFundHoldersSearchFetcher, "funds/disclosure-holders-search", {"name": "Vanguard"}),
    ],
)
@pytest.mark.anyio
async def test_non_array_bodies_raise_convex_value_error(wire, fetcher, endpoint, params):
    wire.add(f"{STABLE}/{endpoint}", json_response({"unexpected": "object"}))

    with pytest.raises(ConvexValueError, match="non-array"):
        await fetcher.fetch_data(params)


@pytest.mark.parametrize(
    "fetcher,endpoint,params,bad_row",
    [
        (
            ConvexvalueBeneficialOwnershipFetcher,
            "acquisition-of-beneficial-ownership",
            {"symbol": "AAPL"},
            {"percentOfClass": {"deep": 1}},
        ),
        (
            ConvexvalueHolderPerformanceFetcher,
            "institutional-ownership/holder-performance-summary",
            {"cik": "0001067983"},
            {"turnover": {"deep": 1}},
        ),
        (
            ConvexvalueHolderIndustryBreakdownFetcher,
            "institutional-ownership/holder-industry-breakdown",
            {"cik": "0001067983", "year": 2026, "quarter": 3},
            {"weight": {"deep": 1}},
        ),
        (
            ConvexvalueIndustrySummaryFetcher,
            "institutional-ownership/industry-summary",
            {"year": 2026, "quarter": 3},
            {"industryValue": {"deep": 1}},
        ),
        (
            ConvexvalueFundHoldersFetcher,
            "funds/disclosure-holders-latest",
            {"symbol": "AAPL"},
            {"weightPercent": {"deep": 1}},
        ),
    ],
)
@pytest.mark.anyio
async def test_rows_that_arrive_but_none_usable_is_a_failed_read(wire, fetcher, endpoint, params, bad_row):
    wire.add(f"{STABLE}/{endpoint}", json_response([bad_row]))

    with pytest.raises(ConvexValueError, match="no usable row"):
        await fetcher.fetch_data(params)


# --------------------------------------------------------------------------- #
# the strict str-only identifier contract (the CLI's ast.literal_eval types
# bare pure-digit tokens; they must be quoted, never stringified)
# --------------------------------------------------------------------------- #


def test_strict_str_only_identifiers_reject_int_bool_before_any_request(wire):
    """Every CV-only ownership query's text/identifier field: an int or bool
    is a parameter error carrying the CLI quoting hint (0 upstream calls) and
    a string still validates."""
    cases = [
        (ConvexvalueBeneficialOwnershipFetcher, "symbol"),
        (ConvexvalueFundHoldersFetcher, "symbol"),
        (ConvexvalueFundHoldersSearchFetcher, "name"),
        (ConvexvalueHolderPerformanceFetcher, "cik"),
        (ConvexvalueHolderIndustryBreakdownFetcher, "cik"),
    ]
    for fetcher, field in cases:
        for bad in (1067983, 5, True, False):
            with pytest.raises(ValidationError, match="quote pure digits"):
                fetcher.transform_query({field: bad})
    assert wire.requests == []
