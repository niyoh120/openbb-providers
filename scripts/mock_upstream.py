"""Mock upstream serving the eight single-source market-data contracts on one port.

Every request is appended to ``wire.ndjson`` so the acceptance run can
attribute each CLI result to the exact upstream call. No credentials are
read, no real network is touched (the sandbox guard in ``sitecustomize``
blocks non-local sockets anyway).

Wire contracts per host:

- ``api.tickflow.fixture.invalid``  — TickFlow ``/v1/quotes`` + ``/v1/klines``
- ``tdx.fixture.invalid``           — tdx-api ``/api/v1/quotes`` + ``/api/v1/klines``
- ``schwab.fixture.invalid``        — schwab-api quotes / price history / option chains
- ``cv.fixture.invalid``            — ConvexValue REST (chains / mas/aggs / mas/open-close
  / screen / query), the FMP proxy news endpoints (``news/stock``,
  ``news/press-releases``, ``news/forex``, ``news/crypto``, the ``*-latest``
  pages and ``fmp-articles``), the FMP proxy ownership/index-snapshot
  endpoints (``institutional-ownership/extract-analytics/holder``,
  ``batch-index-quotes``) and the FMP proxy chart endpoints
  (``historical-price-eod/{full,dividend-adjusted,non-split-adjusted}``,
  ``historical-chart/{1min,5min,15min,30min,1hour,4hour}``)
- ``finnhub.fixture.invalid``       — Finnhub ``/api/v1/company-news`` + ``/api/v1/news``
- ``news.futunn.fixture.invalid`` / ``ai-news-search.futunn.fixture.invalid`` — Futunn flash list + news search
- akshare SDK                       — stubbed module (spot table + kline frames), no HTTP

Special symbols script failure modes:
- ``FAIL``  → HTTP 429 (rate limit; fatal)
- ``EMPTY`` → valid empty payload (success, zero rows)
- ``OUTAGE`` → HTTP 503 (server outage)
- ``TRUNCATED`` (tdx) → window-mode ``meta.truncated="max_window_bars"``: the
  20000-bar cap cut the window; the adapter must return the newest bars and
  surface the official ``OpenBBWarning``.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(sys.argv[1])
WIRE = ROOT / "wire.ndjson"
NEW_YORK = ZoneInfo("America/New_York")
SHANGHAI = ZoneInfo("Asia/Shanghai")

DAY = "2026-02-10"
NEWS_DAY = "2026-04-14"
BAR = {"open": 10.0, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 112}
CV_TICKER = "O:SPY260918C00600000"
SCHWAB_CONTRACT = "AAPL  260909C00317500"
NEWS_ROW = {
    "datetime": int(datetime(2026, 4, 14, 15, tzinfo=timezone.utc).timestamp()),
    "publishedDate": "2026-04-14 11:00:00",
    "date": "2026-04-14 11:00:00",
    "headline": "Common headline",
    "title": "Common headline",
    "url": "https://example.invalid/a",
    "link": "https://example.invalid/a",
    "publisher": "Wire News",
    "source": "Wire News",
    "symbol": "AAPL",
    "symbols": "AAPL",
}
OLD_NEWS_ROW = {
    **NEWS_ROW,
    "headline": "Old headline",
    "title": "Old headline",
    "url": "https://example.invalid/old",
    "link": "https://example.invalid/old",
}
SECOND_NEWS_ROW = {
    **NEWS_ROW,
    "headline": "Second headline",
    "title": "Second headline",
    "url": "https://example.invalid/b",
    "link": "https://example.invalid/b",
}

CV_CHAIN_FIELDS_COUNT = 32


def _in_kline_window(datetime_text: str, start: str | None, end: str | None) -> bool:
    """tdx-api window mode: inclusive [start, end] trade-date filter on YYYY-MM-DD."""
    day = datetime_text[:10]
    if start is not None and day < start:
        return False
    return not (end is not None and day > end)


def _kline_anchor_day(params: dict) -> str:
    """In-window anchor date for the synthetic tdx kline bars.

    The CLI acceptance runs with no pinned clock (the Fetcher fills
    ``start_date = today - lookback`` for date-less calls), so a hard-coded
    date would fall outside the requested window. Anchor on the request
    instead: ``end`` when given, else ``start``, else the exchange-local
    today (the adapter always sends at least one bound in window mode).
    """
    end = params.get("end")
    if end:
        return end
    start = params.get("start")
    if start:
        return start
    zone = NEW_YORK if params.get("market") == "us" else SHANGHAI
    return datetime.now(zone).date().isoformat()


def _kline_window_days(params: dict, count: int) -> list[str]:
    """``count`` distinct ascending in-window dates for the synthetic tdx bars.

    Steps backwards from the anchor while the days stay inside the window,
    then forwards when the start bound stops the backward walk; a single-day
    window yields the one day it holds.
    """
    anchor = date.fromisoformat(_kline_anchor_day(params))
    start = date.fromisoformat(params["start"]) if params.get("start") else None
    end = date.fromisoformat(params["end"]) if params.get("end") else None
    days = [anchor]
    for step in range(1, count):
        candidate = anchor - timedelta(days=step)
        if start is not None and candidate < start:
            break
        days.append(candidate)
    for step in range(1, count):
        if len(days) >= count:
            break
        candidate = anchor + timedelta(days=step)
        if end is not None and candidate > end:
            break
        if candidate not in days:
            days.append(candidate)
    return [day.isoformat() for day in sorted(days)]


def _is_schwab_instant(value: str) -> bool:
    """schwab-api ``_parse_instant`` contract: a plain date or an ISO datetime.

    A bare ``YYYY-MM-DD`` (read by the real upstream as UTC midnight) and an
    ISO string carrying a ``T``-separated time are data; anything else —
    digit-only epoch integers in particular — is rejected with 422.
    """
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return True
    if "T" in value and "-" in value:
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return False
        return True
    return False


def _cv_call_fields(ticker: str) -> list:
    values = [None] * CV_CHAIN_FIELDS_COUNT
    values[0] = "2026-09-18"  # expiration_date
    values[1] = 600.0  # strike_price
    values[2] = "call"  # contract_type
    values[3] = ticker  # ticker
    values[4] = "american"  # exercise_style
    values[5] = 100  # shares_per_contract
    values[8] = 0.18  # implied_volatility
    values[11] = 3.1  # bid
    values[13] = 3.2  # ask
    values[15] = 3.15  # midpoint (mark)
    values[17] = 603.15  # break_even_price
    values[18] = 1200  # open_interest
    values[19] = 340  # day_volume
    values[28] = "SPY"  # underlying_symbol
    values[29] = 600.0  # underlying_price
    return values


def record(entry: dict) -> None:
    with WIRE.open("a") as file:
        file.write(json.dumps(entry) + "\n")


def response_for(method: str, url: str, body: dict) -> tuple[int, object]:
    parts = urlsplit(url)
    path = parts.path
    params = {key: values[0] for key, values in parse_qs(parts.query).items()}
    host = parts.netloc
    record(
        {
            "host": host,
            "method": method,
            "path": path,
            "query": {k: v for k, v in params.items() if k != "token"},
            "body": body,
        }
    )
    symbol = (
        params.get("symbol")
        or params.get("symbols")
        or params.get("thscode")
        or params.get("thscodes")
        or params.get("codes")
        or params.get("code")
        or body.get("symbol")
        or body.get("symbols")
        or body.get("ticker")
        or body.get("keyword")
        or ""
    )
    # TickFlow appends a market suffix (AAPL -> AAPL.US): the scripted
    # failure symbols key on the bare code. CV option commands carry the OCC
    # ticker on body.ticker with an explicit ``O:`` prefix — strip it so the
    # sentinels keep matching.
    bare = symbol.split(".")[0].removeprefix("O:")
    if bare == "FAIL":
        return 429, {"error": "fixture rate limit"}
    if bare == "SECRET":
        # Redaction sentinel: the error body carries credential-shaped text the
        # public output must never contain (whole or truncated).
        return 503, {
            "error": "outage token=shSent1n2l3 secret=https://svc:pw123@upstream.invalid/x?token=shSent1n2l3",
        }
    if bare == "OUTAGE":
        return 503, {"error": "fixture outage"}
    if bare == "EMPTY" and path.startswith("/api/v1/klines"):
        return (
            200,
            {
                "data": [],
                "meta": {
                    "complete": True,
                    "count": 0,
                    "limit": 20000 if params.get("start") else 100,
                    "start": params.get("start"),
                    "end": params.get("end"),
                    "truncated": None,
                },
            },
        )
    if bare == "EMPTY" and path == "/api/v1/equity/price/quote":
        # Schwab answers an explicit invalidSymbols error object (a real
        # upstream failure, not an empty success).
        return 200, {"errors": {"invalidSymbols": [params.get("symbols")]}}
    if bare == "EMPTY":
        return 200, []

    if path.startswith("/v1/"):
        if path.endswith("/klines"):
            if params.get("period") != "1d":
                return 400, {"error": "fixture only serves period=1d"}
            if bare == "TSBOOL":
                # bool is an int subclass: a naive reader renders it as epoch
                # second 1 (a fake 1970 bar). The adapter must reject it.
                return 200, {"data": [{"timestamp": True, "open": 2.0, "high": 2.5, "low": 1.5, "close": 2.2}]}
            if bare == "TSEPOCH0":
                # Epoch second 0 is falsy-but-legal: a truthiness-based time
                # selection would drop it; a real bar must come back.
                return 200, {"data": [{"timestamp": 0, "open": 2.0, "high": 2.5, "low": 1.5, "close": 2.2}]}
            if bare == "NONFINITE":
                # float()-tolerated non-finite shapes: the strings "NaN",
                # "±Infinity", the out-of-range "1e999" and a JSON integer
                # beyond float range. None may reach the CLI output.
                return 200, {
                    "data": [
                        {"date": DAY, "open": "NaN", "high": "Infinity", "low": "-Infinity", "close": "1e999"},
                        {"date": DAY, "open": 10**400, "high": 1.0, "low": 1.0, "close": 1.0},
                    ]
                }
            if bare == "FINITEOK":
                # The strict-read control: finite numbers, numeric strings and
                # a real zero are data.
                return 200, {"data": [{"date": DAY, "open": 10, "high": "13.5", "low": 0, "close": -2.25}]}
            return 200, {"data": [{**BAR, "date": DAY}]}
        if path.endswith("/quotes"):
            if bare == "BADNUM":
                # Redaction sentinel: a non-numeric cell carrying
                # credential-shaped text the public error must never echo.
                return 200, {"data": [{"symbol": symbol, "last_price": "abc sk-review-Zq7mPl3wXy9"}]}
            return 200, {"data": [{"symbol": symbol, "last_price": 13.0}]}
        return 404, {"error": f"no fixture for {path}"}

    if path.startswith("/api/v1/equity") or path.startswith("/api/v1/options"):
        if path == "/api/v1/equity/price/quote":
            if symbol == "EMPTY":
                return 200, {"errors": {"invalidSymbols": [params["symbols"]]}, "AAPL": None}
            return 200, {
                params["symbols"]: {
                    "symbol": params["symbols"],
                    "description": "Fixture Corp",
                    "quote": {
                        "lastPrice": 32.0,
                        "bidPrice": 31.9,
                        "askPrice": 32.1,
                        "totalVolume": 1234,
                        "closePrice": 31.0,
                    },
                }
            }
        if path == "/api/v1/equity/price/historical":
            if bare == "NONFINITE":
                # Single-cell fault: only open is the float()-tolerated string
                # "NaN"; the timestamp stays a valid epoch millisecond.
                return 200, {
                    "candles": [
                        {
                            "datetime": 1770741000000,
                            "open": "NaN",
                            "high": 13.0,
                            "low": 9.0,
                            "close": 12.0,
                            "volume": 112,
                        }
                    ]
                }
            # schwab-api rejects any window edge that is not a plain date or an
            # ISO datetime with a 422 (_parse_instant); digit-only epoch
            # integers must fail here exactly like the real upstream.
            for edge in ("start", "end"):
                value = params.get(edge)
                if value is not None and not _is_schwab_instant(value):
                    return 422, {"detail": f"{edge} must be an ISO date (YYYY-MM-DD) or datetime"}
            return 200, {"candles": [{**BAR, "datetime": 1770741000000}]}
        if path == "/api/v1/options/chains":
            contract = {
                "putCall": "CALL",
                "symbol": SCHWAB_CONTRACT,
                "strikePrice": 317.5,
                "bid": 5.0,
                "ask": 5.3,
                "volatility": 20.0,
                "delta": 0.6,
                "openInterest": 360,
                "daysToExpiration": 3,
                "multiplier": 100.0,
                "exerciseType": "A",
                "quoteTimeInLong": 1770740999923,
            }
            if bare == "NONFINITE":
                # Single-cell fault: only bid is the float()-tolerated string
                # "NaN"; every other field keeps the healthy contract shape.
                bad = {**contract, "bid": "NaN"}
                return 200, {
                    "symbol": params["symbol"],
                    "underlyingPrice": 319.97,
                    "numberOfContracts": 1,
                    "callExpDateMap": {"2027-01-15:15": {"317.5": [bad]}},
                    "putExpDateMap": {},
                }
            return 200, {
                "symbol": params["symbol"],
                "underlyingPrice": 319.97,
                "numberOfContracts": 1,
                "callExpDateMap": {"2027-01-15:15": {"317.5": [contract]}},
                "putExpDateMap": {},
            }
        return 404, {"error": f"no fixture for {path}"}

    if path.startswith("/api/v1/company-news") or path == "/api/v1/news":
        if path == "/api/v1/company-news":
            if symbol == "EMPTY":
                return 200, []
            return 200, [NEWS_ROW]
        if path == "/api/v1/news":
            return 200, [NEWS_ROW, SECOND_NEWS_ROW]
        return 404, {"error": f"no fixture for {path}"}

    if path.startswith("/api/v1/"):
        if path.endswith("/quotes"):
            if symbol == "EMPTY":
                return 200, {"data": [], "meta": {}}
            return 200, {"data": [{"market": params["market"], "code": symbol, "price": 12.0}], "meta": {}}
        if path.endswith("/klines"):
            start = params.get("start")
            end = params.get("end")
            if bare == "NONFINITE":
                # Single-cell fault: only close is the out-of-range string
                # "1e999" (float() would overflow); the rest of the bar and the
                # window meta stay healthy. The bar sits on an in-window date.
                return (
                    200,
                    {
                        "data": [
                            {
                                "datetime": _kline_anchor_day(params),
                                "open": 10.0,
                                "high": 13.0,
                                "low": 9.0,
                                "close": "1e999",
                                "volume": 112,
                            }
                        ],
                        "meta": {
                            "complete": True,
                            "count": 1,
                            "limit": 20000,
                            "start": start,
                            "end": end,
                            "truncated": None,
                        },
                    },
                )
            truncated = None
            bar_days = [_kline_anchor_day(params)]
            if bare == "TRUNCATED":
                # The requested window exceeds the service's 20000-bar cap:
                # the answer keeps only the newest bars (in-window dates) and
                # meta flags the missing oldest part; the adapter must still
                # return the rows and surface the official OpenBBWarning.
                truncated = "max_window_bars"
                bar_days = _kline_window_days(params, 2)
            rows = [{**BAR, "datetime": day} for day in bar_days]
            # Window mode (start/end 过滤): only closed bars whose trade_date
            # lies inside the inclusive [start, end] window, time-ascending.
            rows = [row for row in rows if _in_kline_window(row["datetime"], start, end)]
            return (
                200,
                {
                    "data": rows,
                    "meta": {
                        "complete": truncated is None,
                        "count": len(rows),
                        "limit": 20000 if start else 100,
                        "start": start,
                        "end": end,
                        "truncated": truncated,
                    },
                },
            )
        return 404, {"error": f"no fixture for {path}"}

    if path.startswith("/api/data/"):
        if path == "/api/data/chains":
            if symbol == "EMPTY":
                return 200, {"symbol": symbol, "contract_count": 0, "chain": []}
            fields = _cv_call_fields("SPY   260918C00600000")
            strike: float | str = 600.0
            if bare == "NONFINITE":
                # Single-cell fault: only the bid slot carries the float()-
                # tolerated string "NaN"; every other slot keeps its healthy
                # value.
                fields = list(fields)
                fields[11] = "NaN"  # bid
            elif bare == "NONFINITESTRIKE":
                # Single-cell fault on the strike position itself: healthy
                # positional fields, float()-tolerated "NaN" in strike_row[0].
                strike = "NaN"
            return 200, {
                "symbol": body.get("symbol", "SPY"),
                "params": body.get("params", []),
                "contract_count": 1,
                "chain": [
                    {
                        "expiration": "2026-09-18",
                        "strikes": [[strike, fields, [None] * CV_CHAIN_FIELDS_COUNT]],
                    }
                ],
            }
        if path == "/api/data/screen":
            filters = body.get("filters") or []
            if symbol == "EMPTY" or any(f.get("value") == "EMPTY" for f in filters):
                return 200, {"columns": ["ticker"], "rows": [], "row_count": 0, "truncated": False}
            if any(f.get("value") == "BADROWS" for f in filters):
                # Both shape keys present but ``rows`` of the wrong type: the
                # boundary must reject it, never pose as an empty screen.
                return 200, {"columns": ["ticker"], "rows": {}}
            return 200, {
                "columns": ["ticker", "open_interest"],
                "rows": [[CV_TICKER, 1200]],
                "row_count": 1,
                "truncated": False,
            }
        if path == "/api/data/query":
            return 200, {"rows": [{"contract_count": 1}], "row_count": 1, "truncated": False}
        if path == "/api/data/mas/aggs":
            if bare == "EMPTY":
                return 200, {"ticker": body.get("ticker"), "results": []}
            return 200, {
                "ticker": body.get("ticker"),
                "results": [
                    {"o": 3.0, "h": 4.0, "l": 2.9, "c": 3.15, "v": 340, "n": 40, "t": 1770741000000, "vw": 3.2}
                ],
            }
        if path == "/api/data/mas/open-close":
            if bare == "EMPTY":
                return 200, {}
            if bare == "BADPRICE":
                # An unparseable non-empty price: no documented sentinel, so
                # the command must fail instead of silently nulling the cell.
                return 200, {
                    "symbol": body.get("ticker"),
                    "from": body.get("date"),
                    "open": 3.0,
                    "close": "n/a",
                }
            if bare == "NONFINITE":
                # float()-tolerated non-finite shapes: the strings "NaN",
                # "±Infinity", the out-of-range "1e999" and a JSON integer
                # beyond float range (this one raises OverflowError inside
                # float() on CPython). None may reach the CLI output.
                return 200, {
                    "symbol": body.get("ticker"),
                    "from": body.get("date"),
                    "open": "NaN",
                    "high": "Infinity",
                    "low": "-Infinity",
                    "close": "1e999",
                    "volume": 10**400,
                }
            if bare == "FINITEOK":
                # The strict-read control: finite numbers, numeric strings and
                # a real zero are data.
                return 200, {
                    "symbol": body.get("ticker"),
                    "from": body.get("date"),
                    "open": "3.0",
                    "high": 3.4,
                    "low": 0,
                    "close": -2.25,
                }
            return 200, {
                "symbol": body.get("ticker"),
                "from": body.get("date"),
                "open": 3.0,
                "high": 3.4,
                "low": 2.9,
                "close": 3.15,
                "volume": 340,
            }
        if path.startswith("/api/data/fmp/stable/institutional-ownership/extract-analytics/holder"):
            # Per-holder analytics for one stock: one healthy row plus a
            # duplicate with a different filing date, so local paging and the
            # filing-date sort are both observable on the wire.
            page = int(body.get("page", 0))
            if symbol == "EMPTY":
                return 200, []
            holder = {
                "date": "2026-09-30",
                "periodEnding": "2026-09-30",
                "filingDate": "2026-11-14",
                "cik": "0001067983",
                "investorName": "BERKSHIRE HATHAWAY INC",
                "symbol": "AAPL",
                "securityName": "APPLE INC",
                "typeOfSecurity": "COM",
                "securityCusip": "037833100",
                "sharesType": "SH",
                "putCallShare": "Share",
                "investmentDiscretion": "SOLE",
                "industryTitle": "ELECTRONIC COMPUTERS",
                "weight": 11.12,
                "lastWeight": 12.0,
                "changeInWeight": -0.88,
                "marketValue": 200000000,
                "sharesNumber": 1000,
                "ownership": 0.66,
                "isNew": False,
                "isSoldOut": False,
            }
            return 200, ([holder] if page == 0 else [])
        if path.startswith("/api/data/fmp/stable/batch-index-quotes"):
            # The whole global index snapshot (the endpoint takes no page):
            # two indices so the local --symbol filter is observable.
            return 200, [
                {
                    "symbol": "^GSPC",
                    "name": "S&P 500",
                    "price": 5800.0,
                    "change": 12.5,
                    "changePercentage": 0.22,
                    "dayHigh": 5810.0,
                    "dayLow": 5785.0,
                    "open": 5790.0,
                    "previousClose": 5787.5,
                    "volume": 0,
                    "currency": "USD",
                    "exchange": "INDEX",
                },
                {
                    "symbol": "^NDX",
                    "name": "NASDAQ 100",
                    "price": 20000.5,
                    "change": 200.0,
                    "changePercentage": 1.01,
                    "volume": 1000,
                },
            ]
        if path == "/api/data/fmp/stable/discounted-cash-flow":
            # DCF fair value (Batch-2A spot-check): the upstream prints the
            # market price under the title-case "Stock Price" key.
            return 200, [
                {
                    "symbol": symbol or "AAPL",
                    "date": DAY,
                    "dcf": 185.5,
                    "Stock Price": 210.0,
                }
            ]
        if path == "/api/data/fmp/stable/exchange-market-hours":
            # One exchange's market-hours snapshot (Batch-2B spot-check).
            return 200, [
                {
                    "exchange": "NASDAQ",
                    "name": "NASDAQ Global Select",
                    "openingHour": "09:30",
                    "closingHour": "16:00",
                    "timezone": "America/New_York",
                    "isMarketOpen": False,
                }
            ]
        if path.startswith("/api/data/fmp/stable/historical-"):
            # Equity/ETF/index chart endpoints: deterministic rows inside the
            # requested window, keyed off symbol/from/to. "from"/"to" are
            # inclusive calendar dates; the answers are newest-first like the
            # real upstream. Intraday rows carry no "symbol" key.
            if symbol == "EMPTY":
                return 200, []
            day_from = str(body.get("from") or DAY)[:10]
            day_to = str(body.get("to") or DAY)[:10]
            intraday = path.startswith("/api/data/fmp/stable/historical-chart/")
            stamp = day_to if day_from <= DAY <= day_to else day_from
            if intraday:
                return 200, [
                    {"date": f"{stamp} 09:30:00", "open": 10.0, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 33}
                ]
            if path.endswith("/full"):
                return 200, [
                    {
                        "symbol": symbol,
                        "date": stamp,
                        "open": 10.0,
                        "high": 13.0,
                        "low": 9.0,
                        "close": 12.0,
                        "volume": 112,
                        "change": 1.0,
                        "changePercent": 0,
                        "vwap": 9.5,
                    }
                ]
            return 200, [
                {
                    "symbol": symbol,
                    "date": stamp,
                    "adjOpen": 9.8,
                    "adjHigh": 12.8,
                    "adjLow": 8.8,
                    "adjClose": 11.8,
                    "volume": 112,
                }
            ]
        if path.startswith("/api/data/fmp/stable/fmp-articles"):
            page = int(body.get("page", 0))
            if page:
                return 200, []
            # The dated articles call still sends page/limit only (the official
            # openbb_fmp fmp-articles contract: dates warn, page/limit only).
            return 200, [
                {
                    "date": "2026-04-14 11:00:00",
                    "title": "Editorial",
                    "link": "https://example.invalid/e",
                    "site": "FMP",
                    "content": "<p>text</p>",
                    "author": "Desk",
                    "image": None,
                    "tickers": "NASDAQ:AAPL",
                }
            ]
        if path.startswith("/api/data/fmp/stable/news/"):
            endpoint = path.rsplit("/", 1)[-1]
            page = int(body.get("page", 0))
            if symbol == "EMPTY":
                return 200, []
            if endpoint.endswith("-latest"):
                return 200, [NEWS_ROW, SECOND_NEWS_ROW]
            if endpoint in ("forex", "crypto") and body.get("symbols"):
                # A dated pair feed: the row must fall inside the request's
                # New-York window (an undated pair call defaults to the current
                # UTC day), and it carries the requested pair.
                pair = str(body["symbols"])
                stamp = datetime.now(timezone.utc).astimezone(NEW_YORK).strftime("%Y-%m-%d %H:%M:%S")
                row = {
                    **NEWS_ROW,
                    "publishedDate": stamp,
                    "date": stamp,
                    "title": f"{pair} pair headline",
                    "headline": f"{pair} pair headline",
                    "symbol": pair,
                    "symbols": pair,
                }
                if pair == "MIX":
                    # Foreign-pair counterexample: the dated pair feed answers
                    # a page holding the requested pair next to a foreign pair
                    # (the market feed is not pair-filtered upstream). One
                    # page, page/limit passthrough; the answer ships whole and
                    # the command stamps it as-is (the page contract is the
                    # official openbb_fmp one: no local re-filter).
                    foreign = {
                        **row,
                        "title": "EURGBP foreign headline",
                        "headline": "EURGBP foreign headline",
                        "symbol": "EURGBP",
                        "symbols": "EURGBP",
                    }
                    return 200, ([row, foreign] if page == 0 else [])
                return 200, ([row] if page == 0 else [])
            # The page contract is upstream's own: the fixture honours the
            # requested ``limit`` (slicing the dated page) so page+limit
            # passthrough is observable on the wire, not just in the body.
            stock_page = [NEWS_ROW, OLD_NEWS_ROW] if page == 0 else []
            requested_limit = int(body.get("limit", 250))
            return 200, stock_page[:requested_limit]
        return 404, {"error": f"no fixture for {path}"}

    if path == "/news_search":
        keyword = params.get("keyword", "")
        if keyword == "EMPTY":
            return 200, {"code": 0, "data": []}
        return 200, {
            "code": 0,
            "data": [
                {
                    "time": "2026-04-14T15:00:00Z",
                    "title": "Common headline",
                    "url": "https://example.invalid/f",
                    "source": "富途资讯",
                }
            ],
        }

    if path.endswith("/get-flash-list"):
        return 200, {
            "code": 0,
            "data": {
                "news": [
                    {
                        "time": "2026-04-14T15:00:00Z",
                        "title": "Common headline",
                        "url": "https://example.invalid/g",
                        "source": "富途快讯",
                    }
                ]
            },
        }

    if path == "/api/a-share/prices/snapshot":
        thscodes = [c.strip() for c in params.get("thscodes", "600519.SH").split(",") if c.strip()]
        return 200, {
            "code": 0,
            "message": "success",
            "request_id": "mock-ht-quote",
            "data": {
                "timestamp": 1770710400000,
                "total": len(thscodes),
                "item": [
                    {
                        "thscode": code,
                        "ticker": code.split(".")[0],
                        "last_price": 1500.0,
                        "open_price": 1490.0,
                        "high_price": 1510.0,
                        "low_price": 1485.0,
                        "prev_price": 1495.0,
                        "volume": 100000,
                        "turnover": 150000000.0,
                        "price_change": 5.0,
                        "price_change_ratio_pct": 0.33,
                    }
                    for code in thscodes
                ],
            },
        }

    if path == "/api/a-share/prices/historical":
        return 200, {
            "code": 0,
            "message": "success",
            "request_id": "mock-ht-hist",
            "data": {
                "timestamp": 1770710400000,
                "item": [
                    {
                        "date_ms": 1770652800000,
                        "open_price": 10.0,
                        "high_price": 13.0,
                        "low_price": 9.0,
                        "close_price": 12.0,
                        "volume": 112,
                        "turnover": 1344.0,
                    }
                ],
            },
        }

    if path == "/api/a-share/special-data/dragon-tiger-list":
        board_type = params.get("board_type", "all")
        return 200, {
            "code": 0,
            "message": "success",
            "request_id": "mock-ht-lhb",
            "data": {
                "timestamp": 1770652800000,
                "board_type": board_type,
                "trade_date": DAY,
                "count": 1,
                "stock_count": 1,
                "stock_items": [{"thscode": "600519.SH", "name": "贵州茅台", "net_value": 10000000}],
                "hot_money_items": [],
            },
        }

    if path == "/api/dump/market-dumps/daily-k/download-url":
        return 200, {
            "code": 0,
            "message": "success",
            "request_id": "mock-ht-dump",
            "data": {
                "presigned_url": "https://s3.example.invalid/daily-k.parquet?sig=mock",
                "presigned_url_expires_at": "2026-12-11T04:00:00Z",
            },
        }

    return 404, {"error": f"no fixture for {host}{path}"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _serve(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {}
        status, payload = response_for(self.command, self.path, body)
        # allow_nan keeps the fixture wire honest: a payload carrying a
        # non-finite float would be invalid JSON anyway, so the mock fails
        # loudly instead of emitting a NaN/Infinity literal.
        content = json.dumps(payload, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    do_GET = _serve
    do_POST = _serve

    def log_message(self, *args) -> None:  # keep the run output clean
        pass


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    WIRE.write_text("")
    (ROOT / "ready").write_text("1")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    (ROOT / "port").write_text(str(server.server_address[1]))
    server.serve_forever()


if __name__ == "__main__":
    main()
