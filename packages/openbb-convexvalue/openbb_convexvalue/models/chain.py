"""ConvexValue chain flattening (``flatten_chain``), feeding the official model.

CV returns a nested chain::

    {"chain": [{"expiration": "2026-07-17",
                "strikes": [[strike, call_fields, put_fields], ...]}]}

where ``call_fields``/``put_fields`` are positional arrays ordered like the
``params`` list sent with the request. The normalizer flattens this into one
row per contract, using the index of each name in :data:`CHAIN_FIELDS` as the
wire contract.

CV fills illiquid strikes with arrays of ``None``; a strike whose call (or
put) side is entirely empty is not a contract and is skipped. Field names
follow the openbb chain conventions where CV has an equivalent
(``midpoint`` -> ``mark``, ``fair_market_value`` -> ``theoretical_price``).
"""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timezone
from math import isfinite
from typing import Any

from ..errors import ConvexValueError
from ..fields import CHAIN_FIELDS

#: CV field name -> position in the positional ``params`` array.
_FIELD_INDEX: dict[str, int] = {name: index for index, name in enumerate(CHAIN_FIELDS)}


def flatten_chain(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand the nested chain into one dict per contract.

    Each strike row is ``[strike, call_fields, put_fields]``; both sides are
    emitted when they carry any non-null value.
    """
    today = datetime.now(timezone.utc).date()
    records: list[dict[str, Any]] = []
    for expiration_block in raw.get("chain", []) if isinstance(raw, dict) else []:
        expiration = _parse_date(expiration_block.get("expiration"))
        if expiration is None:
            continue
        dte = max((expiration - today).days, 0)
        for strike_row in expiration_block.get("strikes", []):
            if not isinstance(strike_row, list) or len(strike_row) < 3:
                continue
            strike, call_fields, put_fields = strike_row[0], strike_row[1], strike_row[2]
            for field_array, fallback_type in ((call_fields, "call"), (put_fields, "put")):
                if isinstance(field_array, list) and _has_data(field_array):
                    records.append(
                        _row_from_fields(
                            field_array,
                            query_symbol=str(raw.get("symbol", "")),
                            strike=strike,
                            expiration=expiration,
                            dte=dte,
                            fallback_option_type=fallback_type,
                        )
                    )
    return records


def _has_data(field_array: list[Any]) -> bool:
    """CV fills illiquid strikes with arrays of ``None``; those are not contracts."""
    return any(value is not None for value in field_array)


def _optional_float(value: Any) -> float | None:
    """One numeric cell: None stays None, a real zero stays zero.

    A non-empty value that cannot be read as a **finite** number (booleans,
    junk text, the strings ``"NaN"``/``"Infinity"``, an out-of-range
    magnitude like ``1e999`` or a huge JSON integer) is a malformed answer
    and fails the command with the source's own error — ``float()`` would
    either pass the non-finite value through (leaking an illegal
    ``NaN``/``Infinity`` constant into the CLI's JSON) or raise a bare
    ``OverflowError``.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise ConvexValueError("ConvexValue option chain returned a non-numeric value") from None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise ConvexValueError("ConvexValue option chain returned a non-numeric value") from None
    if not isfinite(number):
        raise ConvexValueError("ConvexValue option chain returned a non-numeric value") from None
    return number


def _required_float(value: Any) -> float:
    """A required finite number (such as ``strike``): missing is also malformed."""
    number = _optional_float(value)
    if number is None:
        raise ConvexValueError("ConvexValue option chain returned a non-numeric value") from None
    return number


def _row_from_fields(
    fields: list[Any],
    *,
    query_symbol: str,
    strike: Any,
    expiration: date_type,
    dte: int,
    fallback_option_type: str,
) -> dict[str, Any]:
    def pick(name: str) -> Any:
        index = _FIELD_INDEX.get(name)
        return fields[index] if index is not None and index < len(fields) else None

    def pick_number(name: str) -> float | None:
        return _optional_float(pick(name))

    return {
        "symbol": query_symbol,
        "contract_symbol": pick("ticker") or "",
        "expiration": expiration,
        "strike": _required_float(strike),
        "option_type": pick("contract_type") or fallback_option_type,
        "delta": pick_number("delta"),
        "gamma": pick_number("gamma"),
        "theta": pick_number("theta"),
        "vega": pick_number("vega"),
        "implied_volatility": pick_number("implied_volatility"),
        "bid": pick_number("bid"),
        "bid_size": pick_number("bid_size"),
        "ask": pick_number("ask"),
        "ask_size": pick_number("ask_size"),
        "mark": pick_number("midpoint"),
        "theoretical_price": pick_number("fair_market_value"),
        "break_even_price": pick_number("break_even_price"),
        "open_interest": pick_number("open_interest"),
        "volume": pick_number("day_volume"),
        "open": pick_number("day_open"),
        "high": pick_number("day_high"),
        "low": pick_number("day_low"),
        "close": pick_number("day_close"),
        "prev_close": pick_number("day_previous_close"),
        "change": pick_number("day_change"),
        "change_percent": pick_number("day_change_percent"),
        "vwap": pick_number("day_vwap"),
        "exercise_style": pick("exercise_style"),
        "contract_size": pick_number("shares_per_contract"),
        "underlying_symbol": pick("underlying_symbol"),
        "underlying_price": pick_number("underlying_price"),
        "underlying_change_to_break_even": pick_number("underlying_change_to_break_even"),
        "last_trade_price": pick_number("trade_price"),
        "dte": dte,
        "fetched_at": _parse_datetime(pick("fetched_at")),
        "source": "convexvalue",
    }


def _parse_date(value: Any) -> date_type | None:
    if value is None:
        return None
    if isinstance(value, date_type):
        return value
    text = str(value)
    if not text:
        return None
    try:
        return date_type.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value)
    if not text or not text.isdigit():
        return None
    # CV timestamps are nanoseconds since epoch; truncate to microseconds.
    try:
        return datetime.fromtimestamp(int(text) / 1e9, tz=timezone.utc)
    except (OSError, OverflowError, ValueError):
        return None
