"""Symbol handling for the openbb_tdx query models (one contract for the three market packages).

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

#: Shared CLI-coercion hint for string-only fields: the OpenBB CLI runs every
#: token through ``ast.literal_eval``, so bare pure digits become integers and
#: leading zeros are lost (or raise). Nested quotes preserve ``str``.
QUERY_HINT = (
    "OpenBB CLI evaluates bare digits as integers; quote pure-digit queries as --query '\"600519\"' or use --batch"
)


def query_or_error(value: Any, *, field_name: str = "query") -> str:
    """Strict ``str``-only search query: reject ``bool`` and every non-``str``.

    ``None`` passes through untouched (pydantic's own required-field check
    reports it); everything else that is not a ``str`` fails *before* any
    upstream request, with the CLI pure-digit quoting hint attached.
    """
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        received = "bool"
    else:
        received = type(value).__name__
    raise ValueError(f"{field_name} must be a string ({received} received); {QUERY_HINT}")


def symbol_or_error(value: Any) -> str:
    """Return the symbol string; raise ``ValueError`` for anything else."""
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError("symbol must be a string (" + type(value).__name__ + " received); " + SYMBOL_HINT)
    symbol = value.strip()
    if not symbol:
        raise ValueError("symbol must not be blank; " + SYMBOL_HINT)
    return symbol
