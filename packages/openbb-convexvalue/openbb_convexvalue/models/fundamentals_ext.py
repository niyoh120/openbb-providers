"""Fundamental extensions over the FMP stable endpoints exposed by the CV proxy.

Five official standard-model fetchers, one upstream request each:

- ``ConvexvalueFinancialRatiosFetcher`` -> ``FinancialRatios`` (``ratios`` / ``ratios-ttm``).
- ``ConvexvalueKeyMetricsFetcher`` -> ``KeyMetrics`` (``key-metrics`` / ``key-metrics-ttm``).
- ``ConvexvalueReportedFinancialsFetcher`` -> ``ReportedFinancials`` (the four ``*-as-reported``
  endpoints, selected by ``statement_type``).
- ``ConvexvalueRevenueGeographicFetcher`` -> ``RevenueGeographic`` (``revenue-geographic-segmentation``).
- ``ConvexvalueRevenueBusinessLineFetcher`` -> ``RevenueBusinessLine`` (``revenue-product-segmentation``).

``period=ttm`` on the ratios / key-metrics series reads the dedicated ``*-ttm`` endpoint: one row whose
every metric carries a ``TTM`` suffix; the suffix is stripped (``strip_suffix``) so the standard field
names validate, ``fiscal_period`` is set to ``TTM`` and the period end / fiscal year are left empty
(the TTM endpoints print neither). FMP returning an empty list is a legitimate empty success
(``result=[]``); an error object or a non-array payload raises ``ConvexValueError``. Real zeros are
kept as ``0`` / ``0.0`` everywhere; missing values become ``None``. The as-reported rows flatten their
dynamic ``data`` payload onto the record with every printed value untouched (the standard model's
``replace_zero`` validator is overridden, so ``0`` / ``0.0`` / ``False`` stay data). The segment
endpoints expand one output row per (period, segment); ``null`` revenues are skipped, ``0`` is kept.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from datetime import date as dateType
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.financial_ratios import FinancialRatiosData
from openbb_core.provider.standard_models.financial_ratios import (
    FinancialRatiosQueryParams as _FinancialRatiosQueryParams,
)
from openbb_core.provider.standard_models.key_metrics import KeyMetricsData
from openbb_core.provider.standard_models.key_metrics import (
    KeyMetricsQueryParams as _KeyMetricsQueryParams,
)
from openbb_core.provider.standard_models.reported_financials import ReportedFinancialsData
from openbb_core.provider.standard_models.reported_financials import (
    ReportedFinancialsQueryParams as _ReportedFinancialsQueryParams,
)
from openbb_core.provider.standard_models.revenue_business_line import RevenueBusinessLineData
from openbb_core.provider.standard_models.revenue_business_line import (
    RevenueBusinessLineQueryParams as _RevenueBusinessLineQueryParams,
)
from openbb_core.provider.standard_models.revenue_geographic import RevenueGeographicData
from openbb_core.provider.standard_models.revenue_geographic import (
    RevenueGeographicQueryParams as _RevenueGeographicQueryParams,
)
from pydantic import Field, model_validator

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
    strip_suffix,
    to_fmp_symbol,
)
from ..transport import command_scope
from .strict_text import strict_upper_symbol_validator

#: Default row cap of the ratios / key-metrics series (upstream for ``ratios``, local for the rest).
_DEFAULT_LIMIT = 5

#: Upstream misspelling on the CV/FMP key-metrics payloads (the camelCase generator keeps it).
_KEY_METRIC_KEY_FIXES: dict[str, str] = {
    "research_and_developement_to_revenue": "research_and_development_to_revenue",
}

#: Header snake names a series row may never overwrite through a stray metric key.
_RESERVED_HEADER_KEYS = frozenset({"period_ending", "fiscal_period", "fiscal_year", "reported_currency", "currency"})


def _clean_query(params: dict[str, Any]) -> dict[str, Any]:
    """Drop the ``None`` values the router injects so each field's own default applies."""
    return {key: value for key, value in dict(params).items() if value is not None}


