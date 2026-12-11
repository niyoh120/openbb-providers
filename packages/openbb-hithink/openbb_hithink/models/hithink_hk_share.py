"""HiThink exclusive HK IPO endpoints (hithink.hk_share.*)."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field

from .base import HithinkEndpointFetcher, HithinkRecordData


class HithinkHkIpoApplicationsQueryParams(QueryParams):
    """HK IPO filing / application list."""

    page: int = Field(default=1, ge=1, description="Page number (>= 1).")


class HithinkHkIpoApplicationsFetcher(HithinkEndpointFetcher[HithinkHkIpoApplicationsQueryParams, HithinkRecordData]):
    endpoint_path = "/api/hk-share/ipo/application-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkHkIpoApplicationsQueryParams:
        return HithinkHkIpoApplicationsQueryParams(**params)


class HithinkHkIpoCalendarQueryParams(QueryParams):
    """HK IPO subscription and awaiting-listing calendar."""

    status: Literal["subscribable", "awaiting_listing"] = Field(
        default="subscribable", description="HK IPO stage: 'subscribable' or 'awaiting_listing'."
    )


class HithinkHkIpoCalendarFetcher(HithinkEndpointFetcher[HithinkHkIpoCalendarQueryParams, HithinkRecordData]):
    endpoint_path = "/api/hk-share/ipo/calendar-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkHkIpoCalendarQueryParams:
        return HithinkHkIpoCalendarQueryParams(**params)


class HithinkHkIpoDetailQueryParams(QueryParams):
    """HK IPO issue detail by issue_code."""

    issue_code: str = Field(min_length=1, max_length=32, description="HK IPO issue_code from calendar_list.")


class HithinkHkIpoDetailFetcher(HithinkEndpointFetcher[HithinkHkIpoDetailQueryParams, HithinkRecordData]):
    endpoint_path = "/api/hk-share/ipo/issue-detail"
    items_mode = "object"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkHkIpoDetailQueryParams:
        return HithinkHkIpoDetailQueryParams(**params)


HK_SHARE_FETCHERS: dict[str, type[Fetcher]] = {
    "HithinkHkIpoApplications": HithinkHkIpoApplicationsFetcher,
    "HithinkHkIpoCalendar": HithinkHkIpoCalendarFetcher,
    "HithinkHkIpoDetail": HithinkHkIpoDetailFetcher,
}
