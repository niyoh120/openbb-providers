"""Schwab US equity, ETF and index price history (``openbb_schwab.historical``).

One upstream read serves all three standard models: ``EquityHistorical``
(``equity.price.historical``), ``EtfHistorical`` (``etf.historical``) and
``IndexHistorical`` (``index.price.historical``) share the same
``fetch_price`` candles (live-verified on the ``$``-prefixed index wire
symbols), the same interval/adjustment contract, the same per-interval
default lookback and the same partial-bar warning; only the query/data base
classes (hence the OpenBB route each one registers) differ.
"""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.equity_historical import (
    EquityHistoricalData,
    EquityHistoricalQueryParams,
)
from openbb_core.provider.standard_models.etf_historical import (
    EtfHistoricalData,
    EtfHistoricalQueryParams,
)
from openbb_core.provider.standard_models.index_historical import (
    IndexHistoricalData,
    IndexHistoricalQueryParams,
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
        """Reject non-string and blank symbols with actionable hints.

        The inherited ``to_upper`` validator runs ``v.upper()`` blindly, so a
        pure-digit CLI argument (OpenBB CLI ``ast.literal_eval`` turns
        ``--symbol 123`` into ``int``) would surface as a raw ``AttributeError``
        or worse, a silent ``bool`` coercion — not a validation error. The
        guard runs first: ``bool`` is an ``int`` subclass and must not pose as
        a ticker either, and a blank string (``""``/``"   "``) dials an empty
        upstream symbol instead of failing at validation. A valid string still
        reaches ``to_upper`` (the standard uppercase normalization) unchanged.
        """
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a string; in OpenBB CLI wrap pure digits as --symbol '\"123\"' or use --batch"
            )
        if not value.strip():
            raise ValueError("symbol must contain a ticker")
        return value

    @model_validator(mode="after")
    def validate_range(self) -> SchwabHistoricalQueryParams:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        if self.adjustment is None:
            self.adjustment = DEFAULT_ADJUSTMENT
        return self


class SchwabHistoricalData(EquityHistoricalData):
    """One daily or intraday OHLCV bar.

    Every price cell is optional on purpose: Schwab can answer a valid bar
    whose ``open`` (or any other price) is missing, and the row must survive
    with ``null`` instead of failing the whole command. A ``0`` close is data;
    only an absent cell is ``null``. Re-declaring ``date`` keeps the standard
    (and inherited) ``date_validate`` validator: ISO strings with a time part
    parse as datetimes, bare strings/dates as dates, and the already-typed
    ``date``/``datetime`` bars this source produces pass through unchanged —
    so the partial-bar warning and window clipping keep working.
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
        return await source.fetch_price(_price_request(query))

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


def _price_request(query: Any) -> PriceRequest:
    """One upstream read request from any of the three historical queries.

    The equity/ETF/index query models declare the same ``symbol``/
    ``interval``/window/``extended`` fields, so one builder serves all three
    fetchers; the source applies the wire-symbol normalization itself.
    """
    return PriceRequest(
        symbol=query.symbol,
        interval=query.interval,
        start_date=_as_date(query.start_date),
        end_date=_as_date(query.end_date),
        extended=query.extended,
    )


# --------------------------------------------------------------------------- #
# EtfHistorical (etf.historical --provider schwab) &
# IndexHistorical (index.price.historical --provider schwab)
#
# Both ride the exact upstream contract of the equity read above: one
# ``fetch_price`` request per query, the same interval/adjustment/extended
# fields, the same per-interval default lookback and the same partial-bar
# warning. Only the standard base classes differ (hence the OpenBB route each
# fetcher registers), and the data classes re-declare the nullable cells the
# standard models would enforce as required positive prices.
# --------------------------------------------------------------------------- #


class SchwabEtfHistoricalQueryParams(EtfHistoricalQueryParams):
    """ETF price-history query: identical contract to the equity query."""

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
        """The equity query's guard (non-string and blank input, 0 requests)."""
        return SchwabHistoricalQueryParams._symbol_must_be_a_string(value)

    @model_validator(mode="after")
    def validate_range(self) -> SchwabEtfHistoricalQueryParams:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        if self.adjustment is None:
            self.adjustment = DEFAULT_ADJUSTMENT
        return self