def _normalize_series_row(
    row: dict[str, Any],
    *,
    ttm: bool,
    currency_field: str,
    key_fixes: dict[str, str] | None = None,
    fallback_symbol: str | None = None,
) -> dict[str, Any]:
    """One series row -> a record under the standard field names.

    The TTM payload carries ``xxxTTM`` keys; the suffix is stripped so the same field names validate.
    Keys that are already standard (``symbol``, ``date``, ``period``, ``calendarYear``,
    ``reportedCurrency``) pass through; every metric value is cleaned (blank / NaN -> ``None``, a real
    ``0`` stays ``0``). A TTM row prints no period end and no fiscal year (the endpoint prints
    neither); ``fiscal_period`` is set to ``TTM``. A row without a ``symbol`` falls back to the
    queried one so the required ``KeyMetricsData.symbol`` always validates.
    """
    cleaned = strip_suffix(row, "TTM") if ttm else dict(row)
    snake = snake_keys(cleaned)
    fiscal_year = snake.pop("calendar_year", None)
    if fiscal_year is None:
        fiscal_year = snake.pop("fiscal_year", None)
    if ttm:
        snake.pop("date", None)
        snake.pop("period", None)
        fiscal_year = None  # a TTM has no meaningful fiscal year (the endpoint prints none)
    record: dict[str, Any] = {
        "symbol": clean_text(snake.pop("symbol", None)) or fallback_symbol,
        "period_ending": None if ttm else as_date(snake.pop("date", None)),
        "fiscal_period": "TTM" if ttm else clean_text(snake.pop("period", None)),
        "fiscal_year": as_int(fiscal_year),
        currency_field: clean_text(snake.pop("reported_currency", None)),
    }
    for key in _RESERVED_HEADER_KEYS:
        snake.pop(key, None)
    fixes = key_fixes or {}
    for key, value in snake.items():
        record[fixes.get(key, key)] = as_float(value)
    return record


# ---------------------------------------------------------------------------
# Financial ratios (FMP `ratios` / `ratios-ttm`) -> FinancialRatios
# ---------------------------------------------------------------------------


