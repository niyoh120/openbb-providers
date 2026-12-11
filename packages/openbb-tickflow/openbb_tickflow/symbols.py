"""Symbol parsing and market inference shared by the adapter and the session rules.

The market returned by :func:`infer_market` names the wall clock a request is
dated in: ``cn`` (Asia/Shanghai), ``hk`` (Asia/Hong_Kong) or ``us``
(America/New_York). Both the epoch window in :mod:`openbb_tickflow.adapter` and
the default lookback anchor in :mod:`openbb_tickflow.intraday` read it from here,
so a symbol is dated the same way on both paths.
"""

from __future__ import annotations


def split_symbol(symbol: str) -> tuple[str, str | None]:
    value = symbol.strip().upper()
    code, _, suffix = value.partition(".")
    return code, suffix or None


SH_SUFFIXES = {"SH", "SS", "XSHG"}
SZ_SUFFIXES = {"SZ", "XSHE"}


def cn_plain_symbol(symbol: str) -> str | None:
    code, suffix = split_symbol(symbol)
    if len(code) == 6 and code.isdigit() and (suffix is None or suffix in SH_SUFFIXES | SZ_SUFFIXES):
        return code
    return None


def is_cn_symbol(symbol: str) -> bool:
    return cn_plain_symbol(symbol) is not None


def cn_exchange(symbol: str) -> str | None:
    code = cn_plain_symbol(symbol)
    if code is None:
        return None
    _, suffix = split_symbol(symbol)
    if suffix in SH_SUFFIXES:
        return "sh"
    if suffix in SZ_SUFFIXES:
        return "sz"
    if code.startswith(("5", "6", "9")):
        return "sh"
    return "sz"


def to_openbb_symbol(symbol: str) -> str:
    code = cn_plain_symbol(symbol)
    exchange = cn_exchange(symbol)
    if code and exchange == "sh":
        return f"{code}.XSHG"
    if code and exchange == "sz":
        return f"{code}.XSHE"
    return symbol.strip().upper()


def infer_market(symbol: str) -> str:
    """Map a user symbol to the market whose wall clock the request is dated in."""
    value = symbol.strip().upper()
    if is_cn_symbol(value):
        return "cn"
    code, suffix = split_symbol(value)
    if suffix == "HK" or (suffix is None and code.isdigit() and len(code) == 5):
        return "hk"
    return "us"
