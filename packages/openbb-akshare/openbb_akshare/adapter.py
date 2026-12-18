"""AKShare upstream adapter (self-contained; mirrors the verified openbb_finance logic).

Coverage (verified surface only, akshare >= 1.20.46):
- A-share quotes (market-wide spot with a per-symbol fallback only when the
  code is missing from the table) and A-share K-lines (1m/5m/15m/30m/60m via
  ``stock_zh_a_hist_min_em``, 1d/1w/1M via ``stock_zh_a_hist_em``);
- Hong Kong snapshots (``stock_hk_spot_em``), daily/weekly/monthly K-lines
  (``stock_hk_hist_em``) and minute bars (``stock_hk_hist_min_em``); HK codes
  are numeric, zero-padded to five digits (``700.HK`` -> ``00700``).

The SDK is imported lazily inside each call (asyncio.to_thread around the
blocking SDK). Error semantics: an empty history window is a valid empty
result; a market-wide spot failure (429/HTTP error) is a failed request and
never silently degrades to a per-symbol fallback. SDK exception text carries
endpoint URLs, so every outward message keeps only the exception class name
and cuts the chain.
"""

from __future__ import annotations

import asyncio
import os
from datetime import date, datetime
from math import isfinite
from typing import Any

import pandas as pd

from .symbols import Market, cn_plain_symbol, cn_suffix, infer_market, to_openbb_symbol

#: Environment variable that can disable the source (default on).
ENABLED_ENV = "AKSHARE_ENABLED"

#: Canonical adjustment mode -> AKShare ``adjust`` parameter value.
DEFAULT_ADJUSTMENT = "splits_and_dividends"
ADJUSTMENT_MAP: dict[str, str] = {
    "splits_and_dividends": "qfq",
    "backward": "hfq",
    "unadjusted": "",
}

#: Columns the spot quote tables must carry (after renaming): one of them is
#: the key every scan matches on; the rest feed the quote row.
_SPOT_COLUMNS = frozenset(
    {"symbol", "name", "last_price", "open", "high", "low", "prev_close", "volume", "change", "change_percent"}
)


class SourceError(RuntimeError):
    """The source cannot fulfill the request (failed request, not empty data).

    The message is redacted at construction time (URL queries/userinfo/fragments
    stripped, registered secrets masked), so an SDK exception text carrying an
    endpoint URL with tokens cannot leak through the CLI.
    """

    def __init__(self, message: object) -> None:
        from .redact import redact_text

        super().__init__(redact_text(message))


class SourceSkippedError(SourceError):
    """The source cannot attempt the request at all (disabled by configuration)."""


class EmptyResponseError(SourceError):
    """The request succeeded but upstream answered with no payload for the item."""


def akshare_enabled() -> bool:
    """Read the enable flag from the environment at call time (default on).

    AKShare needs no credentials; ``AKSHARE_ENABLED=0`` turns the source off
    for deployments that must stay SDK-free.
    """
    return (os.environ.get(ENABLED_ENV) or "").strip().lower() not in {"0", "false", "no", "off"}


