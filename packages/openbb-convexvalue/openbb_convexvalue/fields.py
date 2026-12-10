"""ConvexValue chain field set.

``/chains`` takes an explicit ``params`` list and caps it at 32 entries (a
longer list answers 400). The list below covers the openbb OptionsChains
fields plus the high-value CV extensions (``fair_market_value``,
``break_even_price``, ``day_vwap``, ``exercise_style``); the remaining fields
of the full 42-field enum are system/metadata values with no analysis use.

The chain body is a positional array, so the order of this tuple is the wire
contract: the chain normalizer reads by index and stays correct only while
the two lists are produced from the same constant.
"""

from __future__ import annotations

CHAIN_FIELDS: tuple[str, ...] = (
    # contract reference
    "expiration_date",
    "strike_price",
    "contract_type",
    "ticker",
    "exercise_style",
    "shares_per_contract",
    # greeks + IV
    "delta",
    "gamma",
    "theta",
    "vega",
    "implied_volatility",
    # pricing
    "bid",
    "bid_size",
    "ask",
    "ask_size",
    "midpoint",
    "fair_market_value",
    "break_even_price",
    # open interest + volume
    "open_interest",
    "day_volume",
    # day stats
    "day_open",
    "day_high",
    "day_low",
    "day_close",
    "day_previous_close",
    "day_change",
    "day_change_percent",
    "day_vwap",
    # underlying
    "underlying_symbol",
    "underlying_price",
    "underlying_change_to_break_even",
    # trade
    "trade_price",
)

assert len(CHAIN_FIELDS) == 32, f"CHAIN_FIELDS must be 32 fields (CV limit), got {len(CHAIN_FIELDS)}"
