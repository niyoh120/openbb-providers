"""SDK-facing adapter extensions: equity search, futures daily bars and China macro series.

Same contract as :mod:`openbb_akshare.adapter` (the quote/price module):

- the AKShare SDK is imported lazily inside each call, around ``asyncio.to_thread``;
- ``AKSHARE_ENABLED`` gates every entry point;
- SDK exception text carries endpoint URLs, so every outward message keeps only
  the exception class name and cuts the chain (:class:`SourceError` redacts at
  construction time);
- an empty upstream answer is a valid empty result; a malformed shape fails
  loudly and never poses as empty data.

Verified surface (akshare 1.20.74, the locked version in ``tests/test_sdk_contract``):

- A-share directory: ``stock_info_a_code_name`` (``code``/``name`` columns,
  the whole A-share board including STAR and BSE);
- HK directory: ``stock_hk_main_board_spot_em`` (the main-board snapshot with
  ``代码``/``名称`` columns, zero-padded five-digit codes);
- futures daily bars: ``futures_zh_daily_sina`` (sina prints the *whole*
  history with ``date``/``open``/``high``/``low``/``close``/``volume``/
  ``hold``/``settle`` columns and takes no date window — the caller's window
  is applied locally);
- macro series: ``macro_china_gdp`` (绝对值 + 同比增长), ``macro_china_cpi``
  (全国-当月 / 同比 / 环比), ``macro_china_ppi`` (当月 / 同比),
  ``macro_china_pmi`` (制造业-指数), ``macro_china_money_supply_em``
  (M1/M2/M0 同比增长), ``interest_rate_lpr_em`` (1年期LPR / 5年期以上LPR),
  ``interest_rate_shibor_js`` (O/N…1Y 定价). The pre-1.19
  ``macro_china_gdp_yearly`` / ``macro_china_cpi_yearly`` endpoints no longer
  exist: the YoY series read from the *current* endpoints' columns instead.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

import pandas as pd

from .adapter import SourceError
from .intervals import normalize_interval
from .symbols import split_symbol

#: Domestic futures exchanges the sina daily endpoint covers. SGE spot-deferred
#: products are not futures; international exchanges (COMEX…) are not served by
#: ``futures_zh_daily_sina`` either — they fail the parameter layer first.
DOMESTIC_FUTURES_EXCHANGES: frozenset[str] = frozenset({"SHFE", "DCE", "CZCE", "CFFEX", "GFEX"})

#: Columns of the A-share directory the scan reads (after renaming).
_A_SHARE_DIRECTORY_COLUMNS = ("code", "name")

#: Macro series catalogue. ``symbol`` -> (SDK function attribute, value column,
#: frequency). One row of the catalogue == one SDK request (or one column of a
#: shared request for the LPR / Shibor tables).
MACRO_SERIES: dict[str, tuple[str, str, str]] = {
    "CN_GDP": ("macro_china_gdp", "国内生产总值-绝对值", "quarter"),
    "CN_GDP_YOY": ("macro_china_gdp", "国内生产总值-同比增长", "quarter"),
    "CN_CPI": ("macro_china_cpi", "全国-当月", "month"),
    "CN_CPI_YOY": ("macro_china_cpi", "全国-同比增长", "month"),
    "CN_PPI": ("macro_china_ppi", "当月", "month"),
    "CN_PPI_YOY": ("macro_china_ppi", "当月同比增长", "month"),
    "CN_PMI": ("macro_china_pmi", "制造业-指数", "month"),
    "CN_M0": ("macro_china_money_supply_em", "流通中的现金(M0)-同比增长", "month"),
    "CN_M1": ("macro_china_money_supply_em", "货币(M1)-同比增长", "month"),
    "CN_M2": ("macro_china_money_supply_em", "货币和准货币(M2)-同比增长", "month"),
    "CN_LPR_1Y": ("interest_rate_lpr_em", "1年期LPR", "month"),
    "CN_LPR_5Y": ("interest_rate_lpr_em", "5年期以上LPR", "month"),
    "CN_SHIBOR_ON": ("interest_rate_shibor_js", "O/N-定价", "day"),
    "CN_SHIBOR_1W": ("interest_rate_shibor_js", "1W-定价", "day"),
    "CN_SHIBOR_2W": ("interest_rate_shibor_js", "2W-定价", "day"),
    "CN_SHIBOR_1M": ("interest_rate_shibor_js", "1M-定价", "day"),
    "CN_SHIBOR_3M": ("interest_rate_shibor_js", "3M-定价", "day"),
    "CN_SHIBOR_6M": ("interest_rate_shibor_js", "6M-定价", "day"),
    "CN_SHIBOR_9M": ("interest_rate_shibor_js", "9M-定价", "day"),
    "CN_SHIBOR_1Y": ("interest_rate_shibor_js", "1Y-定价", "day"),
}

#: Date column each macro endpoint prints (after the SDK's own renaming).
_MACRO_DATE_COLUMNS: dict[str, str] = {
    "macro_china_gdp": "季度",
    "macro_china_cpi": "月份",
    "macro_china_ppi": "月份",
    "macro_china_pmi": "月份",
    "macro_china_money_supply_em": "月份",
    "interest_rate_lpr_em": "日期",
    "interest_rate_shibor_js": "日期",
}

#: Description catalogue rows carry (the static ``AvailableIndicators`` text).
MACRO_SERIES_DESCRIPTIONS: dict[str, str] = {
    "CN_GDP": "China nominal gross domestic product, quarterly absolute value (100 million CNY).",
    "CN_GDP_YOY": "China GDP year-over-year growth rate, quarterly (%).",
    "CN_CPI": "China consumer price index, national month-on-1992-base reading (%).",
    "CN_CPI_YOY": "China consumer price index, national year-over-year growth (%).",
    "CN_PPI": "China producer price index, monthly reading (%).",
    "CN_PPI_YOY": "China producer price index, year-over-year growth (%).",
    "CN_PMI": "China manufacturing purchasing managers index, official reading.",
    "CN_M0": "China cash in circulation (M0) year-over-year growth (%).",
    "CN_M1": "China narrow money supply (M1) year-over-year growth (%).",
    "CN_M2": "China broad money supply (M2) year-over-year growth (%).",
    "CN_LPR_1Y": "China one-year loan prime rate (%).",
    "CN_LPR_5Y": "China five-year-plus loan prime rate (%).",
    "CN_SHIBOR_ON": "Shanghai interbank offered rate, overnight fixing (%).",
    "CN_SHIBOR_1W": "Shanghai interbank offered rate, one-week fixing (%).",
    "CN_SHIBOR_2W": "Shanghai interbank offered rate, two-week fixing (%).",
    "CN_SHIBOR_1M": "Shanghai interbank offered rate, one-month fixing (%).",
    "CN_SHIBOR_3M": "Shanghai interbank offered rate, three-month fixing (%).",
    "CN_SHIBOR_6M": "Shanghai interbank offered rate, six-month fixing (%).",
    "CN_SHIBOR_9M": "Shanghai interbank offered rate, nine-month fixing (%).",
    "CN_SHIBOR_1Y": "Shanghai interbank offered rate, one-year fixing (%).",
}

CHINA_ALIASES: frozenset[str] = frozenset({"china", "cn", "中国", "chinese", "chn"})


def is_china(country: str | None) -> bool:
    """True for the China variants ``economy.*`` commands accept."""
    return (country or "").strip().lower() in CHINA_ALIASES


def require_macro_enabled() -> None:
    from .adapter import akshare_enabled

    if not akshare_enabled():
        from .adapter import SourceSkippedError

        raise SourceSkippedError("akshare is disabled (set AKSHARE_ENABLED=1 to enable)")


async def to_thread_frame(function: Any, *args: Any, **kwargs: Any) -> pd.DataFrame:
    """Run one blocking SDK call in a worker thread and classify failures."""
    try:
        frame = await asyncio.to_thread(function, *args, **kwargs)
    except Exception as exc:  # noqa: BLE001 — SDK errors carry endpoint URLs
        raise SourceError(f"AKShare request failed: {type(exc).__name__}") from None
    if not isinstance(frame, pd.DataFrame):
        raise SourceError("AKShare returned a non-table answer") from None
    return frame


# --------------------------------------------------------------------- #
# Equity search
# --------------------------------------------------------------------- #


def _wants_hk_directory(query: str, is_symbol: bool) -> bool:
    """HK directory scan trigger: a blank query answers the whole directory, a
    ``.HK`` suffix names HK, a numeric keyword of at most five digits is an HK
    code shape (A-share codes are six digits), and a CJK keyword can match an
    HK listing name (the boards share the language)."""
    text = query.strip().upper()
    if not text:
        return True
    code, suffix = split_symbol(text)
    if suffix == "HK":
        return True
    if any("\u4e00" <= character <= "\u9fff" for character in text):
        return True
    return is_symbol and code.isdigit() and 1 <= len(code) <= 5


async def fetch_equity_search(query: str, is_symbol: bool | None = None) -> list[dict[str, Any]]:
    """Search the A-share board (always) and the HK main board (when the query
    names HK, is blank, or carries a short numeric code). The first matches of
    each board keep the upstream order; A-share rows come before HK rows."""
    import akshare as ak

    require_macro_enabled()
    text = query.strip().upper()
    plain = text.partition(".")[0]
    results: list[dict[str, Any]] = []

    a_frame = await to_thread_frame(ak.stock_info_a_code_name)
    results.extend(_search_directory_rows(a_frame, text, plain, is_symbol, market="cn"))

    if _wants_hk_directory(text, bool(is_symbol)):
        hk_frame = await to_thread_frame(ak.stock_hk_main_board_spot_em)
        results.extend(_search_directory_rows(hk_frame, text, plain, is_symbol, market="hk"))

    return results


def _search_directory_rows(
    frame: pd.DataFrame,
    text: str,
    plain: str,
    is_symbol: bool | None,
    *,
    market: str,
) -> list[dict[str, Any]]:
    """Directory rows matching the keyword, judged per row exactly like the
    legacy implementation: ``is_symbol`` matches the code (substring, which
    subsumes an exact match); otherwise the code or the name carries the text."""
    if frame is None or len(frame.columns) == 0:
        return []
    renamed = frame.rename(columns={"代码": "code", "证券代码": "code", "简称": "name", "名称": "name"})
    missing = [column for column in _A_SHARE_DIRECTORY_COLUMNS if column not in renamed.columns]
    if missing:
        raise SourceError(f"AKShare directory is missing the {missing[0]} column") from None
    kept: list[dict[str, Any]] = []
    for _, row in renamed.iterrows():
        symbol = str(row.get("code") or "").strip()
        name = str(row.get("name") or "").strip()
        if not symbol:
            continue
        symbol_text = symbol.upper()
        if is_symbol:
            matched = (plain or text) in symbol_text
        else:
            matched = text in symbol_text or text in name.upper()
        if matched:
            display = f"{symbol_text}.HK" if market == "hk" else symbol_text
            kept.append({"symbol": display, "name": name or None, "source": "akshare"})
    return kept


# --------------------------------------------------------------------- #
# Futures daily bars (sina)
# --------------------------------------------------------------------- #


def futures_exchange(symbol: str) -> str | None:
    """Exchange short code of ``CODE.EXCHANGE`` (``rb.SHFE`` -> ``SHFE``)."""
    _, suffix = split_symbol(symbol)
    return suffix if suffix in DOMESTIC_FUTURES_EXCHANGES else None


def futures_plain_code(symbol: str) -> str:
    """Uppercase variety code of a futures symbol (``rb.SHFE`` -> ``RB``)."""
    code, _ = split_symbol(symbol)
    return code


def parse_futures_expiration(expiration: str) -> tuple[str, int]:
    """``YYYY-MM`` -> ``(YY, month)`` (``2026-10`` -> ``("26", 10)``)."""
    text = expiration.strip()
    parts = text.split("-")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit() or len(parts[1]) > 2:
        raise SourceError(f"expected an expiration of the form YYYY-MM: {expiration}")
    year = int(parts[0])
    month = int(parts[1])
    if month < 1 or month > 12:
        raise SourceError(f"expiration month is out of range: {expiration}")
    return f"{year % 100:02d}", month


def sina_futures_symbol(symbol: str, expiration: str | None) -> str:
    """The sina contract code: ``<CODE>0`` main continuous, ``<CODE><YYMM>``
    for a month contract."""
    code = futures_plain_code(symbol)
    if expiration:
        year, month = parse_futures_expiration(expiration)
        return f"{code}{year}{month:02d}"
    return f"{code}0"


async def fetch_futures_price(
    symbol: str,
    *,
    interval: str = "1d",
    expiration: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """Sina daily futures bars for ``CODE.EXCHANGE``; the closed
    ``[start_date, end_date]`` window is applied locally (the endpoint prints
    the whole history and takes no window)."""
    import akshare as ak

    from .adapter import _optional_float, pd_to_datetime

    require_macro_enabled()
    normalized = normalize_interval(interval)
    if normalized != "1d":
        raise SourceError(f"AKShare futures historical supports daily bars only, got interval: {interval}")
    exchange = futures_exchange(symbol)
    if exchange is None:
        raise SourceError(
            "AKShare futures requires <CODE>.EXCHANGE with a domestic exchange "
            f"(SHFE/DCE/CZCE/CFFEX/GFEX), got: {symbol}"
        )
    contract = sina_futures_symbol(symbol, expiration)
    try:
        frame = await asyncio.to_thread(ak.futures_zh_daily_sina, symbol=contract)
    except Exception as exc:  # noqa: BLE001 — SDK errors carry endpoint URLs
        raise SourceError(f"AKShare futures history failed for {contract}: {type(exc).__name__}") from None
    if not isinstance(frame, pd.DataFrame):
        raise SourceError("AKShare futures returned a non-table answer") from None
    if frame is None or len(frame.columns) == 0 or frame.empty:
        return []
    missing = [column for column in ("date", "close") if column not in frame.columns]
    if missing:
        raise SourceError(f"AKShare futures answer is missing the {missing[0]} column") from None
    display = symbol.strip().upper()
    rows: list[dict[str, Any]] = []
    for _, row in frame.iterrows():
        parsed = pd_to_datetime(row.get("date"))
        bar_date = parsed.date() if isinstance(parsed, datetime) else None
        if bar_date is None:
            raise SourceError("AKShare futures answer carries an unparseable date") from None
        if start_date is not None and bar_date < start_date:
            continue
        if end_date is not None and bar_date > end_date:
            continue
        rows.append(
            {
                "symbol": display,
                "date": bar_date,
                "open": _optional_float(row.get("open")),
                "high": _optional_float(row.get("high")),
                "low": _optional_float(row.get("low")),
                "close": _optional_float(row.get("close")),
                "volume": _optional_float(row.get("volume")),
                "open_interest": _optional_float(row.get("hold")),
                "settlement": _optional_float(row.get("settle")),
                "source": "akshare",
            }
        )
    return rows


# --------------------------------------------------------------------- #
# China macro series
# --------------------------------------------------------------------- #


def macro_symbol_or_error(symbol: str | None) -> str:
    """The normalized supported series name, or a parameter error listing them."""
    text = (symbol or "").strip().upper()
    if text in MACRO_SERIES:
        return text
    supported = ", ".join(sorted(MACRO_SERIES))
    raise ValueError(f"symbol must be one of the supported China indicators: {supported}")


async def fetch_macro_indicator(
    symbol: str,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict[str, Any]]:
    """One China macro series (single SDK request, shared-table columns reused
    across series), as ``date``/``symbol``/``symbol_root``/``country``/``value`` rows."""
    import akshare as ak

    require_macro_enabled()
    normalized = macro_symbol_or_error(symbol)
    function_name, value_column, _frequency = MACRO_SERIES[normalized]
    function = getattr(ak, function_name, None)
    if function is None:
        raise SourceError(f"the installed akshare has no {function_name}") from None
    frame = await to_thread_frame(function)
    rows = macro_frame_rows(frame, normalized, function_name, value_column)
    if start_date or end_date:
        rows = [row for row in rows if in_date_window(row["date"], start_date, end_date)]
    return rows


def macro_frame_rows(
    frame: pd.DataFrame, normalized: str, function_name: str, value_column: str
) -> list[dict[str, Any]]:
    """Normalized observation rows of one macro frame (oldest first is kept as
    upstream prints it; the caller's window filter does not reorder)."""
    from .adapter import _optional_float

    if frame is None or len(frame.columns) == 0 or frame.empty:
        return []
    date_column = _MACRO_DATE_COLUMNS[function_name]
    if date_column not in frame.columns:
        raise SourceError(f"AKShare macro answer is missing the {date_column} column") from None
    if value_column not in frame.columns:
        raise SourceError(f"AKShare macro answer is missing the {value_column} column") from None
    symbol_root = normalized.removeprefix("CN_").split("_")[0]
    rows: list[dict[str, Any]] = []
    for _, row in frame.iterrows():
        day = normalize_macro_date(row.get(date_column))
        rows.append(
            {
                "date": day,
                "symbol": normalized,
                "symbol_root": symbol_root,
                "country": "china",
                "value": _optional_float(row.get(value_column)),
                "source": "akshare",
            }
        )
    return rows


def normalize_macro_date(value: Any) -> str:
    """One upstream date cell -> the ISO day the standard model carries.

    ``pd.to_datetime`` answers the eastmoney tables directly; the fallbacks
    cover the shapes the CJK endpoints actually print (``2022年10月份``,
    ``2024年第1季度``, a bare ``YYYYMM``). A quarter maps to its last day, a
    month to its first."""
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return text
    try:
        return pd.to_datetime(text).date().isoformat()
    except Exception:  # noqa: BLE001 — CJK shapes fall through
        pass
    if "年" in text and "季度" in text:
        year, quarter_text = text.split("年", 1)
        digits = [character for character in quarter_text if character.isdigit()]
        if year.isdigit() and digits:
            quarter = int(digits[-1])
            month_day = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}.get(quarter)
            if month_day:
                return f"{int(year):04d}-{month_day}"
    if "年" in text:
        year, month_text = text.split("年", 1)
        month = "".join(character for character in month_text if character.isdigit())
        if year.isdigit() and month:
            return f"{int(year):04d}-{int(month):02d}-01"
    if len(text) == 6 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-01"
    return text


def in_date_window(day: str, start_date: str | None, end_date: str | None) -> bool:
    """Closed string-window test on the ISO prefix (``2024-06`` <= day <= end)."""
    if start_date and day[:10] < start_date[:10]:
        return False
    return bool(not end_date or day[:10] <= end_date[:10])
