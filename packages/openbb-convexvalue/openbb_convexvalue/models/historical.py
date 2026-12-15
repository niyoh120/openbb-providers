"""Equity/ETF/index historical prices: the FMP chart endpoints through the CV ``fmp/stable`` proxy.

Three official OpenBB shared models read the ten FMP ``/stable`` chart endpoints (one fetcher
per model, same ten endpoints each — FMP serves US equities, ETFs and ``^``-prefixed indices
alike):

- ``ConvexvalueEquityHistoricalFetcher`` (``EquityHistorical``): daily
  ``historical-price-eod/{full,dividend-adjusted,non-split-adjusted}`` and intraday
  ``historical-chart/{1min,5min,15min,30min,1hour,4hour}``;
- ``ConvexvalueEtfHistoricalFetcher`` (``EtfHistorical``) and
  ``ConvexvalueIndexHistoricalFetcher`` (``IndexHistorical``): the same ten endpoints.
Upstream contract (verified against the CV proxy): every endpoint answers a JSON array
newest-first; params are ``symbol`` (required), inclusive calendar dates ``from``/``to``, and —
intraday only — the ``nonadjusted`` flag. ``historical-price-eod/full`` rows carry
``{symbol, date, open, high, low, close, volume, change, changePercent, vwap}``; the two other
EOD shapes carry ``adjOpen/adjHigh/adjLow/adjClose`` instead of OHLC (and no
``change``/``changePercent``/``vwap``); intraday rows carry ``{date, open, high, low, close,
volume}`` with **no** ``symbol`` key and naive ``America/New_York`` timestamps
(``YYYY-MM-DD HH:MM:SS``). ``historical-price-eod/light`` is intentionally unused: it carries no
OHLC and is unreachable from the official parameter space.

Every upstream call is row-capped (EOD: 5000 rows anchored at ``to``; intraday caps vary per
interval), so each request window is split with :func:`day_segments` into segments small enough
that no single call can be truncated. Segments are read oldest-first, rows are de-duplicated on
``(symbol, date)``, sorted ascending, and stamped with the requested ``symbol`` and
``source="convexvalue"``. A comma-separated multi-symbol request fans out into one segmented
read per symbol. An empty answer is an empty success; an FMP error envelope, a non-array body or
a malformed row raises :class:`ConvexValueError` through the shared ``fetch_fmp_rows`` contract;
HTTP 401/402/429 stop the command's source in the shared transport.
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from datetime import date as date_type
from datetime import datetime, time, timedelta
from typing import Any, Literal

from openbb_core.app.model.abstract.warning import OpenBBWarning
from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.equity_historical import (
    EquityHistoricalData as StandardEquityHistoricalData,
)
from openbb_core.provider.standard_models.equity_historical import (
    EquityHistoricalQueryParams as StandardEquityHistoricalQueryParams,
)
from openbb_core.provider.standard_models.etf_historical import (
    EtfHistoricalData as StandardEtfHistoricalData,
)
from openbb_core.provider.standard_models.etf_historical import (
    EtfHistoricalQueryParams as StandardEtfHistoricalQueryParams,
)
from openbb_core.provider.standard_models.index_historical import (
    IndexHistoricalData as StandardIndexHistoricalData,
)
from openbb_core.provider.standard_models.index_historical import (
    IndexHistoricalQueryParams as StandardIndexHistoricalQueryParams,
)
from pydantic import Field, field_validator, model_validator

from ..errors import ConvexValueError
from ..fmp import (
    SOURCE_NAME,
    as_date,
    as_float,
    as_int,
    day_segments,
    fetch_fmp_rows,
    to_fmp_symbol,
)
from ..transport import command_scope
from ..window import NEW_YORK, UTC, parse_naive_datetime

#: Bar intervals spelled exactly as this source serves them (no ``60m``/``1w``/``1M`` aliases).
Interval = Literal["1m", "5m", "15m", "30m", "1h", "4h", "1d"]

#: Adjustment modes of the daily endpoints; ``splits_only`` is the upstream's own default
#: (``historical-price-eod/full``). ``None`` resolves to it so OpenBB core's merged
#: ``ExtraParams`` default stays ``None`` across providers.
Adjustment = Literal["splits_only", "splits_and_dividends", "unadjusted"]
DEFAULT_ADJUSTMENT: Adjustment = "splits_only"

#: Default ``start_date`` lookback per interval (calendar days) when the caller gives none,
#: counted back from the explicit ``end_date`` or the current ``America/New_York`` date
#: (sibling Schwab/TDX convention: a bounded default request instead of full history).
DEFAULT_LOOKBACK_DAYS: dict[str, int] = {
    "1m": 5,
    "5m": 10,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "4h": 90,
    "1d": 90,
}

#: Largest calendar window of one daily upstream call. The EOD endpoints cap a response at
#: 5000 rows anchored at ``to``; ~252 trading days/year keeps 3650 calendar days (~2520 bars)
#: well under that cap.
EOD_SEGMENT_DAYS = 3650

#: Regular-session bars per trading day on each intraday endpoint (live-probed upstream).
INTRADAY_BARS_PER_DAY: dict[str, int] = {
    "1m": 390,
    "5m": 78,
    "15m": 26,
    "30m": 13,
    "1h": 7,
    "4h": 2,
}

#: Largest calendar window of one intraday upstream call. Bars only print on trading days
#: (~5 of every 7 calendar days), so the real worst case is trading days per segment
#: (a 123-calendar-day window holds at most 89 weekdays). Budgets are sized so the
#: worst-case rows stay strictly below the live-probed per-call row maximum
#: (1m 1170, 5m 624, 15m 832, 30m 273, 1h 438, 4h 247):
#: 1m 2d->2tD x390=780, 5m 6d->5tD x78=390, 15m 30d->22tD x26=572, 30m 20d->15tD x13=195,
#: 1h 62d->45tD x7=315, 4h 123d->89tD x2=178. The every-calendar-day ceiling
#: (2x390=780, 6x78=468, 30x26=780, 20x13=260, 62x7=434, 123x2=246) stays under the
#: caps too, as a belt-and-suspenders second bound.
INTRADAY_SEGMENT_DAYS: dict[str, int] = {
    "1m": 2,
    "5m": 6,
    "15m": 30,
    "30m": 20,
    "1h": 62,
    "4h": 123,
}

#: Interval -> FMP chart endpoint (the interval is encoded in the endpoint, never in a param).
INTRADAY_ENDPOINT_BY_INTERVAL: dict[str, str] = {
    "1m": "historical-chart/1min",
    "5m": "historical-chart/5min",
    "15m": "historical-chart/15min",
    "30m": "historical-chart/30min",
    "1h": "historical-chart/1hour",
    "4h": "historical-chart/4hour",
}

#: Adjustment -> FMP daily endpoint.
EOD_ENDPOINT_BY_ADJUSTMENT: dict[str, str] = {
    "splits_only": "historical-price-eod/full",
    "splits_and_dividends": "historical-price-eod/dividend-adjusted",
    "unadjusted": "historical-price-eod/non-split-adjusted",
}


# --------------------------------------------------------------------------- #
# clock & regular session (local mirror of the sibling intraday helpers)
# --------------------------------------------------------------------------- #


def now_utc() -> datetime:
    """Current instant in UTC (module-level so tests can monkeypatch the clock)."""
    return datetime.now(UTC)


def new_york_today(*, now: datetime | None = None) -> date_type:
    """The current calendar date in ``America/New_York``."""
    moment = now if now is not None else now_utc()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(NEW_YORK).date()


def _is_regular_session(moment: datetime) -> bool:
    """True Monday-Friday 09:30-16:00 ET (no holiday calendar: the honest approximation)."""
    if moment.weekday() > 4:  # 5 = Saturday, 6 = Sunday
        return False
    return time(9, 30) <= moment.time() < time(16, 0)


def warn_if_last_bar_partial(
    symbol: str | None,
    records: Sequence[Any],
    *,
    now: datetime | None = None,
) -> None:
    """Warn (``OpenBBWarning``) when the newest record is today's open US session.

    The row stays data; the warning is the official channel, so the result metadata
    stays exactly ``{"returned": n}``. ``records`` may hold dicts or Pydantic objects;
    an empty sequence is a no-op. Only the first ten characters of the last record's
    ``date`` (its ``YYYY-MM-DD`` day) are compared, so intraday bars keep working.
    """
    if not records:
        return
    last = records[-1]
    last_date = last.get("date") if isinstance(last, dict) else getattr(last, "date", None)
    moment = now if now is not None else now_utc()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    local = moment.astimezone(NEW_YORK)
    if not _is_regular_session(local):
        return
    if str(last_date)[:10] != local.date().isoformat():
        return
    warnings.warn(
        f"{symbol}: US market is currently open; the last bar may be a partial-session snapshot (OHLCV not final).",
        OpenBBWarning,
        stacklevel=2,
    )


# --------------------------------------------------------------------------- #
# query parameters (shared contract across the three standard models)
# --------------------------------------------------------------------------- #


def _chart_symbol(value: Any) -> str:
    """Spelled-form symbol check: strings only, no blank (list) items, upper-cased.

    The standard ``to_upper`` validator would crash on a non-string (``None.upper()``);
    replacing it rejects ``None``/``""``/``"   "``/``bool``/``int`` at the parameter layer
    with zero upstream requests. A comma-separated list with any blank item is rejected.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError("symbol must be a non-empty string")
    symbols = [part.strip() for part in value.split(",")]
    if any(not part for part in symbols):
        raise ValueError("symbol list contains a blank item")
    return ",".join(part.upper() for part in symbols)


