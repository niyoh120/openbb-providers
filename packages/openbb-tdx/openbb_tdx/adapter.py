"""TDX upstream adapter: a plain HTTP consumer of the local tdx-api service.

The service owns the whole TDX protocol complexity (handshake, binary framing,
host failover, QFQ adjustment); this adapter only maps user symbols to the
service's ``(market, code)`` pairs, pages ``/klines`` with contract checks and
normalizes rows. Everything is self-contained: mirrors the verified semantics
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
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from math import isfinite
from typing import Any, AsyncIterator, Literal

import httpx

Market = Literal["cn", "us", "hk", "global", "future"]

#: TCP connect timeout per HTTP request.
CONNECT_TIMEOUT_SECONDS = 5.0
#: Per-request read timeout; must cover the service-side 30s request budget.
READ_TIMEOUT_SECONDS = 35.0
#: Wall-clock budget for one public fetch call (queueing + all pages).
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

#: Kline pagination: single-page cap, page budget, and the default newest-window
#: size when the caller gives no start_date (TDX convention).
KLINE_PAGE_LIMIT = 1000
KLINE_MAX_PAGES = 20
DEFAULT_KLINE_COUNT = 700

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
    ) -> list[dict[str, Any]]:
        if start_date is not None and end_date is not None and start_date > end_date:
            raise SourceError(f"TDX invalid date range: start_date {start_date} > end_date {end_date}")
        service_market, service_code = _to_service_market(symbol, market)
        interval_key = _service_interval(interval)
        adjust_key = _service_adjust(adjustment, service_market)
        async with self._fetch_scope() as client:
            return await self._collect_klines(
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
        return _normalize_quote(row, symbol, meta)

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

    async def _collect_klines(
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
    ) -> list[dict[str, Any]]:
        """Page /klines backward following the service's own cursor.

        Official cursor-follow mode (the official openbb_intrinio pattern):
        each page's ``meta["complete"]`` and ``meta["next_offset"]`` decide
        whether to continue; ``KLINE_MAX_PAGES`` bounds the chain and
        ``next_offset > cursor`` guards against a dead loop.

        - offset starts at 0 (newest) and follows the service's ``next_offset``.
        - With start_date: page until the oldest bar is strictly older than
          start_date (so the start day's early minutes are never dropped) or the
          service declares the history end (meta.complete); output is the
          inclusive [start_date, end_date] window.
        - Without start_date: keep at most the DEFAULT_KLINE_COUNT newest bars
          dated on or before end_date (end_date=None keeps the newest window).
        - Truncation is never returned as success: page-budget exhaustion, a
          missing/regressed cursor, a repeated page (complete=False) or an
          incomplete empty page raise SourceError.
        """
        minute = interval in MINUTE_INTERVALS
        # Pages concatenate in fetch order; the rollover pass runs on the raw
        # (page-ordered) sequence so a US session split across pages keeps its
        # true datetimes, then the merge is de-duplicated and sorted ascending
        # so even an anomalous page order returns ascending history.
        raw_merged: list[dict[str, Any]] = []
        merged: list[dict[str, Any]] = []
        cursor = 0

        for _page_index in range(KLINE_MAX_PAGES):
            data, meta = await self._get_envelope(
                client,
                "/klines",
                {
                    "market": service_market,
                    "code": service_code,
                    "interval": interval,
                    "adjust": adjust,
                    "offset": cursor,
                    "limit": KLINE_PAGE_LIMIT,
                },
            )
            rows = _require_bar_rows(data)
            _validate_page_meta(meta, rows, cursor)
            complete = meta["complete"]

            if not rows:
                if complete is False:
                    raise SourceError("TDX kline pagination returned an empty page with an incomplete status")
                break  # explicit history end

            items = [_normalize_bar_row(row, symbol, interval) for row in rows]
            raw_merged = items + raw_merged
            # Re-run the rollover on the whole raw run: a page boundary may
            # split a US session, and only the complete sequence reveals where
            # it wraps. Sorting happens after the rollover — sorting first
            # would destroy the wrap detection (an ascending merge never shows
            # the evening -> morning decrease the wrap is recognized by).
            merged = _normalize_minute_session_rollover(raw_merged, market=market) if minute else raw_merged
            merged = _dedupe_by_datetime(merged)
            merged.sort(key=lambda item: item["date"])

            if complete:
                # Service-declared history end wins even when a next_offset
                # rides along on a full final page.
                break
            next_offset = meta.get("next_offset")
            if next_offset is None or next_offset <= cursor:
                raise SourceError("TDX kline pagination cursor is missing or regressed")

            if start_date is not None:
                # Strict "<": a page reaching the start day still misses that
                # day's early minutes, so only a genuinely older bar stops paging.
                if merged and _bar_date(merged[0]["date"]) < start_date:
                    break
            else:
                in_window = sum(1 for item in merged if end_date is None or _bar_date(item["date"]) <= end_date)
                if in_window >= DEFAULT_KLINE_COUNT:
                    break
            cursor = next_offset
        else:
            raise SourceError(
                f"TDX kline pagination exhausted the {KLINE_MAX_PAGES}-page budget without covering the request"
            )

        return _finalize_kline_window(merged, start_date, end_date)


def _dedupe_by_datetime(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop repeated bar datetimes, keeping the first (oldest-position) occurrence.

    The service may repeat a bar across page boundaries; the merged run is
    ordered, so the first occurrence is the one already placed correctly.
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


def _to_service_market(symbol: str, market_hint: Market) -> tuple[str, str]:
    """Map a user symbol to the tdx-api (market id, native code) pair."""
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

    Indices have no corporate actions and tdx-api rejects ``qfq`` on index
    markets with HTTP 422, so valid adjustments collapse to ``none`` there.
    """
    mapped = ADJUSTMENT_MAP.get(adjustment)
    if mapped is None:
        raise SourceError(f"TDX unsupported adjustment: {adjustment}")
    if service_market in INDEX_SERVICE_MARKETS:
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


def _validate_page_meta(meta: dict[str, Any], rows: list[dict[str, Any]], cursor: int) -> None:
    """Contract-check list-endpoint paging metadata before trusting the cursor.

    Every numeric field must be a real ``int`` (``bool`` is an ``int`` subclass
    and floats like ``0.0``/``1.0`` are rejected: a wire that answers JSON
    numbers as floats is breaking the contract and the cursor cannot be
    trusted).
    """
    offset = meta.get("offset")
    limit = meta.get("limit")
    count = meta.get("count")
    complete = meta.get("complete")
    if not isinstance(complete, bool):
        raise SourceError("TDX kline meta is missing the complete flag")
    if not _is_exact_int(offset):
        raise SourceError(f"TDX kline meta has an invalid offset: {offset!r}")
    if offset != cursor:
        raise SourceError(f"TDX kline meta offset {offset!r} does not match the requested offset {cursor}")
    if not _is_exact_int(limit) or limit < 1:
        raise SourceError(f"TDX kline meta has an invalid limit: {limit!r}")
    if not _is_exact_int(count):
        raise SourceError(f"TDX kline meta has an invalid count: {count!r}")
    if count != len(rows):
        raise SourceError(f"TDX kline meta count {count!r} does not match the returned {len(rows)} rows")
    next_offset = meta.get("next_offset")
    if next_offset is not None and not _is_exact_int(next_offset):
        raise SourceError(f"TDX kline meta has an invalid next_offset: {next_offset!r}")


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
        "change_percent": (change / prev_close * 100) if change is not None and prev_close else None,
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


def _finalize_kline_window(
    merged: list[dict[str, Any]],
    start_date: date | None,
    end_date: date | None,
) -> list[dict[str, Any]]:
    """Apply the date window and the default newest-700 cap."""
    if start_date is not None:
        return [
            item
            for item in merged
            if _bar_date(item["date"]) >= start_date and (end_date is None or _bar_date(item["date"]) <= end_date)
        ]
    in_window = [item for item in merged if end_date is None or _bar_date(item["date"]) <= end_date]
    return in_window[-DEFAULT_KLINE_COUNT:]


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


def _bar_date(value: date | datetime) -> date:
    return value.date() if isinstance(value, datetime) else value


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
