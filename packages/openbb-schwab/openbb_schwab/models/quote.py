"""Schwab US equity quote (``openbb_schwab.quote``)."""

from __future__ import annotations

import warnings
from datetime import datetime
from typing import Any

from openbb_core.app.model.abstract.warning import OpenBBWarning
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from openbb_core.provider.utils.descriptions import QUERY_DESCRIPTIONS
from pydantic import Field, field_validator

from .. import source as schwab_source


class SchwabQuoteQueryParams(QueryParams):
    """One US equity symbol."""

    symbol: str = Field(description=QUERY_DESCRIPTIONS.get("symbol", ""))

    @field_validator("symbol", mode="before")
    @classmethod
    def normalize_symbol(cls, value: Any) -> Any:
        """Validate the shape first, then keep the string normalization.

        A non-string (a pure-digit CLI argument arrives as ``int`` via OpenBB
        CLI's ``ast.literal_eval``; ``bool`` is an ``int`` subclass) fails here
        with the quoting hint instead of the inherited ``QueryParams``
        validator's raw ``AttributeError``. Valid strings keep strip/uppercase
        and the blank-string rejection.
        """
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a string; in OpenBB CLI wrap pure digits as --symbol '\"123\"' or use --batch"
            )
        text = value.strip().upper()
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text


class SchwabQuoteData(Data):
    """One Schwab quote row; missing fields stay ``null`` (they are data, not errors)."""

    symbol: str = Field(
        description=(
            "Requested ticker, echoed as requested (a futures root stays '/ES'); when upstream resolved "
            "a different contract, its wire symbol is in contract_symbol."
        )
    )
    asset_type: str | None = Field(
        default=None,
        description="Upstream assetMainType ('EQUITY', 'INDEX', 'FUTURE', ...); futures roots resolve to 'FUTURE'.",
    )
    contract_symbol: str | None = Field(
        default=None,
        description=(
            "The upstream-resolved front-month contract, set for futures roots only (e.g. '/ESH27' for '/ES'); "
            "null for equities and indices, or when the contract itself was requested."
        ),
    )
    name: str | None = Field(default=None, description="Company or security description.")
    last_price: float | None = Field(default=None, description="Last trade price (includes extended hours).")
    last_timestamp: datetime | None = Field(
        default=None, description="Last trade timestamp in America/New_York local time."
    )
    bid: float | None = Field(default=None)
    bid_size: float | None = Field(default=None)
    ask: float | None = Field(default=None)
    ask_size: float | None = Field(default=None)
    open: float | None = Field(default=None)
    high: float | None = Field(default=None)
    low: float | None = Field(default=None)
    close: float | None = Field(
        default=None, description="Latest regular-session close price (regular.regularMarketLastPrice)."
    )
    prev_close: float | None = Field(
        default=None,
        description=(
            "Schwab reference prior close (quote.closePrice); rolls over to the latest regular close around 03:30 ET."
        ),
    )
    volume: float | None = Field(default=None)
    change: float | None = Field(default=None, description="Net change vs prev_close (quote.netChange).")
    change_percent: float | None = Field(
        default=None,
        description=(
            "Net percent change vs prev_close, as a normalized percentage "
            "(quote.netPercentChange / 100; e.g. 0.0437 = 4.37%). Futures answer a null netPercentChange, "
            "so it is derived as netChange / closePrice."
        ),
        json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100},
    )
    year_high: float | None = Field(default=None)
    year_low: float | None = Field(default=None)
    market_status: str | None = Field(
        default=None,
        description="Session classification of the quote ('regular', 'pre_market', 'after_hours', or 'closed').",
    )
    regular_change: float | None = Field(
        default=None, description="Latest regular-session net change (regular.regularMarketNetChange)."
    )
    regular_change_percent: float | None = Field(
        default=None,
        description=(
            "Latest regular-session percent change, as a normalized percentage "
            "(regular.regularMarketPercentChange / 100)."
        ),
        json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100},
    )
    regular_timestamp: datetime | None = Field(
        default=None, description="Latest regular-session trade timestamp in America/New_York local time."
    )
    extended_change: float | None = Field(
        default=None,
        description="Extended-hours change vs latest regular close (quote.postMarketChange).",
    )
    extended_change_percent: float | None = Field(
        default=None,
        description=(
            "Extended-hours percent change vs latest regular close, as a normalized percentage "
            "(quote.postMarketPercentChange / 100)."
        ),
        json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100},
    )
    source: str = Field(default="schwab", description="Data source.")


def _format_normalized_percent(value: float | None) -> str:
    """Format a normalized decimal percentage for diagnostic warnings (e.g. ``0.0437 (+4.37%)``)."""
    if value is None:
        return "null"
    return f"{value:.4g} ({value * 100:+.2f}%)"


def _warn_if_extended_baseline_differs(row: SchwabQuoteData) -> None:
    """Warn when extended-hours ``change_percent`` uses a different baseline than regular ``close``."""
    if row.market_status not in ("after_hours", "pre_market"):
        return
    if row.close is None or row.prev_close is None:
        return
    if abs(row.close - row.prev_close) <= 1e-6:
        return
    if row.extended_change_percent is None:
        return
    if row.change_percent is not None and abs(row.change_percent - row.extended_change_percent) <= 1e-6:
        return
    warnings.warn(
        (
            f"{row.symbol}: Schwab extended-hours quote ({row.market_status}) — "
            f"prev_close={row.prev_close} differs from latest regular close={row.close} "
            f"(e.g. before ~03:30 ET closePrice rollover or ex-dividend adjustment), so "
            f"change_percent={_format_normalized_percent(row.change_percent)} is measured vs prev_close; "
            f"use extended_change_percent={_format_normalized_percent(row.extended_change_percent)} "
            f"for the move vs regular close."
        ),
        OpenBBWarning,
        stacklevel=2,
    )


class SchwabQuoteFetcher(Fetcher[SchwabQuoteQueryParams, list[SchwabQuoteData]]):
    """Fetch one quote from the local schwab-api service."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> SchwabQuoteQueryParams:
        return SchwabQuoteQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: SchwabQuoteQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        source = schwab_source.get_source(credentials) if credentials else schwab_source.get_source()
        return [await source.fetch_quote(query.symbol)]

    @staticmethod
    def transform_data(
        query: SchwabQuoteQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> list[SchwabQuoteData]:
        del query, kwargs
        rows = [SchwabQuoteData.model_validate(row) for row in data]
        for row in rows:
            _warn_if_extended_baseline_differs(row)
        return rows
