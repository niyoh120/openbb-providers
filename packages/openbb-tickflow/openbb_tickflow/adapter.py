"""TickFlow upstream adapter (self-contained; mirrors the verified openbb_finance logic).

Covers the verified surface: quotes snapshot (``/v1/quotes``, chunks of 5),
daily K-lines (``/v1/klines``, ``period=1d``), instrument search and the index
directory (``/v1/universes``, ``/v1/universes/batch`` posted in chunks of 50
ids, ``/v1/instruments`` posted in chunks of 1000 symbols). Symbol mapping: CN
``600519.XSHG -> 600519.SH`` (suffix or digit-prefix inference), HK
``700.HK -> 00700.HK``, US tickers -> ``AAPL.US``.

Gating: ``TICKFLOW_API_KEY`` must be set and non-empty; ``TICKFLOW_BASE_URL``
overrides the default ``https://api.tickflow.org``. Credentials travel in the
``X-API-Key`` header; nothing here reads .env files or account stores.
"""

from __future__ import annotations

from datetime import date, datetime, time
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .config import API_KEY_ENV, BASE_URL_ENV, TickflowSettings, tickflow_settings  # noqa: F401  (re-exported)
from .symbols import (  # noqa: F401  (re-exported: same names as before the split)
    SH_SUFFIXES,
    SZ_SUFFIXES,
    cn_exchange,
    cn_plain_symbol,
    infer_market,
    is_cn_symbol,
    split_symbol,
    to_openbb_symbol,
)

#: Default upstream root, overridden via ``TICKFLOW_BASE_URL``.
DEFAULT_BASE_URL = "https://api.tickflow.org"

#: Quotes are requested in chunks of this size (verified wire behavior).
QUOTE_CHUNK_SIZE = 5
#: ``/v1/universes/batch`` is posted in chunks of this many ids (verified wire behavior).
UNIVERSE_BATCH_CHUNK_SIZE = 50
#: ``/v1/instruments`` is posted in chunks of this many symbols (verified wire behavior).
INSTRUMENT_CHUNK_SIZE = 1000
#: One short-lived client per call with this total timeout.
REQUEST_TIMEOUT_SECONDS = 30.0

#: Canonical adjustment mode -> TickFlow ``adjust`` query value.
DEFAULT_ADJUSTMENT = "splits_and_dividends"
ADJUSTMENT_MAP: dict[str, str] = {
    "splits_and_dividends": "forward",
    "backward": "backward",
    "unadjusted": "none",
}


class SourceError(RuntimeError):
    """The source cannot fulfill the request (failed request, not empty data).

    The message is redacted at construction time (URL queries/userinfo
    stripped, configured keys masked), so an upstream detail echoed into one
    call site cannot leak a token through the CLI.
    """

    def __init__(self, message: object) -> None:
        from .redact import redact_text

        super().__init__(redact_text(message))


class SourceSkippedError(SourceError):
    """The source cannot attempt the request at all (e.g. no API key configured)."""


class EmptyResponseError(SourceError):
    """The request succeeded but upstream answered with no payload for the item."""


class ConfigError(SourceError):
    """A configured value cannot be used; the message names the variable, never the value."""


#: Market wall-clock timezone used to turn a user date into the epoch the API
#: filters on. Computed explicitly so the request never depends on the host TZ.
MARKET_TIMEZONES: dict[str, ZoneInfo] = {
    "cn": ZoneInfo("Asia/Shanghai"),
    "hk": ZoneInfo("Asia/Hong_Kong"),
    "us": ZoneInfo("America/New_York"),
}

#: Fixed text of the base-URL configuration error (the value is never echoed).
BASE_URL_ERROR = f"{BASE_URL_ENV} is not a valid http(s) base URL"
#: Fixed text of the API-key configuration error (the value is never echoed).
API_KEY_ERROR = f"{API_KEY_ENV} is not a valid header value (ASCII, no whitespace/control characters)"


