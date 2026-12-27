"""OpenBB provider wiring for the TDX single-source package.

Standard-model identity: the fetchers register under the shared official
standard-model keys (``EquityQuote`` / ``EquityHistorical`` /
``EquitySearch`` / ``EtfHistorical`` / ``IndexHistorical`` /
``FuturesHistorical``), so the shared official commands answer with
``--provider tdx``. Query params subclass the official standard models:

- ``symbol`` stays a **string only** (the CLI's ``ast.literal_eval`` turns a
  bare number into an int): the subclass replaces the standard's ``to_upper``
  validator with the spelled-form check so a non-string fails the parameter
  layer before any request.
- ``interval`` re-declares this source's verified set (``1m``…``1M``, case
  sensitive; the service accepts no aliases).
- Data rows subclass the official ``EquityQuoteData`` /
  ``EquityHistoricalData``: OHLC cells are re-declared nullable (a missing
  price keeps the bar), and the extra ``amount``/``symbol``/``source``
  columns ride the standard ``Data`` ``extra="allow"`` config. Dotted US
  class shares (``BRK.B``) are rejected by the adapter before any request
  (the service's code truncation would mis-address them) — original
  coverage intact.

Fetchers turn upstream rows into OpenBB standard models; the quote fetcher
maps a valid empty upstream answer (EmptyResponseError) to ``[]`` and drops
identifier-only snapshots. Rows carry ``source="tdx"``.

Defaults and intraday honesty: ``transform_query`` fills a per-interval default
``start_date`` when the caller passes none (``DEFAULT_LOOKBACK_DAYS``, counted
back from ``end_date`` or from the symbol's exchange date), and
``transform_data`` raises the official ``OpenBBWarning`` when the newest bar
belongs to a session that is still running or when the service truncated the
kline window at its 20000-bar cap (see :mod:`openbb_tdx.intraday`).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from openbb_core.provider.standard_models.equity_historical import (
    EquityHistoricalData as StandardEquityHistoricalData,
)
from openbb_core.provider.standard_models.equity_historical import (
    EquityHistoricalQueryParams as StandardEquityHistoricalQueryParams,
)
from openbb_core.provider.standard_models.equity_quote import (
    EquityQuoteData as StandardEquityQuoteData,
)
from openbb_core.provider.standard_models.equity_quote import (
    EquityQuoteQueryParams as StandardEquityQuoteQueryParams,
)
from openbb_core.provider.standard_models.equity_search import (
    EquitySearchData as StandardEquitySearchData,
)
from openbb_core.provider.standard_models.equity_search import (
    EquitySearchQueryParams as StandardEquitySearchQueryParams,
)
from openbb_core.provider.standard_models.etf_historical import (
    EtfHistoricalData as StandardEtfHistoricalData,
)
from openbb_core.provider.standard_models.etf_historical import (
    EtfHistoricalQueryParams as StandardEtfHistoricalQueryParams,
)
from openbb_core.provider.standard_models.futures_historical import (
    FuturesHistoricalData as StandardFuturesHistoricalData,
)
from openbb_core.provider.standard_models.futures_historical import (
    FuturesHistoricalQueryParams as StandardFuturesHistoricalQueryParams,
)
from openbb_core.provider.standard_models.index_historical import (
    IndexHistoricalData as StandardIndexHistoricalData,
)
from openbb_core.provider.standard_models.index_historical import (
    IndexHistoricalQueryParams as StandardIndexHistoricalQueryParams,
)
from pydantic import Field, field_validator, model_validator

from .adapter import (
    EmptyResponseError,
    KlineWindow,
    TdxUpstream,
    infer_market,
    require_futures_exchange,
)
from .config import tdx_settings
from .intraday import market_today, warn_if_last_bar_partial, warn_if_window_truncated
from .symbols_contract import query_or_error, symbol_or_error


class TdxQuoteQueryParams(StandardEquityQuoteQueryParams):
    """TDX equity quote query (standard ``symbol`` field, string-only)."""

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings with the spelled-form hint."""
        symbol = symbol_or_error(value)
        return symbol.upper()


class TdxQuoteData(StandardEquityQuoteData):
    """TDX equity quote snapshot (official standard fields; null = missing cell)."""


