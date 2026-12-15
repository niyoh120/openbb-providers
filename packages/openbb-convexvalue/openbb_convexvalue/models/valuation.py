"""Valuation & financial scores through the CV ``fmp/stable`` proxy.

Five CV-only commands under ``convexvalue.fundamental.*``; every command reads
its FMP ``/stable`` endpoint(s) through ``POST /api/data/fmp/stable/<endpoint>``:

| fetcher | command |
|---|---|
| ``ConvexvalueDcfFetcher`` | ``convexvalue.fundamental.dcf`` (``discounted-cash-flow`` or the levered variant) |
| ``ConvexvalueCustomDcfFetcher`` | ``convexvalue.fundamental.custom_dcf`` (``custom-discounted-cash-flow``/levered) |
| ``ConvexvalueOwnerEarningsFetcher`` | ``convexvalue.fundamental.owner_earnings`` (``owner-earnings``) |
| ``ConvexvalueEnterpriseValuesFetcher`` | ``convexvalue.fundamental.enterprise_values`` (``enterprise-values``) |
| ``ConvexvalueFinancialScoresFetcher`` | ``convexvalue.fundamental.financial_scores`` (``financial-scores``) |

Boundaries (the package-wide contract): an empty upstream list is a legitimate
empty success (``result=[]``); an FMP error payload or a malformed (non-list)
body raises :class:`ConvexValueError`. Missing prints (``""`` / ``"NA"``
/ ``"N/A"``) and non-finite figures read as ``None`` while a real ``0`` /
``0.0`` is data. Symbols travel through :func:`to_fmp_symbol`
(``BRK.B`` -> ``BRK-B``). The DCF endpoints answer one row, ``owner-earnings``
/ ``enterprise-values`` answer a series sorted by ``date`` descending and
truncated to ``limit`` locally, and the custom-DCF projection is sorted by
numeric ``year`` descending with rows truncated locally to ``limit``. Rows
arriving but none surviving normalization is a failed request, never an empty
success. Every row is stamped ``source="convexvalue"`` and the DCF/custom-DCF
records carry the ``levered`` flag of the endpoint actually read.
"""

from __future__ import annotations

import math
from datetime import date as dateType
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, ValidationError, field_validator, model_validator

from ..errors import ConvexValueError
from ..fmp import (
    SOURCE_NAME,
    as_date,
    as_float,
    as_int,
    clean_text,
    fetch_fmp_rows,
    finalize_rows,
    snake_keys,
    to_fmp_symbol,
)
from ..transport import command_scope

#: FMP prints missing values as these markers (blank text handled by :func:`clean_text`).
_MISSING_MARKERS = frozenset({"NA", "N/A"})


def _text(value: Any) -> str | None:
    """Stripped text; FMP's missing prints (``""`` / ``"NA"`` / ``"N/A"``) read as ``None``."""
    text = clean_text(value)
    return None if text is not None and text.upper() in _MISSING_MARKERS else text


def _finite(value: Any) -> float | None:
    """A finite number as ``float``; blanks / missing prints / NaN / Inf -> ``None``, a real ``0`` stays."""
    if isinstance(value, bool):
        return None
    num = as_float(value)
    return num if num is not None and math.isfinite(num) else None


def _clean_query(params: dict[str, Any]) -> dict[str, Any]:
    """Drop the ``None`` values the router injects so each field's own default applies."""
    return {key: value for key, value in dict(params).items() if value is not None}


def _clean_numeric(value: Any) -> Any:
    """One cell of a custom-DCF projection: non-finite numbers and missing prints -> ``None``."""
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return _finite(value)
    if isinstance(value, str):
        return _text(value)
    return value


def _require_usable(rows: list[dict[str, Any]], records: list[Any], endpoint: str) -> None:
    """Rows arrived but none survived normalization: a failed request, never an empty success."""
    if rows and not records:
        raise ConvexValueError(f"FMP endpoint {endpoint} returned no usable row in {len(rows)} row(s)")


