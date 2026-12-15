"""Valuation & financial scores: the five ``convexvalue.fundamental.*`` fetchers.

Covered through the ``wire`` fixture (a mocked upstream recording every POST):
endpoint selection per ``levered`` / ``period``, the exact request bodies
(only the set assumption keys travel, class-share symbols on the wire form),
the ``"Stock Price"`` / ``costofDebt`` upstream key quirks, missing prints vs.
real zeros, date/year descending sorts with local ``limit`` truncation, the
empty-list empty success, and the failure contracts (error payload, malformed
body, all-malformed rows, blank / non-string symbol rejected with 0 requests).
"""

from __future__ import annotations

from datetime import date

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.valuation import (
    ConvexvalueCustomDcfFetcher,
    ConvexvalueCustomDcfQueryParams,
    ConvexvalueDcfFetcher,
    ConvexvalueDcfQueryParams,
    ConvexvalueEnterpriseValuesFetcher,
    ConvexvalueEnterpriseValuesQueryParams,
    ConvexvalueFinancialScoresFetcher,
    ConvexvalueFinancialScoresQueryParams,
    ConvexvalueOwnerEarningsFetcher,
    ConvexvalueOwnerEarningsQueryParams,
)
from pydantic import ValidationError

from .conftest import json_response

DCF_PATH = "/api/data/fmp/stable/discounted-cash-flow"
LEVERED_DCF_PATH = "/api/data/fmp/stable/levered-discounted-cash-flow"
CUSTOM_DCF_PATH = "/api/data/fmp/stable/custom-discounted-cash-flow"
CUSTOM_LEVERED_DCF_PATH = "/api/data/fmp/stable/custom-levered-discounted-cash-flow"
OWNER_EARNINGS_PATH = "/api/data/fmp/stable/owner-earnings"
ENTERPRISE_VALUES_PATH = "/api/data/fmp/stable/enterprise-values"
FINANCIAL_SCORES_PATH = "/api/data/fmp/stable/financial-scores"

STABLE_PATHS = {
    "dcf": DCF_PATH,
    "levered-dcf": LEVERED_DCF_PATH,
    "custom-dcf": CUSTOM_DCF_PATH,
    "custom-levered-dcf": CUSTOM_LEVERED_DCF_PATH,
    "owner-earnings": OWNER_EARNINGS_PATH,
    "enterprise-values": ENTERPRISE_VALUES_PATH,
    "financial-scores": FINANCIAL_SCORES_PATH,
}


# --------------------------------------------------------------------------- #
# validation (0 upstream requests)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "params_cls",
    [
        ConvexvalueDcfQueryParams,
        ConvexvalueCustomDcfQueryParams,
        ConvexvalueOwnerEarningsQueryParams,
        ConvexvalueEnterpriseValuesQueryParams,
        ConvexvalueFinancialScoresQueryParams,
    ],
)
def test_blank_or_non_string_symbol_is_rejected_before_any_request(wire, params_cls):
    """Validation happens at query construction, so no upstream request is dispatched."""
    for bad in ("", "   ", 123, None):
        with pytest.raises(ValidationError):
            params_cls.model_validate({"symbol": bad})
    assert wire.requests == []


@pytest.mark.parametrize(
    "params_cls",
    [
        ConvexvalueDcfQueryParams,
        ConvexvalueCustomDcfQueryParams,
        ConvexvalueOwnerEarningsQueryParams,
        ConvexvalueEnterpriseValuesQueryParams,
        ConvexvalueFinancialScoresQueryParams,
    ],
)
def test_symbol_travels_in_the_class_share_wire_form(params_cls):
    assert params_cls.model_validate({"symbol": "brk.b"}).symbol == "BRK-B"
    assert params_cls.model_validate({"symbol": " brk.b "}).symbol == "BRK-B"


def test_custom_dcf_rejects_non_finite_or_boolean_assumptions():
    for bad in (float("nan"), float("inf"), float("-inf"), True):
        with pytest.raises(ValidationError):
            ConvexvalueCustomDcfQueryParams.model_validate({"symbol": "AAPL", "beta": bad})
        with pytest.raises(ValidationError):
            ConvexvalueCustomDcfQueryParams.model_validate({"symbol": "AAPL", "tax_rate": bad})
    # a real 0 assumption is a value
    assert ConvexvalueCustomDcfQueryParams.model_validate({"symbol": "AAPL", "ebitda_pct": 0}).ebitda_pct == 0.0


