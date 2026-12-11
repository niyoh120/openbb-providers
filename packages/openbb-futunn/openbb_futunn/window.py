"""UTC day windows for the Futu news command.

Same convention as the other news packages: everything works on **UTC
calendar days**, a publication instant belongs to exactly one UTC day
regardless of the host time zone, and a window ``[start, end]`` is closed on
both ends. Defaults follow ``resolve_news_window``:

- both dates given -> that closed window;
- only ``end`` -> the look-back ending on ``end``;
- only ``start`` -> from ``start`` to the UTC today;
- neither -> the look-back ending on the UTC today.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

#: Default look-back when the caller gives no window.
DEFAULT_NEWS_WINDOW_DAYS = 7
#: Longest calendar span (in days) sent to the futunn financial-calendar
#: endpoint per request: a wider window is silently truncated upstream (a
#: whole month answered one page while its weeks summed to 1,079 rows), so
#: every calendar window is read in segments of at most this size.
MAX_CALENDAR_SEGMENT_DAYS = 7
#: ``limit`` always has a value and never exceeds the hard cap, so one call can
#: never pull an unbounded number of rows; page through with ``offset``.
DEFAULT_NEWS_LIMIT = 100
MAX_NEWS_LIMIT = 500

UTC = timezone.utc


def utc_today(now: datetime | None = None) -> date:
    """The UTC calendar day of *now* (default: the current instant)."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return current.astimezone(UTC).date()


def to_utc(moment: datetime) -> datetime:
    """Attach UTC to a naive instant; convert an aware one."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def utc_day(moment: datetime | date) -> date:
    """The UTC calendar day of an instant."""
    if isinstance(moment, datetime):
        return to_utc(moment).date()
    if isinstance(moment, date):
        return moment
    raise TypeError(f"expected datetime or date, got {type(moment).__name__}")


def resolve_news_window(
    start: date | None,
    end: date | None,
    *,
    today: date | None = None,
    days: int = DEFAULT_NEWS_WINDOW_DAYS,
) -> tuple[date, date]:
    """Validate then resolve the closed UTC-day window.

    A reversed explicit window is rejected before any upstream request; ``days``
    is the look-back when only ``end`` (or nothing) is given.
    """
    if start is not None and end is not None and start > end:
        raise ValueError(f"start_date {start.isoformat()} is after end_date {end.isoformat()}")
    today = today or utc_today()
    if start is not None and end is not None:
        return start, end
    if end is not None:
        return _shift(end, -(days - 1)), end
    if start is not None:
        return start, max(start, today)
    return _shift(today, -(days - 1)), today


def within_days(moment: datetime | date, start: date, end: date) -> bool:
    """True when the instant's UTC day lies in the closed ``[start, end]`` window."""
    return start <= utc_day(moment) <= end


def resolve_calendar_window(
    start: date | None,
    end: date | None,
    *,
    today: date | None = None,
) -> tuple[date, date]:
    """Validate then resolve the closed UTC-day window of a calendar command.

    A reversed explicit window is rejected before any upstream request. With
    no dates (or a single bound) the window collapses to the UTC today — the
    calendars are point-in-time reads, not look-backs.
    """
    if start is not None and end is not None and start > end:
        raise ValueError(f"start_date {start.isoformat()} is after end_date {end.isoformat()}")
    today = today or utc_today()
    if start is not None and end is not None:
        return start, end
    if end is not None:
        return end, end
    if start is not None:
        return start, max(start, today)
    return today, today


def day_segments(start: date, end: date, size: int) -> list[tuple[date, date]]:
    """Split the inclusive ``[start, end]`` window into contiguous chunks of at most ``size`` days.

    One request never spans more calendar days than the upstream answers
    completely, and a failure can be pinned to the exact dates it covers.
    """
    if size < 1:
        raise ValueError("segment size must be >= 1")
    if start > end:
        return []
    segments: list[tuple[date, date]] = []
    cursor = start
    step = timedelta(days=size - 1)
    while cursor <= end:
        seg_end = min(cursor + step, end)
        segments.append((cursor, seg_end))
        cursor = seg_end + timedelta(days=1)
    return segments


def date_range_key(start: date, end: date) -> str:
    """Stable human-readable label of a date range for coverage reports."""
    return start.isoformat() if start == end else f"{start.isoformat()}..{end.isoformat()}"


def _shift(day: date, days: int) -> date:
    """``day + days`` clamped to the representable range."""
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return date.min if days < 0 else date.max