class AkshareUpstream:
    """SDK-facing adapter for A-share and HK market data."""

    name = "akshare"

    @property
    def enabled(self) -> bool:
        return akshare_enabled()

    def require_enabled(self) -> None:
        if not self.enabled:
            raise SourceSkippedError(f"akshare is disabled (set {ENABLED_ENV}=1 to enable)")

    # ------------------------------------------------------------------ #
    # Quotes
    # ------------------------------------------------------------------ #

    async def fetch_quote(self, symbol: str) -> dict[str, Any]:
        self.require_enabled()
        market = infer_market(symbol)
        if market == "hk":
            return await self._fetch_hk_quote(symbol)
        plain = cn_plain_symbol(symbol)
        if plain is None:
            raise SourceError(f"AKShare quote only supports China A-share symbols: {symbol}")
        _require_supported_cn_market(symbol)
        return await self._quote_with_fallback(plain, symbol)

    async def _quote_with_fallback(self, plain: str, symbol: str) -> dict[str, Any]:
        """Market-wide spot quote; the per-symbol endpoint is only for a symbol miss.

        A failed market-wide request (HTTP error, 429, SDK exception) is a
        failed request: it is raised instead of being swallowed, because
        answering ``ok: true`` with an empty row set would hide an outage.
        """
        import akshare as ak

        try:
            df = await asyncio.to_thread(ak.stock_zh_a_spot_em)
        except Exception as exc:  # noqa: BLE001 — SDK errors carry endpoint URLs
            raise SourceError(f"AKShare A-share spot request failed: {type(exc).__name__}") from None
        # A non-DataFrame answer is a malformed upstream: fail it here instead
        # of letting ``.rename`` raise a bare AttributeError.
        if not isinstance(df, pd.DataFrame):
            raise SourceError("AKShare A-share spot returned a non-table answer") from None
        data = df.rename(
            columns={
                "代码": "symbol",
                "名称": "name",
                "最新价": "last_price",
                "今开": "open",
                "最高": "high",
                "最低": "low",
                "昨收": "prev_close",
                "成交量": "volume",
                "涨跌额": "change",
                "涨跌幅": "change_percent",
            }
        )
        if data.empty:
            # Same contract as the HK snapshot: an empty (or column-less) table
            # is "no snapshot", not a per-symbol fallback trigger.
            raise EmptyResponseError("empty A-share quote snapshot")
        missing = [column for column in _SPOT_COLUMNS if column not in data.columns]
        if missing:
            raise SourceError(f"AKShare A-share spot snapshot is missing the {missing[0]} column") from None
        matched = data[data["symbol"].astype(str).str.zfill(6) == plain]
        if not matched.empty:
            return _quote_from_spot_row(matched.iloc[0], symbol)
        # The code is not in the market-wide table: the per-symbol endpoint is
        # the documented fallback (suspended/withheld rows land here too).
        try:
            return await asyncio.to_thread(_fetch_individual_quote, ak, plain, symbol)
        except EmptyResponseError:
            raise
        except SourceError:
            raise
        except Exception as exc:  # noqa: BLE001 — SDK errors carry endpoint URLs
            raise SourceError(f"AKShare per-symbol quote failed: {type(exc).__name__}") from None

    async def _fetch_hk_quote(self, symbol: str) -> dict[str, Any]:
        """HK snapshot: scan the market-wide table for the requested code."""
        import akshare as ak

        code = hk_code(symbol)
        try:
            frame = await asyncio.to_thread(ak.stock_hk_spot_em)
        except Exception as exc:  # noqa: BLE001 — SDK errors carry endpoint URLs
            raise SourceError(f"AKShare HK snapshot request failed: {type(exc).__name__}") from None
        # Same non-table guard as the A-share snapshot: judged before ``.empty``
        # so a scalar/str answer is the source's own redacted error.
        if not isinstance(frame, pd.DataFrame):
            raise SourceError("AKShare HK snapshot returned a non-table answer") from None
        if frame.empty:
            raise EmptyResponseError("empty HK quote snapshot")
        # The scan and the row reader below both index these columns directly:
        # a table missing one is a malformed answer, checked before the scan.
        missing = [
            column
            for column in ("代码", "名称", "最新价", "今开", "最高", "最低", "昨收", "成交量")
            if column not in frame.columns
        ]
        if missing:
            raise SourceError(f"AKShare HK snapshot is missing the {missing[0]} column") from None
        rows = frame.loc[frame["代码"].astype(str).str.zfill(5) == code]
        if rows.empty:
            raise EmptyResponseError("symbol missing in HK quote snapshot")
        row = rows.rename(
            columns={
                "名称": "name",
                "最新价": "last_price",
                "今开": "open",
                "最高": "high",
                "最低": "low",
                "昨收": "prev_close",
                "成交量": "volume",
                "涨跌额": "change",
                "涨跌幅": "change_percent",
            }
        ).iloc[0]
        return _quote_from_spot_row(row, f"{code}.HK")

    # ------------------------------------------------------------------ #
    # Price history
    # ------------------------------------------------------------------ #

    async def fetch_price(
        self,
        symbol: str,
        market: Market,
        interval: str = "1d",
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        adjustment: str = DEFAULT_ADJUSTMENT,
    ) -> list[dict[str, Any]]:
        self.require_enabled()
        if market == "hk":
            return await self._fetch_hk_price(
                symbol, interval, start_date=start_date, end_date=end_date, adjustment=adjustment
            )
        return await self._fetch_cn_price(
            symbol, interval, start_date=start_date, end_date=end_date, adjustment=adjustment
        )

    async def _fetch_cn_price(
        self,
        symbol: str,
        interval: str,
        *,
        start_date: date | None,
        end_date: date | None,
        adjustment: str = DEFAULT_ADJUSTMENT,
    ) -> list[dict[str, Any]]:
        import akshare as ak

        from .intervals import is_intraday_interval, normalize_interval

        normalized = normalize_interval(interval)
        ak_adjust = _akshare_adjust(adjustment)
        plain = cn_plain_symbol(symbol)
        if plain is None:
            raise SourceError(f"AKShare price only supports China A-share symbols: {symbol}")
        _require_supported_cn_market(symbol)
        output_symbol = to_openbb_symbol(symbol)
        minute = is_intraday_interval(normalized)
        try:
            if minute:
                period = normalized.removesuffix("m").replace("1h", "60")
                df = await asyncio.to_thread(
                    ak.stock_zh_a_hist_min_em,
                    symbol=plain,
                    start_date=(start_date or date(1979, 9, 1)).isoformat() + " 00:00:00",
                    end_date=(end_date or date(2222, 1, 1)).isoformat() + " 23:59:59",
                    period=period,
                    adjust=ak_adjust,
                )
            else:
                period = {"1d": "daily", "1w": "weekly", "1M": "monthly"}.get(normalized, "daily")
                df = await asyncio.to_thread(
                    ak.stock_zh_a_hist_em,
                    symbol=plain,
                    period=period,
                    start_date=start_date.strftime("%Y%m%d") if start_date else "19700101",
                    end_date=end_date.strftime("%Y%m%d") if end_date else "20500101",
                    adjust=ak_adjust,
                )
        except Exception as exc:  # noqa: BLE001 — SDK errors carry endpoint URLs
            raise SourceError(f"AKShare A-share history failed for {plain}: {type(exc).__name__}") from None
        rows = _normalize_dataframe(df, output_symbol, preserve_datetime=minute)
        # The 1-minute branch slices on the SDK's own timeline; the window is
        # re-applied locally so start/end hold for every granularity.
        return _filter_date_window(rows, start_date, end_date)

    async def _fetch_hk_price(
        self,
        symbol: str,
        interval: str,
        *,
        start_date: date | None,
        end_date: date | None,
        adjustment: str = DEFAULT_ADJUSTMENT,
    ) -> list[dict[str, Any]]:
        import akshare as ak

        from .intervals import is_intraday_interval, normalize_interval

        normalized = normalize_interval(interval)
        ak_adjust = _akshare_adjust(adjustment)
        code = hk_code(symbol)
        minute = is_intraday_interval(normalized)
        start = (
            (start_date or date(1979, 9, 1)).isoformat() + " 00:00:00"
            if minute
            else ((start_date or date(1970, 1, 1)).strftime("%Y%m%d"))
        )
        end = (
            (end_date or date(2222, 1, 1)).isoformat() + " 23:59:59"
            if minute
            else ((end_date or date(2222, 1, 1)).strftime("%Y%m%d"))
        )
        period = normalized[:-1] if minute else {"1d": "daily", "1w": "weekly", "1M": "monthly"}[normalized]
        try:
            # Attribute access is inside the try: a renamed/missing SDK symbol
            # must surface as a redacted failed request, never as a raw NameError.
            fn = ak.stock_hk_hist_min_em if minute else ak.stock_hk_hist_em
            df = await asyncio.to_thread(
                fn, symbol=code, period=period, start_date=start, end_date=end, adjust=ak_adjust
            )
        except Exception as exc:  # noqa: BLE001 — SDK errors carry endpoint URLs
            raise SourceError(f"AKShare HK history failed for {code}.HK: {type(exc).__name__}") from None
        rows = _normalize_dataframe(df, f"{code}.HK", preserve_datetime=minute)
        return _filter_date_window(rows, start_date, end_date)


