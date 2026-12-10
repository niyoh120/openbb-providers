"""Interval normalization shared by the A-share and HK price paths."""

from __future__ import annotations

MINUTE_INTERVALS = frozenset({"1m", "5m", "15m", "30m", "60m"})
#: Aliases resolving into minute intervals (verified user-facing forms).
_ALIASES = {"1": "1m", "5": "5m", "15": "15m", "30": "30m", "60": "60m", "1h": "60m", "d": "1d", "w": "1w", "m": "1M"}


def normalize_interval(interval: str) -> str:
    """Canonicalize user interval aliases, keeping ``1M`` (month) distinct from ``1m``."""
    if interval in _ALIASES:
        return _ALIASES[interval]
    if interval in {"1d", "1w", "1M", "1m", "5m", "15m", "30m", "60m"}:
        return interval
    lowered = interval.lower()
    if lowered == "1m":
        # Case-sensitive pair: only a lowercase input resolves to minutes.
        return "1m" if interval == "1m" else "1M"
    return interval


def is_intraday_interval(interval: str) -> bool:
    """True for minute-grained intervals; ``1M`` stays monthly."""
    return normalize_interval(interval) in MINUTE_INTERVALS
