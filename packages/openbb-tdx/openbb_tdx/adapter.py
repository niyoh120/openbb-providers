"""TDX upstream adapter: a plain HTTP consumer of the local tdx-api service.

The service owns the whole TDX protocol complexity (handshake, binary framing,
host failover, QFQ adjustment); this adapter only maps user symbols to the
service's ``(market, code)`` pairs, queries ``/klines`` in date-window mode
(one request per window) and pages the directory endpoints (``/instruments*``)
with contract checks, and normalizes rows.
Everything is self-contained: mirrors the verified semantics
of the ``openbb_finance`` ``TdxSource`` without importing it.

Gating: ``TDX_API_BASE_URL`` must expand to a non-empty http(s) root; an
optional ``TDX_API_KEY`` travels as the ``X-API-Key`` header.

Resource budgets (same as the verified original):
- per request: 5s connect / 35s read (the service itself budgets 30s);
- per public fetch call: one short-lived client + a 60s wall-clock budget;
- the service performs upstream retries; each HTTP request is sent once.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from math import isfinite
from typing import Any, AsyncIterator, Literal, NamedTuple
from zoneinfo import ZoneInfo

import httpx

Market = Literal["cn", "us", "hk", "global", "future"]

#: TCP connect timeout per HTTP request.
CONNECT_TIMEOUT_SECONDS = 5.0
#: Per-request read timeout; must cover the service-side 30s request budget.
READ_TIMEOUT_SECONDS = 35.0
#: Wall-clock budget for one public fetch call (queueing + the request).
FETCH_BUDGET_SECONDS = 60.0

#: Service API root appended to the configured base URL.
API_PREFIX = "/api/v1"

#: Intervals the service accepts; user-facing aliases resolve through
#: normalize_interval ("60" -> "60m") plus the explicit "1h" -> "60m" map.
SERVICE_INTERVALS: dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "60m": "60m",
    "1h": "60m",
    "1d": "1d",
    "1w": "1w",
    "1M": "1M",
}
#: Minute-grained service intervals; daily+ bars are date-typed.
MINUTE_INTERVALS = frozenset({"1m", "5m", "15m", "30m", "60m"})

#: Public interval capability (router-level filtering mirrors this set).
SUPPORTED_INTERVALS = frozenset(SERVICE_INTERVALS)

#: Canonical adjustment mode -> tdx-api ``adjust`` parameter value.
DEFAULT_ADJUSTMENT = "splits_and_dividends"
ADJUSTMENT_MAP: dict[str, str] = {
    "splits_and_dividends": "qfq",
    "unadjusted": "none",
}
INDEX_SERVICE_MARKETS = frozenset({"intl_index", "hk_index"})
#: Futures/SGE wire markets have no corporate actions either; qfq collapses to
#: none there (CFFEX search is disabled server-side but klines still exist).
FUTURES_WIRE_MARKETS = frozenset({"shfe", "dce", "czce", "cffex", "gfex", "comex", "nymex", "cbot", "sge"})

#: Service-side truncation flags of the kline window meta.
KLINE_TRUNCATED_LIMIT = "limit"
KLINE_TRUNCATED_MAX_WINDOW_BARS = "max_window_bars"

SH_SUFFIXES = {"SH", "SS", "XSHG"}
SZ_SUFFIXES = {"SZ", "XSHE"}

#: User alias -> tdx-api native code for US/HK indices; the service
#: normalizes these internally and quote rows echo the native code back,
#: so consumer and matcher must use the native form.
INTL_INDEX_SERVICE_CODES: dict[str, str] = {
    "SPX": "A_SPX",
    "DJI": "A_DJI",
    "IXIC": "A_IXIC",
    "NDX": "A_NDX",
}
HK_INDEX_SERVICE_CODES: dict[str, str] = {
    "HSI": "HSI",
    "HSCEI": "HZ5014",
    "HSTECH": "HZ5017",
}

#: Exchange short code -> tdx-api market id (domestic futures, international
#: futures, and SGE spot-deferred products).
FUTURES_SERVICE_MARKETS: dict[str, str] = {
    "SHFE": "shfe",
    "DCE": "dce",
    "CZCE": "czce",
    "CFFEX": "cffex",
    "GFEX": "gfex",
    "COMEX": "comex",
    "NYMEX": "nymex",
    "CBOT": "cbot",
    "SGE": "sge",
}
#: Recognized futures/SGE exchange suffixes (``<CODE>.<EXCHANGE>`` symbols).
FUTURES_EXCHANGES = frozenset(FUTURES_SERVICE_MARKETS)
#: Domestic commodity exchanges: month contract ``<CODE><YYMM>``; CFFEX main
#: continuous is ``<CODE>L0`` (service README + live test contract), the
#: commodity exchanges use ``<CODE>L8``.
DOMESTIC_FUTURES_EXCHANGES = frozenset({"SHFE", "DCE", "CZCE", "CFFEX", "GFEX"})
#: International exchanges: main continuous ``<CODE>00W``, month contract
#: ``<CODE><YY><month-letter>`` (e.g. 2026-12 -> "26Z").
INTL_FUTURES_EXCHANGES = frozenset({"COMEX", "NYMEX", "CBOT"})
DOMESTIC_MAIN_CONTINUOUS_SUFFIX = "L8"
CFFEX_MAIN_CONTINUOUS_SUFFIX = "L0"
INTL_MAIN_CONTINUOUS_SUFFIX = "00W"

#: Domestic Chinese variety-name aliases keyed by ``(exchange, variety_code)``
#: (``variety_code = symbol.split('.', 1)[0]``). The exchange key is mandatory:
#: bare codes overlap across exchanges (``SI`` is 工业硅 on GFEX but Silver on
#: COMEX; ``C`` is 玉米 on DCE but Corn on CBOT), so an unkeyed table would
#: make ``SI.GFEX`` answer to "silver". Lookup is case-insensitive on the
#: query side; values carry the standard Chinese product name first plus
#: common short forms.
DOMESTIC_FUTURES_ALIASES: dict[tuple[str, str], tuple[str, ...]] = {
    # SHFE (incl. INE products served under the shfe directory market).
    ("SHFE", "RB"): ("螺纹钢", "螺纹"),
    ("SHFE", "HC"): ("热轧卷板", "热卷"),
    ("SHFE", "WR"): ("线材",),
    ("SHFE", "SS"): ("不锈钢",),
    ("SHFE", "CU"): ("沪铜", "铜"),
    ("SHFE", "AL"): ("沪铝", "铝"),
    ("SHFE", "ZN"): ("沪锌", "锌"),
    ("SHFE", "PB"): ("沪铅", "铅"),
    ("SHFE", "NI"): ("沪镍", "镍"),
    ("SHFE", "SN"): ("沪锡", "锡"),
    ("SHFE", "AD"): ("铸造铝合金",),
    ("SHFE", "AU"): ("沪金", "黄金"),
    ("SHFE", "AG"): ("沪银", "白银"),
    ("SHFE", "FU"): ("燃料油", "燃油"),
    ("SHFE", "LU"): ("低硫燃料油", "低硫燃油"),
    ("SHFE", "BU"): ("沥青", "石油沥青"),
    ("SHFE", "RU"): ("天然橡胶", "橡胶", "沪胶"),
    ("SHFE", "NR"): ("20号胶",),
    ("SHFE", "BR"): ("合成橡胶", "丁二烯橡胶"),
    ("SHFE", "SP"): ("纸浆",),
    ("SHFE", "AO"): ("氧化铝",),
    ("SHFE", "SC"): ("原油",),
    ("SHFE", "BC"): ("国际铜",),
    ("SHFE", "EC"): ("集运指数", "欧线", "集运欧线"),
    # DCE.
    ("DCE", "I"): ("铁矿石", "铁矿"),
    ("DCE", "J"): ("焦炭",),
    ("DCE", "JM"): ("焦煤",),
    ("DCE", "A"): ("豆一", "黄大豆1号"),
    ("DCE", "B"): ("豆二", "黄大豆2号"),
    ("DCE", "M"): ("豆粕",),
    ("DCE", "Y"): ("豆油",),
    ("DCE", "P"): ("棕榈油", "棕榈"),
    ("DCE", "C"): ("玉米",),
    ("DCE", "CS"): ("玉米淀粉", "淀粉"),
    ("DCE", "RR"): ("粳米",),
    ("DCE", "JD"): ("鸡蛋",),
    ("DCE", "LH"): ("生猪",),
    ("DCE", "FB"): ("纤维板",),
    ("DCE", "BB"): ("胶合板",),
    ("DCE", "L"): ("塑料", "聚乙烯", "LLDPE"),
    ("DCE", "V"): ("PVC", "聚氯乙烯"),
    ("DCE", "PP"): ("聚丙烯",),
    ("DCE", "EG"): ("乙二醇",),
    ("DCE", "EB"): ("苯乙烯",),
    ("DCE", "PG"): ("液化石油气", "液化气", "LPG"),
    ("DCE", "LG"): ("原木",),
    ("DCE", "BZ"): ("纯苯",),
    # CZCE.
    ("CZCE", "SR"): ("白糖",),
    ("CZCE", "CF"): ("棉花", "郑棉"),
    ("CZCE", "CY"): ("棉纱",),
    ("CZCE", "TA"): ("PTA", "精对苯二甲酸"),
    ("CZCE", "MA"): ("甲醇", "郑醇"),
    ("CZCE", "FG"): ("玻璃",),
    ("CZCE", "SA"): ("纯碱",),
    ("CZCE", "SH"): ("烧碱",),
    ("CZCE", "PX"): ("对二甲苯",),
    ("CZCE", "PF"): ("短纤",),
    ("CZCE", "PR"): ("瓶片",),
    ("CZCE", "OI"): ("菜油", "菜籽油"),
    ("CZCE", "RM"): ("菜粕",),
    ("CZCE", "RS"): ("菜籽", "油菜籽"),
    ("CZCE", "PK"): ("花生",),
    ("CZCE", "AP"): ("苹果",),
    ("CZCE", "CJ"): ("红枣",),
    ("CZCE", "UR"): ("尿素",),
    ("CZCE", "SF"): ("硅铁",),
    ("CZCE", "SM"): ("锰硅",),
    ("CZCE", "ZC"): ("动力煤",),
    ("CZCE", "WH"): ("强麦",),
    ("CZCE", "PM"): ("普麦",),
    ("CZCE", "RI"): ("早籼稻",),
    ("CZCE", "LR"): ("晚籼稻",),
    ("CZCE", "JR"): ("粳稻",),
    # GFEX.
    ("GFEX", "SI"): ("工业硅",),
    ("GFEX", "LC"): ("碳酸锂",),
    ("GFEX", "PS"): ("多晶硅",),
    ("GFEX", "PT"): ("铂",),
    ("GFEX", "PD"): ("钯",),
    # CFFEX: stock index (quarterly delivery months) and treasury futures.
    ("CFFEX", "IF"): ("沪深300", "沪深300股指", "股指期货"),
    ("CFFEX", "IH"): ("上证50", "上证50股指", "股指期货"),
    ("CFFEX", "IC"): ("中证500", "中证500股指", "股指期货"),
    ("CFFEX", "IM"): ("中证1000", "中证1000股指", "股指期货"),
    ("CFFEX", "TS"): ("2年期国债", "二债", "国债期货"),
    ("CFFEX", "TF"): ("5年期国债", "五债", "国债期货"),
    ("CFFEX", "T"): ("10年期国债", "十债", "国债期货"),
    ("CFFEX", "TL"): ("30年期国债", "三十债", "国债期货"),
}

#: Stock-index CFFEX varieties with their canonical short names (the synthetic
#: catalog's ``name`` prefix; full alias sets live in DOMESTIC_FUTURES_ALIASES).
CFFEX_INDEX_VARIETIES: dict[str, str] = {
    "IF": "沪深300",
    "IH": "上证50",
    "IC": "中证500",
    "IM": "中证1000",
}

#: Treasury CFFEX varieties: same shape, quarterly-only delivery months
#: (当季/下季/隔季, rolling past the current quarter month after the second
#: Friday).
CFFEX_TREASURY_VARIETIES: dict[str, str] = {
    "TS": "2年期国债",
    "TF": "5年期国债",
    "T": "10年期国债",
    "TL": "30年期国债",
}

#: CFFEX quarterly delivery months (all stock-index and treasury contracts).
CFFEX_DELIVERY_MONTHS = frozenset({3, 6, 9, 12})

#: Equity index rows carry 4 contracts per variety (当月/下月/下季/隔季);
#: treasuries carry 3 (当季/下季/隔季). Catalog size stays bounded.
CFFEX_INDEX_CONTRACTS_PER_VARIETY = 4
CFFEX_TREASURY_CONTRACTS_PER_VARIETY = 3

#: International futures month letter (F=Jan ... Z=Dec, skipping I/L/O).
FUTURES_MONTH_LETTERS: dict[int, str] = {
    1: "F",
    2: "G",
    3: "H",
    4: "J",
    5: "K",
    6: "M",
    7: "N",
    8: "Q",
    9: "U",
    10: "V",
    11: "X",
    12: "Z",
}
FUTURES_MONTH_NUMBERS: dict[str, int] = {letter: month for month, letter in FUTURES_MONTH_LETTERS.items()}

#: SGE (上海黄金交易所) spot-deferred products: fixed native codes, no
#: expiration concept.
SGE_SPOT_MAP: dict[str, str] = {
    "AU.SGE": "Au(T+D)",  # 黄金递延
    "AG.SGE": "Ag(T+D)",  # 白银递延
    "AU9999.SGE": "Au99.99",  # 黄金99.99
}

#: Equity search targets all five stock markets. Futures search covers the
#: directory-enabled futures markets: the CFFEX directory capability is
#: disabled in the service (upstream directory missing).
EQUITY_SEARCH_MARKETS = ("cn_sh", "cn_sz", "hk", "hk_gem", "us")
FUTURES_SEARCH_MARKETS = ("shfe", "dce", "czce", "gfex", "comex", "nymex", "cbot", "sge")
#: Directory/search paging: per-page cap, page budget, result budget and the
#: concurrent-market fan-out width.
SEARCH_PAGE_LIMIT = 1000
SEARCH_MAX_PAGES = 10
SEARCH_MAX_RESULTS = 10_000
SEARCH_CONCURRENCY = 3


def _next_quarter_months(today: date, count: int) -> list[tuple[int, int]]:
    """The next ``count`` (year, month) pairs on the {3,6,9,12} quarterly cycle,

    starting at/after today's month; month 12 wraps to month 3 of the
    following year.
    """
    upcoming = [(today.year, month) for month in sorted(CFFEX_DELIVERY_MONTHS) if month >= today.month]
    wrapped = [(today.year + 1, month) for month in sorted(CFFEX_DELIVERY_MONTHS)]
    return (upcoming + wrapped)[:count]


def _active_quarter_months(today: date, count: int, settled: Callable[[int, int], date]) -> list[tuple[int, int]]:
    """The ``count`` listed quarterly contracts as of ``today``.

    When the nearest quarter month is the current month and its settlement
    day (third/second Friday) has passed, that contract is delivered and the
    window rolls one quarter forward — exactly the CFFEX
    "当月/下月/下季/隔季" resp. "当季/下季/隔季" listing ladder.
    """
    months = _next_quarter_months(today, count + 1)
    if months and months[0][1] == today.month and today > settled(*months[0]):
        months = months[1:]
    return months[:count]


def _third_friday(year: int, month: int) -> date:
    """Third Friday of the month (CFFEX stock-index contract settlement day)."""
    return _nth_weekday(year, month, weekday=4, n=3)


def _second_friday(year: int, month: int) -> date:
    """Second Friday of the month (CFFEX treasury contract settlement day)."""
    return _nth_weekday(year, month, weekday=4, n=2)


def _nth_weekday(year: int, month: int, *, weekday: int, n: int) -> date:
    """The ``n``-th given weekday (0=Monday .. 6=Sunday) of a month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return date(year, month, 1 + offset + 7 * (n - 1))


