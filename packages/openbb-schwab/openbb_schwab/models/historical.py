"""Schwab US equity price history (``openbb_schwab.historical``)."""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.equity_historical import (
    EquityHistoricalQueryParams,
)
from pydantic import Field, field_validator, model_validator

from .. import source as schwab_source
from ..intraday import market_today, warn_if_last_bar_partial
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

#: Interval -> default lookback window (days) when no ``start_date`` is given
#: (official provider style: a bounded default request instead of an unbounded
#: one the service would silently cap). Finer bars get a shorter window because
#: Schwab caps a response at 40,000 candles.
DEFAULT_LOOKBACK_DAYS: dict[str, int] = {
    "1m": 5,
    "5m": 10,
    "10m": 15,
    "15m": 15,
    "30m": 30,
    "1d": 90,
    "1w": 365,
    "1M": 1095,
}

assert set(DEFAULT_LOOKBACK_DAYS) == SUPPORTED_INTERVALS  # every interval needs a default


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

    @field_validator("symbol", mode="before")
    @classmethod
    def _symbol_must_be_a_string(cls, value: Any) -> Any:
        """Reject non-string symbols with one actionable hint.

        The inherited ``to_upper`` validator runs ``v.upper()`` blindly, so a
        pure-digit CLI argument (OpenBB CLI ``ast.literal_eval`` turns
        ``--symbol 123`` into ``int``) would surface as a raw ``AttributeError``
        or worse, a silent ``bool`` coercion — not a validation error. The
        guard runs first: ``bool`` is an ``int`` subclass and must not pose as
        a ticker either. A valid string still reaches ``to_upper`` (the
        standard uppercase normalization) unchanged.
        """
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a string; in OpenBB CLI wrap pure digits as --symbol '\"123\"' or use --batch"
            )
        return value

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
        updated = dict(params)
        if updated.get("start_date") is None:
            interval = updated.get("interval") or "1d"
            if isinstance(interval, str) and interval in DEFAULT_LOOKBACK_DAYS:
                anchor = _lookback_anchor(updated.get("end_date"))
                # An unparseable end_date skips the default so Pydantic reports
                # the bad value instead of a default one masking it.
                if anchor is not None:
                    updated["start_date"] = anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
        return SchwabHistoricalQueryParams(**updated)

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
        del kwargs
        rows = [SchwabHistoricalData.model_validate(row) for row in data]
        # The row stays data; the caller is told the newest bar is still forming
        # during the regular session. The warning is the official channel, so
        # metadata stays exactly {"returned": n}.
        warn_if_last_bar_partial(query.symbol, rows)
        return AnnotatedResult(result=rows, metadata={"returned": len(rows)})


def _lookback_anchor(end_date: Any) -> date_type | None:
    """The day the default lookback counts back from.

    An explicit ``end_date`` wins (so a historical window keeps its own right
    edge); otherwise the ET trading day is the anchor. ``None`` means the value
    cannot be read as a date and the default must be skipped.
    """
    if end_date is None:
        return market_today()
    if isinstance(end_date, datetime):
        return end_date.date()
    if isinstance(end_date, date_type):
        return end_date
    try:
        return date_type.fromisoformat(str(end_date)[:10])
    except ValueError:
        return None


def _as_date(value: Any) -> date_type | None:
    if value is None or isinstance(value, date_type):
        return value
    return date_type.fromisoformat(str(value)[:10])
