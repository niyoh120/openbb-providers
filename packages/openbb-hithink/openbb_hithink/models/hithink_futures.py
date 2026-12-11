"""HiThink exclusive domestic futures endpoints (hithink.futures.*)."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, field_validator

from ..symbols import normalize_thscode
from .base import HithinkEndpointFetcher, HithinkRecordData


class HithinkFuturesNoParamsQuery(QueryParams):
    """Parameterless futures catalog query."""


class HithinkFuturesContractsListQueryParams(QueryParams):
    """Paginated futures contracts reference list."""

    limit: int = Field(default=100, ge=1, le=1000, description="Page size (1-1000).")
    offset: int = Field(default=0, ge=0, description="Pagination offset (>= 0).")


class HithinkFuturesVarietyPlatesFetcher(HithinkEndpointFetcher[HithinkFuturesNoParamsQuery, HithinkRecordData]):
    endpoint_path = "/api/futures/variety-plates/list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesNoParamsQuery:
        return HithinkFuturesNoParamsQuery(**params)


class HithinkFuturesContractsListFetcher(
    HithinkEndpointFetcher[HithinkFuturesContractsListQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/futures/contracts/list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesContractsListQueryParams:
        return HithinkFuturesContractsListQueryParams(**params)


class HithinkFuturesMainContinuousFetcher(HithinkEndpointFetcher[HithinkFuturesNoParamsQuery, HithinkRecordData]):
    endpoint_path = "/api/futures/contracts/main-continuous-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesNoParamsQuery:
        return HithinkFuturesNoParamsQuery(**params)


class HithinkFuturesMainListFetcher(HithinkEndpointFetcher[HithinkFuturesNoParamsQuery, HithinkRecordData]):
    endpoint_path = "/api/futures/contracts/main-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesNoParamsQuery:
        return HithinkFuturesNoParamsQuery(**params)


class HithinkFuturesSecondaryMainListFetcher(HithinkEndpointFetcher[HithinkFuturesNoParamsQuery, HithinkRecordData]):
    endpoint_path = "/api/futures/contracts/secondary-main-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesNoParamsQuery:
        return HithinkFuturesNoParamsQuery(**params)


class HithinkFuturesCommodityIndexListFetcher(HithinkEndpointFetcher[HithinkFuturesNoParamsQuery, HithinkRecordData]):
    endpoint_path = "/api/futures/contracts/commodity-index-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesNoParamsQuery:
        return HithinkFuturesNoParamsQuery(**params)


class HithinkFuturesIntradayQueryParams(QueryParams):
    """Futures contract or commodity index intraday price series."""

    thscode: str = Field(description="Full futures contract or commodity index thscode (e.g. 'CU2601.SHF').")
    session: Literal["pre_market", "intraday", "post_market"] = Field(default="intraday", description="Market session.")
    trade_date: str | None = Field(default="0", description="Public API supports '0' (current trading day).")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="thscode")


class HithinkFuturesIntradayFetcher(HithinkEndpointFetcher[HithinkFuturesIntradayQueryParams, HithinkRecordData]):
    endpoint_path = "/api/futures/prices/intraday"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesIntradayQueryParams:
        return HithinkFuturesIntradayQueryParams(**params)


# --- Positions ---


class HithinkFuturesPosVarietyDailyQueryParams(QueryParams):
    """Daily positions by futures variety."""

    date: str = Field(description="Trade date (YYYY-MM-DD).")


class HithinkFuturesPosVarietyDailyFetcher(
    HithinkEndpointFetcher[HithinkFuturesPosVarietyDailyQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/futures/positions/variety-daily"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesPosVarietyDailyQueryParams:
        return HithinkFuturesPosVarietyDailyQueryParams(**params)


class HithinkFuturesPosCompanyVarietyDailyQueryParams(QueryParams):
    """Daily brokerage positions across 1-5 futures varieties."""

    __json_schema_extra__ = {"varieties": {"multiple_items_allowed": True}}

    date: str = Field(description="Trade date (YYYY-MM-DD).")
    varieties: str = Field(description="1-5 comma-separated uppercase variety codes (e.g. 'CU,AL').")


class HithinkFuturesPosCompanyVarietyDailyFetcher(
    HithinkEndpointFetcher[HithinkFuturesPosCompanyVarietyDailyQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/futures/positions/company-variety-daily"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesPosCompanyVarietyDailyQueryParams:
        return HithinkFuturesPosCompanyVarietyDailyQueryParams(**params)


class HithinkFuturesPosContractDailyQueryParams(QueryParams):
    """Daily brokerage positions for one futures contract."""

    thscode: str = Field(description="Full futures contract thscode.")
    variety: str = Field(description="Uppercase variety code matching the contract.")
    date: str = Field(description="Trade date (YYYY-MM-DD).")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="thscode")


class HithinkFuturesPosContractDailyFetcher(
    HithinkEndpointFetcher[HithinkFuturesPosContractDailyQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/futures/positions/contract-daily"
    items_key = "position_item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesPosContractDailyQueryParams:
        return HithinkFuturesPosContractDailyQueryParams(**params)


class HithinkFuturesPosContractHistQueryParams(QueryParams):
    """Historical brokerage positions for one futures contract and company."""

    thscode: str = Field(description="Full futures contract thscode.")
    variety: str = Field(description="Uppercase variety code.")
    company: str = Field(description="Futures company name.")
    start_date: str = Field(description="Start date (YYYY-MM-DD, within 1 year of today).")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="thscode")


class HithinkFuturesPosContractHistFetcher(
    HithinkEndpointFetcher[HithinkFuturesPosContractHistQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/futures/positions/contract-historical"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesPosContractHistQueryParams:
        return HithinkFuturesPosContractHistQueryParams(**params)


class HithinkFuturesPosCompanyListFetcher(HithinkEndpointFetcher[HithinkFuturesNoParamsQuery, HithinkRecordData]):
    endpoint_path = "/api/futures/positions/company-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesNoParamsQuery:
        return HithinkFuturesNoParamsQuery(**params)


# --- Basis, Warehouse Receipts & Calendar ---


class HithinkFuturesBasisLatestFetcher(HithinkEndpointFetcher[HithinkFuturesNoParamsQuery, HithinkRecordData]):
    endpoint_path = "/api/futures/basis/main-continuous-latest"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesNoParamsQuery:
        return HithinkFuturesNoParamsQuery(**params)


class HithinkFuturesBasisHistQueryParams(QueryParams):
    """Historical spot-futures basis for one futures contract."""

    thscode: str = Field(description="Full futures contract thscode.")
    spot_indicator_id: str | None = Field(default=None, description="Optional spot indicator ID.")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="thscode")


class HithinkFuturesBasisHistFetcher(HithinkEndpointFetcher[HithinkFuturesBasisHistQueryParams, HithinkRecordData]):
    endpoint_path = "/api/futures/basis/historical"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesBasisHistQueryParams:
        return HithinkFuturesBasisHistQueryParams(**params)


class HithinkFuturesDateRangeQueryParams(QueryParams):
    """Futures contract date-range query (warehouse receipts or trading schedule)."""

    thscode: str = Field(description="Full futures contract thscode.")
    start_date: str = Field(description="Start date (YYYY-MM-DD).")
    end_date: str = Field(description="End date (YYYY-MM-DD).")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="thscode")


class HithinkFuturesWarehouseReceiptsFetcher(
    HithinkEndpointFetcher[HithinkFuturesDateRangeQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/futures/warehouse-receipts/historical"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesDateRangeQueryParams:
        return HithinkFuturesDateRangeQueryParams(**params)


class HithinkFuturesTradingScheduleFetcher(
    HithinkEndpointFetcher[HithinkFuturesDateRangeQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/futures/calendar/trading-schedule"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesDateRangeQueryParams:
        return HithinkFuturesDateRangeQueryParams(**params)


class HithinkFuturesSessionTimelineQueryParams(QueryParams):
    """Most recent trading day session timeline for one futures contract."""

    thscode: str = Field(description="Full futures contract thscode.")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="thscode")


class HithinkFuturesSessionTimelineFetcher(
    HithinkEndpointFetcher[HithinkFuturesSessionTimelineQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/futures/calendar/session-timeline"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesSessionTimelineQueryParams:
        return HithinkFuturesSessionTimelineQueryParams(**params)


FUTURES_EXCLUSIVE_FETCHERS: dict[str, type[Fetcher]] = {
    "HithinkFuturesVarietyPlates": HithinkFuturesVarietyPlatesFetcher,
    "HithinkFuturesContractsList": HithinkFuturesContractsListFetcher,
    "HithinkFuturesMainContinuous": HithinkFuturesMainContinuousFetcher,
    "HithinkFuturesMainList": HithinkFuturesMainListFetcher,
    "HithinkFuturesSecondaryMainList": HithinkFuturesSecondaryMainListFetcher,
    "HithinkFuturesCommodityIndexList": HithinkFuturesCommodityIndexListFetcher,
    "HithinkFuturesIntraday": HithinkFuturesIntradayFetcher,
    "HithinkFuturesPosVarietyDaily": HithinkFuturesPosVarietyDailyFetcher,
    "HithinkFuturesPosCompanyVarietyDaily": HithinkFuturesPosCompanyVarietyDailyFetcher,
    "HithinkFuturesPosContractDaily": HithinkFuturesPosContractDailyFetcher,
    "HithinkFuturesPosContractHist": HithinkFuturesPosContractHistFetcher,
    "HithinkFuturesPosCompanyList": HithinkFuturesPosCompanyListFetcher,
    "HithinkFuturesBasisLatest": HithinkFuturesBasisLatestFetcher,
    "HithinkFuturesBasisHist": HithinkFuturesBasisHistFetcher,
    "HithinkFuturesWarehouseReceipts": HithinkFuturesWarehouseReceiptsFetcher,
    "HithinkFuturesTradingSchedule": HithinkFuturesTradingScheduleFetcher,
    "HithinkFuturesSessionTimeline": HithinkFuturesSessionTimelineFetcher,
}
