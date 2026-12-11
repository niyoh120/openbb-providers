"""Schwab US equity price history (``openbb_schwab.historical``)."""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.equity_historical import (
    EquityHistoricalQueryParams,
)
from pydantic import Field, model_validator

from .. import source as schwab_source
from ..source import SUPPORTED_INTERVALS, PriceRequest

#: The service's whitelist; 60m is intentionally absent (Schwab serves no
#: hourly candles, so the request is rejected instead of failing upstream).
Interval = Literal["1m", "5m", "10m", "15m", "30m", "1d", "1w", "1M"]

#: Schwab only serves split-adjusted candles; ``None`` resolves to
#: ``DEFAULT_ADJUSTMENT`` so OpenBB core's merged ``ExtraParams`` default stays
#: ``None`` across providers and explicit requests for other modes are rejected.
Adjustment = Literal["splits_only"]
DEFAULT_ADJUSTMENT: Adjustment = "splits_only"

assert set(Interval.__args__) == SUPPORTED_INTERVALS  # keep the two lists in sync


class SchwabHistoricalQueryParams(EquityHistoricalQueryParams):
    """Price-history query: symbol, interval and optional closed date window."""

    interval: Interval = Field(default="1d", description="Bar interval.")
    adjustment: Adjustment | None = Field(
        default=None,
        description="Price adjustment: Schwab only serves split-adjusted ('splits_only', default) bars.",
    )
    extended: bool = Field(
        default=False,
        description="Include pre/post-market bars for intraday intervals (ignored for daily+ bars).",
    )

    @model_validator(mode="after")
    def validate_range(self) -> SchwabHistoricalQueryParams:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        if self.adjustment is None:
            self.adjustment = DEFAULT_ADJUSTMENT
        return self


class SchwabHistoricalData(Data):
    """One daily or intraday OHLCV bar.

    Every price cell is optional on purpose: Schwab can answer a valid bar
    whose ``open`` (or any other price) is missing, and the row must survive
    with ``null`` instead of failing the whole command. A ``0`` close is data;
    only an absent cell is ``null``.
    """

    date: date_type | datetime = Field(description="Bar timestamp.")
    symbol: str | None = Field(default=None)
    open: float | None = Field(default=None, description="Open price (null when the upstream has none).")
    high: float | None = Field(default=None)
    low: float | None = Field(default=None)
    close: float | None = Field(default=None)
    volume: float | None = Field(default=None)
    source: str = Field(default="schwab", description="Data source.")


class SchwabHistoricalFetcher(Fetcher[SchwabHistoricalQueryParams, list[SchwabHistoricalData]]):
    """Fetch price history from the local schwab-api service."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> SchwabHistoricalQueryParams:
        return SchwabHistoricalQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: SchwabHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        source = schwab_source.get_source(credentials) if credentials else schwab_source.get_source()
        request = PriceRequest(
            symbol=query.symbol,
            interval=query.interval,
            start_date=_as_date(query.start_date),
            end_date=_as_date(query.end_date),
            extended=query.extended,
        )
        return await source.fetch_price(request)

    @staticmethod
    def transform_data(
        query: SchwabHistoricalQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[SchwabHistoricalData]]:
        del query, kwargs
        rows = [SchwabHistoricalData.model_validate(row) for row in data]
        return AnnotatedResult(result=rows, metadata={"returned": len(rows)})


def _as_date(value: Any) -> date_type | None:
    if value is None or isinstance(value, date_type):
        return value
    return date_type.fromisoformat(str(value)[:10])
