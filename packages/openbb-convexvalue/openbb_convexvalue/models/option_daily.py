"""Single-day option contract OHLCV (``openbb_convexvalue.option_daily``).

CV's ``/mas/open-close`` takes one trading day. ``date`` wins; otherwise
``start_date`` / ``end_date`` are used. At least one of the three must be set —
the requirement is enforced by the query validator, before any request.
"""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from math import isfinite
from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from openbb_core.provider.utils.descriptions import QUERY_DESCRIPTIONS
from pydantic import Field, field_validator, model_validator

from ..errors import ConvexValueError
from ..options import fetch_option_open_close
from ..transport import command_scope
from .strict_text import occ_contract_symbol_validator


class ConvexvalueOptionDailyQueryParams(QueryParams):
    """Option contract single-day OHLCV query."""

    symbol: str = Field(description=QUERY_DESCRIPTIONS.get("symbol", ""))
    date: str | None = Field(
        default=None,
        description="Trading day YYYY-MM-DD. Defaults to start_date or end_date when omitted.",
    )
    start_date: str | None = Field(default=None, description="Alternative to date: read as the trading day.")
    end_date: str | None = Field(default=None, description="Alternative to date: read as the trading day.")

    # OCC contract normalization (see ``strict_text``): bare/padded contract
    # codes get the ``O:`` prefix; a bare underlying is a parameter error —
    # all before any upstream request.
    _normalize_symbol = occ_contract_symbol_validator()

    @field_validator("date", "start_date", "end_date", mode="before")
    @classmethod
    def normalize_day(cls, value: Any) -> Any:
        """Keep the trading day as ``YYYY-MM-DD``.

        The REST transport serializes a ``date``-typed value as an ISO
        datetime, while the CLI literal is plain text: both must produce the
        same wire day, so any date/datetime stamp is reduced to its calendar day.
        """
        if value is None or isinstance(value, str):
            return value.strip() if isinstance(value, str) else value
        text = getattr(value, "date", None)
        if text is not None:  # datetime -> its day
            return value.date().isoformat()
        if hasattr(value, "isoformat"):
            return value.isoformat()[:10]
        return value

    @model_validator(mode="after")
    def resolve_date(self) -> ConvexvalueOptionDailyQueryParams:
        if not self.date:
            self.date = self.start_date or self.end_date
        if not self.date:
            raise ValueError("one of date, start_date, or end_date is required for option daily data")
        self.date = _day(self.date)
        return self


class ConvexvalueOptionDailyData(Data):
    """One option contract single-day bar (every price cell optional, see module notes)."""

    date: date_type | datetime | None = Field(default=None, description="Trading day.")
    symbol: str | None = Field(default=None)
    open: float | None = Field(default=None)
    high: float | None = Field(default=None)
    low: float | None = Field(default=None)
    close: float | None = Field(default=None)
    volume: float | None = Field(default=None)
    pre_market: float | None = Field(default=None, description="Pre-market price.")
    after_hours: float | None = Field(default=None, description="After-hours price.")
    source: str = Field(default="convexvalue", description="Data source.")


class ConvexvalueOptionDailyFetcher(Fetcher[ConvexvalueOptionDailyQueryParams, list[ConvexvalueOptionDailyData]]):
    """Fetch one option contract's single-day bar from ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueOptionDailyQueryParams:
        merged: dict[str, Any] = {}
        for key, value in dict(params).items():
            if value is None:
                continue
            merged[key] = _iso(value) if key in ("date", "start_date", "end_date") else value
        return ConvexvalueOptionDailyQueryParams(**merged)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueOptionDailyQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        del kwargs
        with command_scope(credentials):
            return await fetch_option_open_close(query.symbol, str(query.date))

    @staticmethod
    def transform_data(
        query: ConvexvalueOptionDailyQueryParams,
        data: dict[str, Any] | None,
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueOptionDailyData]]:
        del query, kwargs
        if not data:
            return AnnotatedResult(result=[], metadata={"returned": 0})
        row = ConvexvalueOptionDailyData(
            symbol=data.get("symbol"),
            date=_parse_date(data.get("from") or data.get("date")),
            open=_day_price(data.get("open")),
            high=_day_price(data.get("high")),
            low=_day_price(data.get("low")),
            close=_day_price(data.get("close")),
            volume=_day_price(data.get("volume")),
            pre_market=_day_price(data.get("preMarket")),
            after_hours=_day_price(data.get("afterHours")),
            source="convexvalue",
        )
        return AnnotatedResult(result=[row], metadata={"returned": 1})


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return getattr(value, "isoformat", lambda: str(value))()


def _day(value: str | None) -> str | None:
    """``YYYY-MM-DD`` from a day or an ISO datetime stamp (the wire day contract)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return date_type.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return text[:10] or None


def _number(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _day_price(value: Any) -> float | None:
    """One day-bar price cell: null/empty stays null, a real zero stays zero.

    There is no documented upstream sentinel for "no data": a non-empty value
    that cannot be read as a **finite** number (``'n/a'``, junk text, the
    strings ``"NaN"``/``"Infinity"``, an out-of-range magnitude like ``1e999``
    or a huge JSON integer) is a malformed answer and fails the command —
    ``float()`` would either pass the non-finite value through (leaking an
    illegal ``NaN``/``Infinity`` constant into the CLI's JSON) or raise a bare
    ``OverflowError``.
    """
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise ConvexValueError("ConvexValue option_daily returned a non-numeric price") from None
    if not isfinite(number):
        raise ConvexValueError("ConvexValue option_daily returned a non-numeric price") from None
    return number


def _parse_date(value: Any) -> date_type | datetime | None:
    if value is None:
        return None
    try:
        return date_type.fromisoformat(str(value)[:10])
    except ValueError:
        return None
