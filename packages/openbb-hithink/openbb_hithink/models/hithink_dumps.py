"""HiThink exclusive Market Dumps presigned Parquet download URL endpoints (hithink.dumps.*)."""

from __future__ import annotations

from typing import Any

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams

from .base import HithinkEndpointFetcher, HithinkRecordData


class HithinkDumpQueryParams(QueryParams):
    """Parameterless presigned Parquet URL request."""


class HithinkDumpDailyKFetcher(HithinkEndpointFetcher[HithinkDumpQueryParams, HithinkRecordData]):
    endpoint_path = "/api/dump/market-dumps/daily-k/download-url"
    items_mode = "object"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkDumpQueryParams:
        return HithinkDumpQueryParams(**params)


class HithinkDumpDailyK10dFetcher(HithinkEndpointFetcher[HithinkDumpQueryParams, HithinkRecordData]):
    endpoint_path = "/api/dump/market-dumps/daily-k-10d/download-url"
    items_mode = "object"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkDumpQueryParams:
        return HithinkDumpQueryParams(**params)


class HithinkDumpAdjustmentFactorsFetcher(HithinkEndpointFetcher[HithinkDumpQueryParams, HithinkRecordData]):
    endpoint_path = "/api/dump/market-dumps/adjustment-factors/download-url"
    items_mode = "object"

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkDumpQueryParams:
        return HithinkDumpQueryParams(**params)


DUMPS_FETCHERS: dict[str, type[Fetcher]] = {
    "HithinkDumpDailyK": HithinkDumpDailyKFetcher,
    "HithinkDumpDailyK10d": HithinkDumpDailyK10dFetcher,
    "HithinkDumpAdjustmentFactors": HithinkDumpAdjustmentFactorsFetcher,
}