class TickflowUpstream:
    """HTTP client-facing adapter for one configured TickFlow endpoint."""

    name = "tickflow"

    def __init__(
        self, base_url: str | None, api_key: str | None, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        from .redact import is_valid_api_key, is_valid_base_url, register_secret

        # The raw configured values are judged exactly as given (no stripping
        # first): absent, empty and malformed are distinct states.
        self.base_url = DEFAULT_BASE_URL
        self.api_key: str | None = None
        self._config_error: str | None = None

        if base_url:
            if not is_valid_base_url(base_url):
                self._config_error = BASE_URL_ERROR
            else:
                self.base_url = base_url.rstrip("/")

        if api_key:
            if is_valid_api_key(api_key):
                self.api_key = api_key
            else:
                self._config_error = self._config_error or API_KEY_ERROR

        self.enabled = bool(self.api_key)
        self._transport = transport
        # Only the key travels in a header; both the key and the configured URL
        # are masked in every message so no log or echoed error can carry them.
        register_secret(self.api_key)
        register_secret(base_url)

    def require_enabled(self) -> None:
        if self._config_error is not None:
            raise ConfigError(self._config_error) from None
        if not self.api_key:
            raise SourceSkippedError(f"TickFlow API key is required (set {API_KEY_ENV})") from None

    async def fetch_quote(self, symbol: str) -> dict[str, Any]:
        self.require_enabled()
        items = await self._fetch_quotes([_to_tickflow_symbol(symbol)])
        if not items:
            # Valid empty quote response (no snapshot for this symbol), not a
            # failed request; the Fetcher maps it to an "empty" outcome.
            raise EmptyResponseError(f"TickFlow quote returned no data for {symbol}")
        return _normalize_quote(items[0], symbol)

    async def fetch_price(
        self,
        symbol: str,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        adjustment: str = DEFAULT_ADJUSTMENT,
    ) -> list[dict[str, Any]]:
        """Daily K-lines only: this source's verified capability is ``period=1d``."""
        self.require_enabled()
        params = {
            "symbol": _to_tickflow_symbol(symbol),
            "period": "1d",
            "adjust": _tickflow_adjust(adjustment),
        }
        if start_date:
            params["start_time"] = _to_timestamp_ms(start_date, market=infer_market(symbol), is_end=False)
        if end_date:
            params["end_time"] = _to_timestamp_ms(end_date, market=infer_market(symbol), is_end=True)
        headers = {"X-API-Key": self.api_key or ""}
        payload = await self._get_json(f"{self.base_url}/v1/klines", params, headers, what="klines")
        records = _extract_records(payload, symbol)
        return [_normalize_record(item, symbol) for item in records]

    async def fetch_equity_search(self, query: str, is_symbol: bool | None = None) -> list[dict[str, Any]]:
        """Instrument search: one explicit symbol, or the whole equity universe filtered locally.

        ``is_symbol`` maps the query to one TickFlow symbol and reads it from
        ``/v1/instruments``. Otherwise the ``stock``/``equity``/``etf`` universes
        are walked (``/v1/universes`` -> ``/v1/universes/batch`` ->
        ``/v1/instruments``) and matched locally on symbol/name/display_name,
        keeping the upstream relevance order.
        """
        self.require_enabled()
        instruments = await self._search_instruments(query, is_symbol=is_symbol)
        return [_normalize_equity_search(item) for item in instruments if _is_equity_instrument(item)]

    async def fetch_available_indices(self) -> list[dict[str, Any]]:
        """Index directory read from the TickFlow ``index`` universes.

        A universe catalog without an ``index`` category (or without symbols)
        is a legal empty answer, not a failed request.
        """
        self.require_enabled()
        universes = await self._fetch_universes()
        index_universe_ids = [
            str(item["id"])
            for item in universes
            if isinstance(item, dict) and str(item.get("category", "")).lower() == "index" and item.get("id")
        ]
        if not index_universe_ids:
            return []
        universe_details = await self._fetch_universe_details(index_universe_ids)
        symbols = _unique_symbols(
            symbol
            for detail in universe_details
            if isinstance(detail.get("symbols"), list)
            for symbol in detail["symbols"]
            if isinstance(symbol, str)
        )
        if not symbols:
            return []
        instruments = await self._fetch_instruments(symbols)
        return [_normalize_available_index(item) for item in instruments if item.get("type") == "index"]

    async def fetch_index_snapshots(self, region: str, symbols: list[str] | None = None) -> list[dict[str, Any]]:
        """Quote snapshots for a region's default index list (or an explicit symbol list).

        ``region`` is ``cn``/``us``/``hk`` (or ``global`` for all three); output
        symbols are OpenBB forms for CN (``XSHG``/``XSHE``) and stripped of the
        US/HK suffix for purely alphabetic index symbols.
        """
        self.require_enabled()
        metadata = _default_index_metadata(region)
        requested = symbols or [item["symbol"] for item in metadata]
        tickflow_symbols = [_to_tickflow_index_symbol(s, _index_symbol_region(s, metadata, region)) for s in requested]
        output_symbols = dict(
            zip(tickflow_symbols, [_normalize_output_symbol(s, region) for s in requested], strict=False)
        )
        items = await self._fetch_quotes(tickflow_symbols)
        return [
            _normalize_index_snapshot(item, output_symbols.get(str(item.get("symbol")), str(item.get("symbol"))))
            for item in items
        ]

    def index_wire_symbols(self, region: str, symbols: list[str]) -> list[str]:
        """Wire symbols for one explicitly requested index list (public for the Fetcher layer)."""
        metadata = _default_index_metadata(region)
        return [_to_tickflow_index_symbol(symbol, _index_symbol_region(symbol, metadata, region)) for symbol in symbols]

    async def _fetch_universes(self) -> list[dict[str, Any]]:
        payload = await self._get_json(
            f"{self.base_url}/v1/universes", {}, {"x-api-key": self.api_key or ""}, what="universes"
        )
        if "data" not in payload:
            raise SourceError("TickFlow universes response has no data field") from None
        data = payload["data"]
        if not isinstance(data, list):
            raise SourceError("TickFlow universes response has a non-array data field") from None
        for item in data:
            if not isinstance(item, dict):
                raise SourceError("TickFlow universes response contains a non-object row") from None
        return data

    async def _fetch_universe_details(self, ids: list[str]) -> list[dict[str, Any]]:
        details: list[dict[str, Any]] = []
        for chunk in _chunks(ids, UNIVERSE_BATCH_CHUNK_SIZE):
            payload = await self._post_json(
                f"{self.base_url}/v1/universes/batch", {"ids": chunk}, what="universe details"
            )
            if "data" not in payload:
                raise SourceError("TickFlow universe details response has no data field") from None
            data = payload["data"]
            if not isinstance(data, dict):
                raise SourceError("TickFlow universe details response has a non-object data field") from None
            details.extend(item for item in data.values() if isinstance(item, dict))
        return details

    async def _fetch_instruments(self, symbols: list[str]) -> list[dict[str, Any]]:
        instruments: list[dict[str, Any]] = []
        for chunk in _chunks(symbols, INSTRUMENT_CHUNK_SIZE):
            payload = await self._post_json(f"{self.base_url}/v1/instruments", {"symbols": chunk}, what="instruments")
            if "data" not in payload:
                raise SourceError("TickFlow instruments response has no data field") from None
            data = payload["data"]
            if not isinstance(data, list):
                raise SourceError("TickFlow instruments response has a non-array data field") from None
            for item in data:
                if not isinstance(item, dict):
                    raise SourceError("TickFlow instruments response contains a non-object row") from None
            instruments.extend(data)
        return instruments

    async def _search_instruments(self, query: str, *, is_symbol: bool | None = None) -> list[dict[str, Any]]:
        if is_symbol:
            return await self._fetch_instruments([_to_tickflow_symbol(query)])
        universes = await self._fetch_universes()
        equity_universe_ids = [
            str(item["id"])
            for item in universes
            if isinstance(item, dict)
            and str(item.get("category", "")).lower() in {"stock", "equity", "etf"}
            and item.get("id")
        ]
        if not equity_universe_ids:
            return []
        universe_details = await self._fetch_universe_details(equity_universe_ids)
        symbols = _unique_symbols(
            symbol
            for detail in universe_details
            if isinstance(detail.get("symbols"), list)
            for symbol in detail["symbols"]
            if isinstance(symbol, str)
        )
        if not symbols:
            return []
        instruments = await self._fetch_instruments(symbols)
        return [item for item in instruments if _matches_instrument(item, query)]

    async def _fetch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        headers = {"x-api-key": self.api_key or ""}
        items: list[dict[str, Any]] = []
        for chunk in _chunks(symbols, QUOTE_CHUNK_SIZE):
            payload = await self._get_json(
                f"{self.base_url}/v1/quotes", {"symbols": ",".join(chunk)}, headers, what="quotes"
            )
            if "data" not in payload:
                raise SourceError("TickFlow quotes response has no data field") from None
            data = payload["data"]
            if not isinstance(data, list):
                raise SourceError("TickFlow quotes response has a non-array data field") from None
            for item in data:
                if not isinstance(item, dict):
                    raise SourceError("TickFlow quotes response contains a non-object row") from None
            items.extend(data)
        return items

    async def _get_json(
        self, url: str, params: dict[str, Any], headers: dict[str, str], *, what: str
    ) -> dict[str, Any]:
        """GET one upstream JSON object; every failure is a redacted, chain-cut error."""
        return await self._request_json("GET", url, params=params, headers=headers, what=what)

    async def _post_json(self, url: str, payload: dict[str, Any], *, what: str) -> dict[str, Any]:
        """POST one JSON body and read back one JSON object; failures mirror ``_get_json``."""
        headers = {"x-api-key": self.api_key or ""}
        return await self._request_json("POST", url, json_payload=payload, headers=headers, what=what)

    async def _request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_payload: dict[str, Any] | None = None,
        headers: dict[str, str],
        what: str,
    ) -> dict[str, Any]:
        """One upstream JSON round trip; every failure is a redacted, chain-cut error."""
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, transport=self._transport) as client:
                response = await client.request(method, url, params=params, json=json_payload, headers=headers)
        except (httpx.InvalidURL, UnicodeError):
            raise ConfigError(BASE_URL_ERROR) from None
        except httpx.HTTPError as exc:
            # The transport error's own text may carry the request URL: only the
            # class name travels and the chain is cut.
            raise SourceError(f"TickFlow {what} request failed: {type(exc).__name__}") from None
        if response.is_error:
            raise SourceError(f"TickFlow {what} request failed: HTTP {response.status_code}") from None
        try:
            payload = response.json()
        except ValueError:
            # The body may carry a URL or a token: nothing of it is chained.
            raise SourceError(f"TickFlow {what} response is not valid JSON") from None
        if not isinstance(payload, dict):
            raise SourceError(f"TickFlow {what} response is not a JSON object") from None
        return payload


