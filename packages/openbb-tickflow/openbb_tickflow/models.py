"""OpenBB provider wiring for the TickFlow single-source package.

Standard-model identity: the fetchers register under the shared
``EquityQuote`` / ``EquityHistorical`` keys (``equity.price.quote`` /
``equity.price.historical`` with ``--provider tickflow``). Query params subclass
the official standard models:

- ``symbol`` stays a **string only** (the CLI's ``ast.literal_eval`` turns a
  bare number into an int): the subclass replaces the standard's ``to_upper``
  validator with the spelled-form check so a non-string fails the parameter
  layer before any request.
- ``interval`` re-declares this source's verified surface (``1d`` only);
  ``5m`` and friends are refused in the parameter layer with the
  allowed-values message (verified CLI behavior).
- Data rows subclass the official ``EquityQuoteData`` /
  ``EquityHistoricalData``: OHLC cells are re-declared nullable (a missing
  price keeps the row), and the extra ``amount``/``symbol``/``source``
  columns ride the standard ``Data`` ``extra="allow"`` config.

Rows carry ``source="tickflow"``; ``result.provider`` is ``tickflow``.

Two session rules complete the model surface (see :mod:`openbb_tickflow.intraday`):

- a ``1d`` query without ``start_date`` gets :data:`DEFAULT_LOOKBACK_DAYS`
  (90) back from ``end_date`` or, when that is absent, from the market-local
  today;
- a session that is currently open and whose newest bar is dated the
  market-local today emits the official ``OpenBBWarning``: that bar can still
  be an in-progress snapshot.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Literal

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

from .adapter import EmptyResponseError, TickflowUpstream
from .config import tickflow_settings
from .intraday import market_today, warn_if_last_bar_partial
from .symbols_contract import symbol_or_error

#: Default lookback (calendar days) applied when a query omits ``start_date``.
DEFAULT_LOOKBACK_DAYS: dict[str, int] = {"1d": 90}


class TickflowQuoteQueryParams(StandardEquityQuoteQueryParams):
    """TickFlow equity quote query (standard ``symbol`` field, string-only)."""

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings with the spelled-form hint."""
        symbol = symbol_or_error(value)
        return symbol.upper()


class TickflowQuoteData(StandardEquityQuoteData):
    """TickFlow equity quote snapshot (official standard fields; null = missing cell)."""


#: Verified adjustment modes; ``None`` resolves to ``DEFAULT_ADJUSTMENT`` so
#: OpenBB core's merged ``ExtraParams`` default stays ``None`` across providers.
Adjustment = Literal["splits_and_dividends", "backward", "unadjusted"]
DEFAULT_ADJUSTMENT: Adjustment = "splits_and_dividends"


class TickflowHistoricalQueryParams(StandardEquityHistoricalQueryParams):
    """TickFlow historical price query (daily bars only)."""

    interval: Literal["1d"] = Field(default="1d", description="Daily bars only: TickFlow covers 1d K-lines.")
    adjustment: Adjustment | None = Field(
        default=None,
        description=(
            "Price adjustment: 'splits_and_dividends' (ratio forward, default), "
            "'backward' (ratio backward), or 'unadjusted'."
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


class TickflowHistoricalData(StandardEquityHistoricalData):
    """TickFlow historical price bar; a null OHLC cell keeps the rest of the row."""

    open: float | None = Field(default=None, description="Open price (null when the upstream has none).")
    high: float | None = Field(default=None, description="High price (null when the upstream has none).")
    low: float | None = Field(default=None, description="Low price (null when the upstream has none).")
    close: float | None = Field(default=None, description="Close price (null when the upstream has none).")
    volume: float | None = Field(default=None, description="Traded volume.")
    amount: float | None = Field(default=None, description="Traded amount (this source's extra column).")
    symbol: str | None = Field(default=None, description="Requested symbol (this source's extra column).")
    source: str | None = Field(default=None, description="Selected data source (this source's extra column).")


def _upstream(credentials: dict[str, str] | None = None) -> TickflowUpstream:
    settings = tickflow_settings(credentials)
    adapter = TickflowUpstream(settings.base_url, settings.api_key)
    if adapter._config_error is None and not adapter.enabled:
        # Absent key = the source is off; a present-but-invalid value raises
        # ConfigError from the adapter with fixed text naming the variable.
        raise ValueError("tickflow is disabled or lacks configuration (set TICKFLOW_API_KEY)")
    return adapter


def quote_has_market_data(record: dict[str, Any]) -> bool:
    """True when the quote carries at least one non-identifier, non-null value."""
    identifier_fields = frozenset({"symbol", "name", "source", "exchange", "type", "expiration", "currency"})
    return any(key not in identifier_fields and value is not None for key, value in record.items())


def _default_start_date(params: dict[str, Any]) -> date | None:
    """The lookback anchor for a query without ``start_date`` (``None`` = leave it unset).

    An explicit ``end_date`` anchors the window; a value that does not parse is
    left for the parameter layer to reject, so no default is invented here. The
    market-local today is the fallback, which keeps a CN query and a US query on
    their own exchange calendars.
    """
    interval = params.get("interval") or "1d"
    if not isinstance(interval, str) or interval not in DEFAULT_LOOKBACK_DAYS:
        return None
    end_date = params.get("end_date")
    if end_date is not None:
        try:
            anchor = date.fromisoformat(str(end_date)[:10])
        except ValueError:
            return None
    else:
        symbol = params.get("symbol")
        anchor = market_today(symbol if isinstance(symbol, str) else None)
    return anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])


class TickflowQuoteFetcher(Fetcher[TickflowQuoteQueryParams, list[TickflowQuoteData]]):
    """Fetcher for single-source TickFlow quotes (shared ``EquityQuote`` model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TickflowQuoteQueryParams:
        return TickflowQuoteQueryParams(**params)

    @staticmethod
    async def aextract_data(query: TickflowQuoteQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        try:
            row = await _upstream(credentials).fetch_quote(query.symbol)
        except EmptyResponseError:
            return []
        return [row] if quote_has_market_data(row) else []

    @staticmethod
    def transform_data(
        query: TickflowQuoteQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[TickflowQuoteData]:
        del query, kwargs
        return [TickflowQuoteData.model_validate(row) for row in data]


class TickflowHistoricalFetcher(Fetcher[TickflowHistoricalQueryParams, list[TickflowHistoricalData]]):
    """Fetcher for single-source TickFlow daily bars (shared ``EquityHistorical`` model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> TickflowHistoricalQueryParams:
        updated = dict(params)
        if updated.get("start_date") is None:
            default_start = _default_start_date(updated)
            if default_start is not None:
                updated["start_date"] = default_start
        return TickflowHistoricalQueryParams(**updated)

    @staticmethod
    async def aextract_data(query: TickflowHistoricalQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        return await _upstream(credentials).fetch_price(
            query.symbol,
            start_date=query.start_date,
            end_date=query.end_date,
            adjustment=query.adjustment or DEFAULT_ADJUSTMENT,
        )

    @staticmethod
    def transform_data(
        query: TickflowHistoricalQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[TickflowHistoricalData]:
        del kwargs
        rows = [TickflowHistoricalData.model_validate(row) for row in data]
        warn_if_last_bar_partial(query.symbol, rows)
        return rows