def _shanghai_today() -> date:
    """Today's date in Asia/Shanghai (CFFEX contract-calendar timezone)."""
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def _cffex_catalog_rows(today: date | None = None) -> list[dict[str, Any]]:
    """Synthetic CFFEX catalog rows: main continuous + active delivery contracts.

    CFFEX has no upstream directory (the service disables that capability), so
    the catalog is computed from the fixed contract calendar: stock-index
    varieties list the current-or-next 4 quarterly months (当月/下月/下季/隔季,
    rolling past the current month after the third Friday) and treasury
    varieties 3 quarterly months (当季/下季/隔季, rolling after the second
    Friday). Codes follow ``<VAR><YYMM>`` with ``expiration=20YY-MM``, exactly
    the shapes ``_to_futures_market`` can quote/historize afterwards.
    ``today`` defaults to the Asia/Shanghai calendar date and is injectable so
    unit tests can pin the contract ladder deterministically.
    """
    if today is None:
        today = _shanghai_today()
    rows: list[dict[str, Any]] = []
    catalog_plan = (
        (CFFEX_INDEX_VARIETIES, CFFEX_INDEX_CONTRACTS_PER_VARIETY, _third_friday),
        (CFFEX_TREASURY_VARIETIES, CFFEX_TREASURY_CONTRACTS_PER_VARIETY, _second_friday),
    )
    for varieties, contract_count, settled in catalog_plan:
        active = _active_quarter_months(today, contract_count, settled)
        for variety, name in varieties.items():
            rows.append(
                {
                    "symbol": f"{variety}.CFFEX",
                    "expiration": None,
                    "code": f"{variety}{CFFEX_MAIN_CONTINUOUS_SUFFIX}",
                    "name": f"{name}主连",
                    "exchange": "CFFEX",
                    "source": "tdx",
                }
            )
            for year, month in active:
                yy_mm = f"{year % 100:02d}{month:02d}"
                rows.append(
                    {
                        "symbol": f"{variety}.CFFEX",
                        "expiration": f"{year}-{month:02d}",
                        "code": f"{variety}{yy_mm}",
                        "name": f"{name}{yy_mm}",
                        "exchange": "CFFEX",
                        "source": "tdx",
                    }
                )
    return rows