class ConvexvalueFinancialRatiosQueryParams(_FinancialRatiosQueryParams):
    """Financial ratios query."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter", "ttm"] = Field(
        default="annual",
        description="annual (default), quarter, or ttm (the ratios-ttm latest trailing-twelve-month row).",
    )
    limit: int | None = Field(default=_DEFAULT_LIMIT, ge=1, description="Max records to return.")


class ConvexvalueFinancialRatiosData(FinancialRatiosData):
    """Financial ratios row (FMP field set, all retained)."""

    reported_currency: str | None = Field(default=None, description="Currency the ratios are reported in.")
    asset_turnover: float | None = Field(default=None)
    book_value_per_share: float | None = Field(default=None)
    bottom_line_profit_margin: float | None = Field(default=None)
    capex_per_share: float | None = Field(default=None)
    capital_expenditure_coverage_ratio: float | None = Field(default=None)
    cash_per_share: float | None = Field(default=None)
    cash_ratio: float | None = Field(default=None)
    continuous_operations_profit_margin: float | None = Field(default=None)
    current_ratio: float | None = Field(default=None)
    debt_service_coverage_ratio: float | None = Field(default=None)
    debt_to_assets_ratio: float | None = Field(default=None)
    debt_to_capital_ratio: float | None = Field(default=None)
    debt_to_equity_ratio: float | None = Field(default=None)
    debt_to_market_cap: float | None = Field(default=None)
    dividend_paid_and_capex_coverage_ratio: float | None = Field(default=None)
    dividend_payout_ratio: float | None = Field(default=None)
    dividend_per_share: float | None = Field(default=None)
    dividend_yield: float | None = Field(default=None)
    dividend_yield_percentage: float | None = Field(default=None)
    ebit_margin: float | None = Field(default=None)
    ebitda_margin: float | None = Field(default=None)
    ebt_per_ebit: float | None = Field(default=None)
    effective_tax_rate: float | None = Field(default=None)
    enterprise_value_multiple: float | None = Field(default=None)
    financial_leverage_ratio: float | None = Field(default=None)
    fixed_asset_turnover: float | None = Field(default=None)
    forward_price_to_earnings_growth_ratio: float | None = Field(default=None)
    free_cash_flow_operating_cash_flow_ratio: float | None = Field(default=None)
    free_cash_flow_per_share: float | None = Field(default=None)
    gross_profit_margin: float | None = Field(default=None)
    interest_coverage_ratio: float | None = Field(default=None)
    interest_debt_per_share: float | None = Field(default=None)
    inventory_turnover: float | None = Field(default=None)
    long_term_debt_to_capital_ratio: float | None = Field(default=None)
    net_income_per_ebt: float | None = Field(default=None, description="Net income / EBT.")
    net_income_per_share: float | None = Field(default=None)
    net_profit_margin: float | None = Field(default=None)
    operating_cash_flow_coverage_ratio: float | None = Field(default=None)
    operating_cash_flow_per_share: float | None = Field(default=None)
    operating_cash_flow_ratio: float | None = Field(default=None)
    operating_cash_flow_sales_ratio: float | None = Field(default=None)
    operating_profit_margin: float | None = Field(default=None)
    payables_turnover: float | None = Field(default=None)
    pretax_profit_margin: float | None = Field(default=None)
    price_to_book_ratio: float | None = Field(default=None)
    price_to_earnings_growth_ratio: float | None = Field(default=None)
    price_to_earnings_ratio: float | None = Field(default=None)
    price_to_fair_value: float | None = Field(default=None)
    price_to_free_cash_flow_ratio: float | None = Field(default=None)
    price_to_operating_cash_flow_ratio: float | None = Field(default=None)
    price_to_sales_ratio: float | None = Field(default=None)
    quick_ratio: float | None = Field(default=None)
    receivables_turnover: float | None = Field(default=None)
    revenue_per_share: float | None = Field(default=None)
    shareholders_equity_per_share: float | None = Field(default=None)
    short_term_operating_cash_flow_coverage_ratio: float | None = Field(default=None)
    solvency_ratio: float | None = Field(default=None)
    tangible_book_value_per_share: float | None = Field(default=None)
    working_capital_turnover_ratio: float | None = Field(default=None)


class ConvexvalueFinancialRatiosFetcher(
    Fetcher[ConvexvalueFinancialRatiosQueryParams, list[ConvexvalueFinancialRatiosData]]
):
    """Fetch FMP financial ratios (annual / quarter / TTM) through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueFinancialRatiosQueryParams:
        return ConvexvalueFinancialRatiosQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueFinancialRatiosQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        symbol = to_fmp_symbol(query.symbol)
        with command_scope(credentials):
            if query.period == "ttm":
                return await fetch_fmp_rows("ratios-ttm", symbol=symbol, limit=query.limit)
            return await fetch_fmp_rows("ratios", symbol=symbol, period=query.period, limit=query.limit)

    @staticmethod
    def transform_data(
        query: ConvexvalueFinancialRatiosQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueFinancialRatiosData]]:
        del kwargs
        ttm = query.period == "ttm"
        records = [
            ConvexvalueFinancialRatiosData.model_validate(
                _normalize_series_row(row, ttm=ttm, currency_field="reported_currency")
            )
            for row in data
        ]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda r: r.period_ending,
            endpoint="ratios-ttm" if ttm else "ratios",
            source=SOURCE_NAME,
        )


# ---------------------------------------------------------------------------
# Key metrics (FMP `key-metrics` / `key-metrics-ttm`) -> KeyMetrics
# ---------------------------------------------------------------------------