def _validated_rows(rows: list[dict[str, Any]], row_fn: Any, data_cls: Any, *, identity: tuple[str, ...]) -> list[Any]:
    """Normalize and validate every row; a row without a usable identity cell is dropped.

    A row whose named identity cells (``symbol``, ``year`` / ``date``) all fail to
    normalize is malformed — the endpoint never prints a projection/series row without
    them — and is dropped like the package's other per-row boundaries; rows arriving
    but none surviving is reported by the caller through :func:`_require_usable`.
    """
    records: list[Any] = []
    for row in rows:
        try:
            record = data_cls.model_validate(row_fn(row))
        except ValidationError:
            continue
        if all(getattr(record, name, None) is None for name in identity):
            continue
        records.append(record)
    return records


def _require_symbol(value: Any) -> str:
    """A required symbol must be a non-blank string; anything else is a parameter error (0 requests)."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("symbol must be a non-empty string")
    return value.strip().upper()


# --------------------------------------------------------------------------- #
# dcf (FMP discounted-cash-flow / levered-discounted-cash-flow)
# --------------------------------------------------------------------------- #


class ConvexvalueDcfQueryParams(QueryParams):
    """DCF fair-value query."""

    symbol: str = Field(description="Ticker symbol.")
    levered: bool = Field(default=False, description="true reads the levered DCF endpoint (debt-adjusted).")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _wire_symbol(cls, value: Any) -> Any:
        """A blank / non-string symbol is a parameter error before any request; the
        library form is converted to the FMP wire form (``BRK.B`` -> ``BRK-B``)."""
        return to_fmp_symbol(_require_symbol(value))


class ConvexvalueDcfData(Data):
    """One DCF valuation row (the endpoint answers the latest estimate)."""

    symbol: str = Field(description="Ticker symbol.", validation_alias="symbol")
    date: dateType | None = Field(
        default=None, description="The day the DCF estimate was computed.", validation_alias="date"
    )
    dcf: float | None = Field(default=None, description="DCF fair value per share.")
    stock_price: float | None = Field(default=None, description="Stock price at the time of the estimate.")
    levered: bool = Field(default=False, description="Whether the row came from the levered endpoint.")
    source: str = Field(default=SOURCE_NAME, description="Data source.")


def _dcf_row(row: dict[str, Any], *, levered: bool) -> dict[str, Any]:
    """One DCF row -> the model record; upstream prints the price under the
    title-case ``"Stock Price"`` key (``stockPrice`` / ``stock_price`` accepted too)."""
    price = row.get("Stock Price")
    if price is None:
        price = row.get("stockPrice", row.get("stock_price"))
    return {
        "symbol": _text(row.get("symbol")),
        "date": as_date(row.get("date")),
        "dcf": _finite(row.get("dcf")),
        "stock_price": _finite(price),
        "levered": levered,
    }


class ConvexvalueDcfFetcher(Fetcher[ConvexvalueDcfQueryParams, list[ConvexvalueDcfData]]):
    """Fetch the DCF fair value of one symbol through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueDcfQueryParams:
        return ConvexvalueDcfQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueDcfQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        endpoint = "levered-discounted-cash-flow" if query.levered else "discounted-cash-flow"
        with command_scope(credentials):
            return await fetch_fmp_rows(endpoint, symbol=to_fmp_symbol(query.symbol))

    @staticmethod
    def transform_data(
        query: ConvexvalueDcfQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueDcfData]]:
        del kwargs
        endpoint = "levered-discounted-cash-flow" if query.levered else "discounted-cash-flow"
        records = _validated_rows(
            data, lambda row: _dcf_row(row, levered=query.levered), ConvexvalueDcfData, identity=("symbol",)
        )
        _require_usable(data, records, endpoint)
        return finalize_rows(records, sort_key=lambda record: record.date, endpoint=endpoint, source=SOURCE_NAME)