# --------------------------------------------------------------------- #
# Adjustment & symbol mapping
# --------------------------------------------------------------------- #


def _tickflow_adjust(adjustment: str) -> str:
    """Map canonical ``adjustment`` to TickFlow's ``adjust`` query parameter."""
    mapped = ADJUSTMENT_MAP.get(adjustment)
    if mapped is None:
        raise SourceError(f"TickFlow unsupported adjustment: {adjustment}")
    return mapped


def _to_tickflow_symbol(symbol: str) -> str:
    value = symbol.strip().upper()
    if not is_cn_symbol(value):
        code, suffix = split_symbol(value)
        if suffix == "HK" and code.isdigit():
            return f"{code.zfill(5)}.HK"
        if suffix:
            return value
        if code.isalpha():
            return f"{code}.US"
        return value
    code, suffix = split_symbol(value)
    if suffix in SH_SUFFIXES:
        return f"{code}.SH"
    if suffix in SZ_SUFFIXES:
        return f"{code}.SZ"
    if code.startswith(("5", "6", "9")):
        return f"{code}.SH"
    return f"{code}.SZ"


# --------------------------------------------------------------------- #
# Row normalization
# --------------------------------------------------------------------- #


def _normalize_quote(item: dict[str, Any], symbol: str) -> dict[str, Any]:
    ext = item.get("ext", {})
    if ext is None:
        ext = {}
    if not isinstance(ext, dict):
        raise SourceError("TickFlow quotes response has a non-object ext field") from None
    return {
        "symbol": symbol,
        "name": ext.get("name"),
        "last_price": _optional_float(item.get("last_price")),
        "open": _optional_float(item.get("open")),
        "high": _optional_float(item.get("high")),
        "low": _optional_float(item.get("low")),
        "prev_close": _optional_float(item.get("prev_close")),
        "volume": _optional_float(item.get("volume")),
        "change": _optional_float(ext.get("change_amount")),
        "change_percent": _scaled_percent(ext.get("change_pct")),
        "source": "tickflow",
    }