# --------------------------------------------------------------------------- #
# dcf
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_dcf_maps_the_stock_price_key_and_stamps_levered_false(wire):
    wire.add(DCF_PATH, json_response([{"symbol": "AAPL", "date": "2026-06-06", "dcf": 151.258, "Stock Price": 307.34}]))

    result = await ConvexvalueDcfFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == DCF_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    row = result.result[0]
    assert row.symbol == "AAPL"
    assert row.date == date(2026, 6, 6)
    assert row.dcf == pytest.approx(151.258)
    assert row.stock_price == pytest.approx(307.34)
    assert row.levered is False
    assert row.source == "convexvalue"
    assert result.metadata["source"] == "convexvalue"


@pytest.mark.anyio
async def test_dcf_levered_routes_to_the_levered_endpoint(wire):
    wire.add(
        LEVERED_DCF_PATH,
        json_response([{"symbol": "AAPL", "date": "2026-06-06", "dcf": 148.2, "stockPrice": 307.34}]),
    )

    result = await ConvexvalueDcfFetcher.fetch_data({"symbol": "AAPL", "levered": True})

    assert wire.requests[0]["path"] == LEVERED_DCF_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    row = result.result[0]
    assert row.stock_price == pytest.approx(307.34)  # camelCase alias accepted too
    assert row.levered is True


@pytest.mark.anyio
async def test_dcf_empty_list_is_an_empty_success(wire):
    wire.add(DCF_PATH, json_response([]))

    result = await ConvexvalueDcfFetcher.fetch_data({"symbol": "AAPL"})

    assert result.result == []
    assert len(wire.requests) == 1


@pytest.mark.anyio
async def test_dcf_missing_price_and_na_dcf_read_as_none(wire):
    wire.add(DCF_PATH, json_response([{"symbol": "AAPL", "date": "2026-06-06", "dcf": "N/A", "Stock Price": ""}]))

    result = await ConvexvalueDcfFetcher.fetch_data({"symbol": "AAPL"})

    row = result.result[0]
    assert row.dcf is None
    assert row.stock_price is None


@pytest.mark.anyio
async def test_dcf_error_payload_raises(wire):
    wire.add(DCF_PATH, json_response({"Error Message": "Invalid API KEY"}))

    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueDcfFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_dcf_non_array_payload_raises(wire):
    wire.add(DCF_PATH, json_response({"unexpected": "shape"}))

    with pytest.raises(ConvexValueError, match="non-array"):
        await ConvexvalueDcfFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_dcf_rows_without_any_usable_row_raise(wire):
    wire.add(DCF_PATH, json_response([{"symbol": "", "dcf": "NA"}]))

    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueDcfFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_dcf_sorts_by_date_descending(wire):
    wire.add(
        DCF_PATH,
        json_response(
            [
                {"symbol": "AAPL", "date": "2025-06-06", "dcf": 100.0, "Stock Price": 200.0},
                {"symbol": "AAPL", "date": "2026-06-06", "dcf": 151.0, "Stock Price": 307.0},
            ]
        ),
    )

    result = await ConvexvalueDcfFetcher.fetch_data({"symbol": "AAPL"})

    assert [row.date for row in result.result] == [date(2026, 6, 6), date(2025, 6, 6)]


# --------------------------------------------------------------------------- #
# custom_dcf
# --------------------------------------------------------------------------- #


CUSTOM_ROW = {
    "year": 2026,
    "symbol": "AAPL",
    "revenue": 400_000_000_000,
    "revenuePercentage": 5.0,
    "ebitda": 130_000_000_000,
    "ebitdaPercentage": 32.5,
    "costofDebt": 0.038,  # upstream's lowercase-o misspelling
    "wacc": 0.089,
    "freeCashFlow": 110_000_000_000,
    "equityValuePerShare": 178.5,
    "price": 307.34,
}


@pytest.mark.anyio
async def test_custom_dcf_default_body_has_only_symbol_and_maps_costofdebt(wire):
    wire.add(CUSTOM_DCF_PATH, json_response([CUSTOM_ROW]))

    result = await ConvexvalueCustomDcfFetcher.fetch_data({"symbol": "AAPL"})

    assert wire.requests[0]["path"] == CUSTOM_DCF_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}  # no assumption key sent
    row = result.result[0]
    assert row.year == 2026
    assert row.cost_of_debt == pytest.approx(0.038)  # costofDebt -> cost_of_debt
    assert row.equity_value_per_share == pytest.approx(178.5)
    assert row.levered is False
    assert row.source == "convexvalue"


