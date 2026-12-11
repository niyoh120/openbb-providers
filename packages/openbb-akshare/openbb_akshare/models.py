"""OpenBB provider wiring for the AKShare single-source package.

Standard-model identity: the fetchers register under the shared
``EquityQuote`` / ``EquityHistorical`` keys (the official CLI's
``equity.price.quote`` / ``equity.price.historical`` commands with ``--provider akshare``).
Query params subclass the official standard models — every field the CLI
passes is a standard field, and the provider carries no extra parameter:

- ``symbol`` stays a **string only**: the official CLI runs arguments through
  ``ast.literal_eval``, so a bare ``--symbol 600519`` arrives as an int. The
  subclass replaces the standard's ``to_upper`` validator (which would crash
  with ``AttributeError: 'int' object has no attribute 'upper'``) with a
  spelled-form check that rejects anything non-string *before any request*.
  A-share codes keep the market suffix (``600519.XSHG``), HK keeps leading
  zeros (``00700.HK``) — upper-casing is safe for both, so the standard
  upper-casing stays through the parent's field validation.
- ``interval`` re-declares this source's verified set (``1m``…``1M``, case
  sensitive) inside the standard's ``Literal``: the CLI parameter table picks
  the provider's own choices, so a ``5m`` ask is refused at the parameter
  layer for the daily-only sources while AKShare serves it.
- Data rows subclass the official ``EquityQuoteData`` /
  ``EquityHistoricalData`` so the shared command's return annotation and the
  CLI serialization (``model_dump(exclude_unset=True, exclude_none=True)``)
  behave exactly as the standard model's. OHLC cells are re-declared nullable
  (one missing price keeps the rest of the bar); the standard's required
  open/high/low/close would fail a whole window on one suspended cell. The
  extra ``amount``/``symbol``/``source`` columns ride the standard ``Data``
  ``extra="allow"`` config and reach the CLI output only when set.

Rows carry ``source="akshare"``; ``result.provider`` is ``akshare``.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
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

from .adapter import AkshareUpstream, EmptyResponseError, infer_market
from .intraday import market_today, warn_if_last_bar_partial
from .symbols_contract import symbol_or_error

#: This source's verified interval surface (aliases are deliberately absent:
#: ``1h``/``d``/``60`` fail the parameter layer with the allowed-values message).
Interval = Literal["1m", "5m", "15m", "30m", "60m", "1d", "1w", "1M"]

#: Verified adjustment modes; ``None`` resolves to ``DEFAULT_ADJUSTMENT`` so
#: OpenBB core's merged ``ExtraParams`` default stays ``None`` across providers.
Adjustment = Literal["splits_and_dividends", "backward", "unadjusted"]
DEFAULT_ADJUSTMENT: Adjustment = "splits_and_dividends"

#: Calendar-day lookback applied per interval when the caller omits ``start_date``
#: (avoids pulling the full listing history for a default query).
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


class AkshareQuoteQueryParams(StandardEquityQuoteQueryParams):
    """AKShare equity quote query (standard ``symbol`` field, string-only)."""

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings with the spelled-form hint."""
        symbol = symbol_or_error(value)
        return symbol.upper()


class AkshareQuoteData(StandardEquityQuoteData):
    """AKShare equity quote snapshot (official standard fields; null = missing cell)."""


class AkshareHistoricalQueryParams(StandardEquityHistoricalQueryParams):
    """AKShare historical price query (A-share and HK)."""

    interval: Interval = Field(
        default="1d", description="Price interval; minute bars keep timestamps, daily+ bars keep dates."
    )
    adjustment: Adjustment | None = Field(
        default=None,
        description=(
            "Price adjustment: 'splits_and_dividends' (forward/qfq, default), "
            "'backward' (hfq), or 'unadjusted'. 1m bars return recent 5-day trends."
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


class AkshareHistoricalData(StandardEquityHistoricalData):
    """AKShare historical price bar; a null OHLC cell keeps the rest of the row."""

    # The standard requires all four OHLC prices; AKShare answers suspended
    # days with missing cells, and a null cell must keep the row.
    open: float | None = Field(default=None, description="Open price (null when the upstream has none).")
    high: float | None = Field(default=None, description="High price (null when the upstream has none).")
    low: float | None = Field(default=None, description="Low price (null when the upstream has none).")
    close: float | None = Field(default=None, description="Close price (null when the upstream has none).")
    volume: float | None = Field(default=None, description="Traded volume.")
    amount: float | None = Field(default=None, description="Traded amount (this source's extra column).")
    symbol: str | None = Field(default=None, description="Requested symbol (this source's extra column).")
    source: str | None = Field(default=None, description="Selected data source (this source's extra column).")


def _upstream() -> AkshareUpstream:
    adapter = AkshareUpstream()
    if not adapter.enabled:
        raise ValueError("akshare is disabled (set AKSHARE_ENABLED=1 to enable)")
    return adapter


def quote_has_market_data(record: dict[str, Any]) -> bool:
    """True when the quote carries at least one non-identifier, non-null value."""
    identifier_fields = frozenset({"symbol", "name", "source", "exchange", "type", "expiration", "currency"})
    return any(key not in identifier_fields and value is not None for key, value in record.items())


class AkshareQuoteFetcher(Fetcher[AkshareQuoteQueryParams, list[AkshareQuoteData]]):
    """Fetcher for single-source AKShare quotes (shared ``EquityQuote`` model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> AkshareQuoteQueryParams:
        return AkshareQuoteQueryParams(**params)

    @staticmethod
    async def aextract_data(query: AkshareQuoteQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del credentials
        try:
            row = await _upstream().fetch_quote(query.symbol)
        except EmptyResponseError:
            return []
        return [row] if quote_has_market_data(row) else []

    @staticmethod
    def transform_data(query: AkshareQuoteQueryParams, data: list[dict[str, Any]], **kwargs) -> list[AkshareQuoteData]:
        del query, kwargs
        return [AkshareQuoteData.model_validate(row) for row in data]


class AkshareHistoricalFetcher(Fetcher[AkshareHistoricalQueryParams, list[AkshareHistoricalData]]):
    """Fetcher for single-source AKShare historical bars (shared ``EquityHistorical`` model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> AkshareHistoricalQueryParams:
        updated = dict(params)
        if updated.get("start_date") is None:
            interval = updated.get("interval") or "1d"
            if isinstance(interval, str) and interval in DEFAULT_LOOKBACK_DAYS:
                anchor: Any = None
                end_date = updated.get("end_date")
                if isinstance(end_date, datetime):
                    anchor = end_date.date()
                elif isinstance(end_date, date):
                    anchor = end_date
                elif isinstance(end_date, str):
                    try:
                        anchor = date.fromisoformat(end_date[:10])
                    except ValueError:
                        anchor = None
                if anchor is None:
                    # Fall back to today on the exchange clock; a malformed
                    # ``end_date`` stays None and pydantic reports it.
                    anchor = market_today(updated.get("symbol"))
                updated["start_date"] = anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
        return AkshareHistoricalQueryParams(**updated)

    @staticmethod
    async def aextract_data(query: AkshareHistoricalQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del credentials
        return await _upstream().fetch_price(
            query.symbol,
            infer_market(query.symbol),
            query.interval,
            start_date=query.start_date,
            end_date=query.end_date,
            adjustment=query.adjustment or DEFAULT_ADJUSTMENT,
        )

    @staticmethod
    def transform_data(
        query: AkshareHistoricalQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[AkshareHistoricalData]:
        del kwargs
        rows = [AkshareHistoricalData.model_validate(row) for row in data]
        warn_if_last_bar_partial(query.symbol, rows)
        return rows
