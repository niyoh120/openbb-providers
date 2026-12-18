"""schwab-api HTTP adapter: quotes, price history and option chains.

The package never holds Schwab credentials: ``services/schwab-api`` (default
``http://127.0.0.1:8010``) owns the OAuth tokens and proxies Schwab REST JSON
untouched. This adapter speaks plain HTTP to it and is configured only through
the environment:

- ``SCHWAB_API_BASE_URL`` — service base URL (required; unset disables the
  source, so importing the package has no cost);
- ``SCHWAB_API_KEY`` — optional service-side ``X-API-Key``.

Wire symbols are normalized before dialing (:func:`_map_symbol`): multi-class
US equities travel with the Schwab REST slash spelling (``BRK.B`` ->
``BRK/B``; verified live across the quote, price history and option chain
endpoints, where the dotted spelling answers ``invalidSymbols``), while the
returned rows keep the caller's requested spelling.

Behaviour verified against the live service (2026-09, see
``services/schwab-api/README.md``):

- pricehistory answers one response (the official openbb_fmp single-request
  pattern): symbol/interval/extended pass through, ``start``/``end`` carry the
  ET-anchored ISO 8601 datetime window when given; Schwab caps a response at
  40,000 candles and silently drops the oldest bars beyond it.
- quotes and candles answer HTTP 200 for all six major US indices; index
  aliases (``^GSPC``/``^SPX``/``NDX``/``^NDX``/``^DJI``/``IXIC``/``^IXIC``/
  ``^RUT``/``^VIX``/...) normalize to the ``$``-prefixed wire form
  (``$SPX``/``$NDX``/``$DJI``/``$COMPX``/``$RUT``/``$VIX``), which needs
  ``indicative=true`` on quotes.
- ``errors.invalidSymbols`` rides along in a 200 response; consumers must
  check it.
- a futures root is resolved upstream to the front-month contract and the
  quote answer is keyed by the resolved contract (``/ES`` -> ``/ESH27``):
  the adapter reads that sole entry, keeps ``symbol`` at the requested root
  (the contract lands in ``contract_symbol``, ``assetMainType`` in
  ``asset_type``) and derives ``change_percent`` from ``netChange`` /
  ``closePrice`` because futures ``netPercentChange`` is null.
- the service answers 503 when its token is missing/unauthenticated.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .errors import (
    EmptyResponseError,
    SchwabConfigError,
    SchwabError,
    is_valid_api_key,
    is_valid_base_url,
    register_secret,
)
from .flatten import flatten_schwab_chain

logger = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")

#: Interval -> the service's whitelisted ``interval`` values.
SUPPORTED_INTERVALS: frozenset[str] = frozenset({"1m", "5m", "10m", "15m", "30m", "1d", "1w", "1M"})

#: Index symbols verified against the service (all six answer HTTP 200 on
#: quotes with ``indicative=true`` and on price history); anything else fails
#: with invalidSymbols. Aliases (``^``-prefixed Yahoo-style spellings, bare
#: COMPX/IXIC names) normalize to the Schwab ``$``-prefixed wire form.
_INDEX_SYMBOL_MAP: dict[str, str] = {
    "SPX": "$SPX",
    "^GSPC": "$SPX",
    "^SPX": "$SPX",
    "NDX": "$NDX",
    "^NDX": "$NDX",
    "DJI": "$DJI",
    "^DJI": "$DJI",
    "COMPX": "$COMPX",
    "IXIC": "$COMPX",
    "^IXIC": "$COMPX",
    "RUT": "$RUT",
    "^RUT": "$RUT",
    "VIX": "$VIX",
    "^VIX": "$VIX",
}

#: US single-letter share-class tickers (``BRK.B``/``BF.B``/``HEI.A``) travel
#: with the Schwab REST slash spelling (``BRK/B``). Only one letter after a
#: single dot matches: multi-letter suffixes are exchange codes (``.HK``/
#: ``.SH``/``.SS``/``.SZ``/``.TO``) and leading/trailing dots are never share
#: classes, so they stay untouched. A single-letter suffix (``.L``) matches
#: too — this source is US-only and a non-US listing fails upstream with
#: either spelling.
_SHARE_CLASS_PATTERN = re.compile(r"[A-Z]{1,5}\.[A-Z]")

_REQUEST_TIMEOUT = 30.0


@dataclass(frozen=True)
class PriceRequest:
    """One price-history request (the source is US-only, so no market routing)."""

    symbol: str
    interval: str = "1d"
    start_date: date | None = None
    end_date: date | None = None
    extended: bool = False


class SchwabSource:
    """Thin client for the local ``schwab-api`` service."""

    name = "schwab"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # The raw environment value is validated as configured: unset means
        # the default, an explicitly set value (even whitespace) must parse.
        resolved = os.environ.get("SCHWAB_API_BASE_URL") if base_url is None else base_url
        raw_key = os.environ.get("SCHWAB_API_KEY") if api_key is None else api_key
        self.api_key = (raw_key or "").strip() or None
        # A configured value that cannot be used fails as a redacted config
        # error naming the env var, never echoing the value itself.
        self.base_url, self._config_error = _validated_base_url(resolved)
        self._key_error = _key_error(raw_key)
        # Only tests inject a transport; production always dials the real service.
        self._transport = transport
        # Both the key and the configured URL are masked in every message.
        register_secret(self.api_key)
        register_secret(raw_key)
        register_secret(resolved)

    @property
    def enabled(self) -> bool:
        return bool(self.base_url)

    # ---- quote -----------------------------------------------------------

    async def fetch_quote(self, symbol: str) -> dict[str, Any]:
        """One quote row from ``/api/v1/equity/price/quote``."""
        requested = symbol.strip().upper()
        api_symbol = _map_symbol(requested)
        params: dict[str, Any] = {"symbols": api_symbol}
        if api_symbol.startswith("$"):
            params["indicative"] = "true"
        payload = await self._get("/api/v1/equity/price/quote", params)
        if not isinstance(payload, dict):
            raise SchwabError(f"Schwab quote response is not an object for {requested}")
        invalid = (payload.get("errors") or {}).get("invalidSymbols")
        if invalid:
            raise SchwabError(f"Schwab reported invalid symbols: {invalid}")
        payload_key, entry = _pick_quote_entry(payload, api_symbol)
        # Only futures contracts resolved upstream land in contract_symbol; wire-normalized keys we dialed do not.
        asset_main_type = entry.get("assetMainType")
        is_future = isinstance(asset_main_type, str) and asset_main_type.strip().upper() == "FUTURE"
        contract_symbol = payload_key if payload_key != api_symbol and is_future else None
        return _quote_to_row(entry, requested, contract_symbol=contract_symbol)

    # ---- price history ---------------------------------------------------

    async def fetch_price(self, request: PriceRequest) -> list[dict[str, Any]]:
        """Candles for the requested window, one upstream request (official openbb_fmp pattern).

        The window travels as America/New_York ISO 8601 datetime bounds when
        given (the upstream rejects epoch integers with HTTP 422 and reads a
        bare date as UTC midnight, which would shift the window); schwabdev
        converts them back to the same epoch milliseconds the old integer
        bounds carried. The answer is one response whose candles are
        converted, ordered ascending and clipped to the requested window.
        Schwab caps a response at 40,000 candles (dropping the oldest side
        silently) — the command reports exactly what upstream answered, never
        a partial read.
        """
        interval = request.interval
        if interval not in SUPPORTED_INTERVALS:
            # A 422 from the service would be a confusing failure: reject the
            # interval before any request (the query model also rejects it).
            raise SchwabError(f"Schwab source does not support interval {interval!r}")
        params: dict[str, Any] = {"symbol": _map_symbol(request.symbol), "interval": interval}
        # Always explicit: Schwab's own default includes pre/post-market bars
        # for minute intervals, so an omitted flag would silently change
        # semantics versus the documented extended=False default.
        params["extended"] = "true" if request.extended else "false"
        # Bars are dated by their America/New_York date, so window edges are
        # anchored to ET midnight (bare-date UTC midnights would collapse for
        # start_date == end_date and reject with "endDate is before startDate").
        # The epoch-millisecond instants are unchanged versus the old integer
        # bounds, and the offsets follow EDT (-04:00) / EST (-05:00).
        if request.start_date:
            day = request.start_date
            params["start"] = datetime(day.year, day.month, day.day, tzinfo=_ET).isoformat()
        if request.end_date:
            day = request.end_date
            params["end"] = datetime(day.year, day.month, day.day, 23, 59, 59, 999000, tzinfo=_ET).isoformat()
        intraday = interval.endswith("m")
        candles = _candles_of(await self._get("/api/v1/equity/price/historical", params))
        # Rows carry the caller's requested spelling: the wire symbol may
        # differ (``BRK.B`` dials as ``BRK/B``, ``NDX`` as ``$NDX``), but the
        # stamped ``symbol`` column must round-trip the request.
        requested = request.symbol.strip().upper()
        rows: list[dict[str, Any]] = []
        for candle in candles:
            # A malformed candle (a missing/non-numeric datetime) is skipped:
            # converting it would raise a bare TypeError and lose the valid
            # bars of the same page.
            if not _has_valid_datetime(candle):
                logger.warning(
                    "Schwab price history skipped a candle without a valid datetime for %s",
                    requested,
                )
                continue
            rows.append(_candle_to_row(candle, requested, intraday=intraday))
        # The upstream may answer unordered; the contract is oldest-first.
        rows.sort(key=_row_sort_key)
        # Clip the window so callers see exactly the requested date range.
        if request.start_date:
            rows = [row for row in rows if _bar_date(row) >= request.start_date]
        if request.end_date:
            rows = [row for row in rows if _bar_date(row) <= request.end_date]
        return rows

    # ---- options ---------------------------------------------------------

    async def fetch_options_chain(self, symbol: str, *, dte: int, strike_count: int) -> dict[str, Any]:
        """Filtered option chain as flat records.

        ``dte``/``strike_count`` are mandatory: unfiltered big chains (SPY)
        overflow Schwab's gateway buffer, which the service surfaces as 502.
        Returns ``{"records": [...], "contract_count": N}``; ``contract_count``
        is Schwab's server-reported total.
        """
        if not dte or int(dte) <= 0:
            raise SchwabError("Schwab option chain requires a positive dte filter")
        if not strike_count or int(strike_count) <= 0:
            raise SchwabError("Schwab option chain requires a positive strike_count filter")
        requested = symbol.strip().upper()
        # The wire ``symbol`` gets the same normalization as quotes and price
        # history (``BRK.B`` dials as ``BRK/B`` — live-verified on this
        # endpoint too), while the flattened rows keep the requested spelling
        # via ``query_symbol``.
        params = {
            "symbol": _map_symbol(requested),
            "dte": int(dte),
            "strike_count": int(strike_count),
        }
        raw = await self._get("/api/v1/options/chains", params)
        records = flatten_schwab_chain(raw, query_symbol=requested)
        contract_count = raw.get("numberOfContracts") if isinstance(raw, dict) else None
        return {"records": records, "contract_count": int(contract_count or len(records))}

    # ---- plumbing --------------------------------------------------------

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        if self._config_error:
            raise SchwabConfigError(self._config_error) from None
        if self._key_error:
            raise SchwabConfigError(self._key_error) from None
        if not self.base_url:
            raise SchwabConfigError("Schwab API base URL is not configured (set SCHWAB_API_BASE_URL)")
        cleaned = {key: value for key, value in params.items() if value is not None}
        headers = {"X-API-Key": self.api_key} if self.api_key else None
        try:
            async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT, transport=self._transport) as client:
                response = await client.get(f"{self.base_url}{path}", params=cleaned, headers=headers)
        except httpx.InvalidURL:
            # A configured URL that httpx rejects is a configuration problem,
            # not a transport one; the value never reaches the message.
            raise SchwabConfigError("Schwab API base URL is not a usable URL") from None
        except httpx.RequestError as exc:
            raise SchwabError(f"schwab-api unreachable: {type(exc).__name__}") from None
        if response.status_code == 503:
            raise SchwabError(
                "schwab-api returned 503 (not authenticated or not started); "
                "open the service UI to authorize, then retry"
            )
        if response.is_error:
            raise SchwabError(f"schwab-api request failed: {response.status_code}: {response.text}")
        try:
            return response.json()
        except ValueError:
            raise SchwabError(f"schwab-api returned a non-JSON response: {response.text}") from None


def _key_error(raw_key: str | None) -> str | None:
    """A fixed configuration error when the key cannot travel as a header.

    Validation is the shared ``errors.is_valid_api_key``; the message names the
    environment variable and never echoes the value.
    """
    if raw_key is None or not raw_key.strip():
        return None
    if not is_valid_api_key(raw_key.strip()):
        return "SCHWAB_API_KEY must be ASCII without whitespace or control characters"
    return None


def get_source(credentials: dict[str, str] | None = None) -> SchwabSource:
    """The source configured from OpenBB credentials or the environment."""
    if not credentials:
        return SchwabSource()
    return SchwabSource(
        base_url=credentials.get("schwab_api_base_url"),
        api_key=credentials.get("schwab_api_key"),
    )


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _candles_of(payload: Any) -> list[dict[str, Any]]:
    """The ``candles`` array of one response; a non-object payload is an upstream error."""
    if not isinstance(payload, dict):
        raise SchwabError(f"schwab-api price history returned {type(payload).__name__}, expected an object")
    candles = payload.get("candles") or []
    if not isinstance(candles, list):
        raise SchwabError("schwab-api price history returned a non-array candles field")
    return [candle for candle in candles if isinstance(candle, dict)]


def _validated_base_url(value: str | None) -> tuple[str, str | None]:
    """``(base_url, config_error)``: the raw configured value when it is usable.

    The environment value is kept **as configured** (no strip): ``None`` means
    the variable is unset, and any explicitly set value — even pure whitespace
    — must validate as a plain http(s) URL. The shared ``is_valid_base_url``
    performs the validation; the error is one fixed sentence naming the
    variable and never echoes the value.
    """
    if value is None:
        return "", None
    if not is_valid_base_url(value):
        return "", (
            "SCHWAB_API_BASE_URL is not a valid URL (expected an http(s) URL without userinfo, query or fragment)"
        )
    configured = value.rstrip("/")
    if not configured:
        return "", "SCHWAB_API_BASE_URL is not a valid URL"
    return configured, None


def _has_valid_datetime(candle: dict[str, Any]) -> bool:
    """True when the candle carries a numeric ``datetime`` epoch (milliseconds).

    ``None``, a ``bool`` (an ``int`` subclass) or any non-int/float value is a
    malformed bar: converting it would raise a bare TypeError, so the candle
    is skipped instead (the valid bars of the same page survive).
    """
    value = candle.get("datetime")
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _row_sort_key(row: dict[str, Any]) -> date:
    """Ascending order key of one converted row: the bar timestamp itself."""
    return row["date"]


def _bar_date(row: dict[str, Any]) -> date:
    value = row["date"]
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _map_symbol(symbol: str) -> str:
    """The wire spelling of one requested symbol.

    The uppercase/strip normalization runs first (the callers already did it,
    but this stays the one authoritative mapping): index aliases resolve
    through ``_INDEX_SYMBOL_MAP``, a ``$``-prefixed value is already wire
    form, and a US single-letter share class (``BRK.B``) becomes the Schwab
    slash spelling (``BRK/B``). Everything else passes through untouched, so
    exchange-code suffixes (``0700.HK``, ``600519.SH``) and already-plain
    tickers never change.
    """
    value = symbol.strip().upper()
    if value in _INDEX_SYMBOL_MAP:
        return _INDEX_SYMBOL_MAP[value]
    if value.startswith("$"):
        return value
    if _SHARE_CLASS_PATTERN.fullmatch(value):
        return value.replace(".", "/")
    return value


def _candle_to_row(candle: dict[str, Any], symbol: str, *, intraday: bool) -> dict[str, Any]:
    timestamp_ms = candle["datetime"]
    if intraday:
        # Minute bars are exposed as America/New_York naive datetimes, aligned
        # with the market-local-time convention of the other sources.
        bar = datetime.fromtimestamp(int(timestamp_ms) / 1000, tz=timezone.utc).astimezone(_ET).replace(tzinfo=None)
    else:
        bar = datetime.fromtimestamp(int(timestamp_ms) / 1000, tz=timezone.utc).astimezone(_ET).date()
    return {
        "symbol": symbol,
        "date": bar,
        "open": _optional_float(candle.get("open")),
        "high": _optional_float(candle.get("high")),
        "low": _optional_float(candle.get("low")),
        "close": _optional_float(candle.get("close")),
        "volume": _optional_float(candle.get("volume")),
        "source": "schwab",
    }


def _pick_quote_entry(payload: dict[str, Any], api_symbol: str) -> tuple[str, dict[str, Any]]:
    """``(payload_key, entry)`` of one single-symbol quote response.

    The exact wire-symbol key wins. Otherwise — Schwab resolves a futures
    root upstream to the front-month contract and keys the answer by the
    resolved contract (``/ES`` -> ``/ESH27``) — the payload's sole symbol
    entry is taken even though its key differs from the requested symbol.
    The quote route accepts one symbol per call, so the fallback stays
    unambiguous: ``errors`` and non-dict values (e.g. a bare
    ``"symbol": "AAPL"``) are not entries, and zero or several entries fail
    as an empty response instead of guessing.
    """
    exact = payload.get(api_symbol)
    if isinstance(exact, dict):
        return api_symbol, exact
    entries = [(key, value) for key, value in payload.items() if key != "errors" and isinstance(value, dict)]
    if len(entries) == 1:
        return entries[0]
    raise EmptyResponseError(f"Schwab quote response missing entry for {api_symbol}")


def _quote_to_row(entry: dict[str, Any], requested_symbol: str, contract_symbol: str | None = None) -> dict[str, Any]:
    quote = entry.get("quote") if isinstance(entry.get("quote"), dict) else {}
    regular = entry.get("regular") if isinstance(entry.get("regular"), dict) else {}
    reference = entry.get("reference") if isinstance(entry.get("reference"), dict) else {}

    last_ts = _optional_et_datetime(quote.get("tradeTime"))
    regular_ts = _optional_et_datetime(regular.get("regularMarketTradeTime"))
    last_price = _optional_float(quote.get("lastPrice"))
    regular_close = _optional_float(regular.get("regularMarketLastPrice"))
    prev_close = _optional_float(quote.get("closePrice"))
    net_change = _optional_float(quote.get("netChange"))
    net_percent_change = _percent_to_decimal(quote.get("netPercentChange"))
    ext_change = _optional_float(quote.get("postMarketChange"))
    ext_percent_change = _percent_to_decimal(quote.get("postMarketPercentChange"))

    market_status = _infer_market_status(
        security_status=quote.get("securityStatus"),
        last_ts=last_ts,
        regular_ts=regular_ts,
        ext_change=ext_change,
    )
    asset_main_type = entry.get("assetMainType")
    # Futures answer a null netPercentChange; derive the normalized decimal
    # from netChange/closePrice (equities keep Schwab's raw value untouched).
    change_percent = net_percent_change
    if (
        asset_main_type == "FUTURE"
        and change_percent is None
        and net_change is not None
        and prev_close is not None
        and prev_close != 0.0
    ):
        change_percent = net_change / prev_close

    return {
        "symbol": requested_symbol,
        "asset_type": asset_main_type,
        "contract_symbol": contract_symbol,
        "name": _optional_text(reference.get("description")) or _optional_text(entry.get("description")),
        "last_price": last_price,
        "last_timestamp": last_ts,
        "bid": _optional_float(quote.get("bidPrice")),
        "bid_size": _optional_float(quote.get("bidSize")),
        "ask": _optional_float(quote.get("askPrice")),
        "ask_size": _optional_float(quote.get("askSize")),
        "open": _optional_float(quote.get("openPrice")),
        "high": _optional_float(quote.get("highPrice")),
        "low": _optional_float(quote.get("lowPrice")),
        "close": regular_close,
        "prev_close": prev_close,
        "volume": _optional_float(quote.get("totalVolume")),
        "change": net_change,
        "change_percent": change_percent,
        "year_high": _optional_float(quote.get("52WeekHigh")),
        "year_low": _optional_float(quote.get("52WeekLow")),
        "market_status": market_status,
        "regular_change": _optional_float(regular.get("regularMarketNetChange")),
        "regular_change_percent": _percent_to_decimal(regular.get("regularMarketPercentChange")),
        "regular_timestamp": regular_ts,
        "extended_change": ext_change,
        "extended_change_percent": ext_percent_change,
        "source": "schwab",
    }


def _optional_text(value: Any) -> str | None:
    """One text cell: a non-empty string passes; absent, non-string or whitespace-only values are ``None``."""
    return value if isinstance(value, str) and value.strip() else None


def _percent_to_decimal(value: Any) -> float | None:
    """Scale Schwab percentage points (4.37 = 4.37%) to OpenBB normalized decimal (0.0437)."""
    pct = _optional_float(value)
    if pct is None:
        return None
    return 0.0 if pct == 0.0 else pct / 100.0


def _optional_et_datetime(value: Any) -> datetime | None:
    """Epoch milliseconds -> America/New_York naive datetime, or ``None`` when absent/zero."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    if value <= 0 or not isfinite(value):
        return None
    return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc).astimezone(_ET).replace(tzinfo=None)