def _chart_window_validate(start_date: Any, end_date: Any, adjustment: Any) -> Adjustment:
    """Shared window/adjustment validation: reversed window rejects, ``None`` resolves."""
    if start_date and end_date and start_date > end_date:
        raise ValueError("start_date comes after end_date")
    return DEFAULT_ADJUSTMENT if adjustment is None else adjustment


def _with_default_lookback(params: dict[str, Any]) -> dict[str, Any]:
    """Fill the per-interval default ``start_date`` when the caller gave none.

    The anchor is the explicit ``end_date`` when readable, else the current
    ``America/New_York`` date. An unparseable ``end_date`` skips the default so
    Pydantic reports the bad value instead of a default one masking it.
    """
    updated = dict(params)
    if updated.get("start_date") is None:
        interval = updated.get("interval") or "1d"
        if isinstance(interval, str) and interval in DEFAULT_LOOKBACK_DAYS:
            anchor = _lookback_anchor(updated.get("end_date"))
            if anchor is not None:
                updated["start_date"] = anchor - timedelta(days=DEFAULT_LOOKBACK_DAYS[interval])
    return updated


def _lookback_anchor(end_date: Any) -> date_type | None:
    """The day the default lookback counts back from; ``None`` when unreadable."""
    if end_date is None:
        return new_york_today()
    if isinstance(end_date, datetime):
        return end_date.date()
    if isinstance(end_date, date_type):
        return end_date
    try:
        return date_type.fromisoformat(str(end_date)[:10])
    except ValueError:
        return None


