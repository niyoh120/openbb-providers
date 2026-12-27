"""Regular-session clock and partial-last-bar warning for the TDX provider.

The provider answers with whatever bars the upstream holds, including the
still-forming bar of a session that is running right now. Official OpenBB
providers flag that case with an ``OpenBBWarning`` instead of silently handing
back a snapshot whose OHLCV is not final, so this module owns the bare minimum
of exchange-calendar knowledge needed for that flag:

- ``cn``: Shanghai 09:30-11:30 and 13:00-15:00, Monday to Friday;
- ``hk``: Hong Kong 09:30-12:00 and 13:00-16:00, Monday to Friday;
- ``us``: New York 09:30-16:00, Monday to Friday.

Weekends and exchange holidays are out of scope (no holiday calendar is
bundled): a weekday is assumed to trade. Every entry point takes an optional
``now`` so tests can pin the clock; ``now_utc`` is the single place that reads
the wall clock.

Index quotes (``SPX``/``HSI``/``^GSPC``...) are levels, never a partial equity
bar: a symbol that routes to an index service market is reported as complete.
The module also owns the kline-window truncation warning: a window answer cut
by the service's 20000-bar cap (``KlineWindow.truncated="max_window_bars"``)
lands in ``OBBject.warnings`` through :func:`warn_if_window_truncated`.
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from openbb_core.app.model.abstract.warning import OpenBBWarning

from .adapter import (
    HK_INDEX_SERVICE_CODES,
    INTL_INDEX_SERVICE_CODES,
    KLINE_TRUNCATED_MAX_WINDOW_BARS,
    KlineWindow,
    infer_market,
)

_SHANGHAI = ZoneInfo("Asia/Shanghai")
_NEW_YORK = ZoneInfo("America/New_York")

#: Half-open regular-session windows per market (local exchange time).
_SESSION_WINDOWS: dict[str, tuple[tuple[time, time], ...]] = {
    "us": ((time(9, 30), time(16, 0)),),
    "cn": ((time(9, 30), time(11, 30)), (time(13, 0), time(15, 0))),
    "hk": ((time(9, 30), time(12, 0)), (time(13, 0), time(16, 0))),
}

#: Message template for a bar that is still forming.
PARTIAL_BAR_WARNING = (
    "{symbol}: {market} market is currently open; the last bar may be a partial-session snapshot (OHLCV not final)."
)

#: Message for a kline window cut by the service's 20000-bar cap (the oldest
#: bars of the requested range are missing; ``meta.truncated=max_window_bars``).
TRUNCATED_WINDOW_WARNING = (
    "TDX kline window exceeded the service's 20000-bar cap; the oldest bars of the requested range are missing "
    "(meta.truncated=max_window_bars)."
)


def warn_if_window_truncated(records: Sequence[Any]) -> None:
    """Emit the official warning when the window answer was cut at 20000 bars.

    ``KlineWindow.truncated == "max_window_bars"`` means the requested range
    holds more bars than the service caps in one answer, so the oldest part of
    the window is silently missing from an otherwise successful result; that
    must ride ``OBBject.warnings`` like the partial-session flag. ``None`` and
    ``"limit"`` stay silent (the rows themselves are complete for what the
    service chose to return).
    """
    if not isinstance(records, KlineWindow) or records.truncated != KLINE_TRUNCATED_MAX_WINDOW_BARS:
        return
    warnings.warn(TRUNCATED_WINDOW_WARNING, OpenBBWarning, stacklevel=2)


def now_utc() -> datetime:
    """Current instant in UTC (module-level so tests can monkeypatch it)."""
    return datetime.now(timezone.utc)


def _as_utc(now: datetime | None) -> datetime:
    """Normalize the clock input: ``None`` reads the wall clock, naive means UTC."""
    stamp = now_utc() if now is None else now
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=timezone.utc)
    return stamp


def _market_zone(market: str) -> ZoneInfo:
    """Exchange time zone for a market id (US trades in New York, the rest here)."""
    return _NEW_YORK if market == "us" else _SHANGHAI


def _session_windows(market: str) -> tuple[tuple[time, time], ...]:
    return _SESSION_WINDOWS.get(market, ())


def is_market_open(market: str, now: datetime | None = None) -> bool:
    """True while ``market`` sits inside its regular session.

    Unknown/composite markets (``intl_index``, ``hk_index``, ``unknown``) have no
    equity session here and always answer ``False``.
    """
    windows = _session_windows(market)
    if not windows:
        return False
    local = _as_utc(now).astimezone(_market_zone(market))
    if local.weekday() >= 5:
        return False
    current = local.time()
    return any(start <= current < end for start, end in windows)


def market_today(symbol: str | None = None, *, now: datetime | None = None) -> date:
    """Calendar date of the exchange a symbol trades on (US in New York, else Shanghai)."""
    zone = _market_zone("us") if isinstance(symbol, str) and infer_market(symbol) == "us" else _SHANGHAI
    return _as_utc(now).astimezone(zone).date()


def _is_index_symbol(symbol: str) -> bool:
    """True when the symbol addresses an index level (never a partial equity bar).

    ``infer_market`` classifies indices as the equity market they belong to
    (``^GSPC`` -> ``us``, ``HSI.HK`` -> ``hk``); the index service code maps are
    what actually distinguish them.
    """
    value = symbol.strip().upper()
    if not value:
        return False
    if value.startswith("^"):
        return True
    return value in INTL_INDEX_SERVICE_CODES or value.split(".", 1)[0] in HK_INDEX_SERVICE_CODES


def last_bar_is_partial(symbol: str, last_date: Any, *, now: datetime | None = None) -> str | None:
    """Return the market id when ``last_date`` is today's bar of a running session."""
    market = infer_market(symbol)
    if _is_index_symbol(symbol):
        return None
    if not is_market_open(market, now):
        return None
    if str(last_date)[:10] != market_today(symbol, now=now).isoformat():
        return None
    return market


def _record_date(record: Any) -> Any:
    """Read the bar date from a dict row or a Pydantic model instance."""
    if isinstance(record, dict):
        return record.get("date")
    return getattr(record, "date", None)


def warn_if_last_bar_partial(symbol: str | None, records: Sequence[Any], *, now: datetime | None = None) -> None:
    """Emit the official warning when the newest record is an in-session snapshot."""
    if not isinstance(symbol, str) or not records:
        return
    market = last_bar_is_partial(symbol, _record_date(records[-1]), now=now)
    if market is None:
        return
    warnings.warn(
        PARTIAL_BAR_WARNING.format(symbol=symbol, market=market.upper()),
        OpenBBWarning,
        stacklevel=2,
    )
