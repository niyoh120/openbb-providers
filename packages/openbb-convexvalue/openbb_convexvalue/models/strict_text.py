"""Shared strict ``str``-only validators for text/identifier query params.

The OpenBB CLI runs ``ast.literal_eval`` on every token, so a bare pure-digit
value arrives typed (``--cik 1067983`` -> ``int(1067983)``). The strict policy
across this package's text/identifier ``QueryParams`` fields:

- an ``int`` or ``bool`` (or any other non-``str``) is a parameter error at
  validation time, before any upstream request — never a silent ``str(value)``
  coercion (leading zeros of a CIK/CUSIP would be lost) and never a raw
  ``AttributeError`` from an upstream ``to_upper`` validator;
- the error message names the CLI quoting form for pure-digit values
  (``--<field> '"1067983"'``) or the ``--batch`` JSON form, so the caller can
  fix the call without reading the source;
- blank / whitespace-only strings stay a parameter error on required fields
  (the field's own validator reports it).

The message texts carry the CLI hint only: the in-process library caller sees
the same actionable advice, and the batch/NDJSON entry point never needs it.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import ValidationInfo, field_validator

__all__ = ["occ_contract_symbol_validator", "reject_message", "strict_str_validator", "strict_upper_symbol_validator"]

#: OCC option-contract body: underlying root (1-6 letters, optionally one
#: adjusting digit) + ``YYMMDD`` expiration + ``C``/``P`` + an 8-digit strike
#: (e.g. ``SPY261218C00688000``, ``BRKB261218P00450000`` or the adjusted-root
#: ``SPY1261218C00688000``).
_OCC_CONTRACT_BODY = re.compile(r"[A-Z]{1,6}\d?\d{6}[CP]\d{8}")


def reject_message(field: str, value: Any) -> str:
    """One actionable error line: what arrived, what to send instead."""
    return (
        f"{field} must be a string, got {type(value).__name__}: {value!r}. "
        f"On the CLI, quote pure digits like --{field} '\"<value>\"' "
        f"(or pass it through --batch)"
    )


def strict_str_validator(*fields: str, blank_message: str | None = None):
    """Build one strict ``str``-only ``before`` field validator.

    Assigned per class (``_require_text = strict_str_validator("cik")``) so
    each validated field gets its own validator name in the Pydantic error
    and every message carries the CLI quoting hint. ``blank_message`` (set on
    required identifiers) rejects blank / whitespace-only strings with the
    field's own message; unset, a blank string passes through for the caller
    (an optional keyword field where ``""`` reads as "no filter").

    ``None`` passes through untouched: the field's own typing (``str | None``)
    decides whether it is optional, and "absent-marker" validators further
    down the chain turn a blank into ``None``. A present string is stripped
    (the wire must not carry caller whitespace).
    """

    def _validate(cls: type, value: Any, info: ValidationInfo) -> Any:
        field = info.field_name or "value"
        if value is None:
            if blank_message is not None:
                # A required identifier: None names no value (Pydantic's own
                # missing-field error stays clearer for a truly absent key).
                raise ValueError(blank_message)
            return None
        if isinstance(value, str):
            text = value.strip()
            if blank_message is not None and not text:
                raise ValueError(blank_message)
            return text
        raise ValueError(reject_message(field, value))

    return field_validator(*fields, mode="before", check_fields=False)(classmethod(_validate))


def strict_upper_symbol_validator():
    """Build one ``to_upper`` replacement for the standard models' symbol validator.

    Assigned as a class attribute (``to_upper = strict_upper_symbol_validator()``)
    on the package's ``QueryParams`` subclasses: the same validator name replaces
    the inherited official ``to_upper`` (which calls ``v.upper()`` and would crash
    the CLI's typed bare token with a raw ``AttributeError``). A non-string symbol
    is a parameter error carrying the pure-digit quoting hint, a blank string is a
    parameter error and a ticker upper-cases.
    """

    def to_upper(cls: type, value: Any) -> Any:
        if value is None:
            raise ValueError("symbol must be a non-empty string")
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(reject_message("symbol", value))
        text = value.strip().upper()
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text

    return field_validator("symbol", mode="before", check_fields=False)(classmethod(to_upper))


def occ_contract_symbol_validator():
    """Build one strict OCC contract-ticker ``before`` validator for ``symbol``.

    Assigned on the option-bars / option-daily ``QueryParams``. The ConvexValue
    gateway 502s on a bare contract code, so the wire always carries the
    ``O:``-prefixed form: a bare (``SPY260918C00600000``) or space-padded
    (``"SPY   261218C00688000"``) contract body is normalized to
    ``O:SPY261218C00688000``, an explicit ``O:...`` input passes through
    upper-cased and whitespace-stripped, and anything that is not an option
    contract ticker (a bare underlying ``SPY``, blank, ``"O:`` alone, a
    non-string) is a parameter error before any upstream request.
    """

    def normalize(cls: type, value: Any) -> Any:
        if not isinstance(value, str):
            raise ValueError(reject_message("symbol", value))
        compact = re.sub(r"\s+", "", value.strip().upper())
        if compact in {"", "O:"}:
            raise ValueError("symbol must be a non-empty OCC option contract ticker (e.g. 'O:SPY261218C00688000')")
        if compact.startswith("O:"):
            return compact
        if _OCC_CONTRACT_BODY.fullmatch(compact):
            return f"O:{compact}"
        raise ValueError(
            "symbol must be an OCC option contract ticker (e.g. 'O:SPY261218C00688000' or 'SPY261218C00688000'); "
            "fetch active contract symbols from derivatives.options.chains or convexvalue.options.screen first"
        )

    return field_validator("symbol", mode="before", check_fields=False)(classmethod(normalize))