#: Search-result normalization labels (user-facing exchange short codes and
#: canonical symbol suffixes; US keeps its raw code).
EQUITY_MARKET_EXCHANGE = {"cn_sh": "XSHG", "cn_sz": "XSHE", "hk": "HK", "hk_gem": "HKGEM", "us": "US"}
EQUITY_MARKET_SYMBOL_SUFFIX = {"cn_sh": ".XSHG", "cn_sz": ".XSHE", "hk": ".HK", "hk_gem": ".HK"}

#: Recognized equity suffix -> search target markets (HK covers main board and
#: GEM because the plain ".HK" suffix does not distinguish).
EQUITY_SUFFIX_TO_MARKETS: dict[str, tuple[str, ...]] = {
    **{suffix: ("cn_sh",) for suffix in SH_SUFFIXES},
    **{suffix: ("cn_sz",) for suffix in SZ_SUFFIXES},
    "HK": ("hk", "hk_gem"),
}


class KlineWindow(NamedTuple):
    """One window-mode ``/klines`` answer: normalized rows plus the truncation flag.

    ``rows`` are the window bars, time-ascending and de-duplicated.
    ``truncated`` mirrors the wire's ``meta.truncated``: ``None``, ``"limit"``
    (the answer was cut at the request's/default bar limit) or
    ``"max_window_bars"`` (the service's 20000-bar cap cut the window and the
    oldest part of the requested range is missing — the caller must surface
    the official ``OpenBBWarning``).
    """

    rows: list[dict[str, Any]]
    truncated: str | None


class SourceError(RuntimeError):
    """The source cannot fulfill the request (failed request, not empty data).

    The message is redacted at construction time (URL queries/userinfo/
    fragments stripped, configured keys masked), so an upstream detail echoed
    into one call site cannot leak a token through the CLI.
    """

    def __init__(self, message: object) -> None:
        from .redact import redact_text

        super().__init__(redact_text(message))


class EmptyResponseError(SourceError):
    """The request succeeded but upstream answered with no payload for the item."""


class ConfigError(SourceError):
    """A configured value cannot be used; the message names the variable, never the value."""


#: Fixed text of the base-URL configuration error (the value is never echoed).
BASE_URL_ERROR = "TDX_API_BASE_URL is not a valid http(s) base URL"
#: Fixed text of the API-key configuration error (the value is never echoed).
API_KEY_ERROR = "TDX_API_KEY is not a valid header value (ASCII, no whitespace/control characters)"


