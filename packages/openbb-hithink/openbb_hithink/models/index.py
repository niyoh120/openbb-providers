"""Official OpenBB V5 ``openbb-index`` standard-model fetchers backed by HiThink REST API."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.available_indices import (
    AvailableIndicesData as StandardAvailableIndicesData,
)
from openbb_core.provider.standard_models.available_indices import (
    AvailableIndicesQueryParams as StandardAvailableIndicesQueryParams,
)
from openbb_core.provider.standard_models.index_constituents import (
    IndexConstituentsData as StandardIndexConstituentsData,
)
from openbb_core.provider.standard_models.index_constituents import (
    IndexConstituentsQueryParams as StandardIndexConstituentsQueryParams,
)
from openbb_core.provider.standard_models.index_historical import (
    IndexHistoricalData as StandardIndexHistoricalData,
)
from openbb_core.provider.standard_models.index_historical import (
    IndexHistoricalQueryParams as StandardIndexHistoricalQueryParams,
)
from openbb_core.provider.standard_models.index_snapshots import (
    IndexSnapshotsData as StandardIndexSnapshotsData,
)
from openbb_core.provider.standard_models.index_snapshots import (
    IndexSnapshotsQueryParams as StandardIndexSnapshotsQueryParams,
)
from pydantic import Field, field_validator

from ..symbols import (
    ms_to_shanghai_date,
    normalize_thscode,
    normalize_thscodes,
    optional_float,
    optional_int,
    optional_percent,
    resolve_ms_window,
)
from ..transport import EnvelopeResult, fetch_hithink
from .base import extract_envelope_metadata, extract_records

DEFAULT_INDEX_SNAPSHOT_SYMBOLS = "000001.SH,399001.SZ,399006.SZ,000300.SH,000905.SH"


# --------------------------------------------------------------------------- #
# 13. index.available -> GET /api/a-share-index/catalog/ths-index-list
# --------------------------------------------------------------------------- #


class HithinkAvailableIndicesQueryParams(StandardAvailableIndicesQueryParams):
    """HiThink index / sector catalog by tag."""

    tag: Literal["cn_concept", "region", "tszs", "industry"] = Field(
        default="cn_concept",
        description="HiThink index tag: 'cn_concept', 'industry', 'region', or 'tszs'.",
    )


class HithinkAvailableIndicesData(StandardAvailableIndicesData):
    """HiThink index / sector directory entry."""


class HithinkAvailableIndicesFetcher(Fetcher[HithinkAvailableIndicesQueryParams, HithinkAvailableIndicesData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkAvailableIndicesQueryParams:
        return HithinkAvailableIndicesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkAvailableIndicesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        return await fetch_hithink(
            "/api/a-share-index/catalog/ths-index-list",
            {"tag": query.tag},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkAvailableIndicesQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkAvailableIndicesData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share-index/catalog/ths-index-list")
        records = [
            HithinkAvailableIndicesData.model_validate(
                {
                    **row,
                    "symbol": str(row.get("thscode")),
                    "name": row.get("name"),
                    "currency": "CNY",
                    "tag": query.tag,
                    "source": "hithink",
                }
            )
            for row in rows
            if row.get("thscode")
        ]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"tag": query.tag, "returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 14. index.constituents -> GET /api/a-share-index/constituents/ths-stock-list
# --------------------------------------------------------------------------- #


class HithinkIndexConstituentsQueryParams(StandardIndexConstituentsQueryParams):
    """Constituent stocks of one HiThink or standard A-share index."""

    @field_validator("symbol", mode="before")
    @classmethod
    def validate_symbol(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="symbol")


class HithinkIndexConstituentsData(StandardIndexConstituentsData):
    """Index constituent stock row."""


class HithinkIndexConstituentsFetcher(Fetcher[HithinkIndexConstituentsQueryParams, HithinkIndexConstituentsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkIndexConstituentsQueryParams:
        return HithinkIndexConstituentsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkIndexConstituentsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        return await fetch_hithink(
            "/api/a-share-index/constituents/ths-stock-list",
            {"thscode": query.symbol},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkIndexConstituentsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkIndexConstituentsData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share-index/constituents/ths-stock-list")
        records = [
            HithinkIndexConstituentsData.model_validate(
                {
                    **row,
                    "symbol": str(row.get("thscode")),
                    "name": row.get("name"),
                    "index_symbol": query.symbol,
                    "source": "hithink",
                }
            )
            for row in rows
            if row.get("thscode")
        ]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"index_symbol": query.symbol, "returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 15. index.snapshots -> GET /api/a-share-index/prices/snapshot
# --------------------------------------------------------------------------- #


class HithinkIndexSnapshotsQueryParams(StandardIndexSnapshotsQueryParams):
    """Latest snapshots for one or more A-share / HiThink indices."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    symbol: str | None = Field(
        default=None,
        description="Comma-separated index thscodes (default: major CN indices 000001.SH,399001.SZ,...).",
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def validate_symbol(cls, value: Any) -> str | None:
        if value is None:
            return None
        return ",".join(normalize_thscodes(value, field_name="symbol"))