class ConvexvalueKeyMetricsQueryParams(_KeyMetricsQueryParams):
    """Key metrics query."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter", "ttm"] = Field(
        default="annual", description="annual (default), quarter, or ttm (the key-metrics-ttm latest TTM row)."
    )
    limit: int | None = Field(default=_DEFAULT_LIMIT, ge=1, description="Max records to return (applied locally).")


class ConvexvalueKeyMetricsData(KeyMetricsData):
    """Key metrics row (FMP field set, all retained)."""

    market_cap: int | float | None = Field(default=None, description="Market capitalization.")
    enterprise_value: int | float | None = Field(default=None, description="Enterprise Value.")
    ev_to_sales: float | None = Field(default=None, description="Enterprise Value to Sales ratio.")
    ev_to_operating_cash_flow: float | None = Field(
        default=None, description="Enterprise Value to Operating Cash Flow ratio."
    )
    ev_to_free_cash_flow: float | None = Field(default=None, description="Enterprise Value to Free Cash Flow ratio.")
    ev_to_ebitda: float | None = Field(default=None, description="Enterprise Value to EBITDA ratio.")
    net_debt_to_ebitda: float | None = Field(default=None, description="Net Debt to EBITDA ratio.")
    current_ratio: float | None = Field(default=None, description="Current Ratio.")
    income_quality: float | None = Field(default=None, description="Income Quality.")
    graham_number: float | None = Field(default=None, description="Graham Number.")
    graham_net_net: float | None = Field(default=None, description="Graham Net Net.")
    tax_burden: float | None = Field(default=None, description="Tax Burden.")
    interest_burden: float | None = Field(default=None, description="Interest Burden.")
    working_capital: int | float | None = Field(default=None, description="Working Capital.")
    invested_capital: int | float | None = Field(default=None, description="Invested Capital.")
    return_on_assets: float | None = Field(default=None, description="Return on Assets.")
    operating_return_on_assets: float | None = Field(default=None, description="Operating Return on Assets.")
    return_on_tangible_assets: float | None = Field(default=None, description="Return on Tangible Assets.")
    return_on_equity: float | None = Field(default=None, description="Return on Equity.")
    return_on_invested_capital: float | None = Field(default=None, description="Return on Invested Capital.")
    return_on_capital_employed: float | None = Field(default=None, description="Return on Capital Employed.")
    earnings_yield: float | None = Field(default=None, description="Earnings Yield.")
    free_cash_flow_yield: float | None = Field(default=None, description="Free Cash Flow Yield.")
    capex_to_operating_cash_flow: float | None = Field(default=None, description="Capex to Operating Cash Flow.")
    capex_to_depreciation: float | None = Field(default=None, description="Capex to Depreciation.")
    capex_to_revenue: float | None = Field(default=None, description="Capex to Revenue.")
    sales_general_and_administrative_to_revenue: float | None = Field(default=None, description="SG&A to Revenue.")
    research_and_development_to_revenue: float | None = Field(default=None, description="R&D to Revenue.")
    stock_based_compensation_to_revenue: float | None = Field(
        default=None, description="Stock Based Compensation to Revenue."
    )
    intangibles_to_total_assets: float | None = Field(default=None, description="Intangibles to Total Assets.")
    average_receivables: int | float | None = Field(default=None, description="Average Receivables.")
    average_payables: int | float | None = Field(default=None, description="Average Payables.")
    average_inventory: int | float | None = Field(default=None, description="Average Inventory.")
    days_of_sales_outstanding: float | None = Field(default=None, description="Days of Sales Outstanding.")
    days_of_payables_outstanding: float | None = Field(default=None, description="Days of Payables Outstanding.")
    days_of_inventory_outstanding: float | None = Field(default=None, description="Days of Inventory Outstanding.")
    operating_cycle: float | None = Field(default=None, description="Operating Cycle.")
    cash_conversion_cycle: float | None = Field(default=None, description="Cash Conversion Cycle.")
    free_cash_flow_to_equity: float | None = Field(default=None, description="Free Cash Flow to Equity.")
    free_cash_flow_to_firm: float | None = Field(default=None, description="Free Cash Flow to Firm.")
    tangible_asset_value: int | float | None = Field(default=None, description="Tangible Asset Value.")
    net_current_asset_value: int | float | None = Field(default=None, description="Net Current Asset Value.")


class ConvexvalueKeyMetricsFetcher(Fetcher[ConvexvalueKeyMetricsQueryParams, list[ConvexvalueKeyMetricsData]]):
    """Fetch FMP key metrics (annual / quarter / TTM) through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueKeyMetricsQueryParams:
        return ConvexvalueKeyMetricsQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueKeyMetricsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        symbol = to_fmp_symbol(query.symbol)
        # The whole series is read (one page upstream); the limit truncates locally after the sort.
        with command_scope(credentials):
            if query.period == "ttm":
                return await fetch_fmp_rows("key-metrics-ttm", symbol=symbol)
            return await fetch_fmp_rows("key-metrics", symbol=symbol, period=query.period)

    @staticmethod
    def transform_data(
        query: ConvexvalueKeyMetricsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueKeyMetricsData]]:
        del kwargs
        ttm = query.period == "ttm"
        fallback = to_fmp_symbol(query.symbol)
        records = [
            ConvexvalueKeyMetricsData.model_validate(
                _normalize_series_row(
                    row,
                    ttm=ttm,
                    currency_field="currency",
                    key_fixes=_KEY_METRIC_KEY_FIXES,
                    fallback_symbol=fallback,
                )
            )
            for row in data
        ]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda r: r.period_ending,
            endpoint="key-metrics-ttm" if ttm else "key-metrics",
            source=SOURCE_NAME,
        )


# ---------------------------------------------------------------------------
# As-reported financials (FMP `*-as-reported`) -> ReportedFinancials
# ---------------------------------------------------------------------------

StatementType = Literal["income", "balance", "cash", "full"]

_STATEMENT_ENDPOINTS: dict[str, str] = {
    "income": "income-statement-as-reported",
    "balance": "balance-sheet-statement-as-reported",
    "cash": "cash-flow-statement-as-reported",
    "full": "financial-statement-full-as-reported",
}

#: Header key -> the standard field it owns; a dynamic column printed under a standard field's snake
#: name never fills that field (the header is the only source of the record's identity).
_HEADER_TO_STANDARD: dict[str, str] = {
    "date": "period_ending",
    "period": "fiscal_period",
    "fiscalYear": "fiscal_year",
    "reportedCurrency": "reported_currency",
}
_IDENTITY_KEYS = frozenset({"symbol", "period_ending", "fiscal_period", "fiscal_year", "reported_currency", "cik"})


def _flatten_reported_row(values: Any) -> Any:
    """The as-reported row as the model validates it: the dynamic ``data`` columns (every value kept
    as printed) under the standard header fields, which are read from the header only."""
    if not isinstance(values, dict):
        return values
    row = dict(values)
    payload = row.pop("data", None)
    out: dict[str, Any] = {}
    if isinstance(payload, dict):
        for key, value in payload.items():
            name = str(key)
            if not name.strip():
                raise ValueError("a dynamic column with a blank key")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"dynamic column {name!r} is not finite: {value!r}")
            if value is not None and not isinstance(value, (bool, int, float, str)):
                raise ValueError(f"dynamic column {name!r} is not a scalar: {type(value).__name__}")
            out[name] = value
    for key in _IDENTITY_KEYS:
        out.pop(key, None)
    out["symbol"] = clean_text(row.get("symbol"))
    for header_key, standard in _HEADER_TO_STANDARD.items():
        if header_key == "date":
            out[standard] = as_date(row.get(header_key))
        elif header_key == "fiscalYear":
            out[standard] = as_int(row.get(header_key))
        else:
            out[standard] = clean_text(row.get(header_key))
    if row.get("cik") is not None:
        out["cik"] = row["cik"]
    return out


class ConvexvalueReportedFinancialsQueryParams(_ReportedFinancialsQueryParams):
    """As-reported financials query."""

    to_upper = strict_upper_symbol_validator()

    statement_type: StatementType = Field(
        default="balance", description="income / balance (default) / cash / full (all statements)."
    )
    period: Literal["annual", "quarter"] = Field(default="annual", description="annual (default) or quarter.")
    limit: int | None = Field(default=None, ge=1, description="Max records to return.")


