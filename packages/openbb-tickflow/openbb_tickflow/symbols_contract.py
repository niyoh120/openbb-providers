"""Symbol handling for the openbb_tickflow query models (one contract for the three market packages).

Symbols are **strings only**. The official CLI runs every argument through
``ast.literal_eval``, so a bare ``--symbol 600519`` arrives as the *integer*
``600519``; accepting it would silently lose formatting (``000001`` becomes
``1``, ``00700`` becomes ``700``). The contract therefore rejects anything that
is not a string, with a message that names the accepted spelled form.

``symbol_or_error`` is total: it never mutates a value, so an int, bool,
negative number, container or blank string fails validation *before* any
upstream request is attempted.
"""

from __future__ import annotations

from typing import Any

#: How a rejected value should be passed instead.
SYMBOL_HINT = "pass the full symbol as a string, e.g. 600519.XSHG / 00700.HK / AAPL"


def symbol_or_error(value: Any) -> str:
    """Return the symbol string; raise ``ValueError`` for anything else."""
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError("symbol must be a string (" + type(value).__name__ + " received); " + SYMBOL_HINT)
    symbol = value.strip()
    if not symbol:
        raise ValueError("symbol must not be blank; " + SYMBOL_HINT)
    return symbol
