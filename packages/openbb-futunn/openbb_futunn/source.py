"""Futu (富途) public web API adapter: keyword news search and flash news.

Two endpoints (verified 2026-10-27 against the live API):

- ``ai-news-search.futunn.com/news_search`` — keyword news search, a current
  snapshot. ``size`` is capped at 50 (a larger value answers an HTTP-200
  business error, ``code=1``). ``sort_type=2`` is the by-time ordering the
  library verified.
- ``news.futunn.com/news-site-api/main/get-flash-list`` — Chinese flash news,
  the latest page (at least 200 rows accepted via ``pageSize``).

A page that mixes valid and malformed entries keeps its valid rows and reports
how many entries it dropped (the caller marks the answer ``partial``); a page
that is non-empty but holds **no** usable article, or an object with no known
record container, is a failed request — never a valid empty page. A genuinely
empty structure (``data: null``, no record container on ``code=0``, an empty
``news`` list) is a valid zero result.

Both endpoints are public: the package holds no credential. Redaction of the
upstream text (URL userinfo/query, business-code echo, keys list) happens in
:mod:`openbb_futunn.errors`, and the transport error's own text is never chained.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from html import unescape
from typing import Any
from urllib.parse import unquote

import httpx

from .errors import FutuError, FutuHttpError, redact_text
from .window import utc_day

NEWS_SEARCH_URL = "https://ai-news-search.futunn.com/news_search"
FLASH_LIST_URL = "https://news.futunn.com/news-site-api/main/get-flash-list"
CALENDAR_URL = "https://news.futunn.com/api/financial-calendar/list"

_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://news.futunn.com/"}
_TIMEOUT = 30.0
#: Largest page size each endpoint accepts (verified 2026-10-27, live).
_COMPANY_NEWS_MAX_PAGE_SIZE = 50
_WORLD_NEWS_MAX_PAGE_SIZE = 200

_HTML_TAG_RE = re.compile(r"<[^>]+>")

_CONTAINERS = (dict, list, tuple, set)

#: Payload keys that carry no records or are plain metadata of a no-hit answer.
_META_KEYS = frozenset({"code", "msg", "message", "data", "list"})


class FutuRows(list):
    """Normalized rows of one request plus how many entries that request dropped."""

    def __init__(self, rows: list[dict[str, Any]], dropped: int = 0) -> None:
        super().__init__(rows)
        self.dropped = int(dropped)


class FutuNewsSource:
    """Thin client for the two Futu news endpoints (no credential)."""

    name = "futunn"

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        # Only tests inject a transport; production always dials the real API.
        self._transport = transport

    @property
    def enabled(self) -> bool:
        """The endpoints are public: the source is always enabled."""
        return True

    # -- keyword news -------------------------------------------------------

    async def fetch_news(
        self,
        keyword: str,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> FutuRows:
        """Keyword search (a current snapshot), filtered on the UTC day of a window."""
        params = {"keyword": keyword, "size": _COMPANY_NEWS_MAX_PAGE_SIZE, "sort_type": 2}
        payload = await self._get(NEWS_SEARCH_URL, params, what="Futu news search")
        records = _news_records_of(payload, "Futu news search")
        rows, dropped = _normalize_news_entries(records, what="Futu news search")
        return FutuRows(_filter_window(rows, start_date, end_date), dropped)

    # -- flash news ---------------------------------------------------------

    async def fetch_world_news(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> FutuRows:
        """Chinese flash news (the latest page), filtered on the UTC day of a window."""
        payload = await self._get(FLASH_LIST_URL, {"pageSize": _WORLD_NEWS_MAX_PAGE_SIZE}, what="Futu flash list")
        records = _flash_news_records_of(payload)
        rows, dropped = _normalize_news_entries(records, what="Futu flash list")
        return FutuRows(_filter_window(rows, start_date, end_date), dropped)

    # -- plumbing -----------------------------------------------------------

    async def _get(
        self,
        url: str,
        params: dict[str, Any] | list[tuple[str, str]],
        *,
        what: str,
        timeout: float = _TIMEOUT,
    ) -> Any:
        try:
            async with httpx.AsyncClient(timeout=timeout, headers=_HEADERS, transport=self._transport) as client:
                response = await client.get(url, params=params)
        except (httpx.InvalidURL, UnicodeError) as exc:
            # A URL the transport cannot encode must surface without the value
            # (an InvalidURL message repeats the URL).
            raise FutuError(f"{what} request failed: {type(exc).__name__}") from None
        except httpx.HTTPError as exc:
            # The transport error's own text may carry the request URL: the chain is not exposed.
            raise FutuError(f"{what} request failed: {type(exc).__name__}") from None
        if response.is_error:
            raise FutuHttpError(f"{what} request failed: {response.status_code}", status_code=response.status_code)
        try:
            payload = _json_or_error(response, what)
        except UnicodeError:
            raise FutuError(f"{what} payload could not be decoded") from None
        if isinstance(payload, dict) and not _code_is_ok(payload.get("code")):
            # HTTP 200 business error (e.g. invalid size): a failed request, never a valid
            # empty page. ``code: false`` is a failure too (a bool is not the success code).
            code = redact_text(payload.get("code"), limit=80)
            raise FutuError(f"{what} returned business error code={code}") from None
        return payload


def get_source() -> FutuNewsSource:
    """The source configured from the environment (the only production entry)."""
    return FutuNewsSource()


async def get_calendar_pages(
    *,
    what: str,
    params_for: Callable[[str | None], list[tuple[str, str]]],
    first_seq_mark: str | None = None,
) -> "CalendarChainResult":
    """Read every page of one financial-calendar window to its last page.

    ``params_for`` builds the request's query for a ``seqMark`` cursor (``None``
    for the first page); it is called per page so the list stays fresh (the
    client must receive a clean copy each time). Pages follow the endpoint's
    ``seqMark`` cursor until ``hasMore`` ends the chain; every read dispatches
    exactly one HTTP request. Rows read before a failed page are kept and the
    failure is reported through the result, never raised past the caller's
    per-segment loop.
    """
    result = CalendarChainResult()
    seq_mark: str | None = first_seq_mark
    seen_cursors: set[str] = set()
    while True:
        query = params_for(seq_mark)
        if seq_mark is not None:
            if not seq_mark or seq_mark in seen_cursors:
                result.fail("the calendar cursor stalled before the last page")
                return result
            seen_cursors.add(seq_mark)
        try:
            payload = await get_source()._get(CALENDAR_URL, query, what=what)
        except FutuError as exc:
            result.fail(str(exc))
            return result
        data = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(data, dict) or not isinstance(data.get("list"), (dict, list)):
            result.fail("the calendar page answered no record list")
            return result
        page_records, malformed = _extract_calendar_records(data["list"])
        result.malformed += malformed
        result.records.extend(page_records)
        result.pages += 1
        more = _has_more(data)
        if more is None:
            result.fail("the calendar page answered no usable hasMore flag")
            return result
        if not more:
            return result
        next_mark = str(data.get("seqMark") or "")
        if not next_mark:
            result.fail("the calendar page promises more rows but answers no cursor")
            return result
        seq_mark = next_mark


class CalendarChainResult:
    """Outcome of one calendar window: the raw records read, pages answered and why the chain ended.

    ``records`` are the raw upstream items (each tagged with its group date);
    ``error`` names the first failure that stopped the chain before its last
    page (rows already read are kept — one failed page never costs its
    siblings); ``complete`` is true only when the chain reached ``hasMore=0``.
    """

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.pages = 0
        self.complete = True
        self.error: str | None = None
        self.malformed = 0

    def fail(self, message: str) -> None:
        self.complete = False
        self.error = message


def _json_or_error(response: httpx.Response, what: str) -> Any:
    """The JSON body; an empty or non-JSON body is a failed request (seen live under rate limiting).

    The snippet is redacted before it is cut short, so a truncated URL can never
    expose its userinfo or query.
    """
    try:
        return response.json()
    except ValueError:
        snippet = redact_text(response.text or "", limit=60)
        raise FutuError(f"{what} returned a non-JSON body ({len(response.text or '')} bytes: {snippet!r})") from None


def _news_records_of(payload: Any, what: str) -> list[Any]:
    """The record list of a news-search payload.

    Shapes the endpoint has used: ``data: [...]`` (current) and a top-level
    ``list: [...]``, plus a no-hit answer of ``code=0`` with no record container
    at all. ``data: null`` is the documented empty answer. A container that is
    present but a non-list, or an object carrying keys this endpoint never
    answered with, is a failed request — never an empty page.
    """
    if not isinstance(payload, dict):
        raise FutuError(f"{what} returned an unexpected payload ({type(payload).__name__})")
    if "data" in payload:
        container: Any = payload["data"]
    elif "list" in payload:
        container = payload["list"]
    else:
        unknown = sorted(map(str, set(payload) - _META_KEYS))
        if unknown:
            keys = redact_text(", ".join(map(str, unknown)))
            raise FutuError(f"{what} returned an unrecognised object (keys: {keys})")
        # Only ``code == 0`` (and nothing unknown) is a legitimate no-hit answer:
        # an empty object or a bare ``{"message": ...}`` says nothing about where
        # the records are, so it fails instead of passing as an empty page.
        if payload.get("code") != 0:
            raise FutuError(
                f"{what} answered no record container and code={redact_text(payload.get('code'), limit=40)}"
            )
        return []
    if container is None and "data" in payload:
        return []  # data: null is the documented empty answer
    if isinstance(container, list):
        return container
    raise FutuError(f"{what} returned {type(container).__name__} instead of a record list")


def _flash_news_records_of(payload: Any) -> list[Any]:
    """The record list of a flash-list payload (``data.news`` / ``data.data.news`` / ``data.list`` / ``data``)."""
    what = "Futu flash list"
    if not isinstance(payload, dict):
        raise FutuError(f"{what} returned an unexpected payload ({type(payload).__name__})")
    data = payload.get("data", payload)
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        raise FutuError(f"{what} returned {type(data).__name__} instead of a record list")
    nested = data.get("data")
    container = nested.get("news") if isinstance(nested, dict) else data.get("news", data.get("list"))
    if container is None:
        unknown = sorted(map(str, set(data) - _META_KEYS))
        # Redact the full text first, truncate after: a long key holding a URL or
        # a secret would otherwise be cut mid-token and survive.
        detail = redact_text("; ".join(map(str, unknown)), limit=80)
        raise FutuError(f"{what} has no record list under the keys it answered with ({detail})")
    if not isinstance(container, list):
        raise FutuError(f"{what} returned {type(container).__name__} instead of a record list")
    return container


def _code_is_ok(code: Any) -> bool:
    """True when the payload carries no error code (``None``) or the integer ``0``.

    A bool is never a success code: ``code: false`` is a reported business error.
    """
    if code is None:
        return True
    return isinstance(code, int) and not isinstance(code, bool) and code == 0


#: Group date the endpoint clustered a calendar item under (a page key of
#: ``data.list``), attached to every extracted record.
CALENDAR_GROUP_DATE_KEY = "_calendar_group_date"
#: Repeats are dropped by the item's identity **plus its whole content**: the
#: same id with a revised value (``actual`` 0 -> 1) is its own record.


def _extract_calendar_records(container: Any) -> tuple[list[dict[str, Any]], int]:
    """``(records, malformed)`` of a calendar page's ``list`` container.

    Shapes the endpoint uses: a dict of ``group_date -> [items]`` (current) and
    a flat list (tolerated). Entries that are not objects, or whose
    ``itemData`` is present but itself an object, are dropped and **counted**;
    each kept record carries the page's group date under
    :data:`CALENDAR_GROUP_DATE_KEY`. A broken date group costs only that date:
    the other groups' valid events survive and the bad group is counted.
    """
    records: list[dict[str, Any]] = []
    malformed = 0
    if isinstance(container, dict):
        groups: list[Any] = []
        for group_date, items in container.items():
            if not isinstance(items, list):
                malformed += 1  # one broken group never costs the page's other dates
                continue
            groups.extend(items)
            for item in items:
                if _is_event_wrapper(item):
                    records.append({**item, CALENDAR_GROUP_DATE_KEY: group_date})
                else:
                    malformed += 1
        return records, malformed
    if isinstance(container, list):
        for item in container:
            if _is_event_wrapper(item):
                records.append(dict(item))
            else:
                malformed += 1
        return records, malformed
    raise FutuError(f"Futu calendar returned {type(container).__name__} instead of a record list")


def _is_event_wrapper(item: Any) -> bool:
    """A calendar entry is an object whose ``itemData`` (when present) is itself an object."""
    if not isinstance(item, dict):
        return False
    return "itemData" not in item or isinstance(item["itemData"], dict)


def _has_more(data: dict[str, Any]) -> bool | None:
    """The page's ``hasMore`` flag: ``True``/``False``, or ``None`` when it cannot be trusted.

    Only the spellings the endpoint has been seen to use count: a JSON boolean
    and the integers ``0``/``1`` (also as strings). ``null``, ``""`` or any
    other value leaves the end of the chain **unconfirmed**, so the caller
    reports it instead of silently truncating.
    """
    raw = data.get("hasMore")
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and not isinstance(raw, bool) and raw in (0, 1):
        return raw == 1
    if isinstance(raw, str) and raw.strip() in ("0", "1"):
        return raw.strip() == "1"
    return None


def _normalize_news_entries(records: list[Any], *, what: str) -> tuple[list[dict[str, Any]], int]:
    """``(rows, dropped)``: normalize the object entries; drop the rest and undated rows.

    A non-empty page that yields no usable article is a failed request: it is
    an all-malformed answer, not a legitimate zero result.
    """
    rows: list[dict[str, Any]] = []
    dropped = 0
    for item in records:
        if not isinstance(item, dict):
            dropped += 1
            continue
        row = _normalize_news(item)
        if row["date"] is None:
            dropped += 1
            continue
        rows.append(row)
    if records and not rows:
        raise FutuError(f"{what} held no usable article entries ({dropped} malformed)")
    return rows, dropped


def _normalize_news(item: dict[str, Any]) -> dict[str, Any]:
    """Futu news row. ``symbols`` carries only tags the provider attached (never the query code)."""
    date_value = item.get("date") or item.get("time") or item.get("publish_time")
    symbols = item.get("symbols") or item.get("relatedStocks") or item.get("quote") or []
    return {
        "date": _parse_datetime(date_value),
        "title": _clean_text(_text_value(item.get("title"), item.get("news_title"), item.get("content")) or ""),
        "author": _text_value(item.get("author")),
        "excerpt": _text_value(item.get("summary"), item.get("excerpt")),
        "body": _text_value(item.get("content")),
        "url": _text_value(item.get("url"), item.get("link"), item.get("detailUrl")) or "",
        "symbols": _normalize_symbols(symbols),
        "source": "futunn",
        "publisher": _clean_text(_text_value(item.get("source"), item.get("media"), item.get("publisher")) or "")
        or None,
    }


def _filter_window(rows: list[dict[str, Any]], start_date: date | None, end_date: date | None) -> list[dict[str, Any]]:
    """Keep rows whose UTC publication day lies in the closed window (either bound optional)."""
    if not (start_date or end_date):
        return rows
    kept = []
    for row in rows:
        day = utc_day(row["date"])
        if (start_date is None or day >= start_date) and (end_date is None or day <= end_date):
            kept.append(row)
    return kept


def _optional_value(*values: Any) -> Any:
    """First meaningful scalar value (``None``, exact "" and non-scalars skipped), else ``None``."""
    for value in values:
        if value is None or isinstance(value, _CONTAINERS):
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _text_value(*values: Any) -> str | None:
    value = _optional_value(*values)
    return None if value is None else str(value).strip() or None


def _clean_text(value: str) -> str:
    return unescape(_HTML_TAG_RE.sub("", value)).strip()


def _normalize_symbols(value: Any) -> str | None:
    """Comma-joined provider tags (strings or ``{symbol|stockCode|code|name}`` dicts), deduplicated."""
    symbols: list[str] = []
    if isinstance(value, str):
        symbols = [_normalize_news_symbol(value)]
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                symbols.append(_normalize_news_symbol(item))
            elif isinstance(item, dict):
                symbol = item.get("symbol") or item.get("stockCode") or item.get("code") or item.get("name")
                if symbol:
                    symbols.append(_normalize_news_symbol(str(symbol)))
    return ",".join(dict.fromkeys(symbols)) or None


def _normalize_news_symbol(symbol: str) -> str:
    """A provider tag kept as given (upper-cased, percent-decoded); the query code never rides here."""
    text = str(symbol or "").strip()
    if not text:
        return ""
    return unquote(text).upper() or text


def _parse_datetime(value: Any) -> datetime | None:
    """Publication instant as UTC; a missing or unparseable value is ``None``."""
    from .window import UTC, to_utc

    if isinstance(value, datetime):
        return _safe_utc(to_utc, value)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.isdigit():
            timestamp = int(text)
            if timestamp > 10_000_000_000:
                timestamp //= 1000
            return datetime.fromtimestamp(timestamp, tz=UTC)
        # Normalise to UTC here: the window filter compares UTC days, and an offset print that cannot
        # exist in UTC must take the no-instant path now instead of overflowing later.
        return _safe_utc(to_utc, datetime.fromisoformat(text.replace("Z", "+00:00")))
    except (ValueError, OverflowError, OSError):
        return None


def _safe_utc(convert: Any, moment: datetime) -> datetime | None:
    """Apply the UTC conversion; an instant outside the representable range is ``None``."""
    try:
        return convert(moment)
    except (OverflowError, OSError, ValueError):
        return None