def _endpoint_for(interval: str, adjustment: str) -> tuple[str, bool]:
    """``(endpoint, is_intraday)`` for the resolved interval/adjustment pair."""
    if interval == "1d":
        return EOD_ENDPOINT_BY_ADJUSTMENT[adjustment], False
    return INTRADAY_ENDPOINT_BY_INTERVAL[interval], True


class ConvexvalueEquityHistoricalQueryParams(StandardEquityHistoricalQueryParams):
    """Equity historical price query (symbol, interval, adjustment, optional window)."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    interval: Interval = Field(default="1d", description="Bar interval.")
    adjustment: Adjustment | None = Field(
        default=None,
        description=(
            "Price adjustment of the daily endpoints: 'splits_only' (default), "
            "'splits_and_dividends' or 'unadjusted'. Intraday bars map the first two to "
            "adjusted and the last to nonadjusted feeds."
        ),
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings and blanks before any request."""
        return _chart_symbol(value)

    @model_validator(mode="after")
    def validate_window(self) -> ConvexvalueEquityHistoricalQueryParams:
        self.adjustment = _chart_window_validate(self.start_date, self.end_date, self.adjustment)
        return self


class ConvexvalueEtfHistoricalQueryParams(StandardEtfHistoricalQueryParams):
    """ETF historical price query (same interval/adjustment contract as equities)."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    interval: Interval = Field(default="1d", description="Bar interval.")
    adjustment: Adjustment | None = Field(
        default=None,
        description=(
            "Price adjustment of the daily endpoints: 'splits_only' (default), "
            "'splits_and_dividends' or 'unadjusted'. Intraday bars map the first two to "
            "adjusted and the last to nonadjusted feeds."
        ),
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings and blanks before any request."""
        return _chart_symbol(value)

    @model_validator(mode="after")
    def validate_window(self) -> ConvexvalueEtfHistoricalQueryParams:
        self.adjustment = _chart_window_validate(self.start_date, self.end_date, self.adjustment)
        return self


