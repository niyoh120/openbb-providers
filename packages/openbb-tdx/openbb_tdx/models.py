"""OpenBB provider wiring for the TDX single-source package.

Standard-model identity: the fetchers register under the shared
``EquityQuote`` / ``EquityHistorical`` keys (``equity.price.quote`` /
``equity.price.historical`` with ``--provider tdx``). Query params subclass the
official standard models:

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
belongs to a session that is still running (see :mod:`openbb_tdx.intraday`).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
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
from pydantic import Field, field_validator, model_validator

from .adapter import EmptyResponseError, TdxUpstream, infer_market
from .config import tdx_settings
from .intraday import market_today, warn_if_last_bar_partial
from .symbols_contract import symbol_or_error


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
        query: TdxHistoricalQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> AnnotatedResult[list[TdxHistoricalData]]:
        del kwargs
        rows = [TdxHistoricalData.model_validate(row) for row in data]
        warn_if_last_bar_partial(query.symbol, rows)
        return AnnotatedResult(result=rows)
