"""FMP news through the ConvexValue proxy (official openbb_fmp request mode).

CV forwards ``/fmp/stable/<endpoint>`` to Financial Modeling Prep. Every call
sends **one** request whose ``page`` and ``limit`` are passed through verbatim
(official openbb_fmp contract, ``page`` capped at 100, ``limit`` at 250):

- ``news/stock`` / ``news/press-releases`` — dated symbol feeds (``symbols``
  + optional ``from``/``to``);
- ``news/forex`` / ``news/crypto`` — dated pair feeds (``symbols`` + optional
  ``from``/``to``);
- ``news/<feed>-latest`` — the market feed's latest page (``general``, or
  ``forex``/``crypto``/``stock``/``press-releases`` without a symbol);
- ``fmp-articles`` — FMP's own editorial articles (page/limit only).

An error object or a string is a failed request, never an empty page: a page
mixing valid and malformed rows raises :class:`MixedRows` carrying its valid
rows, so the driver keeps exactly the rows a clean page would have produced.
"""

from __future__ import annotations

import warnings
from datetime import date
from typing import Any

from . import transport as cv_transport
from .errors import ConvexValueError
from .window import new_york_naive_as_utc

#: Recorded source name on every row.
SOURCE_NAME = "convexvalue"

#: FMP spells US class shares with a dash (``BRK-B``).
_CLASS_SEPARATORS = (".", "/")

#: Warning FMP's undated endpoints answer with when the caller still sends dates
#: (the official openbb_fmp world_news fetcher warns the same text and keeps the
#: request moving).
UNSUPPORTED_DATES_WARNING = "start_date and end_date are not supported for this endpoint."


class MixedRows(ConvexValueError):
    """A page mixed valid rows with malformed ones; valid rows are kept and the bad ones reported."""

    def __init__(self, endpoint: str, rows: list[dict[str, Any]], bad: int) -> None:
        super().__init__(f"FMP endpoint {endpoint} returned {bad} malformed row(s) among {len(rows) + bad}")
        self.rows = rows
        self.bad = bad


async def fetch_news_page(
    symbol: str | None,
    *,
    limit: int,
    page: int,
    start: date | None = None,
    end: date | None = None,
    feed: str = "stock",
) -> list[dict[str, Any]]:
    """One page of ``news/<feed>`` (``stock``/``press-releases``), or of its ``*-latest`` form without a symbol.

    ``page``/``limit`` pass through to FMP; the dates travel as given (no
    shift, no local filtering — the caller owns the window it asked for).
    """
    if symbol is None:
        return await fetch_latest_page(f"news/{feed}-latest", limit=limit, page=page, start=start, end=end)
    endpoint = f"news/{feed}"
    body = {"symbols": symbol, "from": _iso(start), "to": _iso(end), "page": page, "limit": limit}
    return _rows(await _fetch_fmp(endpoint, **body), endpoint, transform=normalize_news)


async def fetch_world_feed_page(
    *,
    feed: str,
    symbols: str | None,
    limit: int,
    page: int,
    start: date | None = None,
    end: date | None = None,
) -> list[dict[str, Any]]:
    """A pair feed: dated ``news/<feed>`` with ``symbols``, otherwise its latest page."""
    if symbols:
        endpoint = f"news/{feed}"
        body = {"symbols": symbols, "from": _iso(start), "to": _iso(end), "page": page, "limit": limit}
        return _rows(await _fetch_fmp(endpoint, **body), endpoint, transform=normalize_news)
    return await fetch_latest_page(f"news/{feed}-latest", limit=limit, page=page, start=start, end=end)


async def fetch_latest_page(
    endpoint: str,
    *,
    limit: int,
    page: int,
    start: date | None = None,
    end: date | None = None,
) -> list[dict[str, Any]]:
    """One page of a ``*-latest`` feed; given dates pass through with the official warning.

    The endpoint itself is undated upstream: the official openbb_fmp
    world_news fetcher warns ``start_date and end_date are not supported for
    this endpoint.`` and sends ``from``/``to`` anyway; this adapter keeps that
    behaviour so the wire looks exactly like the official provider's.
    """
    if start is not None or end is not None:
        warnings.warn(UNSUPPORTED_DATES_WARNING, stacklevel=2)
    body: dict[str, Any] = {"page": page, "limit": limit}
    if start is not None and end is not None:
        body.update({"from": _iso(start), "to": _iso(end)})
    payload = await _fetch_fmp(endpoint, **body)
    return _rows(payload, endpoint, transform=normalize_news)


async def fetch_fmp_articles_page(*, limit: int, page: int) -> list[dict[str, Any]]:
    """One page of ``fmp-articles`` (undated upstream, newest first, page/limit only)."""
    payload = await _fetch_fmp("fmp-articles", page=page, limit=limit)
    return _rows(payload, "fmp-articles", transform=normalize_article)


async def fetch_fmp_articles_page_dated(
    *,
    limit: int,
    page: int,
    start: date | None = None,
    end: date | None = None,
) -> list[dict[str, Any]]:
    """``fmp-articles`` with the official openbb_fmp date handling: warn when dates arrive, page/limit only.

    The endpoint ignores ``from``/``to``; the official world_news fetcher
    answers a dated call with the same warning and keeps the request moving.
    """
    if start is not None or end is not None:
        warnings.warn(UNSUPPORTED_DATES_WARNING, stacklevel=2)
    return await fetch_fmp_articles_page(limit=limit, page=page)