class ConvexvalueIndexHistoricalQueryParams(StandardIndexHistoricalQueryParams):
    """Index historical price query (same interval/adjustment contract as equities)."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    interval: Interval = Field(default="1d", description="Bar interval.")
    adjustment: Adjustment | None = Field(
        default=None,
        description=(
            "Price adjustment of the daily endpoints: 'splits_only' (default), "
            "'splits_and_dividends' or 'unadjusted'. Indices carry no corporate actions, "
            "so every mode answers raw levels in practice."
        ),
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Replace the standard's ``to_upper``: reject non-strings and blanks before any request."""
        return _chart_symbol(value)

    @model_validator(mode="after")
    def validate_window(self) -> ConvexvalueIndexHistoricalQueryParams:
        self.adjustment = _chart_window_validate(self.start_date, self.end_date, self.adjustment)
        return self


# --------------------------------------------------------------------------- #
# data models (standard fields + this source's extra columns)
# --------------------------------------------------------------------------- #


class ConvexvalueEquityHistoricalData(StandardEquityHistoricalData):
    """One equity OHLCV bar (daily or intraday) plus the FMP chart extras.

    Every price cell is optional on purpose (the ``openbb-schwab`` sibling
    convention): a valid bar can carry a missing or non-finite cell and the row
    must survive with ``null`` instead of failing the whole command. ``volume``
    /``vwap`` are optional on the standard model already; ``change`` and
    ``change_percent`` (a normalized fraction, not percent points) exist only on
    the daily ``full`` shape and read as ``null`` elsewhere.
    """

    open: float | None = Field(default=None, description="Open price (null when the upstream has none).")
    high: float | None = Field(default=None, description="High price (null when the upstream has none).")
    low: float | None = Field(default=None, description="Low price (null when the upstream has none).")
    close: float | None = Field(default=None, description="Close price (null when the upstream has none).")
    change: float | None = Field(default=None, description="Change vs the previous close (daily full shape only).")
    change_percent: float | None = Field(
        default=None,
        description="Percent change vs the previous close, as a normalized fraction (6.21% -> 0.0621).",
        json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100},
    )
    source: str = Field(default="convexvalue", description="Data source.")


class ConvexvalueEtfHistoricalData(StandardEtfHistoricalData):
    """One ETF OHLCV bar; the standard's required positive OHLC relaxes to nullable
    (a missing cell keeps the row) and ``volume`` keeps its nullable ``int``."""

    open: float | None = Field(default=None, description="Open price (null when the upstream has none).")
    high: float | None = Field(default=None, description="High price (null when the upstream has none).")
    low: float | None = Field(default=None, description="Low price (null when the upstream has none).")
    close: float | None = Field(default=None, description="Close price (null when the upstream has none).")
    volume: int | None = Field(default=None, description="Traded volume (null when the upstream has none).")
    source: str = Field(default="convexvalue", description="Data source.")