def _akshare_adjust(adjustment: str) -> str:
    """Map canonical ``adjustment`` to AKShare's ``adjust`` argument."""
    mapped = ADJUSTMENT_MAP.get(adjustment)
    if mapped is None:
        raise SourceError(f"AKShare unsupported adjustment: {adjustment}")
    return mapped


def hk_code(symbol: str) -> str:
    """Validate and zero-pad an HK stock code (``700.HK`` -> ``00700``)."""
    code = symbol.strip().split(".")[0].strip()
    if not code.isdigit() or len(code) > 5:
        raise SourceError(f"expected a numeric Hong Kong stock code: {symbol}")
    return code.zfill(5)


def _require_supported_cn_market(symbol: str) -> None:
    """Reject CN symbols the SDK cannot address on the right exchange.

    The eastmoney endpoints derive the market from the *code prefix* only:
    ``market_code = 1 if symbol.startswith("6") else 0`` (akshare 1.20.74,
    ``stock_zh_a_hist_em``). Consequences this guard makes explicit instead of
    silently answering with a peer instrument:

    - a 5- or 9-prefix Shanghai instrument (funds/B shares) would be requested
      from Shenzhen: the upstream cannot serve it here, so the request fails
      early with a clear message;
    - an explicit ``.SH`` on a non-``6`` code (``000001.SH``) would query
      Shenzhen and return 平安银行;
    - an explicit ``.SZ`` on a ``6`` code would query Shanghai.
    """
    plain = cn_plain_symbol(symbol)
    if plain is None:
        return
    sh_by_prefix = plain.startswith("6")
    if plain.startswith(("5", "9")) and not sh_by_prefix:
        raise SourceError(
            f"AKShare addresses A shares by code prefix; {symbol} is a Shanghai 5/9-prefix "
            "instrument but the SDK would query Shenzhen, so this source cannot serve it."
        )
    suffix = cn_suffix(symbol)
    if suffix == "sh" and not sh_by_prefix:
        raise SourceError(
            f"AKShare derives the market from the code prefix; {symbol} would query Shenzhen. "
            "Use the Shenzhen code or drop the unsupported suffix."
        )
    if suffix == "sz" and sh_by_prefix:
        raise SourceError(
            f"AKShare derives the market from the code prefix; {symbol} would query Shanghai. "
            "Use the Shanghai code or drop the unsupported suffix."
        )