@pytest.mark.anyio
async def test_custom_dcf_levered_routes_to_the_levered_endpoint(wire):
    wire.add(CUSTOM_LEVERED_DCF_PATH, json_response([CUSTOM_ROW]))

    result = await ConvexvalueCustomDcfFetcher.fetch_data({"symbol": "AAPL", "levered": True})

    assert wire.requests[0]["path"] == CUSTOM_LEVERED_DCF_PATH
    assert result.result[0].levered is True


@pytest.mark.anyio
async def test_custom_dcf_sends_only_set_assumptions_with_fmp_names(wire):
    wire.add(CUSTOM_DCF_PATH, json_response([CUSTOM_ROW]))

    await ConvexvalueCustomDcfFetcher.fetch_data(
        {
            "symbol": "AAPL",
            "revenue_growth_pct": 8.5,
            "ebitda_pct": 0,
            "tax_rate": 21.0,
            "beta": 1.2,
            "risk_free_rate": 4.5,
        }
    )

    assert wire.requests[0]["body"] == {
        "symbol": "AAPL",
        "revenueGrowthPct": 8.5,
        "ebitdaPct": 0,  # a real 0 assumption travels
        "taxRate": 21.0,
        "beta": 1.2,
        "riskFreeRate": 4.5,
    }


@pytest.mark.anyio
async def test_custom_dcf_sorts_by_year_desc_and_truncates_locally(wire):
    rows = [{**CUSTOM_ROW, "year": year, "revenue": 400_000_000_000 + year} for year in (2026, 2028, 2027)]
    wire.add(CUSTOM_DCF_PATH, json_response(rows))

    result = await ConvexvalueCustomDcfFetcher.fetch_data({"symbol": "AAPL", "limit": 2})

    assert [row.year for row in result.result] == [2028, 2027]
    metadata = dict(result.metadata)
    metadata.pop("source", None)
    metadata.pop("endpoint", None)
    assert metadata == {"returned": 2, "total": 3, "truncated": True}


@pytest.mark.anyio
async def test_custom_dcf_row_without_a_year_sorts_last(wire):
    rows = [{**CUSTOM_ROW, "year": None}, {**CUSTOM_ROW, "year": 2027}]
    wire.add(CUSTOM_DCF_PATH, json_response(rows))

    result = await ConvexvalueCustomDcfFetcher.fetch_data({"symbol": "AAPL"})

    assert [row.year for row in result.result] == [2027, None]


@pytest.mark.anyio
async def test_custom_dcf_keeps_zero_cells_and_nones_missing_prints(wire):
    row = {**CUSTOM_ROW, "revenue": 0, "wacc": "N/A", "beta": None, "freeCashFlow": float("inf")}
    wire.add(CUSTOM_DCF_PATH, json_response([row]))

    result = await ConvexvalueCustomDcfFetcher.fetch_data({"symbol": "AAPL"})

    record = result.result[0]
    assert record.revenue == 0.0
    assert record.wacc is None
    assert record.beta is None
    assert record.free_cash_flow is None


@pytest.mark.anyio
async def test_custom_dcf_empty_is_empty_success_and_errors_raise(wire):
    wire.add(CUSTOM_DCF_PATH, json_response([]))
    assert (await ConvexvalueCustomDcfFetcher.fetch_data({"symbol": "AAPL"})).result == []

    wire.add(CUSTOM_DCF_PATH, json_response({"Error Message": "Invalid API KEY"}))
    with pytest.raises(ConvexValueError, match="Invalid API KEY"):
        await ConvexvalueCustomDcfFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_custom_dcf_all_malformed_rows_raise(wire):
    # An all-None projection row is unusable: the endpoint never prints a body with no
    # figures, so a row that normalizes to nothing but headers is malformed.
    wire.add(CUSTOM_DCF_PATH, json_response([{"symbol": "", "year": "garbage", "costofDebt": "NA"}]))

    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueCustomDcfFetcher.fetch_data({"symbol": "AAPL"})


# --------------------------------------------------------------------------- #
# owner_earnings
# --------------------------------------------------------------------------- #


def owner_earnings_row(**overrides):
    row = {
        "symbol": "AAPL",
        "reportedCurrency": "USD",
        "fiscalYear": 2025,
        "period": "FY",
        "date": "2025-09-30",
        "averagePPE": 50_000_000_000,
        "maintenanceCapex": 11_000_000_000,
        "ownersEarnings": 95_000_000_000,
        "growthCapex": 2_000_000_000,
        "ownersEarningsPerShare": 6.2,
    }
    row.update(overrides)
    return row