class ConvexvalueIndexHistoricalData(StandardIndexHistoricalData):
    """One index OHLCV bar plus the daily ``full`` extras (``vwap``/``change`` columns)."""

    vwap: float | None = Field(default=None, description="Volume-weighted average price (daily full shape only).")
    change: float | None = Field(default=None, description="Change vs the previous close (daily full shape only).")
    change_percent: float | None = Field(
        default=None,
        description="Percent change vs the previous close, as a normalized fraction (6.21% -> 0.0621).",
        json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100},
    )
    source: str = Field(default="convexvalue", description="Data source.")


# --------------------------------------------------------------------------- #
# row normalization & the segmented read
# --------------------------------------------------------------------------- #


def _fraction(value: Any) -> float | None:
    """FMP percentage points -> the normalized fraction (6.21 -> 0.0621); a real ``0`` stays ``0.0``."""
    percent = as_float(value)
    return None if percent is None else percent / 100.0


def _bar_record(row: dict[str, Any], *, symbol: str, shape: str) -> dict[str, Any] | None:
    """One upstream chart row -> a flat record; an undated row is dropped (``None``).

    ``shape`` is ``"intraday"`` (no ``symbol`` key upstream, naive local stamp),
    ``"eod_full"`` (``changePercent`` normalized, ``vwap``/``change`` kept) or
    ``"eod_adjusted"`` (``adjOpen``/``adjHigh``/``adjLow``/``adjClose`` become the OHLC).
    Missing/non-finite numeric cells read as ``None``.
    """
    if shape == "intraday":
        stamp = parse_naive_datetime(row.get("date"))
    else:
        stamp = as_date(row.get("date"))
    if stamp is None:
        return None
    record: dict[str, Any] = {"symbol": symbol, "date": stamp, "source": SOURCE_NAME}
    if shape == "intraday":
        record.update(
            open=as_float(row.get("open")),
            high=as_float(row.get("high")),
            low=as_float(row.get("low")),
            close=as_float(row.get("close")),
            volume=as_int(row.get("volume")),
        )
    elif shape == "eod_full":
        record.update(
            open=as_float(row.get("open")),
            high=as_float(row.get("high")),
            low=as_float(row.get("low")),
            close=as_float(row.get("close")),
            volume=as_int(row.get("volume")),
            vwap=as_float(row.get("vwap")),
            change=as_float(row.get("change")),
            change_percent=_fraction(row.get("changePercent")),
        )
    else:  # eod_adjusted: adj keys carry the prices (plain keys as a defensive fallback)
        record.update(
            open=as_float(row.get("adjOpen", row.get("open"))),
            high=as_float(row.get("adjHigh", row.get("high"))),
            low=as_float(row.get("adjLow", row.get("low"))),
            close=as_float(row.get("adjClose", row.get("close"))),
            volume=as_int(row.get("volume")),
        )
    return record