class HithinkIndexSnapshotsData(StandardIndexSnapshotsData):
    """Index snapshot row."""


class HithinkIndexSnapshotsFetcher(Fetcher[HithinkIndexSnapshotsQueryParams, HithinkIndexSnapshotsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkIndexSnapshotsQueryParams:
        return HithinkIndexSnapshotsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkIndexSnapshotsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        thscodes = query.symbol or DEFAULT_INDEX_SNAPSHOT_SYMBOLS
        return await fetch_hithink(
            "/api/a-share-index/prices/snapshot",
            {"thscodes": thscodes},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkIndexSnapshotsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkIndexSnapshotsData]]:
        del query, kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share-index/prices/snapshot")
        records = [
            HithinkIndexSnapshotsData.model_validate(
                {
                    **row,
                    "symbol": str(row.get("thscode")),
                    "name": row.get("name"),
                    "currency": "CNY",
                    "price": optional_float(row.get("last_price")),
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
            for row in rows
            if row.get("thscode")
        ]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 16. index.price.historical -> GET /api/a-share-index/prices/historical
# --------------------------------------------------------------------------- #


class HithinkIndexHistoricalQueryParams(StandardIndexHistoricalQueryParams):
    """Historical daily K-line bars for one A-share / HiThink index (up to 5 years)."""

    interval: Literal["1d"] = Field(default="1d", description="Daily bars only ('1d').")

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="symbol")


class HithinkIndexHistoricalData(StandardIndexHistoricalData):
    """Index daily OHLCV bar."""


class HithinkIndexHistoricalFetcher(Fetcher[HithinkIndexHistoricalQueryParams, HithinkIndexHistoricalData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkIndexHistoricalQueryParams:
        return HithinkIndexHistoricalQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkIndexHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        start_ms, end_ms = resolve_ms_window(query.start_date, query.end_date, default_days=365, max_years=5)
        return await fetch_hithink(
            "/api/a-share-index/prices/historical",
            {
                "thscode": query.symbol,
                "interval": query.interval,
                "start": start_ms,
                "end": end_ms,
            },
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkIndexHistoricalQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkIndexHistoricalData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/a-share-index/prices/historical")
        records: list[HithinkIndexHistoricalData] = []
        for row in rows:
            bar_date = ms_to_shanghai_date(row.get("date_ms"))
            if bar_date is None:
                continue
            records.append(
                HithinkIndexHistoricalData.model_validate(
                    {
                        "date": bar_date,
                        "symbol": query.symbol,
                        "open": optional_float(row.get("open_price")),
                        "high": optional_float(row.get("high_price")),
                        "low": optional_float(row.get("low_price")),
                        "close": optional_float(row.get("close_price")),
                        "volume": optional_int(row.get("volume")),
                        "amount": optional_float(row.get("turnover")),
                        "source": "hithink",
                    }
                )
            )
        records.sort(key=lambda item: item.date)
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )
