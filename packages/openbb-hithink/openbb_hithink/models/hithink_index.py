"""HiThink exclusive index reverse-lookup endpoint (hithink.index.*)."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, field_validator

from ..symbols import normalize_a_share_symbols
from .base import HithinkEndpointFetcher, HithinkRecordData


class HithinkIndexByStockQueryParams(QueryParams):
    """Reverse-lookup HiThink concepts/industries/regions belonging to given A-share stocks."""

    __json_schema_extra__ = {"thscode": {"multiple_items_allowed": True}}

    thscode: str = Field(description="1-100 comma-separated A-share thscodes (e.g. '000713.SZ,600519.SH').")
    type: Literal["cn_concept", "industry", "region", "tszs"] | None = Field(
        default=None, description="Optional index category filter."
    )

    @field_validator("thscode", mode="before")
    @classmethod
    def _val_codes(cls, value: Any) -> str:
        return ",".join(normalize_a_share_symbols(value, max_count=100, field_name="thscode"))


class HithinkIndexByStockFetcher(HithinkEndpointFetcher[HithinkIndexByStockQueryParams, HithinkRecordData]):
    endpoint_path = "/api/a-share-index/constituents/ths-index-list-by-stock"
    items_mode = "item"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkIndexByStockQueryParams:
        return HithinkIndexByStockQueryParams(**params)


INDEX_EXCLUSIVE_FETCHERS: dict[str, type[Fetcher]] = {
    "HithinkIndexByStock": HithinkIndexByStockFetcher,
}
