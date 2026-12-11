"""Shared FMP-through-ConvexValue transport and normalization helpers.

ConvexValue proxies Financial Modeling Prep ``/stable/<endpoint>`` endpoints as
``POST /api/data/fmp/stable/<endpoint>`` with JSON bodies. Every fundamental,
estimate, reference, ownership, calendar, ETF, index and macro fetcher in this
package builds on these helpers so error handling, symbol normalization, TTM
suffix stripping, date segmentation and list metadata stay uniform.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any, TypeVar

from openbb_core.provider.abstract.annotated_result import AnnotatedResult

from . import transport as cv_transport
from .errors import ConvexValueError

SOURCE_NAME = "convexvalue"

_CLASS_SEPARATORS = (".", "/")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_ACRONYM_BOUNDARY = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_ERROR_MESSAGE_KEYS = ("Error Message", "error-message", "errorMessage", "error")

T = TypeVar("T")


def to_fmp_symbol(symbol: str) -> str:
    """Library symbol -> FMP symbol (``BRK.B`` -> ``BRK-B``), upper-cased."""
    value = symbol.strip().upper()
    for separator in _CLASS_SEPARATORS:
        if separator in value:
            code, _, suffix = value.partition(separator)
            if len(suffix) == 1 and suffix.isalpha():
                return f"{code}-{suffix}"
    return value


def camel_to_snake(name: str) -> str:
    """``netIncomePerEBTTTM`` -> ``net_income_per_ebt_ttm``."""
    return _ACRONYM_BOUNDARY.sub("_", _CAMEL_BOUNDARY.sub("_", name)).lower()


def strip_suffix(row: dict[str, Any], suffix: str) -> dict[str, Any]:
    """Rename ``<key><suffix>`` keys to snake_case ``<key>`` (used by ``*-ttm`` endpoints)."""
    out: dict[str, Any] = {}
    for key, value in row.items():
        if key.endswith(suffix) and len(key) > len(suffix):
            out[camel_to_snake(key[: -len(suffix)])] = value
        else:
            out[key] = value
    return out


def snake_keys(row: dict[str, Any]) -> dict[str, Any]:
    """Return a copy with all top-level keys converted from camelCase to snake_case."""
    return {camel_to_snake(key): value for key, value in row.items()}


def is_error_payload(payload: Any) -> bool:
    """True when an FMP-through-CV JSON response is an upstream error envelope."""
    if isinstance(payload, str):
        return True
    if not isinstance(payload, dict):
        return False
    for key in _ERROR_MESSAGE_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return True
    return str(payload.get("status", "")).upper() == "ERROR"


def error_summary(payload: Any) -> str:
    """Extract readable error text from an FMP error payload."""
    if isinstance(payload, dict):
        for key in _ERROR_MESSAGE_KEYS:
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return str(payload)


async def fetch_fmp_raw(endpoint: str, **params: Any) -> Any:
    """POST ``fmp/stable/<endpoint>`` with non-empty params and reject FMP error payloads."""
    body = {key: value for key, value in params.items() if value is not None and value != ""}
    payload = await cv_transport.get_transport().post(f"fmp/stable/{endpoint.lstrip('/')}", body)
    if is_error_payload(payload):
        raise ConvexValueError(f"FMP endpoint {endpoint} returned an error payload: {error_summary(payload)}")
    return payload


async def fetch_fmp_rows(endpoint: str, *, allow_object: bool = False, **params: Any) -> list[dict[str, Any]]:
    """POST ``fmp/stable/<endpoint>`` and validate a JSON list of dict rows."""
    payload = await fetch_fmp_raw(endpoint, **params)
    if allow_object and isinstance(payload, dict):
        return [payload]
    if not isinstance(payload, list):
        raise ConvexValueError(f"FMP endpoint {endpoint} returned a non-array payload")
    if not payload:
        return []
    error_rows = [row for row in payload if isinstance(row, dict) and is_error_payload(row)]
    if error_rows and len(error_rows) == len(payload):
        raise ConvexValueError(f"FMP endpoint {endpoint} returned an error payload: {error_summary(error_rows[0])}")
    bad = [row for row in payload if not isinstance(row, dict)]
    if bad:
        raise ConvexValueError(f"FMP endpoint {endpoint} returned {len(bad)} malformed row(s)")
    return [row for row in payload if not is_error_payload(row)]


def clean_text(value: Any) -> str | None:
    """Strip text and convert empty/blank strings to ``None``."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def as_date(value: Any) -> date | None:
    """Parse ISO date / datetime strings into ``datetime.date``; invalid values -> ``None``."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def as_float(value: Any) -> float | None:
    """Coerce finite numbers to ``float``; blanks, NaN and Inf -> ``None``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def as_int(value: Any) -> int | None:
    """Coerce finite integer-like values to ``int``; invalid/blank -> ``None``."""
    num = as_float(value)
    if num is None:
        return None
    return int(round(num))


def day_segments(start: date, end: date, max_days: int) -> list[tuple[date, date]]:
    """Split inclusive ``[start, end]`` into contiguous windows of at most ``max_days`` days."""
    if max_days < 1:
        raise ValueError("max_days must be >= 1")
    if start > end:
        return []
    segments: list[tuple[date, date]] = []
    cursor = start
    step = timedelta(days=max_days - 1)
    while cursor <= end:
        seg_end = min(cursor + step, end)
        segments.append((cursor, seg_end))
        cursor = seg_end + timedelta(days=1)
    return segments


def finalize_rows(
    records: list[T],
    *,
    limit: int | None = None,
    sort_key: Callable[[T], Any] | None = None,
    reverse: bool = True,
    **extra_meta: Any,
) -> AnnotatedResult[list[T]]:
    """Sort records (``None`` always last), head-truncate to ``limit`` and attach metadata."""
    ordered = list(records)
    if sort_key is not None:
        present = [row for row in ordered if sort_key(row) is not None]
        missing = [row for row in ordered if sort_key(row) is None]
        present.sort(key=sort_key, reverse=reverse)
        ordered = present + missing
    limited = ordered[:limit] if limit is not None else ordered
    metadata: dict[str, Any] = {
        "returned": len(limited),
        "total": len(ordered),
        "truncated": len(limited) < len(ordered),
        **extra_meta,
    }
    return AnnotatedResult(result=limited, metadata=metadata)
