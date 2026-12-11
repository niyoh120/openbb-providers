"""Trading-session rules: default lookback anchoring and partial-bar warnings.

Two behaviors read the market's own wall clock here, never the host timezone:

- a missing ``start_date`` is anchored on the market-local day
  (:func:`market_today`), so a CN query is dated in Asia/Shanghai and a US query
  in America/New_York;
- when the market sits inside its regular session and the newest bar's date is
  the market-local today, that bar may still be an in-progress snapshot, so the
  official ``OpenBBWarning`` is emitted through :func:`warn_if_last_bar_partial`.

Only the regular sessions are modelled (no pre/post market, no holiday
calendar): US 09:30-16:00, CN 09:30-11:30 and 13:00-15:00, HK 09:30-12:00 and
13:00-16:00, Monday to Friday, in the market's local time. A bar dated before
the market-local today is final; so is any bar outside the session.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time, timezone
from typing import Any
from warnings import warn
from zoneinfo import ZoneInfo

from openbb_core.app.model.abstract.warning import OpenBBWarning

from .symbols import infer_market

_SHANGHAI = ZoneInfo("Asia/Shanghai")
_NEW_YORK = ZoneInfo("America/New_York")

#: Regular-session windows per market, in the market's own wall clock.
_SESSIONS: dict[str, tuple[tuple[time, time], ...]] = {
    "us": ((time(9, 30), time(16, 0)),),
    "cn": ((time(9, 30), time(11, 30)), (time(13, 0), time(15, 0))),
    "hk": ((time(9, 30), time(12, 0)), (time(13, 0), time(16, 0))),
}

#: Zone dating a symbol that is not a US one; everything else is Asia/Shanghai.
_DEFAULT_ZONE = _SHANGHAI


def now_utc() -> datetime:
    """Current UTC instant; module-level so tests can freeze it."""
    return datetime.now(timezone.utc)


def _in_zone(now: datetime | None, zone: ZoneInfo) -> datetime:
    """``now`` rendered in ``zone``; a naive value is read as UTC, ``None`` as the current instant."""
    moment = now_utc() if now is None else now
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(zone)


def is_market_open(market: str, now: datetime | None = None) -> bool:
    """True when ``market`` is inside its regular session at ``now``."""
    windows = _SESSIONS.get(market)
    if not windows:
        return False
    local = _in_zone(now, _NEW_YORK if market == "us" else _SHANGHAI)
    if local.weekday() >= 5:
        return False
    clock = local.time()
    return any(start <= clock < end for start, end in windows)


def market_today(symbol: str | None = None, *, now: datetime | None = None) -> date:
    """The market-local day of ``now``: New York for US symbols, Shanghai otherwise."""
    is_us = isinstance(symbol, str) and infer_market(symbol) == "us"
    return _in_zone(now, _NEW_YORK if is_us else _DEFAULT_ZONE).date()


def last_bar_is_partial(symbol: str, last_date: Any, *, now: datetime | None = None) -> str | None:
    """The market name when the newest bar can still be an in-progress session snapshot."""
    market = infer_market(symbol)
    if not is_market_open(market, now):
        return None
    if str(last_date)[:10] == market_today(symbol, now=now).isoformat():
        return market
    return None


def warn_if_last_bar_partial(symbol: str | None, records: Sequence[Any], *, now: datetime | None = None) -> None:
    """Emit the official warning when ``records`` ends on a possibly partial bar."""
    if not records:
        return
    latest = records[-1]
    last_date = latest.get("date") if isinstance(latest, dict) else getattr(latest, "date", None)
    if last_date is None:
        return
    market = last_bar_is_partial(symbol or "", last_date, now=now)
    if market is None:
        return
    warn(
        f"{symbol}: {market.upper()} market is currently open; "
        "the last bar may be a partial-session snapshot (OHLCV not final).",
        OpenBBWarning,
        stacklevel=2,
    )
