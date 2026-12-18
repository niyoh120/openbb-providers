"""Official OpenBB V5 ``openbb-equity`` standard-model fetchers backed by HiThink REST API."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.balance_sheet import (
    BalanceSheetData as StandardBalanceSheetData,
)
from openbb_core.provider.standard_models.balance_sheet import (
    BalanceSheetQueryParams as StandardBalanceSheetQueryParams,
)
from openbb_core.provider.standard_models.calendar_ipo import (
    CalendarIpoData as StandardCalendarIpoData,
)
from openbb_core.provider.standard_models.calendar_ipo import (
    CalendarIpoQueryParams as StandardCalendarIpoQueryParams,
)
from openbb_core.provider.standard_models.cash_flow import (
    CashFlowStatementData as StandardCashFlowStatementData,
)
from openbb_core.provider.standard_models.cash_flow import (
    CashFlowStatementQueryParams as StandardCashFlowStatementQueryParams,
)
from openbb_core.provider.standard_models.company_filings import (
    CompanyFilingsData as StandardCompanyFilingsData,
)
from openbb_core.provider.standard_models.company_filings import (
    CompanyFilingsQueryParams as StandardCompanyFilingsQueryParams,
)
from openbb_core.provider.standard_models.equity_historical import (
    EquityHistoricalData as StandardEquityHistoricalData,
)
from openbb_core.provider.standard_models.equity_historical import (
    EquityHistoricalQueryParams as StandardEquityHistoricalQueryParams,
)
from openbb_core.provider.standard_models.equity_quote import (
    EquityQuoteData as StandardEquityQuoteData,
)
from openbb_core.provider.standard_models.equity_quote import (
    EquityQuoteQueryParams as StandardEquityQuoteQueryParams,
)
from openbb_core.provider.standard_models.equity_search import (
    EquitySearchData as StandardEquitySearchData,
)
from openbb_core.provider.standard_models.equity_search import (
    EquitySearchQueryParams as StandardEquitySearchQueryParams,
)
from openbb_core.provider.standard_models.financial_ratios import (
    FinancialRatiosData as StandardFinancialRatiosData,
)
from openbb_core.provider.standard_models.financial_ratios import (
    FinancialRatiosQueryParams as StandardFinancialRatiosQueryParams,
)
from openbb_core.provider.standard_models.historical_dividends import (
    HistoricalDividendsData as StandardHistoricalDividendsData,
)
from openbb_core.provider.standard_models.historical_dividends import (
    HistoricalDividendsQueryParams as StandardHistoricalDividendsQueryParams,
)
from openbb_core.provider.standard_models.historical_splits import (
    HistoricalSplitsData as StandardHistoricalSplitsData,
)
from openbb_core.provider.standard_models.historical_splits import (
    HistoricalSplitsQueryParams as StandardHistoricalSplitsQueryParams,
)
from openbb_core.provider.standard_models.income_statement import (
    IncomeStatementData as StandardIncomeStatementData,
)
from openbb_core.provider.standard_models.income_statement import (
    IncomeStatementQueryParams as StandardIncomeStatementQueryParams,
)
from openbb_core.provider.standard_models.key_metrics import (
    KeyMetricsData as StandardKeyMetricsData,
)
from openbb_core.provider.standard_models.key_metrics import (
    KeyMetricsQueryParams as StandardKeyMetricsQueryParams,
)
from pydantic import Field, field_validator, model_validator

from ..errors import HithinkParameterError, HithinkUpstreamError
from ..symbols import (
    date_to_end_ms,
    date_to_start_ms,
    ms_to_shanghai_date,
    normalize_a_share_symbol,
    normalize_a_share_symbols,
    optional_float,
    optional_int,
    optional_percent,
    parse_date_input,
    require_string_query,
    resolve_ms_window,
    today_shanghai,
)
from ..transport import EnvelopeResult, fetch_hithink
from .base import extract_envelope_metadata, extract_records

Adjustment = Literal["splits_and_dividends", "backward", "unadjusted"]
DEFAULT_ADJUSTMENT: Adjustment = "splits_and_dividends"
_ADJUST_MAP = {
    "splits_and_dividends": "forward",
    "backward": "backward",
    "unadjusted": "none",
}
_INTERVAL_MAP = {
    "1d": "1d",
    "1w": "1w",
    "1M": "1mo",
}


# --------------------------------------------------------------------------- #
# 1. equity.price.quote -> GET /api/a-share/prices/snapshot
# --------------------------------------------------------------------------- #


class HithinkEquityQuoteQueryParams(StandardEquityQuoteQueryParams):
    """A-share latest quote snapshot (one or comma-separated thscodes)."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return ",".join(normalize_a_share_symbols(value, field_name="symbol"))