class ConvexvalueReportedFinancialsData(ReportedFinancialsData):
    """As-reported row: standard header + every dynamic column (0 / 0.0 / False / null kept as printed)."""

    # The standard names are the only validation aliases of the header fields: the flatten step
    # already writes them, and the Core Data base's camelCase alias generator would otherwise let a
    # dynamic column printed under a header's camelCase name (``periodEnding``) claim the field.
    period_ending: dateType = Field(
        description="The ending date of the reporting period.", validation_alias="period_ending"
    )
    fiscal_period: str = Field(
        description="The fiscal period of the report (e.g. FY, Q1).", validation_alias="fiscal_period"
    )
    fiscal_year: int | None = Field(
        default=None, description="The fiscal year of the fiscal period.", validation_alias="fiscal_year"
    )
    symbol: str | None = Field(default=None, validation_alias="symbol")
    reported_currency: str | None = Field(default=None, validation_alias="reported_currency")
    cik: str | None = Field(default=None, validation_alias="cik", coerce_numbers_to_str=True)

    @model_validator(mode="before")
    @classmethod
    def replace_zero(cls, values: Any) -> Any:
        """Override the standard model's ``replace_zero``: zeros, ``0.0`` and ``False`` are data here."""
        return values

    @model_validator(mode="before")
    @classmethod
    def _flatten(cls, values: Any) -> Any:
        """Flatten the dynamic ``data`` payload under the standard header, every value untouched."""
        return _flatten_reported_row(values)


class ConvexvalueReportedFinancialsFetcher(
    Fetcher[ConvexvalueReportedFinancialsQueryParams, list[ConvexvalueReportedFinancialsData]]
):
    """Fetch FMP as-reported financial statements through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueReportedFinancialsQueryParams:
        return ConvexvalueReportedFinancialsQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueReportedFinancialsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        endpoint = _STATEMENT_ENDPOINTS[query.statement_type]
        with command_scope(credentials):
            return await fetch_fmp_rows(endpoint, symbol=to_fmp_symbol(query.symbol), period=query.period)

    @staticmethod
    def transform_data(
        query: ConvexvalueReportedFinancialsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueReportedFinancialsData]]:
        del kwargs
        records = [ConvexvalueReportedFinancialsData.model_validate(row) for row in data]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda r: r.period_ending,
            endpoint=_STATEMENT_ENDPOINTS[query.statement_type],
            source=SOURCE_NAME,
        )


# ---------------------------------------------------------------------------
# Revenue segments (FMP `revenue-*-segmentation`) -> RevenueGeographic / RevenueBusinessLine
# ---------------------------------------------------------------------------


def _iter_segment_leaves(data: dict[str, Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Depth-first (label, revenue) leaves; nested region trees flatten to ``" - "``-joined paths."""
    for key, value in data.items():
        label = f"{prefix} - {key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from _iter_segment_leaves(value, label)
        else:
            yield label, value


def _expand_segments(
    rows: list[dict[str, Any]],
    *,
    kind: Literal["region", "business_line"],
    strip_region_suffix: bool,
) -> list[dict[str, Any]]:
    """One output record per (period, segment); ``null`` revenues are skipped, ``0`` is kept.

    A period row whose date fails to parse, or whose segment payload is no object, is malformed. A
    segment whose revenue would not parse is dropped. A page with rows but nothing usable left (no
    valid record and no legitimately empty period) is a failed request; valid periods that report no
    segment are an empty success.
    """
    records: list[dict[str, Any]] = []
    malformed = 0
    dropped = 0
    empty = 0
    for row in rows:
        period_ending = as_date(row.get("date"))
        if period_ending is None:
            malformed += 1
            continue
        data = row.get("data")
        if not isinstance(data, dict):
            malformed += 1
            continue
        if not data or all(value is None for value in data.values()):
            empty += 1  # a valid period legitimately reporting no segment
            continue
        header = {
            "symbol": clean_text(row.get("symbol")),
            "period_ending": period_ending,
            "fiscal_year": as_int(row.get("fiscalYear")),
            "fiscal_period": clean_text(row.get("period")),
            "filing_date": as_date(row.get("filingDate")),
        }
        for label, value in _iter_segment_leaves(data):
            if value is None:
                continue
            if isinstance(value, bool) or as_float(value) is None:
                dropped += 1
                continue
            text = str(label).strip()
            if strip_region_suffix:
                text = text.replace("Segment", "").strip()
            if not text:
                dropped += 1
                continue
            records.append({**header, kind: text, "revenue": value})
    if rows and not records and empty == 0:
        raise ConvexValueError(
            f"revenue segmentation returned no usable records: {malformed} malformed period row(s), "
            f"{dropped} malformed segment(s)"
        )
    return records


