"""TickFlow upstream adapter (self-contained; mirrors the verified openbb_finance logic).

Covers the verified surface: quotes snapshot (``/v1/quotes``, chunks of 5) and
daily K-lines (``/v1/klines``, ``period=1d``). Symbol mapping: CN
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

#: Default upstream root, overridden via ``TICKFLOW_BASE_URL``.
DEFAULT_BASE_URL = "https://api.tickflow.org"

#: Quotes are requested in chunks of this size (verified wire behavior).
QUOTE_CHUNK_SIZE = 5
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
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, transport=self._transport) as client:
                response = await client.get(url, params=params, headers=headers)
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


def infer_market(symbol: str) -> str:
    """Map a user symbol to the market whose wall clock the request is dated in."""
    value = symbol.strip().upper()
    if is_cn_symbol(value):
        return "cn"
    code, suffix = split_symbol(value)
    if suffix == "HK" or (suffix is None and code.isdigit() and len(code) == 5):
        return "hk"
    return "us"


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
