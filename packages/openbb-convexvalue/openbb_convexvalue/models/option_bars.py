"""Option contract historical bars (``openbb_convexvalue.option_bars``).

A contract (e.g. ``O:SPY260731C00750000``) is fetched from CV's Massive
Aggregates endpoint, which returns ``{o,h,l,c,v,n,t,vw}`` per bar. Both
``start_date`` and ``end_date`` are required and rejected at parameter
validation time, before any request. ``symbol`` must be an OCC option
contract ticker: a bare (``SPY260918C00600000``) or space-padded
(``"SPY   260918C00600000"``) code is normalized to the ``O:``-prefixed wire
form (the CV gateway 502s without it), and anything else is a parameter
error before any request.
"""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timezone
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from openbb_core.provider.utils.descriptions import QUERY_DESCRIPTIONS
from pydantic import Field, model_validator

from ..options import fetch_option_aggregates
from ..transport import command_scope
from .strict_text import occ_contract_symbol_validator


class ConvexvalueOptionBarsQueryParams(QueryParams):
    """Option contract bars query; both dates are required."""

    symbol: str = Field(description=QUERY_DESCRIPTIONS.get("symbol", ""))
    start_date: date_type | None = Field(default=None, description="Start date (required). YYYY-MM-DD.")
    end_date: date_type | None = Field(default=None, description="End date (required). YYYY-MM-DD.")
    multiplier: int = Field(default=1, ge=1, description="Bar multiplier (e.g. 1, 5).")
    timespan: Literal["second", "minute", "hour", "day", "week", "month", "quarter", "year"] = Field(
        default="day", description="Bar timespan."
    )

    # OCC contract normalization (see ``strict_text``): bare/padded contract
    # codes get the ``O:`` prefix; a bare underlying is a parameter error —
    # all before any upstream request.
    _normalize_symbol = occ_contract_symbol_validator()

    @model_validator(mode="after")
    def require_dates(self) -> ConvexvalueOptionBarsQueryParams:
        if not self.start_date or not self.end_date:
            raise ValueError("start_date and end_date are required for option historical data")
        if self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        return self


class ConvexvalueOptionBarsData(Data):
    """One option contract OHLCV bar.

    The four prices, volume and vwap are optional: a valid bar can carry a
    missing cell (CV answers bars with ``null`` there) and the row must
    survive instead of failing the command. ``0`` is data; only an absent
    cell is ``null``.
    """

    date: datetime | None = Field(default=None, description="Bar timestamp (CV t, epoch ms).")
    symbol: str | None = Field(default=None, description="Option contract ticker.")
    open: float | None = Field(default=None)
    high: float | None = Field(default=None)
    low: float | None = Field(default=None)
    close: float | None = Field(default=None)
    volume: float | None = Field(default=None)
    vwap: float | None = Field(default=None)
    transactions: int | None = Field(default=None, description="Trade count (CV n).")
    source: str = Field(default="convexvalue", description="Data source.")


class ConvexvalueOptionBarsFetcher(Fetcher[ConvexvalueOptionBarsQueryParams, list[ConvexvalueOptionBarsData]]):
    """Fetch option aggregate bars from ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueOptionBarsQueryParams:
        return ConvexvalueOptionBarsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueOptionBarsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            raw = await fetch_option_aggregates(
                ticker=query.symbol,
                multiplier=query.multiplier,
                timespan=query.timespan,
                date_from=query.start_date.isoformat(),
                date_to=query.end_date.isoformat(),
            )
        results = raw.get("results") or [] if isinstance(raw, dict) else []
        # A valid 0-bar answer (no ``results`` key, or ``results: null`` with
        # ``resultsCount: 0`` — checked in ``_check_payload``) yields no bars;
        # anything list-typed is iterated (non-dict rows are skipped).
        return [
            {
                "symbol": raw.get("ticker") if isinstance(raw, dict) else None,
                "date": _ms_to_datetime(bar.get("t")),
                "open": bar.get("o"),
                "high": bar.get("h"),
                "low": bar.get("l"),
                "close": bar.get("c"),
                "volume": bar.get("v"),
                "vwap": bar.get("vw"),
                "transactions": bar.get("n"),
                "source": "convexvalue",
            }
            for bar in results
            if isinstance(bar, dict)
        ]

    @staticmethod
    def transform_data(
        query: ConvexvalueOptionBarsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueOptionBarsData]]:
        del query, kwargs
        records = [ConvexvalueOptionBarsData.model_validate(row) for row in data]
        return AnnotatedResult(result=records, metadata={"returned": len(records)})


def _ms_to_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1000.0, tz=timezone.utc)
    except (TypeError, OSError, OverflowError, ValueError):
        return None
