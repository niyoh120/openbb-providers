"""Time helpers for the FMP news rows (official openbb_fmp paging contract).

FMP buckets articles by America/New_York dates and prints offset-free
timestamps; ``new_york_naive_as_utc`` applies the documented convention and
returns the publication instant in UTC. Page bounds travel as calendar dates
exactly as the caller gave them: the paging contract is upstream's own
(``page``/``limit``), so no window resolution happens here.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

#: Default ``limit`` of a news query (rows per upstream page).
DEFAULT_NEWS_LIMIT = 100
#: FMP's single-page cap; ``limit`` never exceeds it (official openbb_fmp).
MAX_NEWS_LIMIT = 250
#: Largest page index FMP accepts (official openbb_fmp caps ``page`` at 100).
FMP_NEWS_MAX_PAGE = 100

UTC = timezone.utc
NEW_YORK = ZoneInfo("America/New_York")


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


def new_york_naive_as_utc(text: str) -> datetime | None:
    """Interpret an FMP timestamp as an instant and return UTC.

    An explicit offset (``...-05:00``, ``...Z``) is honoured; only an
    offset-free stamp is read as America/New_York, with DST taken from the zone
    database. An unparseable print yields ``None`` (the row is dropped: an
    article that cannot be placed on a timeline is malformed).
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        parsed = parse_naive_datetime(raw)
        if parsed is None:
            return None
    aware = parsed if parsed.tzinfo else parsed.replace(tzinfo=NEW_YORK)
    try:
        return aware.astimezone(UTC)
    except (OverflowError, OSError, ValueError):
        return None


def parse_naive_datetime(text: str) -> datetime | None:
    """Parse ``YYYY-MM-DD[ HH:MM[:SS]]`` into a naive datetime, else ``None``."""
    raw = str(text or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None
