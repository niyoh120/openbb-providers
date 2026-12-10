"""Flatten the nested Schwab option chain into one record per contract.

``schwab-api`` forwards Schwab's ``/options/chains`` answer untouched::

    {"symbol": "AAPL",
     "underlyingPrice": 319.97,
     "callExpDateMap": {"2026-09-09:3": {"317.5": [contract, ...]}},
     "putExpDateMap": {"2026-09-09:3": {...}}}

The outer map key is ``YYYY-MM-DD:N`` (expiration : days-to-expiration), the
inner key is the strike as a string, and each contract is a flat JSON object.

Field conventions (kept identical to the CV chain model so a caller can read
both sources the same way):

- ``option_type`` is lowercase ``call``/``put`` (Schwab prints ``CALL``/``PUT``);
- ``implied_volatility`` is a decimal (Schwab prints a percent, ``25.62``);
- ``exercise_style`` is ``american``/``european`` (Schwab prints ``A``/``E``);
- ``expiration`` is a ``date`` so chain rows are comparable across sources;
- ``fetched_at`` is the per-contract quote timestamp, the only freshness
  signal Schwab provides.
"""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timezone
from math import isfinite
from typing import Any

from .errors import SchwabError

# Schwab exerciseType A (American) / E (European) -> lowercase style.
_EXERCISE_TYPE_MAP = {"A": "american", "E": "european"}

#: Schwab's sentinel for "no implied volatility"; it must read as missing data.
_VOLATILITY_SENTINEL_MAX = 0.0


def flatten_schwab_chain(raw: dict[str, Any], *, query_symbol: str | None = None) -> list[dict[str, Any]]:
    """Expand the nested chain into one dict per contract (call and put maps)."""
    if not isinstance(raw, dict):
        return []
    underlying = (query_symbol or str(raw.get("symbol") or "")).strip().upper()
    underlying_price = _optional_float(raw.get("underlyingPrice"))
    records: list[dict[str, Any]] = []
    for map_key, fallback_type in (("callExpDateMap", "call"), ("putExpDateMap", "put")):
        expirations = raw.get(map_key)
        if not isinstance(expirations, dict):
            continue
        for exp_key, strikes in expirations.items():
            expiration = _parse_expiration_key(exp_key)
            if expiration is None or not isinstance(strikes, dict):
                continue
            for contracts in strikes.values():
                if not isinstance(contracts, list):
                    continue
                for contract in contracts:
                    if isinstance(contract, dict):
                        records.append(
                            _contract_to_row(
                                contract,
                                underlying=underlying,
                                underlying_price=underlying_price,
                                expiration=expiration,
                                fallback_option_type=fallback_type,
                            )
                        )
    return records


def _contract_to_row(
    contract: dict[str, Any],
    *,
    underlying: str,
    underlying_price: float | None,
    expiration: date_type,
    fallback_option_type: str,
) -> dict[str, Any]:
    option_type = str(contract.get("putCall") or fallback_option_type).lower()
    option_type = "call" if option_type.startswith("c") else "put"
    volatility = _optional_float(contract.get("volatility"))
    if volatility is not None and volatility <= _VOLATILITY_SENTINEL_MAX:
        volatility = None
    return {
        "symbol": underlying,
        "underlying_symbol": underlying,
        "underlying_price": underlying_price,
        "contract_symbol": str(contract.get("symbol") or "").replace(" ", ""),
        "expiration": expiration,
        "strike": _optional_float(contract.get("strikePrice")),
        "option_type": option_type,
        "delta": _optional_float(contract.get("delta")),
        "gamma": _optional_float(contract.get("gamma")),
        "theta": _optional_float(contract.get("theta")),
        "vega": _optional_float(contract.get("vega")),
        "implied_volatility": volatility / 100.0 if volatility is not None else None,
        "bid": _optional_float(contract.get("bid")),
        "bid_size": _optional_float(contract.get("bidSize")),
        "ask": _optional_float(contract.get("ask")),
        "ask_size": _optional_float(contract.get("askSize")),
        "mark": _optional_float(contract.get("mark")),
        "theoretical_price": _optional_float(contract.get("theoreticalOptionValue")),
        "break_even_price": _optional_float(contract.get("breakEven")),
        "open_interest": _optional_float(contract.get("openInterest")),
        "volume": _optional_float(contract.get("totalVolume")),
        "open": _optional_float(contract.get("openPrice")),
        "high": _optional_float(contract.get("highPrice")),
        "low": _optional_float(contract.get("lowPrice")),
        "close": _optional_float(contract.get("closePrice")),
        "change": _optional_float(contract.get("netChange")),
        "change_percent": _optional_float(contract.get("percentChange")),
        "exercise_style": _EXERCISE_TYPE_MAP.get(str(contract.get("exerciseType") or "").strip().upper()),
        "contract_size": _optional_float(contract.get("multiplier")),
        "last_trade_price": _optional_float(contract.get("last")),
        "dte": contract.get("daysToExpiration"),
        "fetched_at": _ms_epoch_to_datetime(contract.get("quoteTimeInLong")),
        "source": "schwab",
    }


def _parse_expiration_key(exp_key: Any) -> date_type | None:
    """Parse the map key ``"2026-09-09:3"`` into a date."""
    text = str(exp_key or "").split(":", 1)[0].strip()
    if not text:
        return None
    try:
        return date_type.fromisoformat(text)
    except ValueError:
        return None


def _ms_epoch_to_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
    except (OSError, OverflowError, TypeError, ValueError):
        return None


def _optional_float(value: Any) -> float | None:
    """One numeric cell: null stays null, a real zero stays zero.

    A non-empty value that cannot be read as a **finite** number (junk text,
    the strings ``"NaN"``/``"Infinity"``, an out-of-range magnitude like
    ``1e999`` or a huge JSON integer) is a malformed answer and fails the
    command with the source's own error — ``float()`` would either pass the
    non-finite value through (leaking an illegal ``NaN``/``Infinity``
    constant into the CLI's JSON) or raise a bare ``OverflowError``.
    """
    if value is None:
        return None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise SchwabError("Schwab option chain returned a non-numeric value") from None
    if not isfinite(number):
        raise SchwabError("Schwab option chain returned a non-numeric value") from None
    return number
