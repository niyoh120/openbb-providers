"""Official OpenBB V5 ``openbb-derivatives`` futures standard-model fetchers backed by HiThink REST API."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.futures_historical import (
    FuturesHistoricalData as StandardFuturesHistoricalData,
)
from openbb_core.provider.standard_models.futures_historical import (
    FuturesHistoricalQueryParams as StandardFuturesHistoricalQueryParams,
)
from openbb_core.provider.standard_models.futures_info import (
    FuturesInfoData as StandardFuturesInfoData,
)
from openbb_core.provider.standard_models.futures_info import (
    FuturesInfoQueryParams as StandardFuturesInfoQueryParams,
)
from openbb_core.provider.standard_models.futures_instruments import (
    FuturesInstrumentsData as StandardFuturesInstrumentsData,
)
from openbb_core.provider.standard_models.futures_instruments import (
    FuturesInstrumentsQueryParams as StandardFuturesInstrumentsQueryParams,
)
from pydantic import Field, field_validator

from ..errors import HithinkParameterError
from ..symbols import (
    date_to_end_ms,
    date_to_start_ms,
    ms_to_shanghai_date,
    normalize_thscode,
    optional_float,
    optional_int,
)
from ..transport import EnvelopeResult, fetch_hithink
from .base import extract_envelope_metadata, extract_records

# --------------------------------------------------------------------------- #
# 22. derivatives.futures.instruments -> GET /api/futures/varieties/list
# --------------------------------------------------------------------------- #


class HithinkFuturesInstrumentsQueryParams(StandardFuturesInstrumentsQueryParams):
    """Domestic futures varieties directory."""


class HithinkFuturesInstrumentsData(StandardFuturesInstrumentsData):
    """Domestic futures variety entry."""


class HithinkFuturesInstrumentsFetcher(Fetcher[HithinkFuturesInstrumentsQueryParams, HithinkFuturesInstrumentsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesInstrumentsQueryParams:
        return HithinkFuturesInstrumentsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkFuturesInstrumentsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del query, kwargs
        return await fetch_hithink("/api/futures/varieties/list", credentials=credentials)

    @staticmethod
    def transform_data(
        query: HithinkFuturesInstrumentsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkFuturesInstrumentsData]]:
        del query, kwargs
        rows = extract_records(data, items_mode="item", path="/api/futures/varieties/list")
        records = [
            HithinkFuturesInstrumentsData.model_validate(
                {
                    **row,
                    "symbol": row.get("main_contract_thscode") or row.get("variety_code"),
                    "source": "hithink",
                }
            )
            for row in rows
        ]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 23. derivatives.futures.info -> GET /api/futures/contracts/detail
# --------------------------------------------------------------------------- #


class HithinkFuturesInfoQueryParams(StandardFuturesInfoQueryParams):
    """Single futures contract reference detail."""

    symbol: str = Field(description="Full futures contract thscode (e.g. 'CU2601.SHF').")

    @field_validator("symbol", mode="before")
    @classmethod
    def validate_symbol(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="symbol")


class HithinkFuturesInfoData(StandardFuturesInfoData):
    """Futures contract detail row."""


class HithinkFuturesInfoFetcher(Fetcher[HithinkFuturesInfoQueryParams, HithinkFuturesInfoData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesInfoQueryParams:
        return HithinkFuturesInfoQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkFuturesInfoQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        return await fetch_hithink(
            "/api/futures/contracts/detail",
            {"thscode": query.symbol},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkFuturesInfoQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkFuturesInfoData]]:
        del kwargs
        rows = extract_records(data, items_mode="object", path="/api/futures/contracts/detail")
        records = [
            HithinkFuturesInfoData.model_validate(
                {
                    **row,
                    "symbol": str(row.get("thscode") or query.symbol),
                    "source": "hithink",
                }
            )
            for row in rows
        ]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 24. derivatives.futures.historical -> GET /api/futures/prices/daily
# --------------------------------------------------------------------------- #


class HithinkFuturesHistoricalQueryParams(StandardFuturesHistoricalQueryParams):
    """Daily OHLCV bars for one futures contract or commodity index."""

    interval: Literal["1d"] = Field(default="1d", description="Public API supports daily bars only ('1d').")

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="symbol")


class HithinkFuturesHistoricalData(StandardFuturesHistoricalData):
    """Futures daily OHLCV + open_interest bar."""

    close: float | None = Field(default=None, description="Closing price.")


class HithinkFuturesHistoricalFetcher(Fetcher[HithinkFuturesHistoricalQueryParams, HithinkFuturesHistoricalData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkFuturesHistoricalQueryParams:
        return HithinkFuturesHistoricalQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkFuturesHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        if (query.start_date is None) != (query.end_date is None):
            raise HithinkParameterError(
                "start_date and end_date must be provided together (or omit both for latest 100 bars)"
            )
        params: dict[str, Any] = {
            "thscode": query.symbol,
            "time_period": "day_1",
        }
        if query.start_date is not None and query.end_date is not None:
            if query.start_date > query.end_date:
                raise HithinkParameterError("start_date must not come after end_date")
            params["start"] = date_to_start_ms(query.start_date)
            params["end"] = date_to_end_ms(query.end_date)
        return await fetch_hithink("/api/futures/prices/daily", params, credentials=credentials)

    @staticmethod
    def transform_data(
        query: HithinkFuturesHistoricalQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkFuturesHistoricalData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/futures/prices/daily")
        records: list[HithinkFuturesHistoricalData] = []
        for row in rows:
            bar_date = ms_to_shanghai_date(row.get("timestamp"))
            if bar_date is None:
                continue
            records.append(
                HithinkFuturesHistoricalData.model_validate(
                    {
                        "date": bar_date,
                        "open": optional_float(row.get("open_price")),
                        "high": optional_float(row.get("high_price")),
                        "low": optional_float(row.get("low_price")),
                        "close": optional_float(row.get("close_price")),
                        "volume": optional_int(row.get("volume")),
                        "amount": optional_float(row.get("turnover")),
                        "open_interest": optional_float(row.get("open_interest")),
                        "symbol": query.symbol,
                        "source": "hithink",
                    }
                )
            )
        records.sort(key=lambda item: item.date)
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )
