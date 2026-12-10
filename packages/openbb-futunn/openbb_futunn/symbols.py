"""Symbol and market rules for Futu news.

- HK codes: a ``.HK`` suffix on 1-5 digits is zero-padded to Futu's 5-digit
  form (``700.HK`` -> ``00700``, ``00700.HK`` -> ``00700``), and a bare
  5-digit code is already Futu's form.
- CN codes: 6 digits with an ``SH``/``SS``/``XSHG``/``SZ``/``XSHE`` suffix, or
  a bare 6-digit code.
- Anything else (US tickers, futures, indexes) is outside Futu news' coverage
  and is rejected as a parameter error before any request.
"""

from __future__ import annotations

SH_SUFFIXES = {"SH", "SS", "XSHG"}
SZ_SUFFIXES = {"SZ", "XSHE"}
HK_CODE_LENGTH = 5


def split_symbol(symbol: str) -> tuple[str, str | None]:
    value = symbol.strip().upper()
    code, _, suffix = value.partition(".")
    return code, suffix or None


def cn_plain_symbol(symbol: str) -> str | None:
    """The plain 6-digit code of a mainland-listed security, else ``None``."""
    code, suffix = split_symbol(symbol)
    if len(code) == 6 and code.isdigit() and (suffix is None or suffix in SH_SUFFIXES | SZ_SUFFIXES):
        return code
    return None


def hk_plain_symbol(symbol: str) -> str | None:
    """Futu's 5-digit HK code (``700.HK`` -> ``00700``), else ``None``.

    A suffixed code is zero-padded to five digits; a bare code must already be
    five digits (a shorter bare code is ambiguous and is not guessed).
    """
    code, suffix = split_symbol(symbol)
    if suffix == "HK":
        if code.isdigit() and 1 <= len(code) <= HK_CODE_LENGTH:
            return code.zfill(HK_CODE_LENGTH)
        return None
    if code.isdigit() and len(code) == HK_CODE_LENGTH and suffix is None:
        return code
    return None


def news_keyword(symbol: str) -> str:
    """The search term for *symbol*: plain digits for HK/CN codes, the upper-cased code otherwise."""
    return cn_plain_symbol(symbol) or hk_plain_symbol(symbol) or split_symbol(symbol)[0]


def market_of(symbol: str) -> str | None:
    """``"cn"`` / ``"hk"`` for the symbols Futu news covers, else ``None``."""
    if cn_plain_symbol(symbol) is not None:
        return "cn"
    if hk_plain_symbol(symbol) is not None:
        return "hk"
    return None


def to_futu_news_keyword(symbol: str | None) -> str | None:
    """Library symbol -> Futu news keyword (``700.HK`` -> ``00700``), ``None`` when empty."""
    if not symbol:
        return None
    return news_keyword(symbol) or None
