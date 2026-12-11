"""HiThink exclusive news & announcement interpretation endpoints (hithink.news.*)."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, field_validator

from ..symbols import normalize_a_share_symbol
from .base import HithinkEndpointFetcher, HithinkRecordData
from .news import FlashTagId


class HithinkNewsArticleDetailQueryParams(QueryParams):
    """News article detail by encoded_seq."""

    client_type: Literal["WEB", "WEB_ENCRYPTED", "PC", "PC_LIST"] = Field(
        default="WEB", description="Client type enum."
    )
    encoded_seq: str = Field(
        description="Encrypted article identifier (from flash encoded_url filename without .shtml)."
    )


class HithinkNewsArticleDetailFetcher(HithinkEndpointFetcher[HithinkNewsArticleDetailQueryParams, HithinkRecordData]):
    endpoint_path = "/api/news/article/detail"
    items_mode = "object"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkNewsArticleDetailQueryParams:
        return HithinkNewsArticleDetailQueryParams(**params)


class HithinkNewsTopicsQueryParams(QueryParams):
    """Hot in-depth financial topics list."""

    tab_id: int = Field(description="Hot topic channel ID.")
    cursor: str | None = Field(default=None, description="Opaque pagination cursor.")
    limit: int = Field(default=10, ge=1, le=10, description="Items per page (1-10).")
    important_only: bool = Field(default=False, description="Only return important topics.")


class HithinkNewsTopicsFetcher(HithinkEndpointFetcher[HithinkNewsTopicsQueryParams, HithinkRecordData]):
    endpoint_path = "/api/news/topic/hot-list"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkNewsTopicsQueryParams:
        return HithinkNewsTopicsQueryParams(**params)


class HithinkNewsAnomalyAnalysisQueryParams(QueryParams):
    """Date-range anomaly interpretation news."""

    begin_date: str = Field(description="Start date (YYYY-MM-DD).")
    end_date: str = Field(description="End date (YYYY-MM-DD).")
    thscode: str | None = Field(default=None, description="Optional thscode filter.")


class HithinkNewsAnomalyAnalysisFetcher(
    HithinkEndpointFetcher[HithinkNewsAnomalyAnalysisQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/news/anomaly/analysis"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkNewsAnomalyAnalysisQueryParams:
        return HithinkNewsAnomalyAnalysisQueryParams(**params)


class HithinkNewsFlashRefreshQueryParams(QueryParams):
    """Incremental refresh of flash news newer than (seq, create_time_ms)."""

    tag_id: FlashTagId = Field(default=21103, description="Flash news channel ID.")
    seq: str = Field(description="Latest known flash seq decimal string.")
    create_time_ms: int = Field(description="Creation timestamp in ms (divisible by 1000) of the latest known flash.")


class HithinkNewsFlashRefreshFetcher(HithinkEndpointFetcher[HithinkNewsFlashRefreshQueryParams, HithinkRecordData]):
    endpoint_path = "/api/news/flash/refresh"
    items_mode = "items"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkNewsFlashRefreshQueryParams:
        return HithinkNewsFlashRefreshQueryParams(**params)


class HithinkNewsNoticeListQueryParams(QueryParams):
    """Per-stock announcement list (returns seq for notice_detail)."""

    thscode: str = Field(description="Full A-share thscode (e.g. '300033.SZ').")
    ctime: str = Field(default="0", description="Opaque cursor ('0' for first screen; pass next_ctime).")
    limit: int = Field(default=20, ge=1, le=100, description="Items per page (1-100).")
    classify: str = Field(default="all", description="Notice classification (default 'all').")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="thscode")


class HithinkNewsNoticeListFetcher(HithinkEndpointFetcher[HithinkNewsNoticeListQueryParams, HithinkRecordData]):
    endpoint_path = "/api/news/notice/list"
    items_mode = "items"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkNewsNoticeListQueryParams:
        return HithinkNewsNoticeListQueryParams(**params)


class HithinkNewsNoticeDetailQueryParams(QueryParams):
    """Announcement detail and structured interpretation by seq."""

    seq: str = Field(description="Notice sequence identifier from notice_list / equity.fundamental.filings.")


class HithinkNewsNoticeDetailFetcher(HithinkEndpointFetcher[HithinkNewsNoticeDetailQueryParams, HithinkRecordData]):
    endpoint_path = "/api/news/notice/detail"
    items_mode = "object"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkNewsNoticeDetailQueryParams:
        return HithinkNewsNoticeDetailQueryParams(**params)


NEWS_EXCLUSIVE_FETCHERS: dict[str, type[Fetcher]] = {
    "HithinkNewsArticleDetail": HithinkNewsArticleDetailFetcher,
    "HithinkNewsTopics": HithinkNewsTopicsFetcher,
    "HithinkNewsAnomalyAnalysis": HithinkNewsAnomalyAnalysisFetcher,
    "HithinkNewsFlashRefresh": HithinkNewsFlashRefreshFetcher,
    "HithinkNewsNoticeList": HithinkNewsNoticeListFetcher,
    "HithinkNewsNoticeDetail": HithinkNewsNoticeDetailFetcher,
}
