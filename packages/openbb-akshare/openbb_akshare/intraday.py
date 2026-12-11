"""Exchange-session helpers for the openbb_akshare package.

Shared clocks: both markets live on ``Asia/Shanghai`` time, sessions run
Monday-Friday, and the official CLI surfaces mid-session data quality
problems as ``OpenBBWarning`` (never as errors, never in results metadata).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timezone
from typing import Any
from warnings import warn
from zoneinfo import ZoneInfo

from openbb_core.app.model.abstract.warning import OpenBBWarning

from .symbols import infer_market

_SHANGHAI = ZoneInfo("Asia/Shanghai")

#: Local wall-clock session windows (minute of day, inclusive start / exclusive end).
_SESSIONS: dict[str, tuple[tuple[int, int], ...]] = {
    "cn": ((570, 690), (780, 900)),  # 09:30-11:30, 13:00-15:00
    "hk": ((570, 720), (780, 960)),  # 09:30-12:00, 13:00-16:00
}


def now_utc() -> datetime:
    """Injectable clock: returns the current UTC instant (monkeypatch target for tests)."""
    return datetime.now(timezone.utc)


def _local_now(now: datetime | None) -> datetime:
    value = now if now is not None else now_utc()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_SHANGHAI)


def is_market_open(market: str, now: datetime | None = None) -> bool:
    """True when the exchange trades right now (Monday-Friday, local session windows)."""
    if market not in _SESSIONS:
        return False
    local = _local_now(now)
    if local.weekday() >= 5:  # Monday=0 ... Sunday=6
        return False
    minute_of_day = local.hour * 60 + local.minute
    return any(lo <= minute_of_day < hi for lo, hi in _SESSIONS[market])


def market_today(symbol: str | None = None, *, now: datetime | None = None) -> date:
    """Current date on the ``Asia/Shanghai`` clock."""
    del symbol
    return _local_now(now).date()


def last_bar_is_partial(symbol: str, last_date: Any, *, now: datetime | None = None) -> str | None:
    """Market name when the last bar is a mid-session snapshot, ``None`` otherwise."""
    market = infer_market(symbol)
    if not is_market_open(market, now):
        return None
    if str(last_date)[:10] == market_today(symbol, now=now).isoformat():
        return market
    return None


def warn_if_last_bar_partial(symbol: str | None, records: Sequence[Any], *, now: datetime | None = None) -> None:
    """Warn when the newest bar of a live session may be a partial-session snapshot.

    Accepts raw dicts and pydantic rows alike: any object exposing ``date`` works.
    """
    if symbol is None or not records:
        return
    last_date = records[-1]["date"] if isinstance(records[-1], dict) else getattr(records[-1], "date", None)
    market = last_bar_is_partial(symbol, last_date, now=now)
    if market is not None:
        warn(
            f"{symbol}: {market.upper()} market is currently open; the last bar may be "
            "a partial-session snapshot (OHLCV not final).",
            OpenBBWarning,
            stacklevel=2,
        )
