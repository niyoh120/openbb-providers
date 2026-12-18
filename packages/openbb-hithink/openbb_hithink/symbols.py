"""Symbol normalization and Asia/Shanghai timestamp helpers for openbb_hithink."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .errors import HithinkParameterError

SHANGHAI_TZ = timezone(timedelta(hours=8))
UTC_TZ = timezone.utc

_A_SHARE_SUFFIX_MAP = {
    "SH": "SH",
    "SS": "SH",
    "XSHG": "SH",
    "SZ": "SZ",
    "XSHE": "SZ",
    "BJ": "BJ",
}

_A_SHARE_RE = re.compile(r"^([0-9]{6})\.([A-Z]+)$")
_THSCODE_RE = re.compile(r"^[A-Z0-9_\-]+\.[A-Z0-9]+$")


def require_string_symbol(value: Any, *, field_name: str = "symbol") -> str:
    """Require a non-empty string symbol (reject CLI int/bool/list literals)."""
    if not isinstance(value, str):
        raise ValueError(
            f"{field_name} must be a valid string with market suffix (e.g. '600519.SH'), got {type(value).__name__}"
        )
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty")
    return cleaned


#: CLI-coercion hint for string-only search queries: the OpenBB CLI runs every
#: token through ``ast.literal_eval``, so bare pure digits become integers and
#: leading zeros are lost (or raise). Nested quotes preserve ``str``.
QUERY_HINT = (
    "OpenBB CLI evaluates bare digits as integers; quote pure-digit queries as --query '\"600519\"' or use --batch"
)


def require_string_query(value: Any, *, field_name: str = "query") -> Any:
    """Strict ``str``-only search query: reject ``bool`` and every non-``str``.

    ``None`` passes through untouched (pydantic's own required-field check
    reports it); everything else that is not a ``str`` fails *before* any
    upstream request, with the CLI pure-digit quoting hint attached.
    """
    if value is None or isinstance(value, str):
        return value
    received = "bool" if isinstance(value, bool) else type(value).__name__
    raise ValueError(f"{field_name} must be a string ({received} received); {QUERY_HINT}")


def normalize_a_share_symbol(value: Any, *, field_name: str = "symbol") -> str:
    """Normalize one A-share ticker to HiThink canonical ``NNNNNN.{SH,SZ,BJ}``."""
    raw = require_string_symbol(value, field_name=field_name).upper()
    if "," in raw:
        raise ValueError(f"{field_name} accepts a single A-share thscode without commas")
    match = _A_SHARE_RE.match(raw)
    if not match:
        raise ValueError(f"{field_name} must be a 6-digit A-share code with exchange suffix (.SH/.SZ/.BJ), got {raw!r}")
    digits, suffix = match.groups()
    canonical = _A_SHARE_SUFFIX_MAP.get(suffix)
    if canonical is None:
        raise ValueError(f"unsupported A-share exchange suffix '.{suffix}' in {raw!r}; expected .SH, .SZ or .BJ")
    return f"{digits}.{canonical}"


def normalize_a_share_symbols(
    value: Any,
    *,
    max_count: int | None = None,
    field_name: str = "symbol",
) -> list[str]:
    """Normalize one or comma-separated A-share symbols, checking token count before dedup."""
    raw = require_string_symbol(value, field_name=field_name)
    tokens = raw.split(",")
    if max_count is not None and len(tokens) > max_count:
        raise HithinkParameterError(f"{field_name} accepts at most {max_count} codes per request (got {len(tokens)})")
    normalized: list[str] = []
    for token in tokens:
        part = token.strip()
        if not part:
            raise ValueError(f"{field_name} contains an empty token")
        normalized.append(normalize_a_share_symbol(part, field_name=field_name))
    return normalized


def normalize_thscode(value: Any, *, field_name: str = "symbol") -> str:
    """Normalize a generic HiThink thscode (index/fund/futures/options/stock) with suffix."""
    raw = require_string_symbol(value, field_name=field_name).upper()
    if "," in raw:
        raise ValueError(f"{field_name} accepts a single thscode without commas")
    match = _A_SHARE_RE.match(raw)
    if match:
        digits, suffix = match.groups()
        if suffix in _A_SHARE_SUFFIX_MAP:
            return f"{digits}.{_A_SHARE_SUFFIX_MAP[suffix]}"
    if not _THSCODE_RE.match(raw):
        raise ValueError(
            f"{field_name} must be a full HiThink thscode with market suffix (e.g. '510300.SH'), got {raw!r}"
        )
    return raw


def normalize_thscodes(
    value: Any,
    *,
    max_count: int | None = None,
    field_name: str = "thscodes",
) -> list[str]:
    """Normalize comma-separated generic HiThink thscodes."""
    raw = require_string_symbol(value, field_name=field_name)
    tokens = raw.split(",")
    if max_count is not None and len(tokens) > max_count:
        raise HithinkParameterError(f"{field_name} accepts at most {max_count} codes per request (got {len(tokens)})")
    normalized: list[str] = []
    for token in tokens:
        part = token.strip()
        if not part:
            raise ValueError(f"{field_name} contains an empty token")
        normalized.append(normalize_thscode(part, field_name=field_name))
    return normalized


def parse_date_input(value: date | datetime | str) -> date:
    """Coerce a date / datetime / YYYY-MM-DD / YYYYMMDD string to ``date``."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if len(text) == 8 and text.isdigit():
            return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
        return date.fromisoformat(text)
    raise HithinkParameterError(f"invalid date value: {value!r}")