def _filter_date_window(
    rows: list[dict[str, Any]], start_date: date | None, end_date: date | None
) -> list[dict[str, Any]]:
    """Apply the closed ``[start_date, end_date]`` window on the bar date."""
    if not rows or (start_date is None and end_date is None):
        return rows
    kept: list[dict[str, Any]] = []
    for row in rows:
        value = row["date"]
        bar_date = value.date() if isinstance(value, datetime) else value
        if start_date is not None and bar_date < start_date:
            continue
        if end_date is not None and bar_date > end_date:
            continue
        kept.append(row)
    return kept


# --------------------------------------------------------------------- #
# Row normalization
# --------------------------------------------------------------------- #


def _percent_to_decimal(value: Any) -> float | None:
    """Scale Eastmoney percentage points (9.09 = 9.09%) to OpenBB normalized decimal (0.0909)."""
    pct = _optional_float(value)
    if pct is None:
        return None
    return 0.0 if pct == 0.0 else pct / 100.0


def _quote_from_spot_row(row: pd.Series, symbol: str) -> dict[str, Any]:
    return {
        "symbol": to_openbb_symbol(symbol),
        "name": _optional_text(row.get("name")),
        "last_price": _optional_float(row.get("last_price")),
        "open": _optional_float(row.get("open")),
        "high": _optional_float(row.get("high")),
        "low": _optional_float(row.get("low")),
        "prev_close": _optional_float(row.get("prev_close")),
        "volume": _optional_float(row.get("volume")),
        "change": _optional_float(row.get("change")),
        "change_percent": _percent_to_decimal(row.get("change_percent")),
        "source": "akshare",
    }