def _optional_float(value: Any) -> float | None:
    """``null`` stays null and a real zero stays zero; anything else must be a finite number.

    The message is fixed text: the raw upstream value never travels outward.
    A value that converts but lands on ``NaN``/``±Infinity`` (the strings
    ``"NaN"``/``"Infinity"``, an out-of-range magnitude like ``1e999``) is a
    malformed answer too: a non-finite float would leak into the CLI's JSON as
    an illegal ``NaN``/``Infinity`` constant.
    """
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise SourceError("TickFlow returned a non-numeric value") from None
    if not isfinite(number):
        raise SourceError("TickFlow returned a non-numeric value") from None
    return number


def _scaled_percent(value: Any) -> float | None:
    """Upstream change_pct is a fraction (0.01 = 1%); scale to percent."""
    scaled = _optional_float(value)
    return scaled * 100 if scaled is not None else None


def _optional_int(value: Any) -> int | None:
    """``null`` stays null; a whole number (``656912728`` or ``656912728.0``) becomes an int.

    The index snapshot's ``volume`` column is an integer upstream, so a
    fractional value is a malformed answer with the fixed message (the raw
    value never travels outward).
    """
    if value is None:
        return None
    number = _optional_float(value)
    if number != int(number):
        raise SourceError("TickFlow returned a non-integer volume") from None
    return int(number)


