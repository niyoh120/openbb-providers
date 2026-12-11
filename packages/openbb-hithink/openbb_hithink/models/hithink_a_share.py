"""HiThink exclusive A-share special data, auction & corporate actions endpoints (hithink.a_share.*)."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, field_validator

from ..symbols import (
    date_to_start_ms,
    normalize_a_share_symbol,
    normalize_a_share_symbols,
    parse_date_input,
)
from ..transport import EnvelopeResult
from .base import HithinkEndpointFetcher, HithinkRecordData, extract_envelope_metadata, extract_records

# --- Corporate actions raw adjustment-factors event stream ---


class HithinkAdjustmentFactorsQueryParams(QueryParams):
    """Raw A-share corporate-action adjustment factor event stream."""

    thscode: str = Field(description="Single A-share thscode (e.g. '600519.SH').")
    start_date: str | None = Field(default=None, description="Optional start date (YYYY-MM-DD).")
    end_date: str | None = Field(default=None, description="Optional end date (YYYY-MM-DD).")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="thscode")


def _adj_factor_params(query: HithinkAdjustmentFactorsQueryParams) -> dict[str, Any]:
    params: dict[str, Any] = {"thscode": query.thscode}
    if query.start_date is not None:
        params["from"] = parse_date_input(query.start_date).isoformat()
    if query.end_date is not None:
        params["to"] = parse_date_input(query.end_date).isoformat()
    return params


class HithinkAdjustmentFactorsFetcher(HithinkEndpointFetcher[HithinkAdjustmentFactorsQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/corporate-actions/adjustment-factors"
    items_mode = "item"
    param_builder = staticmethod(_adj_factor_params)

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkAdjustmentFactorsQueryParams:
        return HithinkAdjustmentFactorsQueryParams(**params)


# --- Auction ---


class HithinkAuctionSnapshotQueryParams(QueryParams):
    """A-share call auction snapshot (up to 100 thscodes)."""

    __json_schema_extra__ = {"thscodes": {"multiple_items_allowed": True}}

    thscodes: str = Field(description="Comma-separated A-share thscodes (1-100).")
    stage: Literal["live", "final"] = Field(default="final", description="Auction stage: 'live' or 'final'.")

    @field_validator("thscodes", mode="before")
    @classmethod
    def _val_codes(cls, value: Any) -> str:
        return ",".join(normalize_a_share_symbols(value, max_count=100, field_name="thscodes"))


class HithinkAuctionSnapshotFetcher(HithinkEndpointFetcher[HithinkAuctionSnapshotQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/auction/snapshot"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkAuctionSnapshotQueryParams:
        return HithinkAuctionSnapshotQueryParams(**params)


class HithinkAuctionBenchmarkQueryParams(QueryParams):
    """Short-term auction benchmark snapshot."""

    date: str | None = Field(default=None, description="Trade date (YYYY-MM-DD); defaults to Asia/Shanghai today.")


class HithinkAuctionBenchmarkFetcher(HithinkEndpointFetcher[HithinkAuctionBenchmarkQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/auction/short-term-benchmark"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkAuctionBenchmarkQueryParams:
        return HithinkAuctionBenchmarkQueryParams(**params)


class HithinkAuctionOpportunitiesQueryParams(QueryParams):
    """Call auction stock opportunities screener."""

    __json_schema_extra__ = {
        "warn_types": {"multiple_items_allowed": True},
        "thscodes": {"multiple_items_allowed": True},
    }

    date: str | None = Field(default=None, description="Trade date (YYYY-MM-DD).")
    warn_types: str | None = Field(default=None, description="Comma-separated opportunity type codes (68710..68727).")
    market: Literal["a_share", "sh_sz_main", "sh_a", "sz_a", "gem", "star"] = Field(
        default="a_share", description="Market scope."
    )
    exclude_st: bool = Field(default=False, description="Exclude ST stocks.")
    thscodes: str | None = Field(default=None, description="Optional comma-separated A-share thscodes (max 50).")
    sort_by: Literal["warn_time", "warn_type"] = Field(default="warn_time", description="Sort field.")
    sort_order: Literal["desc", "asc"] = Field(default="desc", description="Sort direction.")
    page: int = Field(default=1, ge=1, description="Page number (>= 1).")
    size: int = Field(default=20, ge=1, le=20, description="Page size (1-20).")

    @field_validator("thscodes", mode="before")
    @classmethod
    def _val_codes(cls, value: Any) -> str | None:
        if value is None:
            return None
        return ",".join(normalize_a_share_symbols(value, max_count=50, field_name="thscodes"))


class HithinkAuctionOpportunitiesFetcher(
    HithinkEndpointFetcher[HithinkAuctionOpportunitiesQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/a-share/special-data/auction-stock-opportunities"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkAuctionOpportunitiesQueryParams:
        return HithinkAuctionOpportunitiesQueryParams(**params)


class HithinkEmptyQueryParams(QueryParams):
    """Parameterless HiThink query."""


class HithinkAuctionOpportunityDatesFetcher(HithinkEndpointFetcher[HithinkEmptyQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/auction-opportunity-dates"
    items_key = "dates"
    scalar_field = "date"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEmptyQueryParams:
        return HithinkEmptyQueryParams(**params)


# --- Limit-up / Limit-down / Limit-break / Ladder / Statistics ---


def _pool_params(query: Any) -> dict[str, Any]:
    out = query.model_dump(exclude_none=True)
    raw_date = out.pop("date", None)
    if raw_date is not None and "date_ms" not in out:
        out["date_ms"] = date_to_start_ms(raw_date)
    return out


class HithinkLimitUpPoolQueryParams(QueryParams):
    """A-share limit-up stock pool."""

    date: str | None = Field(default=None, description="Trade date (YYYY-MM-DD), converted to Asia/Shanghai 00:00 ms.")
    date_ms: int | None = Field(
        default=None, description="Optional raw Unix ms timestamp (overrides date if both set)."
    )
    page: int = Field(default=1, ge=1, description="Page number (>= 1).")
    size: int = Field(default=50, ge=1, le=200, description="Page size (1-200).")
    sort_field: Literal["last_price", "continue_day_cnt", "seal_money", "limit_up_time"] = Field(
        default="last_price", description="Sort field."
    )
    sort_dir: Literal["asc", "desc"] = Field(default="desc", description="Sort direction.")


class HithinkLimitUpPoolFetcher(HithinkEndpointFetcher[HithinkLimitUpPoolQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/limit-up-pool"
    items_mode = "item"
    param_builder = staticmethod(_pool_params)

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkLimitUpPoolQueryParams:
        return HithinkLimitUpPoolQueryParams(**params)


class HithinkLimitDownPoolQueryParams(QueryParams):
    """A-share limit-down stock pool."""

    date: str | None = Field(default=None, description="Trade date (YYYY-MM-DD).")
    date_ms: int | None = Field(default=None, description="Optional raw Unix ms timestamp.")
    page: int = Field(default=1, ge=1, description="Page number (>= 1).")
    size: int = Field(default=50, ge=1, le=200, description="Page size (1-200).")
    sort_field: Literal[
        "last_limit_time", "first_limit_time", "last_price", "price_change_ratio_pct", "turnover_ratio_pct"
    ] = Field(default="last_limit_time", description="Sort field.")
    sort_dir: Literal["asc", "desc"] = Field(default="desc", description="Sort direction.")


class HithinkLimitDownPoolFetcher(HithinkEndpointFetcher[HithinkLimitDownPoolQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/limit-down-pool"
    items_mode = "item"
    param_builder = staticmethod(_pool_params)

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkLimitDownPoolQueryParams:
        return HithinkLimitDownPoolQueryParams(**params)


class HithinkLimitBreakPoolQueryParams(QueryParams):
    """A-share limit-up break (炸板) stock pool."""

    date: str | None = Field(default=None, description="Trade date (YYYY-MM-DD).")
    date_ms: int | None = Field(default=None, description="Optional raw Unix ms timestamp.")
    page: int = Field(default=1, ge=1, description="Page number (>= 1).")
    size: int = Field(default=50, ge=1, le=200, description="Page size (1-200).")
    sort_field: Literal["price_change_ratio_pct", "open_times", "last_price", "turnover_ratio_pct", "turnover"] = Field(
        default="price_change_ratio_pct", description="Sort field."
    )
    sort_dir: Literal["asc", "desc"] = Field(default="desc", description="Sort direction.")


class HithinkLimitBreakPoolFetcher(HithinkEndpointFetcher[HithinkLimitBreakPoolQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/limit-break-pool"
    items_mode = "item"
    param_builder = staticmethod(_pool_params)

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkLimitBreakPoolQueryParams:
        return HithinkLimitBreakPoolQueryParams(**params)


class HithinkLimitUpLadderFetcher(HithinkEndpointFetcher[HithinkEmptyQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/limit-up-ladder"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEmptyQueryParams:
        return HithinkEmptyQueryParams(**params)


class HithinkLimitUpStatisticsQueryParams(QueryParams):
    """A-share limit-up strength and board promotion statistics."""

    date: str | None = Field(default=None, description="Trade date (YYYY-MM-DD); omit for latest trading day.")


class HithinkLimitUpStatisticsFetcher(HithinkEndpointFetcher[HithinkLimitUpStatisticsQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/limit-up-statistics"
    items_mode = "object"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkLimitUpStatisticsQueryParams:
        return HithinkLimitUpStatisticsQueryParams(**params)


# --- Hot stock rankings ---


class HithinkHotListQueryParams(QueryParams):
    """HiThink hot stock or skyrocket ranking."""

    period: Literal["day", "hour"] = Field(default="day", description="Ranking period: 'day' or 'hour'.")
    limit: int = Field(default=30, ge=1, le=100, description="Number of entries (1-100).")


class HithinkHotStockListFetcher(HithinkEndpointFetcher[HithinkHotListQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/hot-stock-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkHotListQueryParams:
        return HithinkHotListQueryParams(**params)


class HithinkSkyrocketListFetcher(HithinkEndpointFetcher[HithinkHotListQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/skyrocket-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkHotListQueryParams:
        return HithinkHotListQueryParams(**params)


class HithinkHotStockHistoryQueryParams(QueryParams):
    """Historical hot stock ranking for one calendar day."""

    date: str = Field(description="Target date (YYYY-MM-DD, within 1 year).")


class HithinkHotStockHistoryFetcher(HithinkEndpointFetcher[HithinkHotStockHistoryQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/hot-stock-list-history"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkHotStockHistoryQueryParams:
        return HithinkHotStockHistoryQueryParams(**params)


class HithinkHotStockRankTrendQueryParams(QueryParams):
    """Single-stock hot-rank trend over a date range."""

    thscode: str = Field(description="Single A-share thscode (e.g. '300034.SZ').")
    start_date: str = Field(description="Start date (YYYY-MM-DD).")
    end_date: str = Field(description="End date (YYYY-MM-DD).")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="thscode")


class HithinkHotStockRankTrendFetcher(HithinkEndpointFetcher[HithinkHotStockRankTrendQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/hot-stock-rank-trend"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkHotStockRankTrendQueryParams:
        return HithinkHotStockRankTrendQueryParams(**params)


# --- Dragon-Tiger list (龙虎榜) ---


class HithinkDragonTigerListQueryParams(QueryParams):
    """A-share dragon-tiger list (all / org / hot_money)."""

    board_type: Literal["all", "org", "hot_money"] = Field(default="all", description="Board type.")
    date: str | None = Field(default=None, description="Trade date (YYYY-MM-DD); omit for latest trading day.")


class HithinkDragonTigerListFetcher(HithinkEndpointFetcher[HithinkDragonTigerListQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/dragon-tiger-list"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkDragonTigerListQueryParams:
        return HithinkDragonTigerListQueryParams(**params)

    @classmethod
    def transform_data(
        cls,
        query: HithinkDragonTigerListQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkRecordData]]:
        del kwargs
        board_type = (
            data.data.get("board_type")
            if isinstance(data.data, dict) and data.data.get("board_type")
            else query.board_type
        )
        list_key = "hot_money_items" if board_type == "hot_money" else "stock_items"
        rows = extract_records(data, items_key=list_key, path=cls.endpoint_path)
        records = [HithinkRecordData.model_validate({**row, "source": "hithink"}) for row in rows]
        meta = extract_envelope_metadata(data, extra={"board_type": board_type, "returned": len(records)})
        return AnnotatedResult(result=records, metadata=meta)


class HithinkDragonTigerInstitutionQueryParams(QueryParams):
    """Per-stock institutional seat trading details on dragon-tiger list."""

    thscode: str = Field(description="Single A-share thscode.")
    date: str | None = Field(default=None, description="Trade date (YYYY-MM-DD).")
    range_days: Literal[1, 3] | None = Field(default=None, description="Window length: 1 or 3 days.")

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_code(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="thscode")


class HithinkDragonTigerInstitutionFetcher(
    HithinkEndpointFetcher[HithinkDragonTigerInstitutionQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/a-share/special-data/dragon-tiger-stock-institution"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkDragonTigerInstitutionQueryParams:
        return HithinkDragonTigerInstitutionQueryParams(**params)


class HithinkDragonTigerDeptRecordQueryParams(QueryParams):
    """Brokerage department profile & representative record."""

    department_id: str = Field(description="Brokerage department ID.")


class HithinkDragonTigerDeptRecordFetcher(
    HithinkEndpointFetcher[HithinkDragonTigerDeptRecordQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/a-share/special-data/dragon-tiger-department-classic-record"
    items_mode = "auto"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkDragonTigerDeptRecordQueryParams:
        return HithinkDragonTigerDeptRecordQueryParams(**params)


class HithinkDragonTigerDeptHistoryQueryParams(QueryParams):
    """Brokerage department historical dragon-tiger appearances."""

    department_id: str = Field(description="Brokerage department ID.")
    page: int = Field(default=1, ge=1, description="Page number (>= 1).")
    size: int = Field(default=30, ge=1, le=30, description="Page size (1-30).")
    min_net_buy_amount: Literal[5000000, 30000000, 50000000, 100000000] | None = Field(
        default=None, description="Minimum net buy amount bucket in CNY."
    )
    sort_field: Literal["trade_date", "change_ratio", "net_buy_amount"] = Field(
        default="trade_date", description="Sort field."
    )
    sort_dir: Literal["asc", "desc"] = Field(default="desc", description="Sort direction.")


class HithinkDragonTigerDeptHistoryFetcher(
    HithinkEndpointFetcher[HithinkDragonTigerDeptHistoryQueryParams, HithinkRecordData]
):
    endpoint_path = "/api/a-share/special-data/dragon-tiger-department-history"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkDragonTigerDeptHistoryQueryParams:
        return HithinkDragonTigerDeptHistoryQueryParams(**params)


# --- Abnormal monitor & anomaly analysis ---


class HithinkAbnormalMonitorQueryParams(QueryParams):
    """Severe abnormal fluctuation & key surveillance stock list."""

    state: Literal["current", "history"] = Field(default="current", description="'current' or 'history'.")
    page: int = Field(default=1, ge=1, description="Page number (>= 1).")
    size: int = Field(default=30, ge=1, le=30, description="Page size (1-30).")


class HithinkAbnormalMonitorFetcher(HithinkEndpointFetcher[HithinkAbnormalMonitorQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/abnormal-monitor-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkAbnormalMonitorQueryParams:
        return HithinkAbnormalMonitorQueryParams(**params)


class HithinkAnomalyListQueryParams(QueryParams):
    """A-share intraday anomaly reason list."""

    __json_schema_extra__ = {"tag_codes": {"multiple_items_allowed": True}}

    tag_codes: str | None = Field(
        default=None,
        description=(
            "Optional comma-separated tags: LIMIT_UP, LIMIT_DOWN, SHARP_RISE, SHARP_FALL, RAPID_RALLY, RAPID_DECLINE."
        ),
    )


class HithinkAnomalyListFetcher(HithinkEndpointFetcher[HithinkAnomalyListQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/anomaly-analysis-list"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkAnomalyListQueryParams:
        return HithinkAnomalyListQueryParams(**params)


class HithinkAnomalyStockQueryParams(QueryParams):
    """Per-stock intraday anomaly reasons (up to 50 thscodes)."""

    __json_schema_extra__ = {"thscodes": {"multiple_items_allowed": True}}

    thscodes: str = Field(description="Comma-separated A-share thscodes (max 50).")

    @field_validator("thscodes", mode="before")
    @classmethod
    def _val_codes(cls, value: Any) -> str:
        return ",".join(normalize_a_share_symbols(value, max_count=50, field_name="thscodes"))


class HithinkAnomalyStockFetcher(HithinkEndpointFetcher[HithinkAnomalyStockQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share/special-data/anomaly-analysis-stock"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkAnomalyStockQueryParams:
        return HithinkAnomalyStockQueryParams(**params)


A_SHARE_FETCHERS: dict[str, type[Fetcher]] = {
    "HithinkAdjustmentFactors": HithinkAdjustmentFactorsFetcher,
    "HithinkAuctionSnapshot": HithinkAuctionSnapshotFetcher,
    "HithinkAuctionBenchmark": HithinkAuctionBenchmarkFetcher,
    "HithinkAuctionOpportunities": HithinkAuctionOpportunitiesFetcher,
    "HithinkAuctionOpportunityDates": HithinkAuctionOpportunityDatesFetcher,
    "HithinkLimitUpPool": HithinkLimitUpPoolFetcher,
    "HithinkLimitDownPool": HithinkLimitDownPoolFetcher,
    "HithinkLimitBreakPool": HithinkLimitBreakPoolFetcher,
    "HithinkLimitUpLadder": HithinkLimitUpLadderFetcher,
    "HithinkLimitUpStatistics": HithinkLimitUpStatisticsFetcher,
    "HithinkHotStockList": HithinkHotStockListFetcher,
    "HithinkHotStockHistory": HithinkHotStockHistoryFetcher,
    "HithinkHotStockRankTrend": HithinkHotStockRankTrendFetcher,
    "HithinkSkyrocketList": HithinkSkyrocketListFetcher,
    "HithinkDragonTigerList": HithinkDragonTigerListFetcher,
    "HithinkDragonTigerInstitution": HithinkDragonTigerInstitutionFetcher,
    "HithinkDragonTigerDeptRecord": HithinkDragonTigerDeptRecordFetcher,
    "HithinkDragonTigerDeptHistory": HithinkDragonTigerDeptHistoryFetcher,
    "HithinkAbnormalMonitor": HithinkAbnormalMonitorFetcher,
    "HithinkAnomalyList": HithinkAnomalyListFetcher,
    "HithinkAnomalyStock": HithinkAnomalyStockFetcher,
}