def _fetch_individual_quote(ak: Any, plain: str, symbol: str) -> dict[str, Any]:
    df = ak.stock_individual_info_em(symbol=plain)
    if df is None or df.empty:
        raise EmptyResponseError(f"AKShare quote returned no data for {symbol}")
    data = dict(zip(df["item"].astype(str), df["value"], strict=False))
    return {
        "symbol": to_openbb_symbol(symbol),
        "name": _optional_text(data.get("股票简称")),
        "last_price": _optional_float(data.get("最新")),
        "open": _optional_float(data.get("今开")),
        "high": _optional_float(data.get("最高")),
        "low": _optional_float(data.get("最低")),
        "prev_close": _optional_float(data.get("昨收")),
        "volume": _optional_float(data.get("成交量")),
        "change": _optional_float(data.get("涨跌额")),
        "change_percent": _percent_to_decimal(data.get("涨跌幅")),
        "source": "akshare",
    }


def _normalize_dataframe(df: Any, symbol: str, *, preserve_datetime: bool = False) -> list[dict[str, Any]]:
    """Rows of one K-line frame.

    Contract for the empty shapes the SDK actually returns: ``None``, a frame
    with **no columns** (``pd.DataFrame()``) and a zero-row frame are all a
    valid empty window (``[]``). A frame that carries rows but none of the
    expected columns is a malformed answer and fails loudly. Anything else (a
    scalar, a string, a dict, a list) is likewise a malformed answer and fails
    loudly — it never poses as an empty success.
    """
    if df is None:
        return []
    if not isinstance(df, pd.DataFrame):
        raise SourceError("AKShare returned a non-table answer for the history request") from None
    if len(df.columns) == 0:
        return []
    if df.empty:
        return []
    rename = {
        "日期": "date",
        "时间": "date",
        "开盘": "open",
        "最高": "high",
        "最低": "low",
        "收盘": "close",
        "成交量": "volume",
        "成交额": "amount",
    }
    data = df.rename(columns=rename)
    if "date" not in data.columns:
        raise SourceError("AKShare returned a frame without a date column") from None
    for column in ("open", "high", "low", "close"):
        if column not in data.columns:
            raise SourceError("AKShare returned a frame without the OHLC columns") from None
    rows: list[dict[str, Any]] = []
    for _, row in data.iterrows():
        parsed = pd_to_datetime(row.get("date"))
        rows.append(
            {
                "symbol": symbol,
                "date": parsed if preserve_datetime else parsed.date() if isinstance(parsed, datetime) else parsed,
                "open": _optional_float(row.get("open")),
                "high": _optional_float(row.get("high")),
                "low": _optional_float(row.get("low")),
                "close": _optional_float(row.get("close")),
                "volume": _optional_float(row.get("volume")),
                "amount": _optional_float(row.get("amount")),
                "source": "akshare",
            }
        )
    return rows


def pd_to_datetime(value: Any) -> datetime:
    import pandas as pd

    parsed = pd.to_datetime(value).to_pydatetime()
    return parsed if isinstance(parsed, datetime) else parsed.to_pydatetime()


def _optional_text(value: Any) -> str | None:
    """Text cell: pandas NaN (and the empty placeholder) becomes ``None``."""
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    return text or None


def _optional_float(value: Any) -> float | None:
    """Numeric cell: NaN and the upstream's suspension markers (``-``/``--``) are null.

    Anything else that cannot be read as a number is a malformed answer and
    fails the request instead of silently becoming null. A value that converts
    but lands on ``NaN``/``±Infinity`` (the strings ``"NaN"``/``"Infinity"``,
    an out-of-range magnitude like ``"1e999"``) or an integer beyond the float
    range is malformed too: a non-finite float would leak into the CLI's JSON
    as an illegal ``NaN``/``Infinity`` constant. The fixed message travels
    outward; the raw upstream value never does, and the chain is cut. Real
    zeros stay zeros.
    """
    if value is None or pd.isna(value):
        return None
    if isinstance(value, str):
        text = value.strip()
        if text in {"", "-", "--", "--."}:
            return None
        value = text
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise SourceError("AKShare returned a non-numeric value") from None
    if not isfinite(number):
        raise SourceError("AKShare returned a non-numeric value") from None
    return number