def date_to_start_ms(value: date | datetime | str) -> int:
    """Start of *value* (00:00:00.000 Asia/Shanghai) in Unix milliseconds."""
    day = parse_date_input(value)
    dt = datetime(day.year, day.month, day.day, 0, 0, 0, 0, tzinfo=SHANGHAI_TZ)
    return int(dt.timestamp() * 1000)


def date_to_end_ms(value: date | datetime | str) -> int:
    """End of *value* (23:59:59.999 Asia/Shanghai) in Unix milliseconds."""
    day = parse_date_input(value)
    dt = datetime(day.year, day.month, day.day, 23, 59, 59, 999000, tzinfo=SHANGHAI_TZ)
    return int(dt.timestamp() * 1000)


def ms_to_shanghai_date(ms: int | float | None) -> date | None:
    """Convert Unix milliseconds to an Asia/Shanghai calendar ``date``."""
    if ms is None:
        return None
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=SHANGHAI_TZ).date()


def ms_to_utc_datetime(ms: int | float | None) -> datetime | None:
    """Convert Unix milliseconds to a UTC-aware ``datetime``."""
    if ms is None:
        return None
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=UTC_TZ)


def today_shanghai() -> date:
    """Current calendar date in Asia/Shanghai."""
    return datetime.now(tz=SHANGHAI_TZ).date()


def resolve_ms_window(
    start_date: date | None,
    end_date: date | None,
    *,
    default_days: int = 365,
    max_years: int | None = None,
) -> tuple[int, int]:
    """Resolve optional ``start_date`` / ``end_date`` to ``(start_ms, end_ms)``."""
    end_day = end_date or today_shanghai()
    start_day = start_date or (end_day - timedelta(days=default_days))
    if start_day > end_day:
        raise HithinkParameterError("start_date must not come after end_date")
    if max_years is not None and (end_day - start_day).days > max_years * 366:
        raise HithinkParameterError(f"date range exceeds the upstream maximum of {max_years} years")
    return date_to_start_ms(start_day), date_to_end_ms(end_day)


def optional_float(value: Any) -> float | None:
    """Parse numeric or numeric-string value to float; preserve None and reject booleans."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def optional_percent(value: Any) -> float | None:
    """Scale upstream percentage points (e.g. 4.37 = 4.37%) to OpenBB normalized decimal (0.0437)."""
    pct = optional_float(value)
    if pct is None:
        return None
    return 0.0 if pct == 0.0 else pct / 100.0


def optional_int(value: Any) -> int | None:
    """Parse integer value while preserving None and rejecting booleans."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None
    return None