# --------------------------------------------------------------------------- #
# custom_dcf (FMP custom-discounted-cash-flow / custom-levered-discounted-cash-flow)
# --------------------------------------------------------------------------- #

#: The 18 optional assumption parameters: snake_case query field -> exact FMP camelCase body key.
#: All are percentages of revenue except ``tax_rate`` / ``beta`` (fractions as published).
_CUSTOM_DCF_ASSUMPTIONS: tuple[tuple[str, str], ...] = (
    ("revenue_growth_pct", "revenueGrowthPct"),
    ("ebitda_pct", "ebitdaPct"),
    ("depreciation_and_amortization_pct", "depreciationAndAmortizationPct"),
    ("cash_and_short_term_investments_pct", "cashAndShortTermInvestmentsPct"),
    ("receivables_pct", "receivablesPct"),
    ("inventories_pct", "inventoriesPct"),
    ("payable_pct", "payablePct"),
    ("ebit_pct", "ebitPct"),
    ("capital_expenditure_pct", "capitalExpenditurePct"),
    ("operating_cash_flow_pct", "operatingCashFlowPct"),
    ("selling_general_and_administrative_expenses_pct", "sellingGeneralAndAdministrativeExpensesPct"),
    ("tax_rate", "taxRate"),
    ("long_term_growth_rate", "longTermGrowthRate"),
    ("cost_of_debt", "costOfDebt"),
    ("cost_of_equity", "costOfEquity"),
    ("market_risk_premium", "marketRiskPremium"),
    ("beta", "beta"),
    ("risk_free_rate", "riskFreeRate"),
)


class ConvexvalueCustomDcfQueryParams(QueryParams):
    """Custom DCF query: the endpoint projects the statement off the given assumptions."""

    symbol: str = Field(description="Ticker symbol.")
    levered: bool = Field(default=False, description="true reads the levered custom DCF endpoint.")
    limit: int | None = Field(default=None, ge=1, description="Max projection rows to return (applied locally).")
    revenue_growth_pct: float | None = Field(default=None, description="Revenue growth per year, percent.")
    ebitda_pct: float | None = Field(default=None, description="EBITDA as a percent of revenue.")
    depreciation_and_amortization_pct: float | None = Field(
        default=None, description="Depreciation & amortization as a percent of revenue."
    )
    cash_and_short_term_investments_pct: float | None = Field(
        default=None, description="Cash & short-term investments as a percent of revenue."
    )
    receivables_pct: float | None = Field(default=None, description="Receivables as a percent of revenue.")
    inventories_pct: float | None = Field(default=None, description="Inventories as a percent of revenue.")
    payable_pct: float | None = Field(default=None, description="Payables as a percent of revenue.")
    ebit_pct: float | None = Field(default=None, description="EBIT as a percent of revenue.")
    capital_expenditure_pct: float | None = Field(
        default=None, description="Capital expenditure as a percent of revenue."
    )
    operating_cash_flow_pct: float | None = Field(
        default=None, description="Operating cash flow as a percent of revenue."
    )
    selling_general_and_administrative_expenses_pct: float | None = Field(
        default=None, description="SG&A expenses as a percent of revenue."
    )
    tax_rate: float | None = Field(default=None, description="Effective tax rate (percent or fraction, as published).")
    long_term_growth_rate: float | None = Field(default=None, description="Terminal growth rate assumption.")
    cost_of_debt: float | None = Field(default=None, description="Cost of debt assumption.")
    cost_of_equity: float | None = Field(default=None, description="Cost of equity assumption.")
    market_risk_premium: float | None = Field(default=None, description="Market risk premium assumption.")
    beta: float | None = Field(default=None, description="Beta assumption.")
    risk_free_rate: float | None = Field(default=None, description="Risk-free rate assumption.")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _wire_symbol(cls, value: Any) -> Any:
        return to_fmp_symbol(_require_symbol(value))

    @model_validator(mode="before")
    @classmethod
    def _reject_non_finite_assumptions(cls, values: Any) -> Any:
        """``NaN`` / ``Inf`` assumptions and booleans are parameter errors, before any request."""
        if not isinstance(values, dict):
            return values
        assumption_names = {name for name, _ in _CUSTOM_DCF_ASSUMPTIONS}
        for name, value in values.items():
            if name in assumption_names:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{name} must be a finite number")
                if not math.isfinite(float(value)):
                    raise ValueError(f"{name} must be a finite number")
        return values