#: Static TickFlow index catalogue: the region defaults for
#: ``index.snapshots`` and the fallback identities the upstream may omit.
TICKFLOW_INDEX_METADATA: list[dict[str, str]] = [
    {"symbol": "000001.XSHG", "name": "上证指数", "exchange": "XSHG", "currency": "CNY", "region": "cn"},
    {"symbol": "000016.XSHG", "name": "上证50", "exchange": "XSHG", "currency": "CNY", "region": "cn"},
    {"symbol": "000300.XSHG", "name": "沪深300", "exchange": "XSHG", "currency": "CNY", "region": "cn"},
    {"symbol": "000905.XSHG", "name": "中证500", "exchange": "XSHG", "currency": "CNY", "region": "cn"},
    {"symbol": "000852.XSHG", "name": "中证1000", "exchange": "XSHG", "currency": "CNY", "region": "cn"},
    {"symbol": "399001.XSHE", "name": "深证成指", "exchange": "XSHE", "currency": "CNY", "region": "cn"},
    {"symbol": "399005.XSHE", "name": "中小100", "exchange": "XSHE", "currency": "CNY", "region": "cn"},
    {"symbol": "399006.XSHE", "name": "创业板指", "exchange": "XSHE", "currency": "CNY", "region": "cn"},
    {"symbol": "399106.XSHE", "name": "深证综指", "exchange": "XSHE", "currency": "CNY", "region": "cn"},
    {"symbol": "SPX", "name": "S&P 500", "exchange": "US", "currency": "USD", "region": "us"},
    {"symbol": "DJI", "name": "Dow Jones Industrial Average", "exchange": "US", "currency": "USD", "region": "us"},
    {"symbol": "IXIC", "name": "NASDAQ Composite", "exchange": "US", "currency": "USD", "region": "us"},
    {"symbol": "NDX", "name": "NASDAQ 100", "exchange": "US", "currency": "USD", "region": "us"},
    {"symbol": "RUT", "name": "Russell 2000", "exchange": "US", "currency": "USD", "region": "us"},
    {"symbol": "VIX", "name": "CBOE Volatility Index", "exchange": "US", "currency": "USD", "region": "us"},
    {"symbol": "HSI", "name": "恒生指数", "exchange": "HKEX", "currency": "HKD", "region": "hk"},
    {"symbol": "HSCEI", "name": "恒生中国企业指数", "exchange": "HKEX", "currency": "HKD", "region": "hk"},
    {"symbol": "HSTECH", "name": "恒生科技指数", "exchange": "HKEX", "currency": "HKD", "region": "hk"},
]


