"""HiThink exclusive public mutual fund & ETF extended endpoints (hithink.fund.*)."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, field_validator, model_validator

from ..errors import HithinkParameterError
from ..symbols import date_to_end_ms, date_to_start_ms, normalize_thscode, normalize_thscodes
from .base import HithinkEndpointFetcher, HithinkRecordData


class _FundSingleCodeQuery(QueryParams):
    thscode: str = Field(description="Full fund thscode with suffix (e.g. '025480.OF' or '510300.SH').")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="thscode")


class _FundSingleOrBatchQuery(QueryParams):
    __json_schema_extra__ = {"thscodes": {"multiple_items_allowed": True}}

    thscode: str | None = Field(default=None, description="Single fund thscode (mutually exclusive with thscodes).")
    thscodes: str | None = Field(
        default=None, description="1-20 comma-separated fund thscodes (mutually exclusive with thscode)."
    )

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_single(cls, value: Any) -> str | None:
        return None if value is None else normalize_thscode(value, field_name="thscode")

    @field_validator("thscodes", mode="before")
    @classmethod
    def _val_batch(cls, value: Any) -> str | None:
        return None if value is None else ",".join(normalize_thscodes(value, max_count=20, field_name="thscodes"))

    @model_validator(mode="after")
    def _check_xor(self) -> _FundSingleOrBatchQuery:
        if (self.thscode is None) == (self.thscodes is None):
            raise ValueError("provide exactly one of 'thscode' or 'thscodes'")
        return self


# --- Company & Market Snapshot ---


class HithinkFundCompanyDetailQueryParams(QueryParams):
    """Fund management company detail by company_id."""

    company_id: str = Field(description="Fund company ID (from etf.info / fund profile).")


class HithinkFundCompanyDetailFetcher(HithinkEndpointFetcher[HithinkFundCompanyDetailQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/companies/detail"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundCompanyDetailQueryParams:
        return HithinkFundCompanyDetailQueryParams(**params)


class HithinkFundMarketSnapshotQueryParams(QueryParams):
    """Exchange-traded fund (ETF/LOF) real-time quote snapshot (1-100 codes)."""

    __json_schema_extra__ = {"thscode": {"multiple_items_allowed": True}}

    thscode: str = Field(description="1-100 comma-separated ETF/LOF thscodes (e.g. '510300.SH,161725.SZ').")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_codes(cls, value: Any) -> str:
        return ",".join(normalize_thscodes(value, max_count=100, field_name="thscode"))


class HithinkFundMarketSnapshotFetcher(HithinkEndpointFetcher[HithinkFundMarketSnapshotQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/market/snapshot"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundMarketSnapshotQueryParams:
        return HithinkFundMarketSnapshotQueryParams(**params)


# --- Performance & NAV ---


class HithinkFundNavQueryParams(_FundSingleCodeQuery):
    """Fund unit/adjusted NAV history."""

    __json_schema_extra__ = {"nav_type": {"multiple_items_allowed": True}}

    range: Literal["week", "month", "tmonth", "hyear", "year", "twoyear", "tyear", "fyear"] | None = Field(
        default=None, description="Optional range window (omit for latest record)."
    )
    nav_type: Literal["unit", "adj", "unit,adj"] | None = Field(
        default="unit,adj", description="NAV type: 'unit', 'adj', or 'unit,adj'."
    )


class HithinkFundNavFetcher(HithinkEndpointFetcher[HithinkFundNavQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/performance/nav"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundNavQueryParams:
        return HithinkFundNavQueryParams(**params)


class HithinkFundNavSnapshotQueryParams(QueryParams):
    """Latest NAV snapshot for 1-20 funds."""

    __json_schema_extra__ = {"thscodes": {"multiple_items_allowed": True}}

    thscodes: str = Field(description="1-20 comma-separated fund thscodes.")

    @field_validator("thscodes", mode="before")
    @classmethod
    def _val_codes(cls, value: Any) -> str:
        return ",".join(normalize_thscodes(value, max_count=20, field_name="thscodes"))


class HithinkFundNavSnapshotFetcher(HithinkEndpointFetcher[HithinkFundNavSnapshotQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/performance/nav-snapshot"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundNavSnapshotQueryParams:
        return HithinkFundNavSnapshotQueryParams(**params)


class HithinkFundReturnsFetcher(HithinkEndpointFetcher[_FundSingleOrBatchQuery, HithinkRecordData]):
    endpoint_path = "/api/fund/performance/returns"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> _FundSingleOrBatchQuery:
        return _FundSingleOrBatchQuery(**params)


class HithinkFundDrawdownsFetcher(HithinkEndpointFetcher[_FundSingleOrBatchQuery, HithinkRecordData]):
    endpoint_path = "/api/fund/performance/drawdowns"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> _FundSingleOrBatchQuery:
        return _FundSingleOrBatchQuery(**params)


class HithinkFundPerformanceIndicatorsQueryParams(_FundSingleCodeQuery):
    """Historical fund performance indicators over a date / ms range."""

    start_date: str | None = Field(
        default=None, description="Start date (YYYY-MM-DD), converted to ms if start omitted."
    )
    end_date: str | None = Field(default=None, description="End date (YYYY-MM-DD), converted to ms if end omitted.")
    start: int | None = Field(default=None, description="Start Unix timestamp in milliseconds.")
    end: int | None = Field(default=None, description="End Unix timestamp in milliseconds.")


def _fund_perf_ind_params(query: HithinkFundPerformanceIndicatorsQueryParams) -> dict[str, Any]:
    start_ms = (
        query.start if query.start is not None else (date_to_start_ms(query.start_date) if query.start_date else None)
    )
    end_ms = query.end if query.end is not None else (date_to_end_ms(query.end_date) if query.end_date else None)
    if start_ms is None or end_ms is None:
        raise HithinkParameterError("provide start/end timestamps or start_date/end_date")
    if start_ms > end_ms:
        raise HithinkParameterError("start must not exceed end")
    return {"thscode": query.thscode, "start": start_ms, "end": end_ms}


class HithinkFundPerformanceIndicatorsFetcher(
    HithinkEndpointFetcher[HithinkFundPerformanceIndicatorsQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/fund/performance/indicators-historical"
    items_mode = "item"
    param_builder = staticmethod(_fund_perf_ind_params)

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundPerformanceIndicatorsQueryParams:
        return HithinkFundPerformanceIndicatorsQueryParams(**params)


# --- Portfolio history & asset allocation ---


class HithinkFundPortfolioHistoryQueryParams(_FundSingleCodeQuery):
    """Historical stock or bond holdings for a report period."""

    report_type: str = Field(description="Report type identifier.")
    end_date: str = Field(description="Report end date (YYYY-MM-DD).")


class HithinkFundStockHistoryFetcher(HithinkEndpointFetcher[HithinkFundPortfolioHistoryQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/portfolio/stock-history"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundPortfolioHistoryQueryParams:
        return HithinkFundPortfolioHistoryQueryParams(**params)


class HithinkFundBondHistoryFetcher(HithinkEndpointFetcher[HithinkFundPortfolioHistoryQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/portfolio/bond-history"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundPortfolioHistoryQueryParams:
        return HithinkFundPortfolioHistoryQueryParams(**params)


class HithinkFundReportDatesQueryParams(_FundSingleCodeQuery):
    """Available stock/bond portfolio report dates."""

    report_type: str | None = Field(default=None, description="Optional report type filter.")


class HithinkFundStockReportDatesFetcher(HithinkEndpointFetcher[HithinkFundReportDatesQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/portfolio/stock-report-dates"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundReportDatesQueryParams:
        return HithinkFundReportDatesQueryParams(**params)


class HithinkFundBondReportDatesFetcher(HithinkEndpointFetcher[HithinkFundReportDatesQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/portfolio/bond-report-dates"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundReportDatesQueryParams:
        return HithinkFundReportDatesQueryParams(**params)


class HithinkFundAssetAllocationFetcher(HithinkEndpointFetcher[_FundSingleCodeQuery, HithinkRecordData]):
    endpoint_path = "/api/fund/portfolio/asset-allocation"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> _FundSingleCodeQuery:
        return _FundSingleCodeQuery(**params)


# --- Holders ---


class HithinkFundHoldersDetailQueryParams(_FundSingleCodeQuery):
    """Institutional vs retail holder breakdown."""

    merge_scope: Literal["all", "merged", "separate"] = Field(default="all", description="Share-class merge scope.")


class HithinkFundHoldersDetailFetcher(HithinkEndpointFetcher[HithinkFundHoldersDetailQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/holders/detail"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundHoldersDetailQueryParams:
        return HithinkFundHoldersDetailQueryParams(**params)


class HithinkFundHoldersTopQueryParams(_FundSingleCodeQuery):
    """Top 10 fund holders."""

    limit: int | None = Field(default=None, ge=1, le=10, description="Max holders (1-10).")


class HithinkFundHoldersTopFetcher(HithinkEndpointFetcher[HithinkFundHoldersTopQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/holders/top"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundHoldersTopQueryParams:
        return HithinkFundHoldersTopQueryParams(**params)


# --- Managers ---


class HithinkFundManagerQueryParams(QueryParams):
    """Fund manager lookup by manager_id."""

    manager_id: str = Field(description="Fund manager ID (from fund profile).")


class HithinkFundManagerDetailFetcher(HithinkEndpointFetcher[HithinkFundManagerQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/managers/detail"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundManagerQueryParams:
        return HithinkFundManagerQueryParams(**params)


class HithinkFundManagerExperienceFetcher(HithinkEndpointFetcher[HithinkFundManagerQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/managers/experience"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundManagerQueryParams:
        return HithinkFundManagerQueryParams(**params)


class HithinkFundManagerStyleFetcher(HithinkEndpointFetcher[HithinkFundManagerQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/managers/investment-style"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundManagerQueryParams:
        return HithinkFundManagerQueryParams(**params)


class HithinkFundManagerPerfQueryParams(QueryParams):
    """Fund manager return series vs peer and benchmark."""

    manager_id: str = Field(description="Fund manager ID.")
    range: Literal["month", "tmonth", "year", "nowyear", "now"] = Field(description="Performance horizon.")


class HithinkFundManagerPerformanceFetcher(
    HithinkEndpointFetcher[HithinkFundManagerPerfQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/fund/managers/performance"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundManagerPerfQueryParams:
        return HithinkFundManagerPerfQueryParams(**params)


# --- Financials, Diagnostics, Dividends, Offerings, News ---


class HithinkFundFinancialIndicatorsFetcher(HithinkEndpointFetcher[_FundSingleCodeQuery, HithinkRecordData]):
    endpoint_path = "/api/fund/financials/indicators"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> _FundSingleCodeQuery:
        return _FundSingleCodeQuery(**params)


class HithinkFundIncomeFetcher(HithinkEndpointFetcher[_FundSingleCodeQuery, HithinkRecordData]):
    endpoint_path = "/api/fund/financials/income-statements"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> _FundSingleCodeQuery:
        return _FundSingleCodeQuery(**params)


class HithinkFundBalanceFetcher(HithinkEndpointFetcher[_FundSingleCodeQuery, HithinkRecordData]):
    endpoint_path = "/api/fund/financials/balance-sheets"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> _FundSingleCodeQuery:
        return _FundSingleCodeQuery(**params)


class HithinkFundDiagnosticsFetcher(HithinkEndpointFetcher[_FundSingleCodeQuery, HithinkRecordData]):
    endpoint_path = "/api/fund/diagnostics/detail"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> _FundSingleCodeQuery:
        return _FundSingleCodeQuery(**params)


class HithinkFundDividendsFetcher(HithinkEndpointFetcher[_FundSingleCodeQuery, HithinkRecordData]):
    endpoint_path = "/api/fund/corporate-actions/dividends"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> _FundSingleCodeQuery:
        return _FundSingleCodeQuery(**params)


class HithinkFundOfferingsQueryParams(QueryParams):
    """Funds currently open or upcoming for subscription."""

    subscribe: Literal["active", "upcoming"] = Field(default="active", description="'active' or 'upcoming'.")


class HithinkFundOfferingsFetcher(HithinkEndpointFetcher[HithinkFundOfferingsQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/offerings/list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundOfferingsQueryParams:
        return HithinkFundOfferingsQueryParams(**params)


class HithinkFundNewsQueryParams(_FundSingleCodeQuery):
    """Fund-related news article list."""

    limit: int | None = Field(default=None, ge=1, le=100, description="Items per page.")
    offset: str | None = Field(default=None, description="Opaque pagination cursor from previous response.")


class HithinkFundNewsFetcher(HithinkEndpointFetcher[HithinkFundNewsQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/news/article-list"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundNewsQueryParams:
        return HithinkFundNewsQueryParams(**params)


# --- QDII Quota & Backtest ---


class HithinkFundQuotaSummaryQueryParams(QueryParams):
    """QDII quota category summary."""

    __json_schema_extra__ = {"tab": {"multiple_items_allowed": True}}

    tab: str = Field(
        default='["nazhi100"]',
        description='JSON array string of categories: ["nazhi100"], ["meigukeji"], ["biaopu"], ["yatai"], ["ouzhou"].',
    )


class HithinkFundQuotaSummaryFetcher(HithinkEndpointFetcher[HithinkFundQuotaSummaryQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/quota/summary"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundQuotaSummaryQueryParams:
        return HithinkFundQuotaSummaryQueryParams(**params)


class HithinkFundQuotaListQueryParams(QueryParams):
    """QDII fund quota detail list."""

    __json_schema_extra__ = {"tab": {"multiple_items_allowed": True}}

    tab: str = Field(
        default='["remen"]',
        description='JSON array string of categories: ["remen"], ["meiguo"], ["yatai"], ["ouzhou"].',
    )
    buy: bool | None = Field(default=None, description="Optional purchasable status filter.")


class HithinkFundQuotaListFetcher(HithinkEndpointFetcher[HithinkFundQuotaListQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/quota/list"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundQuotaListQueryParams:
        return HithinkFundQuotaListQueryParams(**params)


class HithinkFundBacktestIndicatorsQueryParams(QueryParams):
    """Available fund online backtest indicators."""


class HithinkFundBacktestIndicatorsFetcher(
    HithinkEndpointFetcher[HithinkFundBacktestIndicatorsQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/fund/backtest/indicators"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundBacktestIndicatorsQueryParams:
        return HithinkFundBacktestIndicatorsQueryParams(**params)


class HithinkFundBacktestResultQueryParams(_FundSingleCodeQuery):
    """Execute HiThink online fund backtest."""

    __json_schema_extra__ = {
        "buy_conditions": {"multiple_items_allowed": True},
        "sell_conditions": {"multiple_items_allowed": True},
    }

    buy_conditions: str = Field(description="Buy condition JSON string (object or array).")
    sell_conditions: str = Field(description="Sell condition JSON string (object or array).")
    buy_frequency_type: str = Field(description="Buy frequency type.")
    max_buy_times: float = Field(description="Maximum buy count.")
    per_buy_amount: float = Field(description="Amount per buy.")


class HithinkFundBacktestResultFetcher(HithinkEndpointFetcher[HithinkFundBacktestResultQueryParams, HithinkRecordData]):
    endpoint_path = "/api/fund/backtest/result"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFundBacktestResultQueryParams:
        return HithinkFundBacktestResultQueryParams(**params)


FUND_EXCLUSIVE_FETCHERS: dict[str, type[Fetcher]] = {
    "HithinkFundCompanyDetail": HithinkFundCompanyDetailFetcher,
    "HithinkFundMarketSnapshot": HithinkFundMarketSnapshotFetcher,
    "HithinkFundNav": HithinkFundNavFetcher,
    "HithinkFundNavSnapshot": HithinkFundNavSnapshotFetcher,
    "HithinkFundReturns": HithinkFundReturnsFetcher,
    "HithinkFundPerformanceIndicators": HithinkFundPerformanceIndicatorsFetcher,
    "HithinkFundDrawdowns": HithinkFundDrawdownsFetcher,
    "HithinkFundStockHistory": HithinkFundStockHistoryFetcher,
    "HithinkFundBondHistory": HithinkFundBondHistoryFetcher,
    "HithinkFundStockReportDates": HithinkFundStockReportDatesFetcher,
    "HithinkFundBondReportDates": HithinkFundBondReportDatesFetcher,
    "HithinkFundAssetAllocation": HithinkFundAssetAllocationFetcher,
    "HithinkFundHoldersDetail": HithinkFundHoldersDetailFetcher,
    "HithinkFundHoldersTop": HithinkFundHoldersTopFetcher,
    "HithinkFundManagerDetail": HithinkFundManagerDetailFetcher,
    "HithinkFundManagerExperience": HithinkFundManagerExperienceFetcher,
    "HithinkFundManagerPerformance": HithinkFundManagerPerformanceFetcher,
    "HithinkFundManagerStyle": HithinkFundManagerStyleFetcher,
    "HithinkFundFinancialIndicators": HithinkFundFinancialIndicatorsFetcher,
    "HithinkFundIncome": HithinkFundIncomeFetcher,
    "HithinkFundBalance": HithinkFundBalanceFetcher,
    "HithinkFundDiagnostics": HithinkFundDiagnosticsFetcher,
    "HithinkFundDividends": HithinkFundDividendsFetcher,
    "HithinkFundOfferings": HithinkFundOfferingsFetcher,
    "HithinkFundNews": HithinkFundNewsFetcher,
    "HithinkFundQuotaSummary": HithinkFundQuotaSummaryFetcher,
    "HithinkFundQuotaList": HithinkFundQuotaListFetcher,
    "HithinkFundBacktestIndicators": HithinkFundBacktestIndicatorsFetcher,
    "HithinkFundBacktestResult": HithinkFundBacktestResultFetcher,
}
