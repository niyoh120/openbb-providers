"""Schwab US equity quote (``openbb_schwab.quote``)."""

from __future__ import annotations

from typing import Any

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

    symbol: str = Field(description="Requested ticker.")
    name: str | None = Field(default=None)
    last_price: float | None = Field(default=None)
    bid: float | None = Field(default=None)
    bid_size: float | None = Field(default=None)
    ask: float | None = Field(default=None)
    ask_size: float | None = Field(default=None)
    open: float | None = Field(default=None)
    high: float | None = Field(default=None)
    low: float | None = Field(default=None)
    prev_close: float | None = Field(default=None)
    volume: float | None = Field(default=None)
    change: float | None = Field(default=None)
    change_percent: float | None = Field(default=None)
    year_high: float | None = Field(default=None)
    year_low: float | None = Field(default=None)
    source: str = Field(default="schwab", description="Data source.")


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
        return [SchwabQuoteData.model_validate(row) for row in data]