# --------------------------------------------------------------------- #
# Search / directory normalization
# --------------------------------------------------------------------- #


def _unique_symbols(symbols: Any) -> list[str]:
    """Stripped, upper-cased, order-preserving symbol de-duplication."""
    seen: set[str] = set()
    unique: list[str] = []
    for symbol in symbols:
        value = str(symbol).strip().upper()
        if not value or value in seen:
            continue
        seen.add(value)
        unique.append(value)
    return unique


def _matches_instrument(item: dict[str, Any], query: str) -> bool:
    """Case-insensitive substring match on symbol / name / display_name; a blank query matches all."""
    needle = query.strip().lower()
    if not needle:
        return True
    fields = (
        item.get("symbol"),
        item.get("name"),
        item.get("display_name"),
    )
    return any(needle in str(value).lower() for value in fields if value is not None)


def _is_equity_instrument(item: dict[str, Any]) -> bool:
    """Search rows keep the equity families; an absent type stays (verified upstream)."""
    instrument_type = str(item.get("type", "")).lower()
    return instrument_type in {"", "stock", "equity", "etf"}


def _openbb_exchange(exchange: str | None) -> str | None:
    """TickFlow exchange code -> the OpenBB MIC-like short form."""
    return {"SH": "XSHG", "SZ": "XSHE", "HK": "HKEX"}.get(exchange or "", exchange)


def _currency(region: Any) -> str | None:
    """Trading currency of a region code (``CN`` -> CNY, ``US`` -> USD, ``HK`` -> HKD)."""
    return {"CN": "CNY", "US": "USD", "HK": "HKD"}.get(str(region))


def _normalize_equity_search(item: dict[str, Any]) -> dict[str, Any]:
    """One search row: OpenBB symbol form, the OpenBB exchange code and the trading currency."""
    symbol = str(item.get("symbol", "")).strip().upper()
    region = str(item.get("region", "")).upper()
    exchange = str(item.get("exchange", "")).upper()
    return {
        "symbol": _normalize_equity_symbol(symbol, region, exchange),
        "name": item.get("name") or item.get("display_name"),
        "exchange": _openbb_exchange(exchange) or None,
        "currency": _currency(region),
        "source": "tickflow",
    }


def _normalize_equity_symbol(symbol: str, region: str, exchange: str) -> str:
    """Output symbol form: OpenBB CN (XSHG/XSHE), bare HK digits, bare US ticker."""
    if region == "CN" or exchange in {"SH", "SZ"}:
        return to_openbb_symbol(symbol)
    code, suffix = split_symbol(symbol)
    if region == "HK" and suffix == "HK" and code.isdigit():
        return f"{code.lstrip('0') or '0'}.HK"
    if region == "US" and suffix == "US":
        return code
    return symbol


def _normalize_available_index(item: dict[str, Any]) -> dict[str, Any]:
    """One index-directory row: OpenBB symbol form, the OpenBB exchange code and the currency."""
    symbol = str(item.get("symbol", "")).strip().upper()
    region = str(item.get("region", "")).upper()
    exchange = str(item.get("exchange", "")).upper() or None
    return {
        "symbol": _normalize_available_index_symbol(symbol, region),
        "name": item.get("name"),
        "exchange": _openbb_exchange(exchange),
        "currency": _currency(region),
        "source": "tickflow",
    }


def _normalize_available_index_symbol(symbol: str, region: str) -> str:
    """OpenBB index symbol: CN XSHG/XSHE, alphabetic US/HK indices without their suffix."""
    code, suffix = split_symbol(symbol)
    if region == "CN":
        return to_openbb_symbol(symbol)
    if region in {"US", "HK"} and suffix == region and code.isalpha():
        return code
    return symbol


