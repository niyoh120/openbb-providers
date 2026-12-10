"""Finnhub HTTP adapter: company news and general headlines.

Two endpoints, both authenticated with the Finnhub API token
(``FINNHUB_API_KEY``, the only credential this package handles):

- ``GET /api/v1/company-news?symbol=&from=&to=`` — articles Finnhub tagged
  with the security (``related``), filterable by date (inclusive, UTC days);
- ``GET /api/v1/news?category=general`` — the latest ~100 general headlines;
  a current snapshot with no history (the caller filters it on the UTC day).

The token travels as the ``X-Finnhub-Token`` request header. Finnhub supports
both that header and the ``?token=`` query form (vendor docs: "API Key" is
accepted in the header ``X-Finnhub-Token``; the query form predates it), and
the header keeps the secret out of request URLs, proxies and library request
logs. ``datetime`` is epoch seconds (or an ISO stamp) decoded as UTC; a row
whose instant cannot be represented is dropped, never allowed to fail its page.

The base URL defaults to ``https://finnhub.io/api/v1`` and can be overridden
with ``FINNHUB_API_BASE_URL`` so an end-to-end check can point the package at a
local mock upstream without patching internals. A configured base URL must be
a plain http(s) URL without userinfo or query; any other value is a redacted
configuration error (the message never repeats the value).
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from .errors import (
    API_KEY_ENV,
    FinnhubConfigError,
    FinnhubDisabledError,
    FinnhubError,
    FinnhubHttpError,
    is_valid_api_key,
    is_valid_base_url,
    redact_text,
    register_secret,
)

DEFAULT_BASE_URL = "https://finnhub.io/api/v1"
BASE_URL_ENV = "FINNHUB_API_BASE_URL"
#: Header Finnhub documents for API-key authentication (keeps the token out of URLs).
TOKEN_HEADER = "X-Finnhub-Token"

_TIMEOUT = 30.0
#: Company-news look-back when the caller gives no window.
_DEFAULT_COMPANY_NEWS_DAYS = 7

UTC = timezone.utc


class FinnhubSource:
    """Thin client for the two Finnhub news endpoints."""

    name = "finnhub"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # The values are used **exactly as configured**: a padded value is not the
        # configured URL/key, so nothing is stripped before validation.
        raw_key = _env(API_KEY_ENV) if api_key is None else api_key
        self.api_key = raw_key.strip()
        raw_base_url = _env(BASE_URL_ENV) if base_url is None else base_url
        # Only tests inject a transport; production always dials the real API.
        self._transport = transport
        # Register every secret seen (raw and trimmed) before anything else can fail,
        # so an error message of any later stage is masked in both forms.
        for candidate in (raw_key, self.api_key, raw_base_url):
            register_secret(candidate)
        self.base_url = DEFAULT_BASE_URL
        self._config_error: str | None = None
        if raw_key and not is_valid_api_key(raw_key):
            # A non-ASCII or control-character key cannot travel as a header; the
            # fixed message names the key variable, never the value.
            self._config_error = f"{API_KEY_ENV} must be a single-line ASCII token (no spaces or control characters)"
        elif raw_base_url and not is_valid_base_url(raw_base_url):
            self._config_error = f"{BASE_URL_ENV} is not a valid URL (expected http(s)://host[:port]/path)"
        elif raw_base_url:
            self.base_url = raw_base_url.rstrip("/")

    @property
    def enabled(self) -> bool:
        """True when a token is configured (otherwise the source is skipped)."""
        return bool(self.api_key)

    # -- company news -------------------------------------------------------

    async def fetch_news(
        self,
        symbol: str,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[dict[str, Any]]:
        """Company news for *symbol* in the closed ``[start_date, end_date]`` UTC window.

        Defaults to the week ending today (UTC). Rows are filtered on the UTC
        publication day afterwards (the endpoint may answer rows just outside
        the requested range); a row whose instant is missing or unrepresentable
        is dropped, so one bad row never fails its page.
        """
        end = end_date or datetime.now(UTC).date()
        start = start_date or _shift(end, -(_DEFAULT_COMPANY_NEWS_DAYS - 1))
        records = await self._get(
            "/company-news",
            {"symbol": symbol.strip().upper(), "from": start.isoformat(), "to": end.isoformat()},
        )
        rows = _news_rows(records)
        return [row for row in rows if _in_window(row, start, end)]

    # -- world news ---------------------------------------------------------

    async def fetch_world_news(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[dict[str, Any]]:
        """Latest general headlines (a snapshot); the caller's window filters it on the UTC day."""
        records = await self._get("/news", {"category": "general"})
        rows = _news_rows(records)
        if start_date is None and end_date is None:
            return rows
        return [row for row in rows if _in_window(row, start_date, end_date)]

    # -- plumbing -----------------------------------------------------------

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        if not self.api_key:
            raise FinnhubDisabledError(f"Finnhub API key is not set (export {API_KEY_ENV})")
        if self._config_error is not None:
            raise FinnhubConfigError(self._config_error)
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as client:
                response = await client.get(
                    f"{self.base_url}{path}",
                    params=params,
                    headers={TOKEN_HEADER: self.api_key},
                )
        except (httpx.InvalidURL, UnicodeError):
            # A URL that httpx cannot encode (IDNA host, non-ASCII port) is a configuration
            # problem: the fixed message never repeats the value.
            raise FinnhubConfigError(
                f"{BASE_URL_ENV} is not a valid URL (expected http(s)://host[:port]/path)"
            ) from None
        except httpx.HTTPError as exc:
            # The transport error's own text may carry the request URL: the chain is not exposed.
            raise FinnhubError(f"Finnhub request failed: {type(exc).__name__}") from None
        if response.is_error:
            raise FinnhubHttpError(f"Finnhub request failed: {response.status_code}", status_code=response.status_code)
        try:
            return response.json()
        except UnicodeError:
            raise FinnhubError("Finnhub response payload could not be decoded") from None
        except ValueError:
            # The body may carry a URL or a credential: it is redacted and truncated, and the
            # original ValueError (whose text repeats the body) is not chained.
            snippet = redact_text(response.text or "", limit=60)
            raise FinnhubError(f"Finnhub returned a non-JSON response: {snippet}") from None