class ConvexvalueRevenueGeographicQueryParams(_RevenueGeographicQueryParams):
    """Revenue by geography query."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter"] = Field(default="annual", description="annual (default) or quarter.")
    structure: Literal["flat", "hierarchical"] = Field(
        default="flat",
        description="flat (default) or hierarchical (nested region trees flatten to ' - '-joined paths).",
    )
    limit: int | None = Field(default=None, ge=1, description="Max records to return (applied after sorting).")


class ConvexvalueRevenueGeographicData(RevenueGeographicData):
    """Revenue attributed to a region for one reporting period."""

    symbol: str | None = Field(default=None, description="Symbol of the company.")


class ConvexvalueRevenueGeographicFetcher(
    Fetcher[ConvexvalueRevenueGeographicQueryParams, list[ConvexvalueRevenueGeographicData]]
):
    """Fetch FMP revenue by geographic segment through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueRevenueGeographicQueryParams:
        return ConvexvalueRevenueGeographicQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueRevenueGeographicQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            return await fetch_fmp_rows(
                "revenue-geographic-segmentation",
                symbol=to_fmp_symbol(query.symbol),
                period=query.period,
                structure=query.structure,
            )

    @staticmethod
    def transform_data(
        query: ConvexvalueRevenueGeographicQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueRevenueGeographicData]]:
        del kwargs
        expanded = _expand_segments(data, kind="region", strip_region_suffix=True)
        records = [ConvexvalueRevenueGeographicData.model_validate(row) for row in expanded]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda r: (r.period_ending, r.revenue),
            endpoint="revenue-geographic-segmentation",
            source=SOURCE_NAME,
        )


class ConvexvalueRevenueBusinessLineQueryParams(_RevenueBusinessLineQueryParams):
    """Revenue by business line / product segment query."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter"] = Field(default="annual", description="annual (default) or quarter.")
    limit: int | None = Field(default=None, ge=1, description="Max records to return (applied after sorting).")


class ConvexvalueRevenueBusinessLineData(RevenueBusinessLineData):
    """Revenue attributed to a business line for one reporting period."""

    symbol: str | None = Field(default=None, description="Symbol of the company.")


class ConvexvalueRevenueBusinessLineFetcher(
    Fetcher[ConvexvalueRevenueBusinessLineQueryParams, list[ConvexvalueRevenueBusinessLineData]]
):
    """Fetch FMP revenue by product segment through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueRevenueBusinessLineQueryParams:
        return ConvexvalueRevenueBusinessLineQueryParams(**_clean_query(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueRevenueBusinessLineQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            return await fetch_fmp_rows(
                "revenue-product-segmentation",
                symbol=to_fmp_symbol(query.symbol),
                period=query.period,
            )

    @staticmethod
    def transform_data(
        query: ConvexvalueRevenueBusinessLineQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueRevenueBusinessLineData]]:
        del kwargs
        expanded = _expand_segments(data, kind="business_line", strip_region_suffix=False)
        records = [ConvexvalueRevenueBusinessLineData.model_validate(row) for row in expanded]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda r: (r.period_ending, r.revenue),
            endpoint="revenue-product-segmentation",
            source=SOURCE_NAME,
        )


__all__ = [
    "ConvexvalueFinancialRatiosData",
    "ConvexvalueFinancialRatiosFetcher",
    "ConvexvalueFinancialRatiosQueryParams",
    "ConvexvalueKeyMetricsData",
    "ConvexvalueKeyMetricsFetcher",
    "ConvexvalueKeyMetricsQueryParams",
    "ConvexvalueReportedFinancialsData",
    "ConvexvalueReportedFinancialsFetcher",
    "ConvexvalueReportedFinancialsQueryParams",
    "ConvexvalueRevenueBusinessLineData",
    "ConvexvalueRevenueBusinessLineFetcher",
    "ConvexvalueRevenueBusinessLineQueryParams",
    "ConvexvalueRevenueGeographicData",
    "ConvexvalueRevenueGeographicFetcher",
    "ConvexvalueRevenueGeographicQueryParams",
]