class SchwabEtfHistoricalData(EtfHistoricalData):
    """One ETF OHLCV bar.

    The standard ``EtfHistoricalData`` types ``open``/``high``/``low``/
    ``close`` as required ``PositiveFloat`` and ``volume`` as a nullable
    ``NonNegativeInt``; both are re-declared nullable here because Schwab can
    answer a valid bar with missing (``null``) or ``0`` cells (index-adjacent
    feeds and pre-market candles included) and the row must survive. The
    standard's inherited ``date_validate`` keeps accepting ``date``/
    ``datetime`` objects untouched.
    """

    date: date_type | datetime = Field(description="Bar timestamp.")
    symbol: str | None = Field(default=None)
    open: float | None = Field(default=None, description="Open price (null when the upstream has none).")
    high: float | None = Field(default=None)
    low: float | None = Field(default=None)
    close: float | None = Field(default=None)
    volume: float | None = Field(default=None)
    source: str = Field(default="schwab", description="Data source.")


class SchwabEtfHistoricalFetcher(Fetcher[SchwabEtfHistoricalQueryParams, list[SchwabEtfHistoricalData]]):
    """Fetch ETF price history (the equity candles, under ``etf.historical``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> SchwabEtfHistoricalQueryParams:
        updated = dict(params)
        if updated.get("start_date") is None:
            interval = updated.get("interval") or "1d"
            if isinstance(interval, str) and interval in DEFAULT_LOOKBACK_DAYS:
                anchor = _lookback_anchor(updated.get("end_date"))
                # An unparseable end_date skips the default so Pydantic reports
                # the bad value instead of a default one masking it.
                if anchor is not None:
                    updated["start_date"] = anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
        return SchwabEtfHistoricalQueryParams(**updated)

    @staticmethod
    async def aextract_data(
        query: SchwabEtfHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        source = schwab_source.get_source(credentials) if credentials else schwab_source.get_source()
        return await source.fetch_price(_price_request(query))

    @staticmethod
    def transform_data(
        query: SchwabEtfHistoricalQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[SchwabEtfHistoricalData]]:
        del kwargs
        rows = [SchwabEtfHistoricalData.model_validate(row) for row in data]
        warn_if_last_bar_partial(query.symbol, rows)
        return AnnotatedResult(result=rows, metadata={"returned": len(rows)})


class SchwabIndexHistoricalQueryParams(IndexHistoricalQueryParams):
    """Index price-history query: identical contract to the equity query."""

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
        """The equity query's guard (non-string and blank input, 0 requests)."""
        return SchwabHistoricalQueryParams._symbol_must_be_a_string(value)

    @model_validator(mode="after")
    def validate_range(self) -> SchwabIndexHistoricalQueryParams:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        if self.adjustment is None:
            self.adjustment = DEFAULT_ADJUSTMENT
        return self


class SchwabIndexHistoricalData(IndexHistoricalData):
    """One index OHLCV bar.

    The standard's OHLC cells are already nullable ``float`` here (indices
    have no mandatory positive prices), but ``volume`` is re-declared as
    ``float | None`` because Schwab prints index volume (when it prints one at
    all) as a plain number on the candle feed; ``symbol`` and the
    ``source="schwab"`` stamp ride along like the sibling models.
    """

    date: date_type | datetime = Field(description="Bar timestamp.")
    symbol: str | None = Field(default=None)
    open: float | None = Field(default=None, description="Open level (null when the upstream has none).")
    high: float | None = Field(default=None)
    low: float | None = Field(default=None)
    close: float | None = Field(default=None)
    volume: float | None = Field(default=None)
    source: str = Field(default="schwab", description="Data source.")


class SchwabIndexHistoricalFetcher(Fetcher[SchwabIndexHistoricalQueryParams, list[SchwabIndexHistoricalData]]):
    """Fetch index price history (the equity candles, under ``index.price.historical``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> SchwabIndexHistoricalQueryParams:
        updated = dict(params)
        if updated.get("start_date") is None:
            interval = updated.get("interval") or "1d"
            if isinstance(interval, str) and interval in DEFAULT_LOOKBACK_DAYS:
                anchor = _lookback_anchor(updated.get("end_date"))
                if anchor is not None:
                    updated["start_date"] = anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
        return SchwabIndexHistoricalQueryParams(**updated)

    @staticmethod
    async def aextract_data(
        query: SchwabIndexHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        source = schwab_source.get_source(credentials) if credentials else schwab_source.get_source()
        return await source.fetch_price(_price_request(query))

    @staticmethod
    def transform_data(
        query: SchwabIndexHistoricalQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[SchwabIndexHistoricalData]]:
        del kwargs
        rows = [SchwabIndexHistoricalData.model_validate(row) for row in data]
        warn_if_last_bar_partial(query.symbol, rows)
        return AnnotatedResult(result=rows, metadata={"returned": len(rows)})