# --------------------------------------------------------------------- #
# Index snapshots
# --------------------------------------------------------------------- #


def _default_index_metadata(region: str) -> list[dict[str, str]]:
    """Static index catalogue rows of ``region`` (``global`` = all three markets)."""
    normalized_region = region.lower()
    if normalized_region == "global":
        return TICKFLOW_INDEX_METADATA.copy()
    return [item for item in TICKFLOW_INDEX_METADATA if item["region"] == normalized_region]


def _index_symbol_region(symbol: str, metadata: list[dict[str, str]], fallback_region: str) -> str:
    """Region of an explicitly requested index (its catalogue row, else the query region)."""
    value = symbol.strip().upper()
    return next((item["region"] for item in metadata if item["symbol"] == value), fallback_region)


def _to_tickflow_index_symbol(symbol: str, region: str) -> str:
    """Wire symbol of an index: alphabetic HK index names ride the ``.HK`` suffix."""
    value = symbol.strip().upper()
    code, suffix = split_symbol(value)
    if region == "hk" and not suffix and code.isalpha():
        return f"{code}.HK"
    return _to_tickflow_symbol(value)


def _normalize_output_symbol(symbol: str, region: str) -> str:
    """Output symbol of an index: OpenBB CN form (XSHG/XSHE), else the stripped upper-case text."""
    if region == "cn":
        return to_openbb_symbol(symbol)
    return symbol.strip().upper()


def _normalize_index_snapshot(item: dict[str, Any], symbol: str) -> dict[str, Any]:
    """One index quote row mapped onto the official ``IndexSnapshotsData`` cells.

    ``change_percent`` stays normalized (the official standard documents
    ``0.0113`` for 1.13%), and the upstream fraction is handed over as-is; the
    equity-quote row scales the same print by 100 because ``EquityQuoteData``
    documents percentage points. A missing ``ext`` reads as missing cells.
    """
    quote = _normalize_quote(item, symbol)
    ext = item.get("ext")
    raw_change_pct = ext.get("change_pct") if isinstance(ext, dict) else None
    return {
        "symbol": symbol,
        "name": quote["name"],
        "currency": _currency(str(item.get("region", "")).upper()),
        "price": quote["last_price"],
        "open": quote["open"],
        "high": quote["high"],
        "low": quote["low"],
        "close": quote["last_price"],
        "volume": _optional_int(quote["volume"]),
        "prev_close": quote["prev_close"],
        "change": quote["change"],
        "change_percent": _optional_float(raw_change_pct),
        "source": "tickflow",
    }


def _chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


#: Columnar K-line fields; the time column may be spelled any of these.
_TIME_COLUMNS = ("timestamp", "time", "date")
#: Columnar fields aligned with the time column (``volume``/``amount`` are optional).
_ALIGNED_COLUMNS = ("open", "high", "low", "close")