@pytest.mark.anyio
async def test_owner_earnings_maps_fields_and_sorts_desc(wire):
    wire.add(
        OWNER_EARNINGS_PATH,
        json_response([owner_earnings_row(), owner_earnings_row(date="2024-09-30", fiscalYear=2024)]),
    )

    result = await ConvexvalueOwnerEarningsFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == OWNER_EARNINGS_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}  # limit=None is not sent
    newest, oldest = result.result
    assert newest.date == date(2025, 9, 30)
    assert newest.fiscal_year == 2025
    assert newest.fiscal_period == "FY"
    assert newest.reported_currency == "USD"
    assert newest.average_ppe == pytest.approx(50_000_000_000)
    assert newest.maintenance_capex == pytest.approx(11_000_000_000)
    assert newest.owners_earnings == pytest.approx(95_000_000_000)
    assert newest.growth_capex == pytest.approx(2_000_000_000)
    assert newest.owners_earnings_per_share == pytest.approx(6.2)
    assert newest.source == "convexvalue"
    assert oldest.date == date(2024, 9, 30)
    assert result.metadata["source"] == "convexvalue"


@pytest.mark.anyio
async def test_owner_earnings_limit_travels_and_truncates(wire):
    wire.add(
        OWNER_EARNINGS_PATH,
        json_response(
            [owner_earnings_row(), owner_earnings_row(date="2024-09-30"), owner_earnings_row(date="2023-09-30")]
        ),
    )

    result = await ConvexvalueOwnerEarningsFetcher.fetch_data({"symbol": "AAPL", "limit": 2})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "limit": 2}
    assert [row.date for row in result.result] == [date(2025, 9, 30), date(2024, 9, 30)]
    assert result.metadata["truncated"] is True


@pytest.mark.anyio
async def test_owner_earnings_zero_and_missing_markers(wire):
    wire.add(
        OWNER_EARNINGS_PATH,
        json_response(
            [
                owner_earnings_row(
                    growthCapex=0,
                    ownersEarningsPerShare="NA",
                    maintenanceCapex="",
                    period=None,
                )
            ]
        ),
    )

    result = await ConvexvalueOwnerEarningsFetcher.fetch_data({"symbol": "AAPL"})

    row = result.result[0]
    assert row.growth_capex == 0.0
    assert row.owners_earnings_per_share is None
    assert row.maintenance_capex is None
    assert row.fiscal_period is None


@pytest.mark.anyio
async def test_owner_earnings_empty_is_empty_success_and_errors_raise(wire):
    wire.add(OWNER_EARNINGS_PATH, json_response([]))
    assert (await ConvexvalueOwnerEarningsFetcher.fetch_data({"symbol": "AAPL"})).result == []

    wire.add(OWNER_EARNINGS_PATH, json_response({"status": "ERROR", "error": "boom"}))
    with pytest.raises(ConvexValueError, match="boom"):
        await ConvexvalueOwnerEarningsFetcher.fetch_data({"symbol": "AAPL"})


# --------------------------------------------------------------------------- #
# enterprise_values
# --------------------------------------------------------------------------- #


def enterprise_row(**overrides):
    row = {
        "symbol": "AAPL",
        "date": "2025-09-30",
        "stockPrice": 255.46,
        "numberOfShares": 15_000_000_000,
        "marketCapitalization": 3_831_900_000_000,
        "minusCashAndCashEquivalents": 50_000_000_000,
        "addTotalDebt": 100_000_000_000,
        "enterpriseValue": 3_881_900_000_000,
    }
    row.update(overrides)
    return row


@pytest.mark.anyio
async def test_enterprise_values_annual_maps_fields_and_sorts_desc(wire):
    wire.add(
        ENTERPRISE_VALUES_PATH,
        json_response([enterprise_row(), enterprise_row(date="2024-09-30", stockPrice=0)]),
    )

    result = await ConvexvalueEnterpriseValuesFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == ENTERPRISE_VALUES_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "annual"}  # limit=None is not sent
    newest, oldest = result.result
    assert newest.date == date(2025, 9, 30)
    assert newest.stock_price == pytest.approx(255.46)
    assert newest.number_of_shares == pytest.approx(15_000_000_000)
    assert newest.market_capitalization == pytest.approx(3_831_900_000_000)
    assert newest.minus_cash_and_cash_equivalents == pytest.approx(50_000_000_000)
    assert newest.add_total_debt == pytest.approx(100_000_000_000)
    assert newest.enterprise_value == pytest.approx(3_881_900_000_000)
    assert newest.source == "convexvalue"
    assert oldest.stock_price == 0.0  # a real 0 price is a value