class HithinkEquityQuoteData(StandardEquityQuoteData):
    """A-share quote snapshot row."""


class HithinkEquityQuoteFetcher(Fetcher[HithinkEquityQuoteQueryParams, HithinkEquityQuoteData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEquityQuoteQueryParams:
        return HithinkEquityQuoteQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkEquityQuoteQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        return await fetch_hithink(
            "/api/a-share/prices/snapshot",
            {"thscodes": query.symbol},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkEquityQuoteQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkEquityQuoteData]]:
        del query, kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share/prices/snapshot")
        records: list[HithinkEquityQuoteData] = []
        for row in rows:
            thscode = row.get("thscode")
            if not thscode:
                continue
            records.append(
                HithinkEquityQuoteData.model_validate(
                    {
                        **row,
                        "symbol": str(thscode),
                        "last_price": optional_float(row.get("last_price")),
                        "open": optional_float(row.get("open_price")),
                        "high": optional_float(row.get("high_price")),
                        "low": optional_float(row.get("low_price")),
                        "prev_close": optional_float(row.get("prev_price")),
                        "volume": optional_int(row.get("volume")),
                        "amount": optional_float(row.get("turnover")),
                        "change": optional_float(row.get("price_change")),
                        "change_percent": optional_percent(row.get("price_change_ratio_pct")),
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 2. equity.price.historical -> /api/a-share/prices/historical & historical-batch
# --------------------------------------------------------------------------- #


class HithinkEquityHistoricalQueryParams(StandardEquityHistoricalQueryParams):
    """A-share historical K-line bars (1d via single endpoint; 1w / 1M via batch endpoint)."""

    interval: Literal["1d", "1w", "1M"] = Field(
        default="1d",
        description="Bar interval: '1d' (daily), '1w' (weekly), or '1M' (monthly).",
    )
    adjustment: Adjustment | None = Field(
        default=None,
        description=("Price adjustment: 'splits_and_dividends' (forward, default), 'backward', or 'unadjusted'."),
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="symbol")

    @model_validator(mode="after")
    def validate_params(self) -> HithinkEquityHistoricalQueryParams:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date must not come after end_date")
        if self.adjustment is None:
            self.adjustment = DEFAULT_ADJUSTMENT
        return self


class HithinkEquityHistoricalData(StandardEquityHistoricalData):
    """A-share historical price bar with nullable OHLC and turnover amount."""

    open: float | None = Field(default=None, description="Opening price.")
    high: float | None = Field(default=None, description="High price.")
    low: float | None = Field(default=None, description="Low price.")
    close: float | None = Field(default=None, description="Closing price.")


class HithinkEquityHistoricalFetcher(Fetcher[HithinkEquityHistoricalQueryParams, HithinkEquityHistoricalData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEquityHistoricalQueryParams:
        return HithinkEquityHistoricalQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkEquityHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        start_ms, end_ms = resolve_ms_window(query.start_date, query.end_date, default_days=365, max_years=10)
        adjust = _ADJUST_MAP[query.adjustment or DEFAULT_ADJUSTMENT]
        interval = _INTERVAL_MAP[query.interval]
        if query.interval == "1d":
            return await fetch_hithink(
                "/api/a-share/prices/historical",
                {
                    "thscode": query.symbol,
                    "interval": interval,
                    "start": start_ms,
                    "end": end_ms,
                    "adjust": adjust,
                },
                credentials=credentials,
            )
        return await fetch_hithink(
            "/api/a-share/prices/historical-batch",
            {
                "thscodes": query.symbol,
                "interval": interval,
                "start": start_ms,
                "end": end_ms,
                "adjust": adjust,
            },
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkEquityHistoricalQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkEquityHistoricalData]]:
        del kwargs
        if query.interval == "1d":
            rows = extract_records(data, items_mode="item", path="/api/a-share/prices/historical")
        else:
            groups = extract_records(data, items_mode="item", path="/api/a-share/prices/historical-batch")
            rows = []
            for group in groups:
                group_items = group.get("item")
                if isinstance(group_items, list):
                    rows.extend(item for item in group_items if isinstance(item, dict))
                elif "date_ms" in group:
                    rows.append(group)

        records: list[HithinkEquityHistoricalData] = []
        for row in rows:
            bar_date = ms_to_shanghai_date(row.get("date_ms"))
            if bar_date is None:
                continue
            records.append(
                HithinkEquityHistoricalData.model_validate(
                    {
                        "date": bar_date,
                        "open": optional_float(row.get("open_price")),
                        "high": optional_float(row.get("high_price")),
                        "low": optional_float(row.get("low_price")),
                        "close": optional_float(row.get("close_price")),
                        "volume": optional_int(row.get("volume")),
                        "amount": optional_float(row.get("turnover")),
                        "symbol": query.symbol,
                        "source": "hithink",
                    }
                )
            )
        records.sort(key=lambda item: item.date)
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(
                data,
                extra={
                    "interval": query.interval,
                    "adjustment": query.adjustment or DEFAULT_ADJUSTMENT,
                    "returned": len(records),
                },
            ),
        )


# --------------------------------------------------------------------------- #
# 3. equity.search -> GET /api/meta/tickers/search
# --------------------------------------------------------------------------- #


class HithinkEquitySearchQueryParams(StandardEquitySearchQueryParams):
    """Search A-share (or filtered asset_type) symbols on HiThink."""

    __json_schema_extra__ = {"asset_type": {"multiple_items_allowed": True}}

    asset_type: str | None = Field(
        default="a-share",
        description="HiThink asset_type filter (comma-separated allowed; default 'a-share').",
    )
    limit: int | None = Field(default=20, ge=1, le=200, description="Maximum search results.")

    @field_validator("query", mode="before")
    @classmethod
    def _query_string(cls, value: Any) -> Any:
        """Reject non-string queries with the CLI pure-digit quoting hint."""
        return require_string_query(value, field_name="query")


class HithinkEquitySearchData(StandardEquitySearchData):
    """HiThink ticker search result."""


class HithinkEquitySearchFetcher(Fetcher[HithinkEquitySearchQueryParams, HithinkEquitySearchData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEquitySearchQueryParams:
        return HithinkEquitySearchQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkEquitySearchQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        q = (query.query or "").strip()
        if not q:
            raise HithinkParameterError("query must not be empty for equity.search")
        return await fetch_hithink(
            "/api/meta/tickers/search",
            {"q": q, "asset_type": query.asset_type, "limit": query.limit},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkEquitySearchQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkEquitySearchData]]:
        del query, kwargs
        rows = extract_records(data, items_mode="item", path="/api/meta/tickers/search")
        records = [
            HithinkEquitySearchData.model_validate(
                {
                    **row,
                    "symbol": row.get("thscode"),
                    "name": row.get("name"),
                    "source": "hithink",
                }
            )
            for row in rows
        ]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 4-6. equity.fundamental.{income,balance,cash}
# --------------------------------------------------------------------------- #


def _build_statement_params(
    *,
    symbol: str,
    period: Literal["annual", "quarterly"],
    limit: int | None,
    start_date: date | None,
    end_date: date | None,
) -> dict[str, Any]:
    if (start_date is None) != (end_date is None):
        raise HithinkParameterError("start_date and end_date must be provided together")
    if start_date is not None and end_date is not None:
        if start_date > end_date:
            raise HithinkParameterError("start_date must not come after end_date")
        if (end_date - start_date).days > 10 * 366:
            raise HithinkParameterError("financial statement date range exceeds 10 years")
        return {
            "thscode": symbol,
            "period": period,
            "start": date_to_start_ms(start_date),
            "end": date_to_end_ms(end_date),
        }
    eff_limit = 4 if limit is None else limit
    if eff_limit < 1 or eff_limit > 20:
        raise HithinkParameterError("limit must be between 1 and 20")
    return {"thscode": symbol, "period": period, "limit": eff_limit}


class HithinkIncomeStatementQueryParams(StandardIncomeStatementQueryParams):
    """A-share consolidated income statement query."""

    period: Literal["annual", "quarterly"] = Field(
        default="annual", description="Reporting period: annual or quarterly."
    )
    start_date: date | None = Field(
        default=None, description="Start date (paired with end_date; mutually exclusive with limit)."
    )
    end_date: date | None = Field(default=None, description="End date (paired with start_date).")

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="symbol")


class HithinkIncomeStatementData(StandardIncomeStatementData):
    """A-share consolidated income statement row."""


class HithinkIncomeStatementFetcher(Fetcher[HithinkIncomeStatementQueryParams, HithinkIncomeStatementData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkIncomeStatementQueryParams:
        return HithinkIncomeStatementQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkIncomeStatementQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        params = _build_statement_params(
            symbol=query.symbol,
            period=query.period,
            limit=query.limit,
            start_date=query.start_date,
            end_date=query.end_date,
        )
        return await fetch_hithink("/api/a-share/financials/income-statements", params, credentials=credentials)

    @staticmethod
    def transform_data(
        query: HithinkIncomeStatementQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkIncomeStatementData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share/financials/income-statements")
        records: list[HithinkIncomeStatementData] = []
        for row in rows:
            period_ending = ms_to_shanghai_date(row.get("period_end_ms"))
            if period_ending is None:
                continue
            records.append(
                HithinkIncomeStatementData.model_validate(
                    {
                        **row,
                        "symbol": row.get("thscode") or query.symbol,
                        "period_ending": period_ending,
                        "fiscal_year": optional_int(row.get("fiscal_year")),
                        "fiscal_period": row.get("fiscal_period"),
                        "revenue": optional_float(row.get("operating_income")),
                        "cost_of_revenue": optional_float(row.get("operating_costs")),
                        "net_income": optional_float(row.get("parent_holder_net_profit")),
                        "consolidated_net_income": optional_float(row.get("net_profit")),
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


class HithinkBalanceSheetQueryParams(StandardBalanceSheetQueryParams):
    """A-share consolidated balance sheet query."""

    period: Literal["annual", "quarterly"] = Field(
        default="annual", description="Reporting period: annual or quarterly."
    )
    start_date: date | None = Field(
        default=None, description="Start date (paired with end_date; mutually exclusive with limit)."
    )
    end_date: date | None = Field(default=None, description="End date (paired with start_date).")

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="symbol")


class HithinkBalanceSheetData(StandardBalanceSheetData):
    """A-share consolidated balance sheet row."""


class HithinkBalanceSheetFetcher(Fetcher[HithinkBalanceSheetQueryParams, HithinkBalanceSheetData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkBalanceSheetQueryParams:
        return HithinkBalanceSheetQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkBalanceSheetQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        params = _build_statement_params(
            symbol=query.symbol,
            period=query.period,
            limit=query.limit,
            start_date=query.start_date,
            end_date=query.end_date,
        )
        return await fetch_hithink("/api/a-share/financials/balance-sheets", params, credentials=credentials)

    @staticmethod
    def transform_data(
        query: HithinkBalanceSheetQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkBalanceSheetData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share/financials/balance-sheets")
        records: list[HithinkBalanceSheetData] = []
        for row in rows:
            period_ending = ms_to_shanghai_date(row.get("period_end_ms"))
            if period_ending is None:
                continue
            records.append(
                HithinkBalanceSheetData.model_validate(
                    {
                        **row,
                        "symbol": row.get("thscode") or query.symbol,
                        "period_ending": period_ending,
                        "fiscal_year": optional_int(row.get("fiscal_year")),
                        "fiscal_period": row.get("fiscal_period"),
                        "total_assets": optional_float(row.get("assets_total")),
                        "cash_and_cash_equivalents": optional_float(row.get("cash")),
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


class HithinkCashFlowStatementQueryParams(StandardCashFlowStatementQueryParams):
    """A-share consolidated cash flow statement query."""

    period: Literal["annual", "quarterly"] = Field(
        default="annual", description="Reporting period: annual or quarterly."
    )
    start_date: date | None = Field(
        default=None, description="Start date (paired with end_date; mutually exclusive with limit)."
    )
    end_date: date | None = Field(default=None, description="End date (paired with start_date).")

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="symbol")


class HithinkCashFlowStatementData(StandardCashFlowStatementData):
    """A-share consolidated cash flow statement row."""


class HithinkCashFlowStatementFetcher(Fetcher[HithinkCashFlowStatementQueryParams, HithinkCashFlowStatementData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkCashFlowStatementQueryParams:
        return HithinkCashFlowStatementQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkCashFlowStatementQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        params = _build_statement_params(
            symbol=query.symbol,
            period=query.period,
            limit=query.limit,
            start_date=query.start_date,
            end_date=query.end_date,
        )
        return await fetch_hithink("/api/a-share/financials/cash-flow-statements", params, credentials=credentials)

    @staticmethod
    def transform_data(
        query: HithinkCashFlowStatementQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkCashFlowStatementData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share/financials/cash-flow-statements")
        records: list[HithinkCashFlowStatementData] = []
        for row in rows:
            period_ending = ms_to_shanghai_date(row.get("period_end_ms"))
            if period_ending is None:
                continue
            records.append(
                HithinkCashFlowStatementData.model_validate(
                    {
                        **row,
                        "symbol": row.get("thscode") or query.symbol,
                        "period_ending": period_ending,
                        "fiscal_year": optional_int(row.get("fiscal_year")),
                        "fiscal_period": row.get("fiscal_period"),
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 7. equity.fundamental.ratios -> GET /api/a-share/financials/indicators
# --------------------------------------------------------------------------- #


def _default_report_period() -> str:
    today = today_shanghai()
    return f"{today.year - 1}-4"


class HithinkFinancialRatiosQueryParams(StandardFinancialRatiosQueryParams):
    """A-share five-ability financial indicators for one report period (e.g. '2025-1' .. '2025-4')."""

    report: str | None = Field(
        default=None,
        description=(
            "HiThink report code (e.g. '2025-1', '2025-2', '2025-3', '2025-4'). Defaults to previous annual report."
        ),
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="symbol")


class HithinkFinancialRatiosData(StandardFinancialRatiosData):
    """Flattened A-share financial indicators record."""


class HithinkFinancialRatiosFetcher(Fetcher[HithinkFinancialRatiosQueryParams, HithinkFinancialRatiosData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFinancialRatiosQueryParams:
        return HithinkFinancialRatiosQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkFinancialRatiosQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        report = (query.report or "").strip() or _default_report_period()
        return await fetch_hithink(
            "/api/a-share/financials/indicators",
            {"thscode": query.symbol, "report": report},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkFinancialRatiosQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkFinancialRatiosData]]:
        del kwargs
        payload = data.data
        if payload is None:
            return AnnotatedResult(result=[], metadata=extract_envelope_metadata(data, extra={"returned": 0}))
        if not isinstance(payload, dict):
            raise HithinkUpstreamError("HiThink financial indicators returned unexpected payload shape")
        abilities = payload.get("abilities")
        if not isinstance(abilities, list) or not abilities:
            return AnnotatedResult(result=[], metadata=extract_envelope_metadata(data, extra={"returned": 0}))

        flat: dict[str, Any] = {
            "symbol": payload.get("thscode") or query.symbol,
            "report": payload.get("report") or query.report,
            "source": "hithink",
        }
        report_str = str(flat.get("report") or "")
        if "-" in report_str:
            year_part, _, q_part = report_str.partition("-")
            if year_part.isdigit():
                flat["fiscal_year"] = int(year_part)
            if q_part in {"1", "2", "3", "4"}:
                flat["fiscal_period"] = f"Q{q_part}" if q_part != "4" else "FY"

        for block in abilities:
            if not isinstance(block, dict):
                continue
            indicators = block.get("indicators")
            if not isinstance(indicators, list):
                continue
            for item in indicators:
                if not isinstance(item, dict) or not item.get("index_id"):
                    continue
                flat[str(item["index_id"])] = optional_float(item.get("value"))

        record = HithinkFinancialRatiosData.model_validate(flat)
        return AnnotatedResult(
            result=[record],
            metadata=extract_envelope_metadata(data, extra={"returned": 1}),
        )


# --------------------------------------------------------------------------- #
# 8. equity.fundamental.metrics -> GET /api/a-share/valuations/snapshot
# --------------------------------------------------------------------------- #


class HithinkKeyMetricsQueryParams(StandardKeyMetricsQueryParams):
    """A-share latest valuation snapshot (PE TTM/MRQ, PB MRQ, PS TTM, PCF TTM)."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return ",".join(normalize_a_share_symbols(value, max_count=100, field_name="symbol"))


class HithinkKeyMetricsData(StandardKeyMetricsData):
    """A-share valuation snapshot row."""


class HithinkKeyMetricsFetcher(Fetcher[HithinkKeyMetricsQueryParams, HithinkKeyMetricsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkKeyMetricsQueryParams:
        return HithinkKeyMetricsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkKeyMetricsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        return await fetch_hithink(
            "/api/a-share/valuations/snapshot",
            {"thscodes": query.symbol},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkKeyMetricsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkKeyMetricsData]]:
        del query, kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share/valuations/snapshot")
        records = [
            HithinkKeyMetricsData.model_validate(
                {
                    **row,
                    "symbol": str(row.get("thscode")),
                    "pe_ratio": optional_float(row.get("pe_ttm")),
                    "pb_ratio": optional_float(row.get("pb_mrq")),
                    "price_to_sales": optional_float(row.get("ps_ttm")),
                    "source": "hithink",
                }
            )
            for row in rows
            if row.get("thscode")
        ]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 9. equity.fundamental.dividends -> GET /api/a-share/corporate-actions/adjustment-factors
# --------------------------------------------------------------------------- #


class HithinkHistoricalDividendsQueryParams(StandardHistoricalDividendsQueryParams):
    """A-share cash dividend events extracted from HiThink adjustment-factors stream."""

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="symbol")


class HithinkHistoricalDividendsData(StandardHistoricalDividendsData):
    """A-share cash dividend event row."""


class HithinkHistoricalDividendsFetcher(Fetcher[HithinkHistoricalDividendsQueryParams, HithinkHistoricalDividendsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkHistoricalDividendsQueryParams:
        return HithinkHistoricalDividendsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkHistoricalDividendsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        params: dict[str, Any] = {"thscode": query.symbol}
        if query.start_date is not None:
            params["from"] = query.start_date.isoformat()
        if query.end_date is not None:
            params["to"] = query.end_date.isoformat()
        return await fetch_hithink(
            "/api/a-share/corporate-actions/adjustment-factors",
            params,
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkHistoricalDividendsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkHistoricalDividendsData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share/corporate-actions/adjustment-factors")
        records: list[HithinkHistoricalDividendsData] = []
        for row in rows:
            amount = optional_float(row.get("dividend_per_share"))
            ex_date = ms_to_shanghai_date(row.get("ex_date_ms"))
            if ex_date is None or amount is None or amount <= 0:
                continue
            records.append(
                HithinkHistoricalDividendsData.model_validate(
                    {
                        **row,
                        "symbol": query.symbol,
                        "ex_dividend_date": ex_date,
                        "amount": amount,
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 10. equity.fundamental.historical_splits -> GET /api/a-share/corporate-actions/adjustment-factors
# --------------------------------------------------------------------------- #


class HithinkHistoricalSplitsQueryParams(StandardHistoricalSplitsQueryParams):
    """A-share bonus/split events extracted from HiThink adjustment-factors stream."""

    start_date: date | None = Field(default=None, description="Optional start date (YYYY-MM-DD).")
    end_date: date | None = Field(default=None, description="Optional end date (YYYY-MM-DD).")

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="symbol")


class HithinkHistoricalSplitsData(StandardHistoricalSplitsData):
    """A-share bonus share / split event row."""


class HithinkHistoricalSplitsFetcher(Fetcher[HithinkHistoricalSplitsQueryParams, HithinkHistoricalSplitsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkHistoricalSplitsQueryParams:
        return HithinkHistoricalSplitsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkHistoricalSplitsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        params: dict[str, Any] = {"thscode": query.symbol}
        if query.start_date is not None:
            params["from"] = query.start_date.isoformat()
        if query.end_date is not None:
            params["to"] = query.end_date.isoformat()
        return await fetch_hithink(
            "/api/a-share/corporate-actions/adjustment-factors",
            params,
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkHistoricalSplitsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkHistoricalSplitsData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share/corporate-actions/adjustment-factors")
        records: list[HithinkHistoricalSplitsData] = []
        for row in rows:
            bonus = optional_float(row.get("per_share_bonus"))
            ex_date = ms_to_shanghai_date(row.get("ex_date_ms"))
            if ex_date is None or bonus is None or bonus <= 0:
                continue
            numerator = round(1.0 + bonus, 6)
            records.append(
                HithinkHistoricalSplitsData.model_validate(
                    {
                        **row,
                        "symbol": query.symbol,
                        "date": ex_date,
                        "numerator": numerator,
                        "denominator": 1.0,
                        "split_ratio": f"{numerator:g}:1",
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 11. equity.fundamental.filings -> GET /api/news/notice/list
# --------------------------------------------------------------------------- #


class HithinkCompanyFilingsQueryParams(StandardCompanyFilingsQueryParams):
    """A-share company announcements/filings list."""

    limit: int | None = Field(default=20, ge=1, le=100, description="Items per page (1-100).")
    ctime: str | None = Field(default="0", description="Opaque pagination cursor ('0' for first page; use next_ctime).")
    classify: str | None = Field(default="all", description="Notice classification filter (default 'all').")

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="symbol")


class HithinkCompanyFilingsData(StandardCompanyFilingsData):
    """A-share company notice / filing row."""


class HithinkCompanyFilingsFetcher(Fetcher[HithinkCompanyFilingsQueryParams, HithinkCompanyFilingsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkCompanyFilingsQueryParams:
        return HithinkCompanyFilingsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkCompanyFilingsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        if not query.symbol:
            raise HithinkParameterError("symbol is required for equity.fundamental.filings with provider=hithink")
        return await fetch_hithink(
            "/api/news/notice/list",
            {
                "thscode": query.symbol,
                "ctime": query.ctime or "0",
                "limit": query.limit or 20,
                "classify": query.classify or "all",
            },
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkCompanyFilingsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkCompanyFilingsData]]:
        del kwargs
        rows = extract_records(data, items_mode="items", path="/api/news/notice/list")
        records: list[HithinkCompanyFilingsData] = []
        for row in rows:
            raw_date = row.get("date")
            url = row.get("pc_url")
            if not raw_date or not url:
                continue
            try:
                filing_date = parse_date_input(str(raw_date)[:10])
            except Exception:
                continue
            records.append(
                HithinkCompanyFilingsData.model_validate(
                    {
                        **row,
                        "symbol": query.symbol,
                        "filing_date": filing_date,
                        "report_url": str(url),
                        "report_type": row.get("type") or row.get("note_type"),
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 12. equity.calendar.ipo -> /api/a-share/ipo/calendar-list & /api/hk-share/ipo/calendar-list
# --------------------------------------------------------------------------- #


class HithinkCalendarIpoQueryParams(StandardCalendarIpoQueryParams):
    """A-share or HK IPO subscription / listing calendar."""

    market: Literal["sh_sz", "bj", "hk"] = Field(
        default="sh_sz",
        description="Market group: 'sh_sz' (A-share SH/SZ), 'bj' (Beijing), or 'hk' (Hong Kong).",
    )
    status: Literal["upcoming", "subscribable", "awaiting_listing"] = Field(
        default="upcoming",
        description="IPO stage: 'upcoming' (A-share only), 'subscribable', or 'awaiting_listing'.",
    )


class HithinkCalendarIpoData(StandardCalendarIpoData):
    """A-share / HK IPO calendar row."""


class HithinkCalendarIpoFetcher(Fetcher[HithinkCalendarIpoQueryParams, HithinkCalendarIpoData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkCalendarIpoQueryParams:
        return HithinkCalendarIpoQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkCalendarIpoQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        if query.market == "hk":
            if query.status == "upcoming":
                raise HithinkParameterError("HK IPO calendar only supports status='subscribable' or 'awaiting_listing'")
            return await fetch_hithink(
                "/api/hk-share/ipo/calendar-list",
                {"status": query.status},
                credentials=credentials,
            )
        return await fetch_hithink(
            "/api/a-share/ipo/calendar-list",
            {"market": query.market, "status": query.status},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkCalendarIpoQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkCalendarIpoData]]:
        del kwargs
        path = "/api/hk-share/ipo/calendar-list" if query.market == "hk" else "/api/a-share/ipo/calendar-list"
        rows = extract_records(data, items_mode="item", path=path)
        records: list[HithinkCalendarIpoData] = []
        for row in rows:
            raw_ipo = row.get("listing_date") or row.get("subscription_date")
            ipo_date: date | None = None
            if raw_ipo:
                try:
                    ipo_date = parse_date_input(str(raw_ipo)[:10])
                except Exception:
                    ipo_date = None
            symbol = row.get("thscode") or row.get("issue_code") or row.get("ticker")
            if query.symbol and symbol and query.symbol.upper() not in str(symbol).upper():
                continue
            records.append(
                HithinkCalendarIpoData.model_validate(
                    {
                        **row,
                        "symbol": symbol,
                        "ipo_date": ipo_date,
                        "source": "hithink",
                    }
                )
            )
        if query.limit is not None:
            records = records[: query.limit]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )
