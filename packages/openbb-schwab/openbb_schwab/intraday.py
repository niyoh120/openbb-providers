"""US regular-session clock and the "last bar may be partial" warning.

Schwab is a US-only source, so every session fact is decided in
``America/New_York`` and the module needs no market routing.

Why the warning exists: ``equity.price.historical`` answers exactly what the
service returns, and during the regular session the newest candle is still
forming (its ``close``/``volume`` keep moving). The row stays data; the caller
is told once, as the official ``OpenBBWarning``, that the last bar is a
partial-session snapshot. ``results_metadata`` is left alone on purpose: the
warning is the official channel, and a metadata flag would duplicate it as a
second, divergent contract.
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from openbb_core.app.model.abstract.warning import OpenBBWarning

#: Schwab serves US equities only, so one timezone decides every session fact.
_NEW_YORK = ZoneInfo("America/New_York")

#: Regular session bounds (ET): 09:30 inclusive, 16:00 exclusive.
_OPEN_TIME = time(9, 30)
_CLOSE_TIME = time(16, 0)


def now_utc() -> datetime:
    """Current instant in UTC (module-level so tests can monkeypatch the clock)."""
    return datetime.now(timezone.utc)


def is_market_open(now: datetime | None = None) -> bool:
    """True during the US regular session: Monday-Friday, 09:30-16:00 ET.

    A naive ``now`` is read as market-local time, an aware one is converted.
    Holidays and early closes are not modelled: the source has no calendar, so
    the weekday/time window is the honest approximation.
    """
    moment = _new_york_time(now)
    if moment.weekday() > 4:  # 5 = Saturday, 6 = Sunday
        return False
    return _OPEN_TIME <= moment.time() < _CLOSE_TIME


def market_today(*, now: datetime | None = None) -> date:
    """The current date in ``America/New_York``."""
    return _new_york_time(now).date()


def last_bar_is_partial(last_date: Any, *, now: datetime | None = None) -> bool:
    """True when *last_date* is the ET day that is still trading right now.

    ``last_date`` is any bar timestamp (``date``, ``datetime`` or their ISO
    string form); only its first 10 characters (the ``YYYY-MM-DD`` day) are
    compared, so intraday bars keep working.
    """
    moment = _new_york_time(now)
    if not is_market_open(moment):
        return False
    return str(last_date)[:10] == market_today(now=moment).isoformat()


def warn_if_last_bar_partial(
    symbol: str | None,
    records: Sequence[Any],
    *,
    now: datetime | None = None,
) -> None:
    """Warn (``OpenBBWarning``) when the newest record is today's open session.

    ``records`` may hold dicts or Pydantic objects (both are what the fetchers
    produce); an empty sequence is a no-op.
    """
    if not records:
        return
    last = records[-1]
    last_date = last.get("date") if isinstance(last, dict) else getattr(last, "date", None)
    if not last_bar_is_partial(last_date, now=now):
        return
    warnings.warn(
        f"{symbol}: US market is currently open; the last bar may be a partial-session snapshot (OHLCV not final).",
        OpenBBWarning,
        stacklevel=2,
    )


def _new_york_time(now: datetime | None) -> datetime:
    """*now* (or the current instant) as an aware ``America/New_York`` datetime."""
    moment = now if now is not None else now_utc()
    if moment.tzinfo is None:
        return moment.replace(tzinfo=_NEW_YORK)
    return moment.astimezone(_NEW_YORK)