@pytest.mark.anyio
async def test_enterprise_values_quarter_sends_quarter_and_limit(wire):
    wire.add(ENTERPRISE_VALUES_PATH, json_response([enterprise_row(date="2025-06-30")]))

    result = await ConvexvalueEnterpriseValuesFetcher.fetch_data({"symbol": "AAPL", "period": "quarter", "limit": 1})

    assert wire.requests[0]["body"] == {"symbol": "AAPL", "period": "quarter", "limit": 1}
    assert result.result[0].date == date(2025, 6, 30)
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_enterprise_values_empty_is_empty_success_and_errors_raise(wire):
    wire.add(ENTERPRISE_VALUES_PATH, json_response([]))
    assert (await ConvexvalueEnterpriseValuesFetcher.fetch_data({"symbol": "AAPL"})).result == []

    wire.add(ENTERPRISE_VALUES_PATH, json_response("an error string"))
    with pytest.raises(ConvexValueError, match="an error string"):
        await ConvexvalueEnterpriseValuesFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_enterprise_values_rows_without_any_usable_row_raise(wire):
    wire.add(ENTERPRISE_VALUES_PATH, json_response([{"symbol": "", "date": "not-a-date"}]))

    with pytest.raises(ConvexValueError, match="no usable row"):
        await ConvexvalueEnterpriseValuesFetcher.fetch_data({"symbol": "AAPL"})


# --------------------------------------------------------------------------- #
# financial_scores
# --------------------------------------------------------------------------- #


@pytest.mark.anyio
async def test_financial_scores_maps_every_field(wire):
    wire.add(
        FINANCIAL_SCORES_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "reportedCurrency": "USD",
                    "altmanZScore": 7.98,
                    "piotroskiScore": 7,
                    "workingCapital": 12_000_000_000,
                    "totalAssets": 352_000_000_000,
                    "retainedEarnings": 1_000_000_000,
                    "ebit": 123_000_000_000,
                    "marketCap": 3_800_000_000_000,
                    "totalLiabilities": 290_000_000_000,
                    "revenue": 391_000_000_000,
                }
            ]
        ),
    )

    result = await ConvexvalueFinancialScoresFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests[0]["path"] == FINANCIAL_SCORES_PATH
    assert wire.requests[0]["body"] == {"symbol": "AAPL"}
    row = result.result[0]
    assert row.symbol == "AAPL"
    assert row.reported_currency == "USD"
    assert row.altman_z_score == pytest.approx(7.98)
    assert row.piotroski_score == pytest.approx(7)
    assert row.working_capital == pytest.approx(12_000_000_000)
    assert row.total_assets == pytest.approx(352_000_000_000)
    assert row.retained_earnings == pytest.approx(1_000_000_000)
    assert row.ebit == pytest.approx(123_000_000_000)
    assert row.market_cap == pytest.approx(3_800_000_000_000)
    assert row.total_liabilities == pytest.approx(290_000_000_000)
    assert row.revenue == pytest.approx(391_000_000_000)
    assert row.source == "convexvalue"
    assert result.metadata["source"] == "convexvalue"


@pytest.mark.anyio
async def test_financial_scores_zero_score_is_a_value_and_missing_reads_none(wire):
    wire.add(
        FINANCIAL_SCORES_PATH,
        json_response(
            [
                {
                    "symbol": "AAPL",
                    "altmanZScore": 0,
                    "piotroskiScore": 0.0,
                    "workingCapital": "N/A",
                    "ebit": "",
                }
            ]
        ),
    )

    result = await ConvexvalueFinancialScoresFetcher.fetch_data({"symbol": "AAPL"})

    row = result.result[0]
    assert row.altman_z_score == 0.0
    assert row.piotroski_score == 0.0
    assert row.working_capital is None
    assert row.ebit is None


@pytest.mark.anyio
async def test_financial_scores_empty_is_empty_success_and_errors_raise(wire):
    wire.add(FINANCIAL_SCORES_PATH, json_response([]))
    assert (await ConvexvalueFinancialScoresFetcher.fetch_data({"symbol": "AAPL"})).result == []

    wire.add(FINANCIAL_SCORES_PATH, json_response({"unexpected": {"nested": "object"}}))
    with pytest.raises(ConvexValueError, match="non-array"):
        await ConvexvalueFinancialScoresFetcher.fetch_data({"symbol": "AAPL"})