def _infer_market_status(
    *,
    security_status: Any,
    last_ts: datetime | None,
    regular_ts: datetime | None,
    ext_change: float | None,
) -> str | None:
    """Classify the quote's session: ``regular``, ``pre_market``, ``after_hours`` or ``closed``."""
    status_text = str(security_status).strip().lower() if security_status is not None else ""
    if status_text == "closed":
        return "closed"
    if last_ts is not None:
        minutes = last_ts.hour * 60 + last_ts.minute
        if last_ts.weekday() < 5 and 9 * 60 + 30 <= minutes < 16 * 60:
            return "regular"
        # Regular closing auction prints can arrive around 16:00–19:00 ET with
        # regularMarketTradeTime >= tradeTime and no extended-hours price move.
        if regular_ts is not None and last_ts <= regular_ts and not ext_change:
            return "regular"
        if minutes < 9 * 60 + 30:
            return "pre_market"
        return "after_hours"
    if ext_change is not None and ext_change != 0.0:
        return "after_hours"
    return None


def _optional_float(value: Any) -> float | None:
    """One numeric cell: null stays null, a real zero stays zero.

    A non-empty value that cannot be read as a **finite** number (junk text,
    the strings ``"NaN"``/``"Infinity"``, an out-of-range magnitude like
    ``1e999`` or a huge JSON integer) is a malformed answer and fails the
    command with the source's own error — ``float()`` would either pass the
    non-finite value through (leaking an illegal ``NaN``/``Infinity``
    constant into the CLI's JSON) or raise a bare ``OverflowError``.
    """
    if value is None:
        return None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise SchwabError("Schwab price history returned a non-numeric value") from None
    if not isfinite(number):
        raise SchwabError("Schwab price history returned a non-numeric value") from None
    return number