class ConvexvalueCustomDcfData(Data):
    """One year of the custom-DCF projection (the endpoint's full field set)."""

    year: int | None = Field(default=None, description="Projection year.")
    symbol: str | None = Field(default=None, description="Ticker symbol.")
    revenue: float | None = Field(default=None)
    revenue_percentage: float | None = Field(default=None)
    ebitda: float | None = Field(default=None)
    ebitda_percentage: float | None = Field(default=None)
    ebit: float | None = Field(default=None)
    ebit_percentage: float | None = Field(default=None)
    depreciation: float | None = Field(default=None)
    depreciation_percentage: float | None = Field(default=None)
    total_cash: float | None = Field(default=None)
    total_cash_percentage: float | None = Field(default=None)
    receivables: float | None = Field(default=None)
    receivables_percentage: float | None = Field(default=None)
    inventories: float | None = Field(default=None)
    inventories_percentage: float | None = Field(default=None)
    payable: float | None = Field(default=None)
    payable_percentage: float | None = Field(default=None)
    capital_expenditure: float | None = Field(default=None)
    capital_expenditure_percentage: float | None = Field(default=None)
    price: float | None = Field(default=None)
    beta: float | None = Field(default=None)
    diluted_shares_outstanding: float | None = Field(default=None)
    cost_of_debt: float | None = Field(default=None, description="Upstream prints the key as ``costofDebt``.")
    tax_rate: float | None = Field(default=None)
    after_tax_cost_of_debt: float | None = Field(default=None)
    risk_free_rate: float | None = Field(default=None)
    market_risk_premium: float | None = Field(default=None)
    cost_of_equity: float | None = Field(default=None)
    total_debt: float | None = Field(default=None)
    total_equity: float | None = Field(default=None)
    total_capital: float | None = Field(default=None)
    debt_weighting: float | None = Field(default=None)
    equity_weighting: float | None = Field(default=None)
    wacc: float | None = Field(default=None)
    operating_cash_flow: float | None = Field(default=None)
    operating_cash_flow_percentage: float | None = Field(default=None)
    pv_lfcf: float | None = Field(default=None)
    sum_pv_lfcf: float | None = Field(default=None)
    long_term_growth_rate: float | None = Field(default=None)
    free_cash_flow: float | None = Field(default=None)
    free_cash_flow_t1: float | None = Field(default=None)
    terminal_value: float | None = Field(default=None)
    present_terminal_value: float | None = Field(default=None)
    enterprise_value: float | None = Field(default=None)
    net_debt: float | None = Field(default=None)
    equity_value: float | None = Field(default=None)
    equity_value_per_share: float | None = Field(default=None)
    levered: bool = Field(default=False, description="Whether the row came from the levered endpoint.")
    source: str = Field(default=SOURCE_NAME, description="Data source.")


def _custom_dcf_row(row: dict[str, Any], *, levered: bool) -> dict[str, Any]:
    """One projection row: snake-cased keys, cleaned cells, the ``costofDebt``
    misspelling folded onto ``cost_of_debt``, the ``levered`` flag stamped."""
    cleaned = {key: _clean_numeric(value) for key, value in row.items()}
    record = snake_keys(cleaned)
    record.pop("costof_debt", None)
    record["cost_of_debt"] = _clean_numeric(row.get("costofDebt", row.get("costOfDebt")))
    record["year"] = as_int(record.get("year"))
    record["levered"] = levered
    return record