#: Verified adjustment modes; ``None`` resolves to ``DEFAULT_ADJUSTMENT`` so
#: OpenBB core's merged ``ExtraParams`` default stays ``None`` across providers.
Adjustment = Literal["splits_and_dividends", "unadjusted"]
DEFAULT_ADJUSTMENT: Adjustment = "splits_and_dividends"


#: Default ``start_date`` lookback per interval (days), used when the caller
#: gives no ``start_date``: one page of history per granularity instead of one
#: fixed 700-bar window (which would be a decade of weekly/monthly bars).
DEFAULT_LOOKBACK_DAYS: dict[str, int] = {
    "1m": 5,
    "5m": 10,
    "15m": 15,
    "30m": 30,
    "60m": 60,
    "1d": 90,
    "1w": 365,
    "1M": 1095,
}


def _as_date(value: Any) -> date | None:
    """Best-effort ``date`` from a query value; ``None`` when it cannot be read."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


def _default_lookback_anchor(params: dict[str, Any]) -> date | None:
    """Date the default ``start_date`` counts back from.

    An explicit ``end_date`` wins; an unreadable one skips the default entirely
    so the parameter layer reports it. Otherwise the anchor is the request
    symbol's exchange date (a US symbol counts back from New York's today, so a
    request after Beijing midnight keeps the session the caller is watching).
    """
    end_date = params.get("end_date")
    if end_date is not None:
        return _as_date(end_date)
    symbol = params.get("symbol")
    return market_today(symbol if isinstance(symbol, str) else None)


class TdxHistoricalQueryParams(StandardEquityHistoricalQueryParams):
    """TDX historical price query."""

    interval: Literal["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1M"] = Field(
        default="1d", description="Price interval."
    )
    adjustment: Adjustment | None = Field(
        default=None,
        description=(
            "Price adjustment: 'splits_and_dividends' (forward/qfq, default) or "
            "'unadjusted'. Indices have no corporate actions and always fetch raw levels."
        ),
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings with the spelled-form hint."""
        symbol = symbol_or_error(value)
        return symbol.upper()

    @model_validator(mode="after")
    def validate_range(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        if self.adjustment is None:
            self.adjustment = DEFAULT_ADJUSTMENT
        return self


class TdxHistoricalData(StandardEquityHistoricalData):
    """TDX historical price bar; a null OHLC cell keeps the rest of the row."""

    open: float | None = Field(default=None, description="Open price (null when the upstream has none).")
    high: float | None = Field(default=None, description="High price (null when the upstream has none).")
    low: float | None = Field(default=None, description="Low price (null when the upstream has none).")
    close: float | None = Field(default=None, description="Close price (null when the upstream has none).")
    volume: float | None = Field(default=None, description="Traded volume (units declared per market).")
    amount: float | None = Field(default=None, description="Traded amount (this source's extra column).")
    symbol: str | None = Field(default=None, description="Requested symbol (this source's extra column).")
    source: str | None = Field(default=None, description="Selected data source (this source's extra column).")


def _upstream(credentials: dict[str, str] | None = None) -> TdxUpstream:
    settings = tdx_settings(credentials)
    adapter = TdxUpstream(settings.base_url, settings.api_key)
    if adapter._config_error is None and not adapter.enabled:
        raise ValueError("tdx is disabled or lacks configuration (set TDX_API_BASE_URL)")
    return adapter


def quote_has_market_data(record: dict[str, Any]) -> bool:
    """True when the quote carries at least one non-identifier, non-null value.

    A record holding only identifiers is an empty upstream snapshot (observed
    on tdx: row exists, every price field null); it must read as "no data".
    """
    identifier_fields = frozenset({"symbol", "name", "source", "exchange", "type", "expiration", "currency"})
    return any(key not in identifier_fields and value is not None for key, value in record.items())


class TdxQuoteFetcher(Fetcher[TdxQuoteQueryParams, list[TdxQuoteData]]):
    """Fetcher for single-source TDX quotes (shared ``EquityQuote`` model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TdxQuoteQueryParams:
        return TdxQuoteQueryParams(**params)

    @staticmethod
    async def aextract_data(query: TdxQuoteQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        try:
            row = await _upstream(credentials).fetch_quote(query.symbol)
        except EmptyResponseError:
            return []
        return [row] if quote_has_market_data(row) else []

    @staticmethod
    def transform_data(query: TdxQuoteQueryParams, data: list[dict[str, Any]], **kwargs) -> list[TdxQuoteData]:
        del query, kwargs
        return [TdxQuoteData.model_validate(row) for row in data]


class TdxHistoricalFetcher(Fetcher[TdxHistoricalQueryParams, list[TdxHistoricalData]]):
    """Fetcher for single-source TDX historical bars (shared ``EquityHistorical`` model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TdxHistoricalQueryParams:
        updated = dict(params)
        if updated.get("start_date") is None:
            interval = updated.get("interval") or "1d"
            if isinstance(interval, str) and interval in DEFAULT_LOOKBACK_DAYS:
                anchor = _default_lookback_anchor(updated)
                if anchor is not None:
                    updated["start_date"] = anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
        return TdxHistoricalQueryParams(**updated)

    @staticmethod
    async def aextract_data(query: TdxHistoricalQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        return await _upstream(credentials).fetch_price(
            query.symbol,
            infer_market(query.symbol),
            query.interval,
            start_date=query.start_date,
            end_date=query.end_date,
            adjustment=query.adjustment or DEFAULT_ADJUSTMENT,
        )

    @staticmethod
    def transform_data(
        query: TdxHistoricalQueryParams, data: KlineWindow, **kwargs
    ) -> AnnotatedResult[list[TdxHistoricalData]]:
        del kwargs
        rows = [TdxHistoricalData.model_validate(row) for row in data.rows]
        warn_if_last_bar_partial(query.symbol, rows)
        warn_if_window_truncated(data)
        return AnnotatedResult(result=rows)


# --------------------------------------------------------------------- #
# EquitySearch (equity.search --provider tdx)
# --------------------------------------------------------------------- #


class TdxEquitySearchQueryParams(StandardEquitySearchQueryParams):
    """TDX equity search query (standard ``query``/``is_symbol`` fields)."""

    @field_validator("query", mode="before")
    @classmethod
    def _query_string(cls, value: Any) -> Any:
        """Reject non-string queries with the CLI pure-digit quoting hint."""
        return query_or_error(value, field_name="query")


class TdxEquitySearchData(StandardEquitySearchData):
    """TDX equity search hit (this source's extra columns ride ``extra="allow"``)."""

    exchange: str | None = Field(default=None, description="Exchange short code (XSHG/XSHE/HK/HKGEM/US).")
    type: str | None = Field(default=None, description="Instrument type (this source reports none).")
    source: str | None = Field(default=None, description="Selected data source.")


class TdxEquitySearchFetcher(Fetcher[TdxEquitySearchQueryParams, list[TdxEquitySearchData]]):
    """Fetcher for single-source TDX equity search (shared ``EquitySearch`` model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TdxEquitySearchQueryParams:
        return TdxEquitySearchQueryParams(**params)

    @staticmethod
    async def aextract_data(query: TdxEquitySearchQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del kwargs
        return await _upstream(credentials).fetch_equity_search(query.query, query.is_symbol)

    @staticmethod
    def transform_data(
        query: TdxEquitySearchQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> AnnotatedResult[list[TdxEquitySearchData]]:
        del query, kwargs
        records = [TdxEquitySearchData.model_validate(row) for row in data]
        metadata: dict[str, Any] = {"returned": len(records)}
        return AnnotatedResult(result=records, metadata=metadata)


# --------------------------------------------------------------------- #
# EtfHistorical (etf.historical --provider tdx)
# --------------------------------------------------------------------- #


class TdxEtfHistoricalQueryParams(StandardEtfHistoricalQueryParams):
    """TDX ETF historical price query (same interval/adjustment contract as equities)."""

    interval: Literal["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1M"] = Field(
        default="1d", description="Price interval."
    )
    adjustment: Adjustment | None = Field(
        default=None,
        description=(
            "Price adjustment: 'splits_and_dividends' (forward/qfq, default) or "
            "'unadjusted'. Index/ETF identities without corporate actions still accept both."
        ),
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings with the spelled-form hint."""
        symbol = symbol_or_error(value)
        return symbol.upper()

    @model_validator(mode="after")
    def validate_range(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        if self.adjustment is None:
            self.adjustment = DEFAULT_ADJUSTMENT
        return self


class TdxEtfHistoricalData(StandardEtfHistoricalData):
    """TDX ETF historical price bar (nullable OHLC/volume keep partial rows)."""

    open: float | None = Field(default=None, description="Open price (null when the upstream has none).")
    high: float | None = Field(default=None, description="High price (null when the upstream has none).")
    low: float | None = Field(default=None, description="Low price (null when the upstream has none).")
    close: float | None = Field(default=None, description="Close price (null when the upstream has none).")
    volume: float | None = Field(default=None, description="Traded volume (units declared per market).")
    amount: float | None = Field(default=None, description="Traded amount (this source's extra column).")
    symbol: str | None = Field(default=None, description="Requested symbol (this source's extra column).")
    source: str | None = Field(default=None, description="Selected data source (this source's extra column).")


class TdxEtfHistoricalFetcher(Fetcher[TdxEtfHistoricalQueryParams, list[TdxEtfHistoricalData]]):
    """Fetcher for single-source TDX ETF historical bars (shared ``EtfHistorical`` model).

    ETFs trade like equities on TDX, so the per-interval default ``start_date``
    lookback and the partial-session warning apply unchanged.
    """

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TdxEtfHistoricalQueryParams:
        updated = dict(params)
        if updated.get("start_date") is None:
            interval = updated.get("interval") or "1d"
            if isinstance(interval, str) and interval in DEFAULT_LOOKBACK_DAYS:
                anchor = _default_lookback_anchor(updated)
                if anchor is not None:
                    updated["start_date"] = anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
        return TdxEtfHistoricalQueryParams(**updated)

    @staticmethod
    async def aextract_data(query: TdxEtfHistoricalQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        return await _upstream(credentials).fetch_price(
            query.symbol,
            infer_market(query.symbol),
            query.interval,
            start_date=query.start_date,
            end_date=query.end_date,
            adjustment=query.adjustment or DEFAULT_ADJUSTMENT,
        )

    @staticmethod
    def transform_data(
        query: TdxEtfHistoricalQueryParams, data: KlineWindow, **kwargs
    ) -> AnnotatedResult[list[TdxEtfHistoricalData]]:
        del kwargs
        rows = [TdxEtfHistoricalData.model_validate(row) for row in data.rows]
        warn_if_last_bar_partial(query.symbol, rows)
        warn_if_window_truncated(data)
        return AnnotatedResult(result=rows)


# --------------------------------------------------------------------- #
# IndexHistorical (index.price.historical --provider tdx)
# --------------------------------------------------------------------- #


class TdxIndexHistoricalQueryParams(StandardIndexHistoricalQueryParams):
    """TDX index historical price query (SPX/DJI/IXIC/NDX/HSI/HSCEI/HSTECH + CN suffix codes)."""

    interval: Literal["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1M"] = Field(
        default="1d", description="Price interval."
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings with the spelled-form hint."""
        symbol = symbol_or_error(value)
        return symbol.upper()

    @model_validator(mode="after")
    def validate_range(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        return self


class TdxIndexHistoricalData(StandardIndexHistoricalData):
    """TDX index historical bar (a null OHLC cell keeps the rest of the row)."""

    open: float | None = Field(default=None, description="Open level (null when the upstream has none).")
    high: float | None = Field(default=None, description="High level (null when the upstream has none).")
    low: float | None = Field(default=None, description="Low level (null when the upstream has none).")
    close: float | None = Field(default=None, description="Close level (null when the upstream has none).")
    volume: float | None = Field(default=None, description="Traded volume (null when the upstream has none).")
    amount: float | None = Field(default=None, description="Traded amount (this source's extra column).")
    source: str | None = Field(default=None, description="Selected data source (this source's extra column).")


class TdxIndexHistoricalFetcher(Fetcher[TdxIndexHistoricalQueryParams, list[TdxIndexHistoricalData]]):
    """Fetcher for single-source TDX index historical bars (shared ``IndexHistorical`` model).

    Indices are levels: the adapter routes them to the index service markets
    (adjustment collapses to ``none``) and the partial-session warning never
    fires for them (a level has no partial equity bar).
    """

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TdxIndexHistoricalQueryParams:
        updated = dict(params)
        if updated.get("start_date") is None:
            interval = updated.get("interval") or "1d"
            if isinstance(interval, str) and interval in DEFAULT_LOOKBACK_DAYS:
                anchor = _default_lookback_anchor(updated)
                if anchor is not None:
                    updated["start_date"] = anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
        return TdxIndexHistoricalQueryParams(**updated)

    @staticmethod
    async def aextract_data(query: TdxIndexHistoricalQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        return await _upstream(credentials).fetch_price(
            query.symbol,
            infer_market(query.symbol),
            query.interval,
            start_date=query.start_date,
            end_date=query.end_date,
            adjustment=DEFAULT_ADJUSTMENT,  # indices carry no corporate actions
        )

    @staticmethod
    def transform_data(
        query: TdxIndexHistoricalQueryParams, data: KlineWindow, **kwargs
    ) -> AnnotatedResult[list[TdxIndexHistoricalData]]:
        del kwargs
        rows = [TdxIndexHistoricalData.model_validate(row) for row in data.rows]
        # Index levels are never a partial equity bar: pass now for consistency
        # with the equity fetchers but expect warn_if_last_bar_partial to be a
        # no-op for index symbols (guarded by _is_index_symbol).
        warn_if_last_bar_partial(query.symbol, rows)
        warn_if_window_truncated(data)
        return AnnotatedResult(result=rows)


# --------------------------------------------------------------------- #
# FuturesHistorical (derivatives.futures.historical --provider tdx)
# --------------------------------------------------------------------- #


class TdxFuturesHistoricalQueryParams(StandardFuturesHistoricalQueryParams):
    """TDX futures historical price query (``<CODE>.<EXCHANGE>`` symbols)."""

    interval: Literal["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1M"] = Field(
        default="1d", description="Price interval."
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings with the spelled-form hint."""
        symbol = symbol_or_error(value)
        return symbol.upper()

    @model_validator(mode="after")
    def validate_range(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        return self


class TdxFuturesHistoricalData(StandardFuturesHistoricalData):
    """TDX futures historical bar (a null OHLC cell keeps the rest of the row)."""

    open: float | None = Field(default=None, description="Open price (null when the upstream has none).")
    high: float | None = Field(default=None, description="High price (null when the upstream has none).")
    low: float | None = Field(default=None, description="Low price (null when the upstream has none).")
    close: float | None = Field(default=None, description="Close price (null when the upstream has none).")
    volume: float | None = Field(default=None, description="Traded volume (units declared per market).")
    amount: float | None = Field(default=None, description="Traded amount (this source's extra column).")
    symbol: str | None = Field(default=None, description="Requested symbol (this source's extra column).")
    source: str | None = Field(default=None, description="Selected data source (this source's extra column).")


class TdxFuturesHistoricalFetcher(Fetcher[TdxFuturesHistoricalQueryParams, list[TdxFuturesHistoricalData]]):
    """Fetcher for single-source TDX futures historical bars (shared ``FuturesHistorical`` model).

    SGE spot products and month contracts resolve through the adapter's
    futures mapping; futures bars are contract snapshots, so the partial
    equity-session warning never applies.
    """

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TdxFuturesHistoricalQueryParams:
        updated = dict(params)
        if updated.get("start_date") is None:
            interval = updated.get("interval") or "1d"
            if isinstance(interval, str) and interval in DEFAULT_LOOKBACK_DAYS:
                anchor = _default_lookback_anchor(updated)
                if anchor is not None:
                    updated["start_date"] = anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
        query = TdxFuturesHistoricalQueryParams(**updated)
        require_futures_exchange(query.symbol)
        return query

    @staticmethod
    async def aextract_data(query: TdxFuturesHistoricalQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        return await _upstream(credentials).fetch_price(
            query.symbol,
            "future",
            query.interval,
            start_date=query.start_date,
            end_date=query.end_date,
            adjustment=DEFAULT_ADJUSTMENT,  # futures klines carry no qfq on the wire
            expiration=query.expiration,
        )

    @staticmethod
    def transform_data(
        query: TdxFuturesHistoricalQueryParams, data: KlineWindow, **kwargs
    ) -> AnnotatedResult[list[TdxFuturesHistoricalData]]:
        del kwargs
        rows = [TdxFuturesHistoricalData.model_validate(row) for row in data.rows]
        warn_if_window_truncated(data)
        return AnnotatedResult(result=rows)


# --------------------------------------------------------------------- #
# TdxFuturesQuote (tdx.futures.quote exclusive route)
# --------------------------------------------------------------------- #


class TdxFuturesQuoteQueryParams(QueryParams):
    """TDX futures quote query params (exclusive route; no official standard model)."""

    symbol: str = Field(description="Futures symbol, e.g. rb.SHFE, GC.COMEX, AU.SGE. No expiration = main continuous.")
    expiration: str | None = Field(
        default=None,
        description="Contract expiration in YYYY-MM form; None for the main continuous contract.",
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def _symbol_string(cls, value: Any) -> Any:
        return symbol_or_error(value).upper()

    @model_validator(mode="after")
    def _validate_symbol(self):
        require_futures_exchange(self.symbol)
        return self


class TdxFuturesQuoteData(Data):
    """TDX futures quote snapshot (exclusive-route data model)."""

    symbol: str | None = Field(default=None, description="Requested symbol.")
    name: str | None = Field(default=None, description="Product or contract name.")
    last_price: float | None = Field(default=None, description="Latest traded price.")
    open: float | None = Field(default=None, description="Opening price.")
    high: float | None = Field(default=None, description="High price.")
    low: float | None = Field(default=None, description="Low price.")
    prev_close: float | None = Field(default=None, description="Previous close price.")
    volume: float | None = Field(default=None, description="Traded volume.")
    change: float | None = Field(default=None, description="Change vs previous close.")
    change_percent: float | None = Field(
        default=None,
        description="Change vs previous close, as a normalized percentage (e.g. 0.0147 = 1.47%).",
        json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100},
    )
    source: str | None = Field(default=None, description="Selected data source.")


class TdxFuturesQuoteFetcher(Fetcher[TdxFuturesQuoteQueryParams, list[TdxFuturesQuoteData]]):
    """Fetcher for TDX futures quote snapshots (``tdx.futures.quote`` route)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TdxFuturesQuoteQueryParams:
        return TdxFuturesQuoteQueryParams(**params)

    @staticmethod
    async def aextract_data(query: TdxFuturesQuoteQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del kwargs
        try:
            row = await _upstream(credentials).fetch_futures_quote(query.symbol, query.expiration)
        except EmptyResponseError:
            return []
        return [row] if quote_has_market_data(row) else []

    @staticmethod
    def transform_data(
        query: TdxFuturesQuoteQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[TdxFuturesQuoteData]:
        del query, kwargs
        return [TdxFuturesQuoteData.model_validate(row) for row in data]


# --------------------------------------------------------------------- #
# TdxFuturesSearch (tdx.futures.search exclusive route)
# --------------------------------------------------------------------- #


class TdxFuturesSearchQueryParams(QueryParams):
    """TDX futures search query params (exclusive route)."""

    query: str = Field(
        description="Search query: variety code (si), user symbol (si.GFEX), or Chinese product name (工业硅)."
    )
    is_symbol: bool = Field(
        default=False,
        description="Treat the query as a symbol fragment instead of a Chinese product name.",
    )

    @field_validator("query", mode="before")
    @classmethod
    def _query_string(cls, value: Any) -> Any:
        """Reject non-string queries with the CLI pure-digit quoting hint."""
        return query_or_error(value, field_name="query")


class TdxFuturesSearchData(Data):
    """TDX futures search result (exclusive-route data model)."""

    symbol: str | None = Field(
        default=None,
        description="User-facing futures symbol, e.g. SI.GFEX. Use with --expiration for month contracts.",
    )
    expiration: str | None = Field(
        default=None, description="Contract expiration in YYYY-MM form; None for the main continuous contract."
    )
    code: str | None = Field(default=None, description="Source-native contract code.")
    name: str | None = Field(default=None, description="Product or contract name.")
    exchange: str | None = Field(
        default=None,
        description="Exchange short code: SHFE, DCE, CZCE, GFEX, COMEX, NYMEX, CBOT, SGE.",
    )
    source: str | None = Field(default=None, description="Selected data source.")


class TdxFuturesSearchFetcher(Fetcher[TdxFuturesSearchQueryParams, list[TdxFuturesSearchData]]):
    """Fetcher for TDX futures search (``tdx.futures.search`` route)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TdxFuturesSearchQueryParams:
        return TdxFuturesSearchQueryParams(**params)

    @staticmethod
    async def aextract_data(query: TdxFuturesSearchQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del kwargs
        return await _upstream(credentials).fetch_futures_search(query.query, query.is_symbol)

    @staticmethod
    def transform_data(
        query: TdxFuturesSearchQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[TdxFuturesSearchData]:
        del query, kwargs
        return [TdxFuturesSearchData.model_validate(row) for row in data]
