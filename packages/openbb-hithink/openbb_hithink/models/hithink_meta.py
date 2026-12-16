"""HiThink exclusive metadata & trading calendar endpoints (hithink.meta.*)."""

from __future__ import annotations

from typing import Any

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, field_validator

from ..errors import HithinkParameterError
from ..symbols import parse_date_input, require_string_query
from .base import HithinkEndpointFetcher, HithinkRecordData


class HithinkTickersListQueryParams(QueryParams):
    """Paginated cross-asset ticker directory (GET /api/meta/tickers/list)."""

    __json_schema_extra__ = {"asset_type": {"multiple_items_allowed": True}}

    asset_type: str | None = Field(
        default=None,
        description=(
            "Optional comma-separated asset_type values: a-share, a-share-index, fund-otc, "
            "fund-etf, fund-lof, fund-reits, forex, futures, futures-commodity-index, options."
        ),
    )
    limit: int | None = Field(default=1000, ge=1, le=10000, description="Page size (1-10000).")
    offset: int | None = Field(default=0, ge=0, description="Pagination offset (>= 0).")


class HithinkTickersListFetcher(HithinkEndpointFetcher[HithinkTickersListQueryParams, HithinkRecordData]):
    endpoint_path = "/api/meta/tickers/list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkTickersListQueryParams:
        return HithinkTickersListQueryParams(**params)


class HithinkTickersSearchQueryParams(QueryParams):
    """Cross-asset ticker search by code or name (GET /api/meta/tickers/search)."""

    __json_schema_extra__ = {"asset_type": {"multiple_items_allowed": True}}

    q: str = Field(description="Search keyword (name, ticker, or thscode).")
    asset_type: str | None = Field(default=None, description="Optional comma-separated asset_type filter.")
    limit: int | None = Field(default=20, ge=1, le=200, description="Maximum items returned.")

    @field_validator("q", mode="before")
    @classmethod
    def _q_string(cls, value: Any) -> Any:
        """Reject non-string keywords with the CLI pure-digit quoting hint."""
        return require_string_query(value, field_name="q")


class HithinkTickersSearchFetcher(HithinkEndpointFetcher[HithinkTickersSearchQueryParams, HithinkRecordData]):
    endpoint_path = "/api/meta/tickers/search"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkTickersSearchQueryParams:
        return HithinkTickersSearchQueryParams(**params)


class HithinkTradingDaysQueryParams(QueryParams):
    """A-share trading calendar (GET /api/a-share/calendar/trading-days)."""

    start_date: str | None = Field(
        default=None,
        description="Start date (YYYYMMDD or YYYY-MM-DD); paired with end_date (omit both for past 1 year).",
    )
    end_date: str | None = Field(
        default=None,
        description="End date (YYYYMMDD or YYYY-MM-DD); paired with start_date (max 10 years).",
    )


def _trading_days_params(query: HithinkTradingDaysQueryParams) -> dict[str, Any]:
    if (query.start_date is None) != (query.end_date is None):
        raise HithinkParameterError("start_date and end_date must be provided together")
    if query.start_date is None or query.end_date is None:
        return {}
    s_day = parse_date_input(query.start_date)
    e_day = parse_date_input(query.end_date)
    if s_day > e_day:
        raise HithinkParameterError("start_date must not come after end_date")
    return {"start_date": s_day.strftime("%Y%m%d"), "end_date": e_day.strftime("%Y%m%d")}


class HithinkTradingDaysFetcher(HithinkEndpointFetcher[HithinkTradingDaysQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/calendar/trading-days"
    items_mode = "item"
    param_builder = staticmethod(_trading_days_params)

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkTradingDaysQueryParams:
        return HithinkTradingDaysQueryParams(**params)


META_FETCHERS: dict[str, type[Fetcher]] = {
    "HithinkTickersList": HithinkTickersListFetcher,
    "HithinkTickersSearch": HithinkTickersSearchFetcher,
    "HithinkTradingDays": HithinkTradingDaysFetcher,
}