def _extract_records(payload: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
    """Rows of a ``/v1/klines`` answer: a row array or an aligned columnar object.

    Every shape check is explicit so a malformed answer is a failed request with
    a redacted message rather than a silently empty page:

    - ``data`` must be an array of objects or an object of aligned arrays;
    - every row element must be an object;
    - the time column must exist, be an array and match the OHLC column lengths;
    - the four OHLC columns must all exist (a missing one is a malformed answer);
    - the optional ``volume``/``amount`` columns must be arrays of the same length.

    A legal empty answer (``data: []``) stays an empty list.
    """
    if "data" not in payload:
        raise SourceError("TickFlow klines response has no data field") from None
    data = payload["data"]
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                raise SourceError("TickFlow klines response contains a non-object row") from None
        return data
    if not isinstance(data, dict):
        raise SourceError("TickFlow klines response has a non-object data field") from None

    time_column = next((name for name in _TIME_COLUMNS if name in data), None)
    if time_column is None:
        raise SourceError("TickFlow klines response has no time column") from None
    timestamps = data[time_column]
    if not isinstance(timestamps, list):
        raise SourceError("TickFlow klines response has a non-array time column") from None
    for name in (*_ALIGNED_COLUMNS, "volume", "amount"):
        if name in data and not isinstance(data[name], list):
            raise SourceError(f"TickFlow klines response has a non-array {name} column") from None
    for name in (*_ALIGNED_COLUMNS, "volume", "amount"):
        if name in data and len(data[name]) != len(timestamps):
            raise SourceError("TickFlow klines response columns are not aligned") from None
    # Every OHLC column must exist before the row loop: relying on the loop's
    # ``data[name][index]`` would surface a bare KeyError instead of the
    # source's own redacted error.
    missing = [name for name in _ALIGNED_COLUMNS if name not in data]
    if missing:
        raise SourceError(f"TickFlow klines response is missing the {missing[0]} column") from None

    rows: list[dict[str, Any]] = []
    for index, timestamp in enumerate(timestamps):
        row = {
            "symbol": symbol,
            time_column: timestamp,
            "open": data["open"][index],
            "high": data["high"][index],
            "low": data["low"][index],
            "close": data["close"][index],
        }
        if "volume" in data:
            row["volume"] = data["volume"][index]
        if "amount" in data:
            row["amount"] = data["amount"][index]
        rows.append(row)
    return rows


def _to_timestamp_ms(value: date, *, market: str, is_end: bool) -> int:
    """Epoch milliseconds of a market-local day edge, independent of the host TZ.

    The API filters bars by epoch time; the bar dates are market wall-clock
    dates, so the window edge is built in the market's timezone (``cn`` ->
    Asia/Shanghai, ``hk`` -> Asia/Hong_Kong, ``us`` -> America/New_York) and
    only then converted to an epoch. A naive ``datetime.combine(...).timestamp()``
    would silently depend on the host timezone.
    """
    zone = MARKET_TIMEZONES.get(market, MARKET_TIMEZONES["us"])
    moment = datetime.combine(value, time.max if is_end else time.min, tzinfo=zone)
    return int(moment.timestamp() * 1000)


#: Fixed text of the timestamp parse failure (the raw value is never echoed).
TIMESTAMP_ERROR = "TickFlow klines response contains an invalid timestamp"


def _normalize_record(item: dict[str, Any], symbol: str) -> dict[str, Any]:
    # First time key whose value is present (``None``), selected explicitly: an
    # ``or``-chain would skip falsy-but-legal values such as epoch ``0``.
    date_value = next((item[key] for key in ("date", "time", "timestamp") if item.get(key) is not None), None)
    if date_value is None:
        raise SourceError("TickFlow kline row has no time value") from None
    if isinstance(date_value, bool):
        # bool is an int subclass: ``True`` would render as epoch second 1 and
        # pose as a real 1970 bar; a boolean time value is malformed.
        raise SourceError(TIMESTAMP_ERROR) from None
    try:
        if isinstance(date_value, int | float):
            timestamp = float(date_value)
            seconds = timestamp / 1000 if timestamp > 10_000_000_000 else timestamp
            # Epoch bars are rendered in the market's wall clock, never the host's.
            zone = MARKET_TIMEZONES.get(infer_market(symbol), MARKET_TIMEZONES["us"])
            parsed = datetime.fromtimestamp(seconds, tz=zone).replace(tzinfo=None)
        else:
            parsed = datetime.fromisoformat(str(date_value).replace("Z", "+00:00"))
    except (ValueError, TypeError, OverflowError, OSError):
        # A stamp that is neither ISO text nor a renderable epoch (NaN, an
        # out-of-range value, junk text) is a malformed answer: the fixed
        # message travels outward and the raw value is never echoed.
        raise SourceError(TIMESTAMP_ERROR) from None
    return {
        "symbol": symbol,
        "date": parsed,
        "open": _optional_float(item.get("open")),
        "high": _optional_float(item.get("high")),
        "low": _optional_float(item.get("low")),
        "close": _optional_float(item.get("close")),
        "volume": _optional_float(item.get("volume")),
        "amount": _optional_float(item.get("amount")),
        "source": "tickflow",
    }
