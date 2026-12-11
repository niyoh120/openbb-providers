"""HiThink exclusive domestic options endpoints (hithink.options.*)."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, field_validator

from ..errors import HithinkParameterError
from ..symbols import date_to_end_ms, date_to_start_ms, normalize_thscode
from .base import HithinkEndpointFetcher, HithinkRecordData


class HithinkOptionsVarietiesQueryParams(QueryParams):
    """Parameterless domestic option varieties query."""


class HithinkOptionsVarietiesFetcher(HithinkEndpointFetcher[HithinkOptionsVarietiesQueryParams, HithinkRecordData]):
    endpoint_path = "/api/options/varieties/list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkOptionsVarietiesQueryParams:
        return HithinkOptionsVarietiesQueryParams(**params)


class HithinkOptionsContractsQueryParams(QueryParams):
    """Paginated domestic option contracts reference list."""

    limit: int = Field(default=100, ge=1, le=1000, description="Page size (1-1000).")
    offset: int = Field(default=0, ge=0, description="Pagination offset (>= 0).")


class HithinkOptionsContractsFetcher(HithinkEndpointFetcher[HithinkOptionsContractsQueryParams, HithinkRecordData]):
    endpoint_path = "/api/options/contracts/list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkOptionsContractsQueryParams:
        return HithinkOptionsContractsQueryParams(**params)


class HithinkOptionSingleCodeQueryParams(QueryParams):
    """Single option contract query."""

    thscode: str = Field(description="Full option contract thscode.")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="thscode")


class HithinkOptionsContractDetailFetcher(
    HithinkEndpointFetcher[HithinkOptionSingleCodeQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/options/contracts/detail"
    items_mode = "object"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkOptionSingleCodeQueryParams:
        return HithinkOptionSingleCodeQueryParams(**params)


class HithinkOptionsDailyQueryParams(HithinkOptionSingleCodeQueryParams):
    """Daily OHLCV bars for one option contract."""

    start_date: str | None = Field(default=None, description="Start date (YYYY-MM-DD); paired with end_date.")
    end_date: str | None = Field(default=None, description="End date (YYYY-MM-DD); paired with start_date.")
    start: int | None = Field(default=None, description="Optional raw start ms timestamp.")
    end: int | None = Field(default=None, description="Optional raw end ms timestamp.")
    time_period: Literal["day_1"] = Field(default="day_1", description="Public API supports 'day_1'.")


def _options_daily_params(query: HithinkOptionsDailyQueryParams) -> dict[str, Any]:
    params: dict[str, Any] = {"thscode": query.thscode, "time_period": query.time_period}
    start_ms = (
        query.start if query.start is not None else (date_to_start_ms(query.start_date) if query.start_date else None)
    )
    end_ms = query.end if query.end is not None else (date_to_end_ms(query.end_date) if query.end_date else None)
    if (start_ms is None) != (end_ms is None):
        raise HithinkParameterError("start and end (or start_date and end_date) must be provided together")
    if start_ms is not None and end_ms is not None:
        if start_ms > end_ms:
            raise HithinkParameterError("start must not exceed end")
        params["start"] = start_ms
        params["end"] = end_ms
    return params


class HithinkOptionsDailyFetcher(HithinkEndpointFetcher[HithinkOptionsDailyQueryParams, HithinkRecordData]):
    endpoint_path = "/api/options/prices/daily"
    items_mode = "item"
    param_builder = staticmethod(_options_daily_params)

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkOptionsDailyQueryParams:
        return HithinkOptionsDailyQueryParams(**params)


class HithinkOptionsIntradayQueryParams(HithinkOptionSingleCodeQueryParams):
    """Intraday series for one option contract."""

    session: Literal["pre_market", "intraday", "post_market"] = Field(default="intraday", description="Market session.")
    trade_date: str | None = Field(default="0", description="Public API supports '0' (current trading day).")


class HithinkOptionsIntradayFetcher(HithinkEndpointFetcher[HithinkOptionsIntradayQueryParams, HithinkRecordData]):
    endpoint_path = "/api/options/prices/intraday"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkOptionsIntradayQueryParams:
        return HithinkOptionsIntradayQueryParams(**params)


class HithinkOptionsSessionTimelineFetcher(
    HithinkEndpointFetcher[HithinkOptionSingleCodeQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/options/calendar/session-timeline"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkOptionSingleCodeQueryParams:
        return HithinkOptionSingleCodeQueryParams(**params)


OPTIONS_EXCLUSIVE_FETCHERS: dict[str, type[Fetcher]] = {
    "HithinkOptionsVarieties": HithinkOptionsVarietiesFetcher,
    "HithinkOptionsContracts": HithinkOptionsContractsFetcher,
    "HithinkOptionsContractDetail": HithinkOptionsContractDetailFetcher,
    "HithinkOptionsDaily": HithinkOptionsDailyFetcher,
    "HithinkOptionsIntraday": HithinkOptionsIntradayFetcher,
    "HithinkOptionsSessionTimeline": HithinkOptionsSessionTimelineFetcher,
}