async def _fetch_fmp(endpoint: str, **params: Any) -> Any:
    body = {key: value for key, value in params.items() if value is not None and value != ""}
    return await cv_transport.get_transport().post(f"fmp/stable/{endpoint.lstrip('/')}", body)


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def _rows(payload: Any, endpoint: str, transform: Any = None) -> list[dict[str, Any]]:
    """FMP stable endpoints answer with a JSON array; any other shape is a failed request.

    An error object (``{"Error Message": ...}``, ``{"status": "ERROR", ...}``) or
    a bare string must never be mistaken for an empty page — that would report
    "nothing here" for a failed request. A legal array whose every entry is an
    error object fails the same way. Legitimate rows are transformed; a row
    without a title/URL or without a parseable date is malformed (a row that
    cannot be placed on a timeline cannot be ordered honestly).
    """
    if _is_error_payload(payload):
        raise ConvexValueError(f"FMP endpoint {endpoint} returned an error payload: {_error_summary(payload)}")
    if not isinstance(payload, list):
        raise ConvexValueError(f"FMP endpoint {endpoint} returned a non-array payload")
    error_rows = [row for row in payload if isinstance(row, dict) and _is_error_payload(row)]
    if error_rows and len(error_rows) == len(payload):
        # Every entry is an error object: the request failed, it answered no
        # article at all (a page mixing good rows and errors keeps the good
        # rows and reports the bad ones as a gap below).
        raise ConvexValueError(f"FMP endpoint {endpoint} returned an error payload: {_error_summary(error_rows[0])}")
    rows: list[dict[str, Any]] = []
    bad = 0
    for row in payload:
        if not isinstance(row, dict) or not _identifying_field_present(row):
            bad += 1
            continue
        transformed = transform(row) if transform is not None else row
        if transformed.get("date") is None:
            bad += 1
            continue
        rows.append(transformed)
    if bad:
        raise MixedRows(endpoint, rows, bad)
    return rows


#: Fields that mark an object as an article row. Only a non-empty value in
#: one of these proves data: request echo fields (``page``, ``limit``), a bare
#: ``symbol`` tag and a lone ``date`` cell never do — an error object can
#: carry any of them (``{"date": …, "title": null, "status": "ERROR"}``).
_ARTICLE_FIELDS = frozenset({"title", "link", "url", "content"})


def _is_error_payload(payload: Any) -> bool:
    """True for the documented failure shapes of the FMP-through-CV proxy.

    ``{"Error Message": …}`` is an error only when its value is non-empty;
    ``{"status": "ERROR", "error": …}`` likewise. A request echo object
    (``{"page": 0, "limit": 250}``) is data-shaped noise, so the
    article-identifying fields alone decide “data”: a present-but-empty cell
    never does. ``{"date": …, "title": null, "status": "ERROR"}`` therefore
    stays an error — a bare date proves nothing — while a row carrying a real
    title/URL/content is an article even when it also has an ``error`` cell
    (some feeds fold optional columns into rows).
    """
    if isinstance(payload, str):
        return True
    if not isinstance(payload, dict):
        return False
    if any(bool(str(payload.get(field) or "").strip()) for field in _ARTICLE_FIELDS):
        return False  # a data row, whatever else it carries
    message = payload.get("Error Message")
    if isinstance(message, str) and message.strip():
        return True
    if str(payload.get("status", "")).upper() == "ERROR":
        return True
    error = payload.get("error")
    return isinstance(error, str) and bool(error.strip())


def _error_summary(payload: Any) -> str:
    """The failure text exactly as received; the error model redacts then truncates."""
    if isinstance(payload, dict):
        for key in ("Error Message", "error"):
            if isinstance(payload.get(key), str) and payload[key].strip():
                return payload[key]
    return str(payload)


def _identifying_field_present(row: dict[str, Any]) -> bool:
    """A news row must carry a title or a URL; anything else is not an article."""
    return bool(str(row.get("title") or "").strip() or str(row.get("link") or row.get("url") or "").strip())


def normalize_news(row: dict[str, Any]) -> dict[str, Any]:
    """FMP article -> news row (UTC publication instant, standard field names)."""
    return {
        "date": new_york_naive_as_utc(str(row.get("publishedDate") or "")),
        "title": str(row.get("title") or ""),
        "author": _text(row.get("publisher")),
        "excerpt": _text(row.get("text")),
        "body": None,
        "images": _text(row.get("image")),
        "url": _text(row.get("url")) or "",
        "symbols": _text(row.get("symbol")),
        "source": SOURCE_NAME,
        "publisher": _text(row.get("publisher")),
    }


def normalize_article(row: dict[str, Any]) -> dict[str, Any]:
    """``fmp-articles`` row -> news row (``date/link/content/author/image/site`` -> standard names).

    The article feed prints ``date`` without an offset (``2026-11-27 17:00:37``);
    the convention for this stream is America/New_York (a documented FMP print).
    ``tickers`` is ``NASDAQ:TSLA``-style and is kept as ``symbols``.
    """
    tickers = _text(row.get("tickers"))
    if tickers:
        tickers = ",".join(part.split(":")[-1] for part in tickers.split(","))
    return {
        "date": new_york_naive_as_utc(str(row.get("date") or "")),
        "title": str(row.get("title") or ""),
        "author": _text(row.get("author")),
        "excerpt": None,
        "body": _text(row.get("content")),
        "images": _text(row.get("image")),
        "url": _text(row.get("link")) or "",
        "symbols": tickers,
        "source": SOURCE_NAME,
        "publisher": _text(row.get("site")),
    }


def to_fmp_symbol(symbol: str) -> str:
    """Library symbol -> FMP symbol (``BRK.B`` -> ``BRK-B``), everything else upper-cased."""
    value = symbol.strip().upper()
    for separator in _CLASS_SEPARATORS:
        if separator in value:
            code, _, suffix = value.partition(separator)
            if len(suffix) == 1 and suffix.isalpha():
                return f"{code}-{suffix}"
    return value


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