def get_source(credentials: dict[str, str] | None = None) -> FinnhubSource:
    """The source configured from OpenBB credentials or the environment."""
    if not credentials:
        return FinnhubSource()
    return FinnhubSource(
        api_key=credentials.get("finnhub_api_key"),
        base_url=credentials.get("finnhub_api_base_url"),
    )


def _env(name: str) -> str:
    """The environment value **exactly as configured** (no stripping: the shared
    validation decides whether padding is acceptable)."""
    return os.environ.get(name) or ""


def _news_rows(payload: Any) -> list[dict[str, Any]]:
    """Normalize the answer; anything but a JSON array is a failed request, never an empty page.

    A row without an instant can never be placed in a window, so it is dropped.
    A **non-empty** page that yields no usable article at all is an
    all-malformed answer: it fails like an unknown payload instead of passing
    as a legitimate zero result (an empty array is the legitimate zero).
    """
    if not isinstance(payload, list):
        raise FinnhubError(f"unexpected Finnhub news payload: {type(payload).__name__}")
    rows = [_normalize_news(item) for item in payload if isinstance(item, dict)]
    dated = [row for row in rows if row["date"] is not None]
    if payload and not dated:
        raise FinnhubError(f"Finnhub news page held no usable article entries ({len(payload)} malformed)")
    return dated


def _normalize_news(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "date": _parse_datetime(item.get("datetime")),
        "title": _text(item.get("headline")) or "",
        "author": _text(item.get("source")),
        "excerpt": _text(item.get("summary")),
        "body": None,
        "images": _text(item.get("image")),
        "url": _text(item.get("url")) or "",
        "symbols": _text(item.get("related")),
        "source": "finnhub",
        "publisher": _text(item.get("source")),
    }


def _in_window(row: dict[str, Any], start_date: date | None, end_date: date | None) -> bool:
    """True when the row's UTC day is inside the closed window (either bound optional)."""
    moment = row.get("date")
    if not isinstance(moment, datetime):
        return False
    day = moment.date()
    return (start_date is None or day >= start_date) and (end_date is None or day <= end_date)


def _text(value: Any) -> str | None:
    """A text cell; an object/array in that position is malformed and reads as missing."""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return None
    text = str(value).strip()
    return text or None


def _parse_datetime(value: Any) -> datetime | None:
    """Finnhub ``datetime`` is epoch seconds (UTC); an ISO stamp is honoured with its offset.

    A missing or unparseable instant is ``None``: an article whose publication
    time is unknown cannot be placed on a day, so it is dropped instead of being
    stamped "now" and shown as the latest news. A stamp whose UTC conversion is
    not representable (e.g. an offset print beyond year 9999) is ``None`` too,
    so one broken row never fails its page.
    """
    if isinstance(value, datetime):
        return _to_utc(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _from_timestamp(value)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.isdigit():
            return _from_timestamp(int(text))
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    return _to_utc(parsed)


def _to_utc(moment: datetime) -> datetime | None:
    """Normalize to UTC; an instant whose UTC form is not representable is ``None``."""
    try:
        return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _from_timestamp(value: int | float) -> datetime | None:
    """Epoch seconds -> UTC; an out-of-range value is ``None`` (the row is dropped)."""
    try:
        return datetime.fromtimestamp(value, tz=UTC)
    except (OSError, OverflowError, ValueError):
        return None


def _shift(day: date, days: int) -> date:
    """``day + days`` clamped to the representable range (``date.min - 1`` must not raise)."""
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return date.min if days < 0 else date.max
