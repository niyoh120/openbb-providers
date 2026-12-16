"""Client-side chain slicing for ``derivatives.options.chains``.

CV's upstream ``POST /api/data/chains`` accepts only ``symbol`` and ``params``
— there is no server-side filter. These helpers slice the flattened rows
locally so a large chain (SPY answers ~13k contracts) can be narrowed on the
client while the fetcher's ``metadata`` keeps reporting the raw upstream
size (``contract_count``) next to the sliced ``returned`` count.

The filters AND together:

- ``expiration`` (comma-separated ``YYYY-MM-DD`` dates, set membership),
- ``dte_min`` / ``dte_max`` on the row's floored DTE,
- ``option_type`` ``call``/``put``,
- ``strike_min`` / ``strike_max`` on the strike,
- ``strike_count``: per expiration, the ``strike_count`` unique strikes
  nearest the ATM reference price (the rows' finite ``underlying_price``,
  else the midpoint of that expiration's remaining unique strikes).

With every filter unset the slice is the identity: the chain passes through
byte-identical to the unfiltered read.
"""

from __future__ import annotations

import math
from datetime import date as date_type
from typing import Any

__all__ = ["slice_chain_rows"]


def parse_expiration_filter(value: str) -> list[date_type]:
    """One or more comma-separated ``YYYY-MM-DD`` dates, as given (validated
    earlier by the query params; this parse keeps the caller's item order)."""
    return [date_type.fromisoformat(item.strip()) for item in value.split(",") if item.strip()]


def _row_passes(
    row: dict[str, Any],
    *,
    expirations: frozenset[date_type] | None,
    dte_min: int | None,
    dte_max: int | None,
    option_type: str | None,
    strike_min: float | None,
    strike_max: float | None,
) -> bool:
    """The AND of every set row filter (the strike_count slice runs later)."""
    if expirations is not None and row.get("expiration") not in expirations:
        return False
    dte = row.get("dte")
    if dte_min is not None and (dte is None or dte < dte_min):
        return False
    if dte_max is not None and (dte is None or dte > dte_max):
        return False
    if option_type is not None and row.get("option_type") != option_type:
        return False
    strike = row.get("strike")
    return not (
        (strike_min is not None and (not isinstance(strike, (int, float)) or strike < strike_min))
        or (strike_max is not None and (not isinstance(strike, (int, float)) or strike > strike_max))
    )


def _atm_reference(rows: list[dict[str, Any]]) -> float:
    """The ATM reference price of one expiration: a finite positive
    ``underlying_price`` from the expiration's remaining rows, else the
    midpoint of its unique strikes."""
    for row in rows:
        price = row.get("underlying_price")
        if isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price > 0:
            return float(price)
    strikes = sorted({row["strike"] for row in rows if isinstance(row.get("strike"), (int, float))})
    return (strikes[0] + strikes[-1]) / 2.0


def _apply_strike_count(rows: list[dict[str, Any]], strike_count: int) -> list[dict[str, Any]]:
    """Per expiration, keep every row whose strike is one of that
    expiration's ``strike_count`` unique strikes nearest its ATM reference
    (ties break toward the lower strike), preserving the rows' original
    order across the whole chain."""
    by_expiration: dict[date_type, list[dict[str, Any]]] = {}
    for row in rows:
        by_expiration.setdefault(row["expiration"], []).append(row)

    kept: list[dict[str, Any]] = []
    for group in by_expiration.values():
        unique_strikes = {row["strike"] for row in group}
        if len(unique_strikes) > strike_count:
            reference = _atm_reference(group)
            unique_strikes = set(
                sorted(unique_strikes, key=lambda strike: (abs(strike - reference), strike))[:strike_count]
            )
        kept.extend(row for row in group if row["strike"] in unique_strikes)
    return kept


def slice_chain_rows(
    rows: list[dict[str, Any]],
    *,
    expiration: str | None = None,
    dte_min: int | None = None,
    dte_max: int | None = None,
    option_type: str | None = None,
    strike_min: float | None = None,
    strike_max: float | None = None,
    strike_count: int | None = None,
) -> list[dict[str, Any]]:
    """The chain slice: every set filter ANDs; ``strike_count`` runs last,
    per expiration, over the rows the other filters kept. All filters unset
    (the default) returns ``rows`` unchanged."""
    if not any(
        value is not None for value in (expiration, dte_min, dte_max, option_type, strike_min, strike_max, strike_count)
    ):
        return rows

    expirations = frozenset(parse_expiration_filter(expiration)) if expiration else None
    kept = [
        row
        for row in rows
        if _row_passes(
            row,
            expirations=expirations,
            dte_min=dte_min,
            dte_max=dte_max,
            option_type=option_type,
            strike_min=strike_min,
            strike_max=strike_max,
        )
    ]
    if strike_count is not None:
        kept = _apply_strike_count(kept, strike_count)
    return kept