class TdxUpstream:
    """HTTP client-facing adapter for one configured tdx-api endpoint."""

    name = "tdx"

    def __init__(
        self,
        base_url: str | None,
        api_key: str | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        from .redact import is_valid_api_key, is_valid_base_url, register_secret

        # The raw configured values are judged exactly as given (no stripping
        # first): absent, empty and malformed are distinct states.
        self.base_url: str | None = None
        self.api_key: str | None = None
        self._config_error: str | None = None

        if base_url:
            if not is_valid_base_url(base_url):
                self._config_error = BASE_URL_ERROR
            else:
                self.base_url = base_url.rstrip("/")

        if api_key is not None:
            if is_valid_api_key(api_key):
                self.api_key = api_key
            else:
                self._config_error = self._config_error or API_KEY_ERROR

        # The tdx-api endpoint is mandatory configuration; without it the
        # source is off (mirrors the original base_url gating).
        self.enabled = bool(self.base_url)
        self._transport = transport
        # Both the key and the configured URL are masked in every message, so a
        # request log or an echoed error can never carry them.
        register_secret(self.api_key)
        register_secret(base_url)

    # ------------------------------------------------------------------ #
    # Public API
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
        expiration: str | None = None,
    ) -> KlineWindow:
        """Fetch one kline date window (exactly one ``GET /klines`` request).

        Window semantics come from the service: the answer holds all closed
        bars whose ``trade_date`` lies in the inclusive ``[start, end]`` window
        (or, with only ``end`` given, the newest service-default bars up to
        ``end``). ``start_date=None, end_date=None`` anchors ``end`` to the
        symbol's exchange-local today so the service serves its own default
        window; the adapter applies no client-side bar cap.
        """
        if start_date is not None and end_date is not None and start_date > end_date:
            raise SourceError(f"TDX invalid date range: start_date {start_date} > end_date {end_date}")
        service_market, service_code = _to_service_market(symbol, market, expiration)
        interval_key = _service_interval(interval)
        adjust_key = _service_adjust(adjustment, service_market)
        async with self._fetch_scope() as client:
            return await self._fetch_kline_window(
                client,
                service_market=service_market,
                service_code=service_code,
                interval=interval_key,
                adjust=adjust_key,
                symbol=symbol,
                market=market,
                start_date=start_date,
                end_date=end_date,
            )

    async def fetch_quote(self, symbol: str) -> dict[str, Any]:
        service_market, service_code = _to_service_market(symbol, infer_market(symbol))
        async with self._fetch_scope() as client:
            data, meta = await self._get_envelope(client, "/quotes", {"market": service_market, "codes": service_code})
        rows = _require_row_dicts(data, "quotes")
        row = _match_quote_row(rows, service_market, service_code, symbol)
        return _normalize_futures_quote(row, symbol, meta)

    async def fetch_futures_quote(self, symbol: str, expiration: str | None = None) -> dict[str, Any]:
        """Futures/SGE quote snapshot (``<CODE>.<EXCHANGE>`` symbols only)."""
        service_market, service_code = _to_futures_market(symbol, expiration)
        async with self._fetch_scope() as client:
            data, meta = await self._get_envelope(client, "/quotes", {"market": service_market, "codes": service_code})
        rows = _require_row_dicts(data, "quotes")
        row = _match_quote_row(rows, service_market, service_code, symbol)
        return _normalize_futures_quote(row, symbol, meta)

    async def fetch_futures_search(self, query: str, is_symbol: bool | None = None) -> list[dict[str, Any]]:
        """Search futures/SGE instruments via the service directory pagination.

        The service exposes no native code search for these markets that also
        resolves user symbols like ``AU9999.SGE`` (the native SGE name is
        ``Au99.99``), so the client pages ``/instruments`` per market and
        matches code/name/symbol (plus the domestic Chinese variety aliases)
        locally, keeping the auxiliary-continuous filtering. CFFEX has no
        upstream directory at all, so its catalog is synthesized from the
        fixed contract calendar and evaluated with the same matcher after the
        8-market fetch succeeds. Strict completeness: any market failure or
        incomplete directory fails the whole search.
        """
        text = (query or "").strip().upper()
        if not text:
            return []
        async with self._fetch_scope() as client:
            rows = await self._search_markets(client, "/instruments", FUTURES_SEARCH_MARKETS, {})
        return self._finalize_futures_search(rows, text, is_symbol)

    def _finalize_futures_search(
        self, rows: list[dict[str, Any]], text: str, is_symbol: bool | None
    ) -> list[dict[str, Any]]:
        """Match normalized directory rows + the synthetic CFFEX catalog.

        Kept separate from the fetch so unit tests can pin the CFFEX catalog
        to an injected ``today`` without touching the wire transport.
        """
        exchange_by_market = {service: exchange for exchange, service in FUTURES_SERVICE_MARKETS.items()}
        results: list[dict[str, Any]] = []
        for row in rows:
            market = row.get("market")
            exchange = exchange_by_market.get(market) if isinstance(market, str) else None
            code = str(row.get("code") or "").strip()
            if exchange is None or not code:
                raise SourceError(f"TDX futures directory returned an unrecognized row (market={market!r})")
            if not _is_queryable_futures_code(exchange, code):
                continue
            symbol, expiration = _futures_contract_symbol(exchange, code)
            name = str(row.get("name") or "").strip()
            if _futures_search_match(exchange, text, code.upper(), name.upper(), symbol.upper(), is_symbol):
                results.append(
                    {
                        "symbol": symbol,
                        "expiration": expiration,
                        "code": code,
                        "name": name,
                        "exchange": exchange,
                        "source": "tdx",
                    }
                )
        results.extend(
            row for row in _cffex_catalog_rows(_shanghai_today()) if _match_catalog_row(row, text, is_symbol)
        )
        return _dedup_sorted(results, key=lambda item: (item["exchange"], item["code"]))

    async def fetch_equity_search(self, query: str, is_symbol: bool | None = None) -> list[dict[str, Any]]:
        """Keyword/code search across cn_sh/cn_sz/hk/hk_gem/us.

        Fully-qualified codes (six-digit CN codes, digit codes with an explicit
        ``.HK`` suffix) take the cheap ``/instruments/info`` fast path; every
        other query pages ``/instruments/search`` across the target markets
        with bounded concurrency. The service's EX search also matches the
        desc field, so results are re-filtered to the public code/name/symbol
        semantics. Strict completeness: any market failure or incomplete
        directory fails the whole search (all-or-nothing).
        """
        text = (query or "").strip()
        if not text:
            return []
        markets, term, info_candidates = _plan_equity_search(text)
        if not term:
            return []
        async with self._fetch_scope() as client:
            if info_candidates is not None:
                hits = await self._equity_info_lookup(client, info_candidates)
                if hits is not None:
                    rows = hits
                else:
                    # Exact-code miss: the full search over the narrowed
                    # markets keeps semantics identical to search-only.
                    rows = await self._search_markets(client, "/instruments/search", markets, {"query": term})
            else:
                rows = await self._search_markets(client, "/instruments/search", markets, {"query": term})
        results = [row for item in rows if (row := _finalize_equity_row(item, term, is_symbol)) is not None]
        return _dedup_sorted(results, key=lambda item: item["symbol"])

    # ------------------------------------------------------------------ #
    # Plumbing
    # ------------------------------------------------------------------ #

    @asynccontextmanager
    async def _fetch_scope(self) -> AsyncIterator[httpx.AsyncClient]:
        """One AsyncClient + one wall-clock budget per public fetch call."""
        if self._config_error is not None:
            raise ConfigError(self._config_error) from None
        if not self.base_url:
            raise SourceError("TDX source has no base_url configured (set TDX_API_BASE_URL)") from None
        try:
            async with asyncio.timeout(FETCH_BUDGET_SECONDS):
                async with self._make_client() as client:
                    yield client
        except TimeoutError:
            raise SourceError(f"TDX fetch exceeded the {FETCH_BUDGET_SECONDS:.0f}s budget") from None
        except (httpx.InvalidURL, UnicodeError):
            # A URL httpx cannot encode (IDNA host, non-ASCII port) is a
            # configuration problem; the fixed text never repeats the value.
            raise ConfigError(BASE_URL_ERROR) from None

    def _make_client(self) -> httpx.AsyncClient:
        headers = {"X-API-Key": self.api_key} if self.api_key else None
        return httpx.AsyncClient(
            base_url=f"{self.base_url}{API_PREFIX}",
            timeout=httpx.Timeout(READ_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
            headers=headers,
            transport=self._transport,
        )

    async def _get_envelope(
        self, client: httpx.AsyncClient, path: str, params: dict[str, Any]
    ) -> tuple[Any, dict[str, Any]]:
        """GET one ``{"data", "meta"}`` envelope; every failure maps to SourceError."""
        cleaned = {key: value for key, value in params.items() if value is not None}
        try:
            response = await client.get(path, params=cleaned)
        except (httpx.InvalidURL, UnicodeError):
            raise ConfigError(BASE_URL_ERROR) from None
        except httpx.HTTPError as exc:
            # The transport error's own text may carry the request URL: only the
            # class name travels and the chain is cut.
            raise SourceError(f"TDX service request failed for {path}: {type(exc).__name__}") from None
        return _parse_envelope(response, path)

    async def _fetch_kline_window(
        self,
        client: httpx.AsyncClient,
        *,
        service_market: str,
        service_code: str,
        interval: str,
        adjust: str,
        symbol: str,
        market: Market,
        start_date: date | None,
        end_date: date | None,
    ) -> KlineWindow:
        """One date-window ``GET /klines`` request; the service filters the window.

        With ``start_date`` the request carries ``start`` (plus ``end`` when
        given); with only ``end_date`` the request carries ``end``; with
        neither, ``end`` anchors to the symbol's exchange-local today so the
        service answers its own default window (newest 100 bars). Neither
        ``offset`` nor ``limit`` is ever sent: the service caps a window at
        20000 bars on its own and reports overflow through
        ``meta.truncated="max_window_bars"`` (surfaced as the official
        ``OpenBBWarning`` by the fetchers). The wire delivers the window
        time-ascending in one response — for US minute/hourly sessions
        crossing Beijing midnight the session's start date rides every bar
        while the time-of-day runs past midnight, so the rollover pass runs
        once over the single ascending run; the merge is de-duplicated and
        sorted ascending so even an anomalous wire order returns ascending
        history.
        """
        minute = interval in MINUTE_INTERVALS
        params: dict[str, Any] = {
            "market": service_market,
            "code": service_code,
            "interval": interval,
            "adjust": adjust,
        }
        if start_date is not None:
            params["start"] = start_date.isoformat()
        if end_date is not None:
            params["end"] = end_date.isoformat()
        elif start_date is None:
            # Service default window (newest 100 bars): anchored on the
            # exchange-local today so an intraday call keeps today's session.
            # Lazy import: intraday.py already imports this module.
            from .intraday import market_today

            params["end"] = market_today(symbol).isoformat()

        data, meta = await self._get_envelope(client, "/klines", params)
        rows = _require_bar_rows(data)
        truncated = _validate_window_meta(meta, rows)
        items = [_normalize_bar_row(row, symbol, interval) for row in rows]
        if minute:
            items = _normalize_minute_session_rollover(items, market=market)
        items = _dedupe_by_datetime(items)
        items.sort(key=lambda item: item["date"])
        return KlineWindow(rows=items, truncated=truncated)

    async def _search_markets(
        self,
        client: httpx.AsyncClient,
        path: str,
        markets: tuple[str, ...],
        params: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Fan out a directory query across markets with bounded concurrency.

        Strict completeness (all-or-nothing): any market failure, an incomplete
        directory, a stalled cursor, or an exhausted page/result/time budget
        raises SourceError and cancels the remaining markets.
        """
        semaphore = asyncio.Semaphore(SEARCH_CONCURRENCY)

        async def run(market: str) -> tuple[str, list[dict[str, Any]]]:
            async with semaphore:
                rows = await self._page_directory(client, path, {**params, "market": market}, market=market)
            return market, rows

        try:
            async with asyncio.TaskGroup() as task_group:
                tasks = [task_group.create_task(run(market)) for market in markets]
        except* SourceError as group:
            raise group.exceptions[0] from None

        # tasks keep the fixed market order; merge before per-market filters.
        merged: list[dict[str, Any]] = []
        for task in tasks:
            merged.extend(task.result()[1])
        if len(merged) > SEARCH_MAX_RESULTS:
            raise SourceError(f"TDX search exceeded the {SEARCH_MAX_RESULTS}-result budget")
        return merged

    async def _page_directory(
        self,
        client: httpx.AsyncClient,
        path: str,
        params: dict[str, Any],
        *,
        market: str,
    ) -> list[dict[str, Any]]:
        """Page a per-market list endpoint until the service declares completion."""
        items: list[dict[str, Any]] = []
        cursor = 0
        for _page in range(SEARCH_MAX_PAGES):
            data, meta = await self._get_envelope(
                client,
                path,
                {**params, "offset": cursor, "limit": SEARCH_PAGE_LIMIT},
            )
            rows = _require_row_dicts(data, f"{path} rows ({market})")
            _validate_directory_meta(meta, rows, cursor)
            if meta.get("directory_complete") is False:
                raise SourceError(f"TDX directory for market {market} is incomplete")
            if not rows:
                if meta["complete"] is False:
                    raise SourceError(
                        f"TDX directory paging for market {market} returned an empty page with an incomplete status"
                    )
                break  # explicit end of the directory / matches
            items.extend(rows)
            if len(items) > SEARCH_MAX_RESULTS:
                raise SourceError(f"TDX search for market {market} exceeded the {SEARCH_MAX_RESULTS}-result budget")
            if meta["complete"]:
                break
            next_offset = meta["next_offset"]
            if next_offset is None or next_offset <= cursor:
                raise SourceError(f"TDX directory paging cursor for market {market} is missing or regressed")
            cursor = next_offset
        else:
            raise SourceError(f"TDX directory paging for market {market} exhausted the {SEARCH_MAX_PAGES}-page budget")
        return items

    async def _equity_info_lookup(
        self,
        client: httpx.AsyncClient,
        candidates: list[tuple[str, str]],
    ) -> list[dict[str, Any]] | None:
        """Resolve exact-code candidates via /instruments/info.

        Returns the first matching row (candidates are the same code across
        mutually exclusive markets), or None when every candidate misses;
        data=null is a normal no-match, not an error."""
        for market, code in candidates:
            data, _meta = await self._get_envelope(client, "/instruments/info", {"market": market, "code": code})
            if data is None:
                continue
            if not isinstance(data, dict):
                raise SourceError(f"TDX instrument info returned a malformed row for {market}/{code}")
            if data.get("market") != market or str(data.get("code") or "") != code:
                raise SourceError(f"TDX instrument info mismatched the requested {market}/{code}")
            return [data]
        return None


def _dedupe_by_datetime(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop repeated bar datetimes, keeping the first occurrence.

    The service may repeat a bar in one window answer; the defensive pass keeps
    the first copy so the merged run never carries duplicates.
    """
    seen: set[date | datetime] = set()
    unique: list[dict[str, Any]] = []
    for item in items:
        if item["date"] in seen:
            continue
        seen.add(item["date"])
        unique.append(item)
    return unique


# ---------------------------------------------------------------------- #
# Symbol mapping
# ---------------------------------------------------------------------- #


def split_symbol(symbol: str) -> tuple[str, str | None]:
    value = symbol.strip().upper()
    code, _, suffix = value.partition(".")
    return code, suffix or None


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


def infer_market(symbol: str) -> Market:
    value = symbol.strip().upper()
    if is_cn_symbol(value):
        return "cn"
    code, suffix = split_symbol(value)
    if suffix == "HK" or (code.isdigit() and len(code) == 5):
        return "hk"
    return "us"


def _strip_equity_suffix(symbol: str) -> tuple[str, str | None]:
    """Split an equity symbol into (code, recognized suffix).

    ``700.HK`` -> ("700", "HK"), ``600519.SH`` -> ("600519", "SH"),
    ``AAPL.US`` -> ("AAPL", "US"). Any other dotted form keeps the whole symbol
    (the caller decides whether it is a class share and rejects it).
    """
    code, suffix = split_symbol(symbol)
    if suffix in SH_SUFFIXES or suffix in SZ_SUFFIXES or suffix in {"HK", "US"}:
        return code, suffix
    return symbol, None


def _to_service_market(symbol: str, market_hint: Market, expiration: str | None = None) -> tuple[str, str]:
    """Map a user symbol to the tdx-api (market id, native code) pair.

    Futures symbols (``<CODE>.<EXCHANGE>`` with a recognized exchange) route
    to their futures market first, before any equity/index inference; the
    optional YYYY-MM ``expiration`` selects the month contract, the default
    resolves the main continuous one.
    """
    if futures_exchange(symbol) is not None:
        return _to_futures_market(symbol, expiration)
    value = symbol.strip().upper()
    service_code = INTL_INDEX_SERVICE_CODES.get(value)
    if service_code is not None:
        return "intl_index", service_code
    service_code = HK_INDEX_SERVICE_CODES.get(value)
    if service_code is not None:
        return "hk_index", service_code
    if market_hint == "cn":
        code = cn_plain_symbol(symbol)
        if code is None:
            raise SourceError(f"TDX only supports China A-share symbols: {symbol}")
        return ("cn_sh" if cn_exchange(symbol) == "sh" else "cn_sz"), code
    code, _suffix = _strip_equity_suffix(value)
    if market_hint == "hk":
        if not code.isdigit():
            raise SourceError(f"TDX invalid Hong Kong symbol: {symbol}")
        padded = code.zfill(5)
        return ("hk_gem" if padded.startswith("08") else "hk"), padded
    if market_hint == "us":
        if not code:
            raise SourceError(f"TDX invalid US symbol: {symbol}")
        if "." in code:
            # Class shares (BRK.B) collide with the service's own truncation
            # rules: the answer echoes a different code and could never be
            # matched back. Rejecting before the request is honest; the README
            # records the limitation.
            raise SourceError(f"TDX does not support dotted US tickers such as {symbol}; use the plain ticker")
        return "us", code
    raise SourceError(f"TDX unsupported market: {market_hint}")


# ---------------------------------------------------------------------- #
# Futures symbol mapping (user symbol + expiration -> (market, native code))
# ---------------------------------------------------------------------- #


def futures_exchange(symbol: str) -> str | None:
    """Futures exchange short code of a symbol (``rb.SHFE`` -> ``SHFE``), else None."""
    _, suffix = split_symbol(symbol.strip().upper())
    if suffix in FUTURES_EXCHANGES:
        return suffix
    return None


def futures_plain_code(symbol: str) -> str:
    """Uppercase variety code part of a futures symbol (``rb.SHFE`` -> ``RB``)."""
    code, _ = split_symbol(symbol)
    return code


def require_futures_exchange(symbol: str) -> str:
    """Validate a futures symbol and return its exchange short code.

    Unknown-suffix symbols like ``DX.NYBOT`` or bare ones like ``VIX`` would
    otherwise be inferred as US equities and routed to the US stock market,
    silently returning unrelated stock data, so they are rejected up front
    with the supported exchange list.
    """
    exchange = futures_exchange(symbol)
    if exchange is not None:
        return exchange
    value = symbol.strip().upper()
    _, suffix = split_symbol(value)
    supported = ", ".join(sorted(FUTURES_EXCHANGES))
    if suffix is None:
        raise ValueError(
            f"Invalid futures symbol {value!r}: expected <CODE>.<EXCHANGE>, e.g. rb.SHFE or GC.COMEX; "
            f"supported exchanges: {supported}"
        )
    raise ValueError(
        f"Invalid futures symbol {value!r}: unsupported exchange {suffix!r}; "
        f"supported exchanges: {supported}. Use futures.search to discover available contracts."
    )


def _parse_expiration(expiration: str) -> tuple[str, int]:
    """Parse YYYY-MM into (YY string, month int), e.g. 2026-10 -> ("26", 10)."""
    match = re.fullmatch(r"(\d{4})-(\d{1,2})", expiration.strip())
    if match is None:
        raise SourceError(f"TDX invalid expiration (expected YYYY-MM): {expiration}")
    year, month = match.group(1), int(match.group(2))
    if not 1 <= month <= 12:
        raise SourceError(f"TDX invalid expiration month: {expiration}")
    return year[-2:], month


def _to_futures_market(symbol: str, expiration: str | None = None) -> tuple[str, str]:
    """Translate a user futures symbol + optional YYYY-MM expiration to tdx-api (market, code).

    Three code families:
    - SGE spot-deferred products use the fixed SGE_SPOT_MAP and ignore expiration.
    - Domestic exchanges: main continuous <CODE>L8 (CFFEX: <CODE>L0 per the
      service README + live test contract), month contract <CODE><YYMM>.
    - International exchanges (COMEX/NYMEX/CBOT): main continuous <CODE>00W,
      month contract <CODE><YY><month-letter>.
    """
    exchange = futures_exchange(symbol)
    if exchange is None:
        raise SourceError(f"TDX invalid futures symbol: {symbol}")
    if exchange == "SGE":
        code = SGE_SPOT_MAP.get(f"{futures_plain_code(symbol)}.SGE")
        if code is None:
            raise SourceError(f"TDX unknown SGE product: {symbol}")
        return FUTURES_SERVICE_MARKETS[exchange], code
    code = futures_plain_code(symbol)
    if expiration is None:
        if exchange == "CFFEX":
            code = f"{code}{CFFEX_MAIN_CONTINUOUS_SUFFIX}"
        elif exchange in INTL_FUTURES_EXCHANGES:
            code = f"{code}{INTL_MAIN_CONTINUOUS_SUFFIX}"
        else:
            code = f"{code}{DOMESTIC_MAIN_CONTINUOUS_SUFFIX}"
    else:
        year, month = _parse_expiration(expiration)
        if exchange in INTL_FUTURES_EXCHANGES:
            code = f"{code}{year}{FUTURES_MONTH_LETTERS[month]}"
        else:
            code = f"{code}{year}{month:02d}"
    return FUTURES_SERVICE_MARKETS[exchange], code


def _futures_contract_symbol(exchange: str, code: str) -> tuple[str, str | None]:
    """Map a tdx-api native contract code to (user symbol, expiration YYYY-MM | None).

    Reverse of _to_futures_market: strips the L8/L0/00W main-continuous suffix
    or the YYMM / YY+month-letter suffix from the variety code and recomputes
    the user-facing symbol and expiration.
    """
    raw = code.strip()
    if exchange == "SGE":
        reverse = {tdx_code: user_symbol for user_symbol, tdx_code in SGE_SPOT_MAP.items()}
        user_symbol = reverse.get(raw)
        if user_symbol:
            return user_symbol, None
        return f"{raw.replace('.', '').upper()}.SGE", None
    upper = raw.upper()
    if exchange in INTL_FUTURES_EXCHANGES:
        if upper.endswith(INTL_MAIN_CONTINUOUS_SUFFIX):
            return f"{upper[: -len(INTL_MAIN_CONTINUOUS_SUFFIX)]}.{exchange}", None
        # Month contract: <VARIETY><YY><month-letter>, e.g. GC26Z.
        if len(upper) >= 4:
            for index in range(len(upper) - 3, 0, -1):
                suffix = upper[index:]
                if suffix[0:2].isdigit() and suffix[2] in FUTURES_MONTH_NUMBERS:
                    month = FUTURES_MONTH_NUMBERS[suffix[2]]
                    return f"{upper[:index]}.{exchange}", f"20{suffix[0:2]}-{month:02d}"
        return f"{upper}.{exchange}", None
    # Domestic: main continuous <CODE>L8 (CFFEX: <CODE>L0), month <CODE><YYMM>.
    main_suffix = CFFEX_MAIN_CONTINUOUS_SUFFIX if exchange == "CFFEX" else DOMESTIC_MAIN_CONTINUOUS_SUFFIX
    if upper.endswith(main_suffix):
        return f"{upper[: -len(main_suffix)]}.{exchange}", None
    if len(upper) >= 5:
        for index in range(len(upper) - 4, 0, -1):
            suffix = upper[index:]
            if suffix.isdigit() and len(suffix) == 4:
                return f"{upper[:index]}.{exchange}", f"20{suffix[0:2]}-{suffix[2:4]}"
    return f"{upper}.{exchange}", None


def _is_queryable_futures_code(exchange: str, code: str) -> bool:
    """Whether a tdx-api directory code maps back to a queryable user symbol.

    Main continuous (L8 / CFFEX L0 / 00W) and month contracts (YYMM /
    YY+month-letter) are queryable through _to_futures_market; auxiliary
    continuous codes (次连 L7, 加权 L9, 连续 00Y) are not, so they are filtered
    from search results.
    """
    upper = code.strip().upper()
    if exchange == "SGE":
        return True
    if exchange in INTL_FUTURES_EXCHANGES:
        if re.fullmatch(r"[A-Z0-9]+00[A-Z]", upper):
            return upper.endswith(INTL_MAIN_CONTINUOUS_SUFFIX)
        return True
    if re.fullmatch(r"[A-Z]+L\d", upper):
        expected = CFFEX_MAIN_CONTINUOUS_SUFFIX if exchange == "CFFEX" else DOMESTIC_MAIN_CONTINUOUS_SUFFIX
        return upper.endswith(expected)
    return True


def _variety_aliases(exchange: str, symbol: str) -> tuple[str, ...]:
    """Domestic Chinese aliases of a contract's ``(exchange, variety_code)`` pair.

    Keyed by the pair, never the bare variety code: codes overlap across
    exchanges (``SI``/``C``) and only the exchange disambiguates. The variety
    code is the user symbol's part before the dot (``HC.SHFE`` -> ``HC``),
    independent of the native code's contract-month suffix.
    """
    variety_code = symbol.split(".", 1)[0].strip().upper()
    return DOMESTIC_FUTURES_ALIASES.get((exchange, variety_code), ())


def _futures_search_match(exchange: str, text: str, code: str, name: str, symbol: str, is_symbol: bool | None) -> bool:
    """Match a futures search query against code/name/symbol (+ domestic aliases).

    With ``is_symbol=True`` the query is treated as a symbol fragment and
    matched strictly against the native code and the user-facing symbol —
    Chinese aliases never match in that mode. Otherwise the query may also
    match the Chinese product name or any registered alias of the row's
    ``(exchange, variety_code)`` pair (case-insensitive substring semantics,
    consistent with the code/name/symbol checks).
    """
    if text in code or text in symbol:
        return True
    if is_symbol:
        return False
    if text in name:
        return True
    return any(text in alias.upper() for alias in _variety_aliases(exchange, symbol))


def _match_catalog_row(row: dict[str, Any], text: str, is_symbol: bool | None) -> bool:
    """Evaluate one synthetic CFFEX catalog row with the shared matcher."""
    return _futures_search_match(
        row["exchange"],
        text,
        row["code"].upper(),
        row["name"].upper(),
        row["symbol"].upper(),
        is_symbol,
    )


def _normalize_futures_quote(row: dict[str, Any], symbol: str, meta: dict[str, Any]) -> dict[str, Any]:
    """Futures quote: the equity snapshot plus the product/contract name."""
    quote = _normalize_quote(row, symbol, meta)
    quote["name"] = str(row.get("name") or "").strip() or None
    return quote


# ---------------------------------------------------------------------- #
# Equity search planning / row finalization
# ---------------------------------------------------------------------- #


def _plan_equity_search(text: str) -> tuple[tuple[str, ...], str, list[tuple[str, str]] | None]:
    """Split a query into (target markets, search term, info fast-path candidates).

    A recognized market suffix narrows the target markets and is stripped from
    the term (US internal dots survive because they are unrecognized suffixes).
    Fast-path candidates are only built for unambiguous complete codes:
    six-digit CN codes and digit codes with an explicit .HK suffix.
    """
    value = text.strip().upper()
    code, suffix = split_symbol(value)
    if suffix in EQUITY_SUFFIX_TO_MARKETS:
        markets = EQUITY_SUFFIX_TO_MARKETS[suffix]
        term = code
        candidates: list[tuple[str, str]] | None = None
        if suffix == "HK" and code.isdigit() and code:
            padded = code.zfill(5)
            candidates = [("hk_gem" if padded.startswith("08") else "hk", padded)]
        elif suffix in SH_SUFFIXES and _is_cn_code(code):
            candidates = [("cn_sh", code)]
        elif suffix in SZ_SUFFIXES and _is_cn_code(code):
            candidates = [("cn_sz", code)]
        return markets, term, candidates
    if _is_cn_code(value):
        # Bare six-digit code: unambiguous CN, but the exchange is unknown.
        return EQUITY_SEARCH_MARKETS, value, [("cn_sh", value), ("cn_sz", value)]
    return EQUITY_SEARCH_MARKETS, value, None


def _is_cn_code(value: str) -> bool:
    return len(value) == 6 and value.isdigit()


def _equity_result_symbol(market: str, code: str) -> str:
    """Canonical user symbol for a directory row (round-trips quote/price)."""
    suffix = EQUITY_MARKET_SYMBOL_SUFFIX.get(market)
    if suffix is None:
        return code  # US keeps its code (internal dots preserved)
    return f"{code}{suffix}"


def _finalize_equity_row(row: dict[str, Any], term: str, is_symbol: bool | None) -> dict[str, Any] | None:
    """Normalize a directory row, enforcing the public search semantics.

    The service's EX search also matches the desc field; rows that only match
    through desc are dropped here. Returns None when the row does not match.
    """
    market = row.get("market")
    code = str(row.get("code") or "").strip()
    if not isinstance(market, str) or market not in EQUITY_MARKET_EXCHANGE or not code:
        raise SourceError(f"TDX equity search returned an unrecognized row (market={market!r})")
    symbol = _equity_result_symbol(market, code)
    name = row.get("name")
    name_text = str(name).strip() if name is not None else ""
    if is_symbol:
        matched = term in code.upper() or term in symbol.upper()
    else:
        matched = term in code.upper() or term in symbol.upper() or term in name_text.upper()
    if not matched:
        return None
    return {
        "symbol": symbol,
        "name": name_text or None,
        "exchange": EQUITY_MARKET_EXCHANGE[market],
        "type": None,
        "source": "tdx",
    }


def _dedup_sorted(rows: list[dict[str, Any]], key: Any) -> list[dict[str, Any]]:
    """Stable dedup by key followed by a deterministic sort."""
    seen: set[Any] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        identity = key(row)
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(row)
    unique.sort(key=key)
    return unique


# ---------------------------------------------------------------------- #
# Interval mapping
# ---------------------------------------------------------------------- #


def normalize_interval(interval: str) -> str:
    """Canonicalize a user interval alias, keeping month/minute case distinct.

    Exact matches win (``"1M"`` stays monthly, ``"1m"`` stays minute); the
    lowercase fallback only applies when the input itself is lowercase or the
    lowercase form carries no minute ambiguity (``"D"`` -> ``"1d"``,
    ``"M"`` -> ``"1M"``).
    """
    mapping = {
        "1": "1m",
        "5": "5m",
        "15": "15m",
        "30": "30m",
        "60": "60m",
        "1h": "60m",
        "d": "1d",
        "w": "1w",
        "m": "1M",
    }
    if interval in mapping:
        return mapping[interval]
    lowered = interval.lower()
    if lowered == "1m":
        # Case-sensitive pair: only a lowercase input resolves to minutes.
        return "1m" if interval == "1m" else "1M"
    return mapping.get(lowered, interval)


def _service_interval(interval: str) -> str:
    """Normalize a user interval to a service-supported interval string."""
    normalized = normalize_interval(interval)
    service = SERVICE_INTERVALS.get(normalized)
    if service is None:
        raise SourceError(f"TDX unsupported interval: {interval}")
    return service


def _service_adjust(adjustment: str, service_market: str) -> str:
    """Map canonical ``adjustment`` to tdx-api's ``adjust`` query value.

    Indices and futures/SGE contracts have no corporate actions and tdx-api
    rejects ``qfq`` there, so valid adjustments collapse to ``none`` for them.
    """
    mapped = ADJUSTMENT_MAP.get(adjustment)
    if mapped is None:
        raise SourceError(f"TDX unsupported adjustment: {adjustment}")
    if service_market in INDEX_SERVICE_MARKETS or service_market in FUTURES_WIRE_MARKETS:
        return "none"
    return mapped


# ---------------------------------------------------------------------- #
# Envelope / error mapping
# ---------------------------------------------------------------------- #


def _parse_envelope(response: httpx.Response, path: str) -> tuple[Any, dict[str, Any]]:
    status = response.status_code
    if status == 401:
        raise SourceError(f"TDX service rejected credentials (401) for {path}")
    if response.is_error:
        raise SourceError(f"TDX service error ({status}) for {path}: {_error_context(response)}")
    try:
        payload = response.json()
    except ValueError:
        # The parse error's own text repeats the body: it is not chained.
        raise SourceError(f"TDX service returned invalid JSON for {path}") from None
    if not isinstance(payload, dict):
        raise SourceError(f"TDX service response is not an object for {path}")
    # Defensive: a well-behaved service maps errors to HTTP status codes, but an
    # error envelope on 200 must still fail loudly instead of returning garbage.
    if isinstance(payload.get("error"), dict):
        error = payload["error"]
        raise SourceError(f"TDX service error for {path}: {error.get('code')}: {error.get('message')}")
    if "data" not in payload or not isinstance(payload.get("meta"), dict):
        raise SourceError(f"TDX service response missing data/meta for {path}")
    return payload["data"], payload["meta"]


def _error_context(response: httpx.Response) -> str:
    """Short non-sensitive failure context: error envelope code or HTTP detail."""
    try:
        payload = response.json()
    except ValueError:
        return f"http {response.status_code}"
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            return f"{error.get('code')}: {error.get('message')}"
        detail = payload.get("detail")
        if isinstance(detail, str) and detail:
            return detail
    return f"http {response.status_code}"


def _require_row_dicts(data: Any, what: str) -> list[dict[str, Any]]:
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise SourceError(f"TDX service returned malformed {what} rows")
    return data


def _require_bar_rows(data: Any) -> list[dict[str, Any]]:
    return _require_row_dicts(data, "kline")


def _validate_window_meta(meta: dict[str, Any], rows: list[dict[str, Any]]) -> str | None:
    """Contract-check one window-mode ``/klines`` meta; return ``meta.truncated``.

    Every numeric field must be a real ``int`` (``bool`` is an ``int`` subclass
    and floats like ``0.0``/``1.0`` are rejected: a wire that answers JSON
    numbers as floats is breaking the contract and the window cannot be
    trusted). ``truncated`` is ``None``, ``"limit"`` (cut at the effective bar
    limit) or ``"max_window_bars"`` (the service's 20000-bar cap cut the
    requested window — the caller must warn); anything else fails loudly.
    """
    limit = meta.get("limit")
    count = meta.get("count")
    complete = meta.get("complete")
    truncated = meta.get("truncated")
    if not isinstance(complete, bool):
        raise SourceError("TDX kline meta is missing the complete flag")
    if not _is_exact_int(limit) or limit < 1:
        raise SourceError(f"TDX kline meta has an invalid limit: {limit!r}")
    if not _is_exact_int(count):
        raise SourceError(f"TDX kline meta has an invalid count: {count!r}")
    if count != len(rows):
        raise SourceError(f"TDX kline meta count {count!r} does not match the returned {len(rows)} rows")
    if truncated not in (None, KLINE_TRUNCATED_LIMIT, KLINE_TRUNCATED_MAX_WINDOW_BARS):
        raise SourceError(f"TDX kline meta has an invalid truncated flag: {truncated!r}")
    offset = meta.get("offset")
    if offset is not None and (not _is_exact_int(offset) or offset != 0):
        raise SourceError(f"TDX kline meta has an invalid offset: {offset!r}")
    return truncated


def _is_exact_int(value: Any) -> bool:
    """True for a real integer: ``bool`` (an ``int`` subclass) and floats (``0.0``) are rejected."""
    return isinstance(value, int) and not isinstance(value, bool)


# ---------------------------------------------------------------------- #
# Row normalization
# ---------------------------------------------------------------------- #


def _match_quote_row(rows: list[dict[str, Any]], service_market: str, service_code: str, symbol: str) -> dict[str, Any]:
    if not rows:
        # HTTP 200 with an empty payload: a valid empty response, not a failed request.
        raise EmptyResponseError(f"TDX quote returned no data for {symbol}")
    for row in rows:
        if str(row.get("market") or "") == service_market and str(row.get("code") or "") == service_code:
            return row
    raise SourceError(f"TDX quote response did not include {symbol} ({service_market}/{service_code})")


def _normalize_quote(row: dict[str, Any], symbol: str, meta: dict[str, Any]) -> dict[str, Any]:
    # Explicit None checks (never `or` chains): price 0 must stay 0, not fall
    # through to a missing fallback key and collapse to None.
    price = _optional_float(row.get("price") if row.get("price") is not None else row.get("last_price"))
    prev_close = _optional_float(row.get("pre_close") if row.get("pre_close") is not None else row.get("prev_close"))
    change = price - prev_close if price is not None and prev_close not in {None, 0} else None
    return {
        "symbol": _normalize_symbol(symbol),
        "name": str(row.get("name") or "").strip() or None,
        "last_price": price,
        "open": _optional_float(row.get("open")),
        "high": _optional_float(row.get("high")),
        "low": _optional_float(row.get("low")),
        "prev_close": prev_close,
        "volume": _quote_volume(row.get("volume"), meta),
        "change": change,
        "change_percent": (change / prev_close) if change is not None and prev_close else None,
        "source": "tdx",
    }


def _quote_volume(value: Any, meta: dict[str, Any]) -> float | None:
    """Convert quote volume using the service's declared unit metadata.

    Only verified unit declarations are converted (currently CN quotes: lot
    with lot_size=100 -> shares); unknown units keep the raw service value.
    """
    unit = meta.get("volume_unit")
    lot_size = meta.get("lot_size")
    if unit == "lot" and isinstance(lot_size, (int, float)) and lot_size > 0:
        return _optional_float(value, multiplier=float(lot_size))
    return _optional_float(value)


def _validate_directory_meta(meta: dict[str, Any], rows: list[dict[str, Any]], cursor: int) -> None:
    """Contract-check directory paging metadata before trusting the cursor.

    Same strictness as the kline window meta (exact ints, ``bool``/float
    rejected) plus the cursor checks the ``/instruments*`` offset/limit
    protocol needs: the echoed ``offset`` must match the requested cursor and
    a present ``next_offset`` must be a real int.
    """
    offset = meta.get("offset")
    limit = meta.get("limit")
    count = meta.get("count")
    complete = meta.get("complete")
    if not isinstance(complete, bool):
        raise SourceError("TDX directory meta is missing the complete flag")
    if not _is_exact_int(offset):
        raise SourceError(f"TDX directory meta has an invalid offset: {offset!r}")
    if offset != cursor:
        raise SourceError(f"TDX directory meta offset {offset!r} does not match the requested offset {cursor}")
    if not _is_exact_int(limit) or limit < 1:
        raise SourceError(f"TDX directory meta has an invalid limit: {limit!r}")
    if not _is_exact_int(count):
        raise SourceError(f"TDX directory meta has an invalid count: {count!r}")
    if count != len(rows):
        raise SourceError(f"TDX directory meta count {count!r} does not match the returned {len(rows)} rows")
    next_offset = meta.get("next_offset")
    if next_offset is not None and not _is_exact_int(next_offset):
        raise SourceError(f"TDX directory meta has an invalid next_offset: {next_offset!r}")


#: Wall-clock noon: a US session's Beijing-midnight wrap sits here (ET 12:00).
_SESSION_WRAP_BOUNDARY = time(12, 0)


def _is_session_wrap(previous: time, current: time) -> bool:
    """True for an evening -> morning step: the only decrease a session wrap produces."""
    return previous >= _SESSION_WRAP_BOUNDARY > current


def _normalize_minute_session_rollover(items: list[dict[str, Any]], *, market: Market) -> list[dict[str, Any]]:
    """Reconstruct true datetimes for sessions that cross Beijing midnight.

    Wire convention (live-verified, US minute/hourly klines): every bar of one
    exchange session carries the session's *start* calendar date, while the
    time-of-day is market wall-clock time that keeps running past midnight
    without incrementing the date. A US session serializes as
    ``D 21:30 ... D 23:55, D 00:00 ... D 04:00`` — wall-clock datetimes that
    descend at the wrap point even though bar order is ascending.

    Only the US market has sessions on the other side of Beijing midnight, and
    only an *evening -> morning* step is a wrap. A same-day out-of-order bar in
    an A-share/HK page (``10:00`` then ``09:31``) is a plain decrease: it keeps
    its calendar date instead of being pushed to the next day, and the market
    gate keeps CN/HK sessions untouched. Daily+ bars are date-typed and never
    enter this path.
    """
    if market != "us":
        return items
    fixed: list[dict[str, Any]] = []
    group_date: date | None = None
    rolled = False
    prev_time = None
    for item in items:
        value = item["date"]
        if not isinstance(value, datetime):
            fixed.append(item)
            group_date, rolled, prev_time = None, False, None
            continue
        if group_date is None or value.date() != group_date:
            group_date = value.date()
            rolled = False
            # A new calendar date continues no wrap: without this reset a smaller
            # time-of-day on the next day would falsely push bars forward.
            prev_time = None
        if prev_time is not None and _is_session_wrap(prev_time, value.time()):
            rolled = True
        if rolled:
            value = datetime.combine(group_date + timedelta(days=1), value.time())
            fixed.append({**item, "date": value})
        else:
            fixed.append(item)
        prev_time = value.time()
    return fixed


def _normalize_bar_row(row: dict[str, Any], symbol: str, interval: str) -> dict[str, Any]:
    return {
        "symbol": _normalize_symbol(symbol),
        "date": _parse_bar_datetime(row.get("datetime"), interval),
        "open": _optional_float(row.get("open")),
        "high": _optional_float(row.get("high")),
        "low": _optional_float(row.get("low")),
        "close": _optional_float(row.get("close")),
        # Service values pass through untouched: units are declared per market
        # (CN/US klines = shares, HK klines = board lots, others unknown).
        "volume": _optional_float(row.get("volume")),
        "amount": _optional_float(row.get("amount")),
        "source": "tdx",
    }


def _parse_bar_datetime(value: Any, interval: str) -> date | datetime:
    text = str(value or "").strip()
    if not text:
        raise SourceError("TDX returned kline row without datetime")
    try:
        if interval in MINUTE_INTERVALS:
            return datetime.fromisoformat(text)
        return date.fromisoformat(text[:10])
    except ValueError:
        raise SourceError(f"TDX returned invalid kline datetime: {text!r}") from None


def _normalize_symbol(symbol: str) -> str:
    if cn_plain_symbol(symbol) is not None:
        return to_openbb_symbol(symbol)
    return symbol.strip().upper()


def _optional_float(value: Any, *, multiplier: float = 1.0) -> float | None:
    """float coercion that preserves 0 vs null and rejects non-numeric garbage.

    A value that converts but lands on ``NaN``/``±Infinity`` (the strings
    ``"NaN"``/``"Infinity"``, an out-of-range magnitude like ``"1e999"``) or
    an integer beyond the float range is a malformed answer: a non-finite
    float would leak into the CLI's JSON as an illegal ``NaN``/``Infinity``
    constant. The fixed message travels outward; the raw upstream value never
    does, and the chain is cut.
    """
    if value in {None, ""}:
        return None
    try:
        number = float(value) * multiplier
    except (TypeError, ValueError, OverflowError):
        raise SourceError("TDX returned a non-numeric value") from None
    if not isfinite(number):
        raise SourceError("TDX returned a non-numeric value") from None
    return number