def _as_date(value: Any) -> date_type | None:
    """A query date as a ``date`` (a datetime is truncated to its day); invalid -> ``None``."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date_type):
        return value
    if isinstance(value, str):
        try:
            return date_type.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


async def _fetch_chart_rows(query: Any, credentials: dict[str, str] | None) -> list[dict[str, Any]]:
    """The segmented upstream read shared by the three chart fetchers.

    One segmented read per requested symbol (comma-separated lists fan out), segments
    oldest-first, rows de-duplicated on ``(symbol, date)`` and sorted ascending. An
    upstream answer that carried rows but yields zero dated rows raises
    :class:`ConvexValueError` (an empty answer stays an empty success).
    """
    endpoint, intraday = _endpoint_for(query.interval, query.adjustment)
    start = _as_date(query.start_date)
    plan_end = _as_date(query.end_date) or new_york_today()
    if start is None:
        # Direct Query() construction without transform_query: no default window exists.
        raise ConvexValueError("start_date is required (the fetcher's transform_query fills the default)")
    segment_days = INTRADAY_SEGMENT_DAYS[query.interval] if intraday else EOD_SEGMENT_DAYS
    segments = day_segments(start, plan_end, segment_days)
    nonadjusted = query.adjustment == "unadjusted"

    collected: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    upstream_rows = 0
    shape = "intraday" if intraday else ("eod_full" if endpoint.endswith("/full") else "eod_adjusted")
    with command_scope(credentials):
        for symbol in query.symbol.split(","):
            fmp_symbol = to_fmp_symbol(symbol)
            for seg_start, seg_end in segments:
                body: dict[str, Any] = {
                    "symbol": fmp_symbol,
                    "from": seg_start.isoformat(),
                    "to": seg_end.isoformat(),
                }
                if intraday:
                    body["nonadjusted"] = nonadjusted
                rows = await fetch_fmp_rows(endpoint, **body)
                upstream_rows += len(rows)
                for row in rows:
                    record = _bar_record(row, symbol=fmp_symbol, shape=shape)
                    if record is None:
                        continue
                    key = (record["symbol"], record["date"].isoformat())
                    if key in seen:
                        continue
                    seen.add(key)
                    collected.append(record)
    if upstream_rows and not collected:
        raise ConvexValueError(f"FMP endpoint {endpoint} returned no dated row in {upstream_rows} row(s)")
    collected.sort(key=lambda record: record["date"])
    return collected


def _chart_result(query: Any, data: list[dict[str, Any]], data_cls: type) -> AnnotatedResult[Any]:
    """Validate the records and answer with metadata exactly ``{"returned": n}``."""
    records = [data_cls.model_validate(row) for row in data]
    warn_if_last_bar_partial(query.symbol, records)
    return AnnotatedResult(result=records, metadata={"returned": len(records)})


# --------------------------------------------------------------------------- #
# fetchers
# --------------------------------------------------------------------------- #


class ConvexvalueEquityHistoricalFetcher(
    Fetcher[ConvexvalueEquityHistoricalQueryParams, list[ConvexvalueEquityHistoricalData]]
):
    """Fetch US equity OHLCV history through ConvexValue (the FMP chart endpoints)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEquityHistoricalQueryParams:
        return ConvexvalueEquityHistoricalQueryParams(**_with_default_lookback(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEquityHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_chart_rows(query, credentials)

    @staticmethod
    def transform_data(
        query: ConvexvalueEquityHistoricalQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEquityHistoricalData]]:
        del kwargs
        return _chart_result(query, data, ConvexvalueEquityHistoricalData)


class ConvexvalueEtfHistoricalFetcher(Fetcher[ConvexvalueEtfHistoricalQueryParams, list[ConvexvalueEtfHistoricalData]]):
    """Fetch ETF OHLCV history through ConvexValue (the FMP chart endpoints)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEtfHistoricalQueryParams:
        return ConvexvalueEtfHistoricalQueryParams(**_with_default_lookback(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEtfHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_chart_rows(query, credentials)

    @staticmethod
    def transform_data(
        query: ConvexvalueEtfHistoricalQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEtfHistoricalData]]:
        del kwargs
        return _chart_result(query, data, ConvexvalueEtfHistoricalData)


class ConvexvalueIndexHistoricalFetcher(
    Fetcher[ConvexvalueIndexHistoricalQueryParams, list[ConvexvalueIndexHistoricalData]]
):
    """Fetch index OHLCV history through ConvexValue (the FMP chart endpoints)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueIndexHistoricalQueryParams:
        return ConvexvalueIndexHistoricalQueryParams(**_with_default_lookback(params))

    @staticmethod
    async def aextract_data(
        query: ConvexvalueIndexHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_chart_rows(query, credentials)

    @staticmethod
    def transform_data(
        query: ConvexvalueIndexHistoricalQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueIndexHistoricalData]]:
        del kwargs
        return _chart_result(query, data, ConvexvalueIndexHistoricalData)
