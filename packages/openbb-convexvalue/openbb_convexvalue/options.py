"""ConvexValue options endpoints (chains, screen, query, aggregates, open-close).

Bodies follow the documented contract (``docs/convexvalue-rest-api.md``):
chains carry an explicit ``params`` list, screens carry ``columns``/``filters``/
``sort``/``limit``, SQL queries pass through to the read-only DuckDB table, and
the two Massive endpoints take one contract ticker.

The body builders are separate functions so every wire shape can be asserted
in one place.
"""

from __future__ import annotations

from typing import Any

from . import transport as cv_transport
from .errors import ConvexValueError
from .fields import CHAIN_FIELDS


async def fetch_chains(symbol: str) -> dict[str, Any]:
    """The full option chain for *symbol* (server-side single-symbol chain)."""
    raw = await cv_transport.get_transport().post("chains", {"symbol": symbol.upper(), "params": list(CHAIN_FIELDS)})
    _check_payload(raw, "chains")
    return raw


async def fetch_screen(
    *,
    columns: list[str],
    filters: list[dict[str, Any]],
    sort: list[dict[str, Any]] | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Cross-symbol contract screen with AND filters."""
    body: dict[str, Any] = {"columns": columns, "filters": filters, "limit": limit}
    if sort:
        body["sort"] = sort
    raw = await cv_transport.get_transport().post("screen", body)
    _check_payload(raw, "screen")
    return raw


async def fetch_query(sql: str, max_rows: int | None = None) -> dict[str, Any]:
    """Read-only ``SELECT``/``WITH`` query against the ``options_snapshots`` table."""
    body: dict[str, Any] = {"sql": sql}
    if max_rows is not None:
        body["max_rows"] = max_rows
    raw = await cv_transport.get_transport().post("query", body)
    _check_payload(raw, "query")
    return raw


async def fetch_option_aggregates(
    *,
    ticker: str,
    multiplier: int,
    timespan: str,
    date_from: str,
    date_to: str,
    adjusted: bool = True,
    sort: str = "asc",
    limit: int = 5000,
) -> dict[str, Any]:
    """Aggregated OHLCV bars for one option contract (Massive Aggregates)."""
    raw = await cv_transport.get_transport().post(
        "mas/aggs",
        {
            "ticker": ticker,
            "multiplier": multiplier,
            "timespan": timespan,
            "from": date_from,
            "to": date_to,
            "adjusted": adjusted,
            "sort": sort,
            "limit": limit,
        },
    )
    _check_payload(raw, "mas/aggs")
    return raw


async def fetch_option_open_close(ticker: str, day: str) -> dict[str, Any]:
    """Single-day OHLCV for one option contract."""
    raw = await cv_transport.get_transport().post("mas/open-close", {"ticker": ticker, "date": day})
    _check_payload(raw, "mas/open-close")
    return raw


#: Success shape of each endpoint (the documented response body). A 200 answer
#: that does not carry its shape is a failed request, never an empty result.
#: ``screen`` must carry **both** keys; every other endpoint answers with any
#: one of its keys. ``mas/aggs`` accepts the Massive 0-bar answer (a bare echo
#: with ``resultsCount: 0`` and no ``results`` key); ``mas/open-close`` drops
#: ``from``: a day echo like ``{"symbol": ..., "from": ...}`` proves no data —
#: only the price keys do.
_SUCCESS_KEYS: dict[str, frozenset[str]] = {
    "chains": frozenset({"chain"}),
    "screen": frozenset({"columns", "rows"}),
    "query": frozenset({"rows"}),
    "mas/aggs": frozenset({"results"}),
    # A day bar answers its prices; an empty ``{}`` is the legitimate "no bar".
    "mas/open-close": frozenset({"open", "high", "low", "close", "volume", "preMarket", "afterHours"}),
}

#: Endpoints whose success keys must all be present (the rest answer with any one).
_ALL_KEYS_REQUIRED = frozenset({"screen"})


def _check_payload(raw: Any, endpoint: str) -> None:
    """A 200 answer that wraps a failure is a failed request, never an empty result.

    Failures are tested **before** any shape check: ``status: ERROR`` or a
    non-empty ``error``/``Error Message`` is a failure whatever request echo it
    carries (``ticker``, ``symbol``, ``page``, ``limit``, ``from``, ``date``,
    ``sql`` and ``row_count`` are request/echo fields and never prove data). A
    success must carry its endpoint's documented shape: ``screen`` needs both
    ``columns`` and ``rows`` (a bare echo with either one missing is a failed
    request), and a day answer carrying only request echoes (``symbol``/``from``)
    is likewise a failed request — an empty ``{}`` stays the documented
    "no bar" answer. ``mas/aggs`` also accepts the Massive 0-bar answer (a bare
    echo with ``resultsCount: 0`` and no ``results`` key: an expired or
    0-trade contract) and requires a present ``results`` to be a list or null.
    """
    if isinstance(raw, str):
        raise ConvexValueError(f"ConvexValue {endpoint} returned an error payload: {raw}")
    if not isinstance(raw, dict):
        return  # a JSON array (the documented empty answer) is accepted as-is
    if str(raw.get("status", "")).upper() == "ERROR":
        raise ConvexValueError(f"ConvexValue {endpoint} returned an error payload: {_summary(raw)}")
    for key in ("error", "Error Message"):
        message = raw.get(key)
        if isinstance(message, str) and message.strip():
            raise ConvexValueError(f"ConvexValue {endpoint} returned an error payload: {_summary(raw)}")
    success = _SUCCESS_KEYS.get(endpoint)
    if success and not _carries_success_shape(endpoint, success, raw):
        if endpoint == "mas/aggs" and _is_zero_bar_echo(raw):
            return  # the Massive 0-bar answer: valid empty, no ``results`` key
        if endpoint == "mas/open-close" and not raw:
            return  # the documented "no bar" answer
        raise ConvexValueError(f"ConvexValue {endpoint} returned an unexpected response shape")
    if endpoint == "mas/aggs" and "results" in raw:
        results = raw["results"]
        if not (results is None or isinstance(results, list)):
            raise ConvexValueError(f"ConvexValue {endpoint} returned an unexpected response shape")
        if results is None and not _is_zero_bar_echo(raw):
            # ``results: null`` with a nonzero count is a truncated answer.
            raise ConvexValueError(f"ConvexValue {endpoint} returned an unexpected response shape")


def _carries_success_shape(endpoint: str, success: frozenset[str], raw: dict[str, Any]) -> bool:
    """``screen`` needs all its keys; the other endpoints any one of theirs."""
    if endpoint in _ALL_KEYS_REQUIRED:
        return success <= set(raw)
    return bool(success & set(raw))


def _is_zero_bar_echo(raw: dict[str, Any]) -> bool:
    """The Massive ``mas/aggs`` 0-bar answer (verified live): a bare request
    echo with ``resultsCount: 0``, ``status: OK``/``DELAYED`` and **no
    ``results`` key**. ``resultsCount`` must be a true ``int`` — a JSON
    ``false`` is never a zero (a truthiness check would accept it) — and any
    other echo-only dict (a truncated body without ``results``) stays a
    failed request.
    """
    count = raw.get("resultsCount")
    if type(count) is not int:
        return False
    return count == 0 and str(raw.get("status", "")).upper() in {"OK", "DELAYED"}


def _summary(raw: Any) -> str:
    """The failure text exactly as received; ``redact_text`` cleans and truncates it."""
    if isinstance(raw, dict):
        for key in ("error", "Error Message"):
            if isinstance(raw.get(key), str) and raw[key].strip():
                return raw[key]
    return str(raw)
