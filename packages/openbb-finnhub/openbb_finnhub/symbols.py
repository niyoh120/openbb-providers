"""Market rules of the Finnhub news package.

The company feed covers **US securities only**; HK, mainland A-shares, the
Beijing exchange, HK indexes and futures contracts are outside its coverage
and are rejected before any request (aligned with the library's
``infer_market_from_symbol`` contract):

- HK: a ``.HK`` suffix on 1-6 digits, a bare 5-digit numeric code, or an HK
  index alias (``HSI``/``HSCEI``/``HSTECH``);
- CN: a 6-digit code bare or with an ``SH``/``SS``/``XSHG``/``SZ``/``XSHE``
  suffix, and the Beijing exchange's ``.BJ``;
- futures: an exchange suffix such as ``RB.SHFE``, ``GC.COMEX`` (the library's
  full futures-exchange set);
- anything URL-shaped or otherwise unidentifiable is rejected too — this feed
  never sends a request it cannot justify.

US tickers (``AAPL``) and class shares (``BRK.B``, ``BRK-B``) pass.
"""

from __future__ import annotations

SH_SUFFIXES = {"SH", "SS", "XSHG"}
SZ_SUFFIXES = {"SZ", "XSHE"}

#: Futures / spot-exchange suffixes the library routes (the full set decides
#: symbol recognition; every one of them is outside this feed's coverage).
FUTURES_EXCHANGES = frozenset(
    {
        "SHFE",
        "DCE",
        "CZCE",
        "CFFEX",
        "GFEX",
        "COMEX",
        "NYMEX",
        "CBOT",
        "SGE",
    }
)

#: HK index aliases (no suffix in the library's canonical form).
HK_INDEX_SYMBOLS = frozenset({"HSI", "HSCEI", "HSTECH"})

#: Beijing exchange suffix (a mainland venue Finnhub's company feed does not cover).
BJ_SUFFIXES = {"BJ"}


def split_symbol(symbol: str) -> tuple[str, str | None]:
    value = symbol.strip().upper()
    code, _, suffix = value.partition(".")
    return code, suffix or None


def cn_plain_symbol(symbol: str) -> str | None:
    """The plain 6-digit code of a mainland-listed security, else ``None``.

    A bare 6-digit code and the recognized exchange suffixes (``SH``/``SS``/
    ``XSHG``, ``SZ``/``XSHE``, Beijing's ``.BJ``) route here; anything else
    reads as a US ticker and passes the gate.
    """
    code, suffix = split_symbol(symbol)
    if len(code) == 6 and code.isdigit() and (suffix is None or suffix in SH_SUFFIXES | SZ_SUFFIXES | BJ_SUFFIXES):
        return code
    return None


def hk_plain_symbol(symbol: str) -> str | None:
    """The HK form: a ``.HK`` suffix on 1-6 digits or a bare 5-digit numeric code."""
    code, suffix = split_symbol(symbol)
    if suffix == "HK":
        if code.isdigit() and 1 <= len(code) <= 6:
            return code.zfill(5)
        return None
    if code.isdigit() and len(code) == 5 and suffix is None:
        return code
    return None


def looks_like_url(symbol: str) -> bool:
    """True when the value carries URL syntax (scheme, host-like ``@`` or ``/`` parts)."""
    text = symbol.strip()
    return "://" in text or " " in text or "@" in text or "/" in text


def market_of(symbol: str) -> str | None:
    """``"cn"`` / ``"hk"`` / ``"future"`` for the symbols Finnhub news does **not** cover.

    ``None`` means the value reads as a US ticker (or a class share), which the
    company feed serves. A URL-shaped value is reported as ``None`` **only** by
    the caller's explicit URL gate; here it is its own rejection reason through
    :func:`rejection_reason`.
    """
    if looks_like_url(symbol):
        return None  # URL-shaped values are rejected separately (see rejection_reason)
    if hk_plain_symbol(symbol) is not None:
        # A .HK suffix decides before the CN rules: 000700.HK is an HK code, not CN.
        return "hk"
    if cn_plain_symbol(symbol) is not None:
        return "cn"
    code, suffix = split_symbol(symbol)
    if suffix in FUTURES_EXCHANGES:
        return "future"
    if suffix in BJ_SUFFIXES:
        return "cn"
    if code in HK_INDEX_SYMBOLS:
        return "hk"
    return None


def rejection_reason(symbol: str) -> str | None:
    """A short reason when *symbol* is outside the company feed's coverage, else ``None``."""
    if looks_like_url(symbol):
        return "finnhub company news needs a US ticker symbol (URL-shaped value rejected)"
    market = market_of(symbol)
    if market is None:
        return None
    if market == "hk":
        return "finnhub company news supports US symbols only (HK codes/indexes are not covered)"
    if market == "future":
        return "finnhub company news supports US symbols only (futures contracts are not covered)"
    return "finnhub company news supports US symbols only (HK/CN codes are not covered)"