class ConvexvalueCustomDcfFetcher(Fetcher[ConvexvalueCustomDcfQueryParams, list[ConvexvalueCustomDcfData]]):
    """Fetch the custom-DCF projection through ConvexValue (only the set assumptions travel)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueCustomDcfQueryParams:
        return ConvexvalueCustomDcfQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueCustomDcfQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        endpoint = "custom-levered-discounted-cash-flow" if query.levered else "custom-discounted-cash-flow"
        assumptions: dict[str, Any] = {}
        for name, key in _CUSTOM_DCF_ASSUMPTIONS:
            value = getattr(query, name)
            if value is not None:
                assumptions[key] = value
        with command_scope(credentials):
            return await fetch_fmp_rows(endpoint, symbol=to_fmp_symbol(query.symbol), **assumptions)

    @staticmethod
    def transform_data(
        query: ConvexvalueCustomDcfQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueCustomDcfData]]:
        del kwargs
        endpoint = "custom-levered-discounted-cash-flow" if query.levered else "custom-discounted-cash-flow"
        records = _validated_rows(
            data,
            lambda row: _custom_dcf_row(row, levered=query.levered),
            ConvexvalueCustomDcfData,
            identity=("symbol", "year"),
        )
        _require_usable(data, records, endpoint)
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda record: record.year,
            endpoint=endpoint,
            source=SOURCE_NAME,
        )


# --------------------------------------------------------------------------- #
# owner_earnings (FMP owner-earnings)
# --------------------------------------------------------------------------- #


class ConvexvalueOwnerEarningsQueryParams(QueryParams):
    """Owner-earnings query."""

    symbol: str = Field(description="Ticker symbol.")
    limit: int | None = Field(default=None, ge=1, description="Max records to return.")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _wire_symbol(cls, value: Any) -> Any:
        return to_fmp_symbol(_require_symbol(value))


class ConvexvalueOwnerEarningsData(Data):
    """One owner-earnings row (Buffett-style owners' earnings per fiscal period)."""

    symbol: str = Field(description="Ticker symbol.", validation_alias="symbol")
    date: dateType | None = Field(default=None, description="Period end date.", validation_alias="date")
    fiscal_year: int | None = Field(default=None, description="Fiscal year of the period.")
    fiscal_period: str | None = Field(default=None, description="Fiscal period (FY, Q1 ...).")
    reported_currency: str | None = Field(default=None, description="Currency the figures are reported in.")
    average_ppe: float | None = Field(default=None, description="Average property, plant & equipment.")
    maintenance_capex: float | None = Field(default=None, description="Maintenance capital expenditure.")
    owners_earnings: float | None = Field(default=None, description="Owners' earnings for the period.")
    growth_capex: float | None = Field(default=None, description="Growth capital expenditure.")
    owners_earnings_per_share: float | None = Field(default=None, description="Owners' earnings per share.")
    source: str = Field(default=SOURCE_NAME, description="Data source.")


def _owner_earnings_row(row: dict[str, Any]) -> dict[str, Any]:
    """One series row -> the model record (figures cleaned, dates parsed)."""
    return {
        "symbol": _text(row.get("symbol")),
        "date": as_date(row.get("date")),
        "fiscal_year": as_int(row.get("fiscalYear")),
        "fiscal_period": _text(row.get("period")),
        "reported_currency": _text(row.get("reportedCurrency")),
        "average_ppe": _finite(row.get("averagePPE")),
        "maintenance_capex": _finite(row.get("maintenanceCapex")),
        "owners_earnings": _finite(row.get("ownersEarnings")),
        "growth_capex": _finite(row.get("growthCapex")),
        "owners_earnings_per_share": _finite(row.get("ownersEarningsPerShare")),
    }


class ConvexvalueOwnerEarningsFetcher(Fetcher[ConvexvalueOwnerEarningsQueryParams, list[ConvexvalueOwnerEarningsData]]):
    """Fetch owner earnings through ConvexValue (sorted by date descending, truncated locally)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueOwnerEarningsQueryParams:
        return ConvexvalueOwnerEarningsQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueOwnerEarningsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            return await fetch_fmp_rows("owner-earnings", symbol=to_fmp_symbol(query.symbol), limit=query.limit)

    @staticmethod
    def transform_data(
        query: ConvexvalueOwnerEarningsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueOwnerEarningsData]]:
        del kwargs
        records = _validated_rows(data, _owner_earnings_row, ConvexvalueOwnerEarningsData, identity=("symbol",))
        _require_usable(data, records, "owner-earnings")
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda record: record.date,
            endpoint="owner-earnings",
            source=SOURCE_NAME,
        )


# --------------------------------------------------------------------------- #
# enterprise_values (FMP enterprise-values)
# --------------------------------------------------------------------------- #


class ConvexvalueEnterpriseValuesQueryParams(QueryParams):
    """Enterprise-value history query."""

    symbol: str = Field(description="Ticker symbol.")
    period: Literal["annual", "quarter"] = Field(default="annual", description="annual (default) or quarter.")
    limit: int | None = Field(default=None, ge=1, description="Max records to return.")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _wire_symbol(cls, value: Any) -> Any:
        return to_fmp_symbol(_require_symbol(value))


class ConvexvalueEnterpriseValuesData(Data):
    """One enterprise-value observation (the endpoint's arithmetic kept as published)."""

    symbol: str = Field(description="Ticker symbol.", validation_alias="symbol")
    date: dateType | None = Field(default=None, description="Observation date.", validation_alias="date")
    stock_price: float | None = Field(default=None, description="Stock price on the observation date.")
    number_of_shares: float | None = Field(default=None, description="Shares outstanding.")
    market_capitalization: float | None = Field(default=None, description="Market capitalization.")
    minus_cash_and_cash_equivalents: float | None = Field(default=None, description="Cash & equivalents subtracted.")
    add_total_debt: float | None = Field(default=None, description="Total debt added.")
    enterprise_value: float | None = Field(default=None, description="Enterprise value.")
    source: str = Field(default=SOURCE_NAME, description="Data source.")


def _enterprise_values_row(row: dict[str, Any]) -> dict[str, Any]:
    """One series row -> the model record (figures cleaned, dates parsed)."""
    return {
        "symbol": _text(row.get("symbol")),
        "date": as_date(row.get("date")),
        "stock_price": _finite(row.get("stockPrice")),
        "number_of_shares": _finite(row.get("numberOfShares")),
        "market_capitalization": _finite(row.get("marketCapitalization")),
        "minus_cash_and_cash_equivalents": _finite(row.get("minusCashAndCashEquivalents")),
        "add_total_debt": _finite(row.get("addTotalDebt")),
        "enterprise_value": _finite(row.get("enterpriseValue")),
    }


class ConvexvalueEnterpriseValuesFetcher(
    Fetcher[ConvexvalueEnterpriseValuesQueryParams, list[ConvexvalueEnterpriseValuesData]]
):
    """Fetch the enterprise-value history through ConvexValue (sorted by date descending)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEnterpriseValuesQueryParams:
        return ConvexvalueEnterpriseValuesQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEnterpriseValuesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            return await fetch_fmp_rows(
                "enterprise-values", symbol=to_fmp_symbol(query.symbol), period=query.period, limit=query.limit
            )

    @staticmethod
    def transform_data(
        query: ConvexvalueEnterpriseValuesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEnterpriseValuesData]]:
        del kwargs
        records = _validated_rows(data, _enterprise_values_row, ConvexvalueEnterpriseValuesData, identity=("symbol",))
        _require_usable(data, records, "enterprise-values")
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda record: record.date,
            endpoint="enterprise-values",
            source=SOURCE_NAME,
        )


# --------------------------------------------------------------------------- #
# financial_scores (FMP financial-scores)
# --------------------------------------------------------------------------- #


class ConvexvalueFinancialScoresQueryParams(QueryParams):
    """Financial-scores query."""

    symbol: str = Field(description="Ticker symbol.")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _wire_symbol(cls, value: Any) -> Any:
        return to_fmp_symbol(_require_symbol(value))


class ConvexvalueFinancialScoresData(Data):
    """One financial-scores row (Altman Z, Piotroski F and the inputs behind them)."""

    symbol: str = Field(description="Ticker symbol.", validation_alias="symbol")
    reported_currency: str | None = Field(
        default=None, description="Currency the figures are reported in.", validation_alias="reported_currency"
    )
    altman_z_score: float | None = Field(default=None, description="Altman Z-Score.")
    piotroski_score: float | None = Field(default=None, description="Piotroski F-Score (0-9).")
    working_capital: float | None = Field(default=None, description="Working capital.")
    total_assets: float | None = Field(default=None, description="Total assets.")
    retained_earnings: float | None = Field(default=None, description="Retained earnings.")
    ebit: float | None = Field(default=None, description="Earnings before interest & taxes.")
    market_cap: float | None = Field(default=None, description="Market capitalization.")
    total_liabilities: float | None = Field(default=None, description="Total liabilities.")
    revenue: float | None = Field(default=None, description="Revenue.")
    source: str = Field(default=SOURCE_NAME, description="Data source.")


def _financial_scores_row(row: dict[str, Any]) -> dict[str, Any]:
    """One scores row -> the model record (figures cleaned)."""
    return {
        "symbol": _text(row.get("symbol")),
        "reported_currency": _text(row.get("reportedCurrency")),
        "altman_z_score": _finite(row.get("altmanZScore")),
        "piotroski_score": _finite(row.get("piotroskiScore")),
        "working_capital": _finite(row.get("workingCapital")),
        "total_assets": _finite(row.get("totalAssets")),
        "retained_earnings": _finite(row.get("retainedEarnings")),
        "ebit": _finite(row.get("ebit")),
        "market_cap": _finite(row.get("marketCap")),
        "total_liabilities": _finite(row.get("totalLiabilities")),
        "revenue": _finite(row.get("revenue")),
    }


class ConvexvalueFinancialScoresFetcher(
    Fetcher[ConvexvalueFinancialScoresQueryParams, list[ConvexvalueFinancialScoresData]]
):
    """Fetch the financial-scores snapshot through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueFinancialScoresQueryParams:
        return ConvexvalueFinancialScoresQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueFinancialScoresQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            return await fetch_fmp_rows("financial-scores", symbol=to_fmp_symbol(query.symbol))

    @staticmethod
    def transform_data(
        query: ConvexvalueFinancialScoresQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueFinancialScoresData]]:
        del kwargs
        records = _validated_rows(data, _financial_scores_row, ConvexvalueFinancialScoresData, identity=("symbol",))
        _require_usable(data, records, "financial-scores")
        return finalize_rows(records, endpoint="financial-scores", source=SOURCE_NAME)


__all__ = [
    "ConvexvalueCustomDcfData",
    "ConvexvalueCustomDcfFetcher",
    "ConvexvalueCustomDcfQueryParams",
    "ConvexvalueDcfData",
    "ConvexvalueDcfFetcher",
    "ConvexvalueDcfQueryParams",
    "ConvexvalueEnterpriseValuesData",
    "ConvexvalueEnterpriseValuesFetcher",
    "ConvexvalueEnterpriseValuesQueryParams",
    "ConvexvalueFinancialScoresData",
    "ConvexvalueFinancialScoresFetcher",
    "ConvexvalueFinancialScoresQueryParams",
    "ConvexvalueOwnerEarningsData",
    "ConvexvalueOwnerEarningsFetcher",
    "ConvexvalueOwnerEarningsQueryParams",
]
