"""Finnhub news (``news.company`` / ``news.general`` with ``--provider finnhub``).

Standard-model identity: the package registers two fetchers under the shared
official keys ``CompanyNews`` and ``WorldNews`` — the public entry points no
longer take a ``--feed``; the feed is decided by which command was called.

- ``CompanyNews`` (``news.company``): articles Finnhub tagged with one **US**
  security (``/company-news``, ``related``). ``symbol`` is required; HK /
  A-share codes are rejected before any request (the feed does not cover
  them). With no dates the window defaults to the last 7 UTC days, and rows
  are filtered on the closed UTC-day window afterwards (the endpoint may
  answer rows just outside the requested range).
- ``WorldNews`` (``news.general``): the latest ~100 general headlines
  (``/news?category=general``), a current snapshot. The standard query's
  date validators populate a default two-week window; with an explicit
  window the snapshot is filtered on the UTC publication day.

Both query params subclass the official standard models, so the CLI's
standard parameter table (``symbol``, ``start_date``, ``end_date``,
``limit``) drives the shared commands and the provider adds no extra
parameter. The subclass replaces the standard validators that cannot run
here: the company feed's ``symbols_validate`` upper-cases anything (an int
symbol would crash with ``AttributeError``), and the world feed's
``start_date``/``end_date`` validators would silently populate a window the
snapshot semantics do not ask for (an undated call must return the snapshot
whole).

A row whose instant is missing or unrepresentable is dropped instead of
failing its page (the old adapter's time contract). ``limit``/``offset``
page over the result; ``page.total`` is exact here (one request) and
``has_more`` is true only when the next page is actually requestable
(offset + limit stays inside the validator's bound). Single-request source:
any upstream failure fails the command (there is no second source to fall
back to), while an empty answer is a success with zero rows.

Every row subclasses the official ``CompanyNewsData`` /
``WorldNewsData`` (the ``url`` column the company standard requires stays
populated by the adapter) and carries provider-only metadata columns
(``publisher``, ``source``, ``match``) through the standard ``Data``
``extra="allow"`` config. The model split is parametric: ``_feed_kind``
keeps the shared request/transform code in one place while each key gets
its own query/row classes.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, TypeVar

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.company_news import (
    CompanyNewsData as StandardCompanyNewsData,
)
from openbb_core.provider.standard_models.company_news import (
    CompanyNewsQueryParams as StandardCompanyNewsQueryParams,
)
from openbb_core.provider.standard_models.world_news import (
    WorldNewsData as StandardWorldNewsData,
)
from openbb_core.provider.standard_models.world_news import (
    WorldNewsQueryParams as StandardWorldNewsQueryParams,
)
from pydantic import Field, field_validator

from .. import source as finnhub_source
from ..errors import FinnhubDisabledError, parameter_error
from ..symbols import rejection_reason
from ..window import (
    DEFAULT_NEWS_LIMIT,
    DEFAULT_NEWS_WINDOW_DAYS,
    MAX_NEWS_LIMIT,
    date_range_key,
    resolve_news_window,
    to_utc,
)

QueryT = TypeVar("QueryT", "CompanyNewsQueryParams", "WorldNewsQueryParams")
RowT = TypeVar("RowT", "CompanyNewsItem", "WorldNewsItem")

#: Which shared command a fetcher class serves; decides the feed, the
#: window default and the metadata's ``feed`` stamp.
FeedKind = Literal["company", "general"]


class CompanyNewsQueryParams(StandardCompanyNewsQueryParams):
    """Company feed query: one US symbol over a closed UTC-day window."""

    symbol: str = Field(description="US ticker for the company feed.")
    # Re-declared to page the snapshot; the annotation keeps the standard's
    # ``| None`` shape because the CLI's merged field inherits the standard's
    # default (None) — the strict-int default here would be overridden and
    # then reject the CLI's None. Bounds are enforced at the fetcher boundary.
    limit: int | None = Field(default=None, strict=True, description="Rows per page (1-%d)." % MAX_NEWS_LIMIT)
    offset: int | None = Field(default=None, strict=True, description="Rows to skip (0-%d)." % MAX_NEWS_LIMIT)

    @field_validator("symbol", mode="before")
    @classmethod
    def symbols_validate(cls, value: Any) -> Any:
        """Replace the standard's upper-casing validator: spell out every rejection.

        A non-string (the CLI's ``literal_eval`` result for a bare number) is
        a parameter error before any request; a blank string is too.
        """
        if not isinstance(value, str):
            raise ValueError("symbol must be a valid string US ticker (the CLI turns a bare number into an int)")
        text = value.strip().upper()
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text


class WorldNewsQueryParams(StandardWorldNewsQueryParams):
    """General feed query: a snapshot the optional UTC-day window filters."""

    # Re-declared to page the snapshot; the annotation keeps the standard's
    # ``| None`` shape because the CLI's merged field inherits the standard's
    # default (None) — the strict-int default here would be overridden and
    # then reject the CLI's None. Bounds are enforced at the fetcher boundary.
    limit: int | None = Field(default=None, strict=True, description="Rows per page (1-%d)." % MAX_NEWS_LIMIT)
    offset: int | None = Field(default=None, strict=True, description="Rows to skip (0-%d)." % MAX_NEWS_LIMIT)

    @field_validator("start_date", mode="before")
    @classmethod
    def start_date_validate(cls, value: Any) -> Any:
        """Replace the standard's auto-populating validator: ``None`` stays ``None``.

        The general feed without dates returns the snapshot whole; the
        standard's two-week default would silently turn that snapshot read
        into a filtered one.
        """
        return value

    @field_validator("end_date", mode="before")
    @classmethod
    def end_date_validate(cls, value: Any) -> Any:
        """Same replacement as ``start_date``: keep an absent bound absent."""
        return value


class CompanyNewsItem(StandardCompanyNewsData):
    """One company-feed article (official standard fields plus provider columns)."""

    # The adapter always answers a url string for this feed (empty string when
    # the upstream omits it), so the standard's required url is satisfied.
    source: str | None = Field(default=None, description="Data source (this provider's column).")
    publisher: str | None = Field(default=None, description="Outlet that published the article.")
    images: str | None = Field(default=None, description="Image URL the upstream attached (kept string-shaped).")
    symbols: str | None = Field(default=None, description="Symbols Finnhub tagged the article with.")
    match: str | None = Field(default=None, description="How the row matched (symbol).")


class WorldNewsItem(StandardWorldNewsData):
    """One general-feed headline (official standard fields plus provider columns)."""

    source: str | None = Field(default=None, description="Data source (this provider's column).")
    publisher: str | None = Field(default=None, description="Outlet that published the article.")
    images: str | None = Field(default=None, description="Image URL the upstream attached (kept string-shaped).")
    symbols: str | None = Field(default=None, description="Symbols Finnhub tagged the article with.")
    match: str | None = Field(default=None, description="How the row matched (market_feed).")


class ExtractedRows(list):
    """Rows plus the metadata the transformation stage publishes."""

    def __init__(self, rows: list[Any], metadata: dict[str, Any]) -> None:
        super().__init__(rows)
        self.metadata = dict(metadata)


class CompanyNewsFetcher(Fetcher[CompanyNewsQueryParams, list[CompanyNewsItem]]):
    """Fetch Finnhub company news (shared ``CompanyNews`` model)."""

    require_credentials = False
    _feed_kind: FeedKind = "company"
    _query_type = CompanyNewsQueryParams
    _row_type = CompanyNewsItem

    @staticmethod
    def transform_query(params: dict[str, Any]) -> CompanyNewsQueryParams:
        return _transform_query(CompanyNewsFetcher, params)

    @staticmethod
    async def aextract_data(query: CompanyNewsQueryParams, credentials, **kwargs) -> ExtractedRows:
        return await _extract_data(CompanyNewsFetcher, query, credentials)

    @staticmethod
    def transform_data(
        query: CompanyNewsQueryParams, data: ExtractedRows, **kwargs
    ) -> AnnotatedResult[list[CompanyNewsItem]]:
        return _transform_data(CompanyNewsFetcher, data)


class WorldNewsFetcher(Fetcher[WorldNewsQueryParams, list[WorldNewsItem]]):
    """Fetch Finnhub general headlines (shared ``WorldNews`` model)."""

    require_credentials = False
    _feed_kind: FeedKind = "general"
    _query_type = WorldNewsQueryParams
    _row_type = WorldNewsItem

    @staticmethod
    def transform_query(params: dict[str, Any]) -> WorldNewsQueryParams:
        return _transform_query(WorldNewsFetcher, params)

    @staticmethod
    async def aextract_data(query: WorldNewsQueryParams, credentials, **kwargs) -> ExtractedRows:
        return await _extract_data(WorldNewsFetcher, query, credentials)

    @staticmethod
    def transform_data(
        query: WorldNewsQueryParams, data: ExtractedRows, **kwargs
    ) -> AnnotatedResult[list[WorldNewsItem]]:
        return _transform_data(WorldNewsFetcher, data)


def _window_of(kind: FeedKind, query: CompanyNewsQueryParams | WorldNewsQueryParams) -> tuple[date, date]:
    """The closed UTC-day window: the company feed defaults to a week, general to one day."""
    days = DEFAULT_NEWS_WINDOW_DAYS if kind == "company" else 1
    return resolve_news_window(query.start_date, query.end_date, days=days)


def _is_snapshot(query: WorldNewsQueryParams) -> bool:
    """True when no window was asked for and the feed answers its own latest page."""
    return query.start_date is None and query.end_date is None


def _transform_query(fetcher: type[Fetcher], params: dict[str, Any]) -> Any:
    """Validate the query, then raise cross-field problems as redacted parameter errors.

    OpenBB prints the raw ``input`` of a pydantic error, so a symbol value must
    never travel through that path.
    """
    kind: FeedKind = fetcher._feed_kind
    # The injected standard_params always carry the merged model's None
    # defaults; the strict int limit/offset must fall back to their own
    # defaults instead of rejecting None (same treatment as CV's news).
    cleaned = {key: value for key, value in params.items() if value is not None}
    query = fetcher._query_type(**cleaned)
    symbol = getattr(query, "symbol", None)
    if kind == "general":
        if symbol:
            raise parameter_error("symbol", "the general feed is a market feed and takes no symbol")
    else:
        reason = rejection_reason(symbol or "")
        if reason is not None:
            raise parameter_error("symbol", reason)
    try:
        _window_of(kind, query)
    except ValueError as exc:
        raise parameter_error("start_date", str(exc)) from None
    return query


def _bounded_pagination(query: Any) -> tuple[int, int]:
    """The (offset, limit) pair with defaults and bounds applied.

    The query fields are optional at the CLI layer (the shared standard slot
    owns the ``None`` default); the old adapter's bounds are enforced here:
    ``limit`` 1..500, ``offset`` 0..500, rejecting before any request.
    """
    offset = query.offset if query.offset is not None else 0
    limit = query.limit if query.limit is not None else DEFAULT_NEWS_LIMIT
    for name, value, low, high in (("limit", limit, 1, MAX_NEWS_LIMIT), ("offset", offset, 0, MAX_NEWS_LIMIT)):
        if isinstance(value, bool) or not isinstance(value, int) or value < low or value > high:
            raise parameter_error(name, f"{name} must be an integer {low}..{high}")
    return offset, limit


async def _extract_data(fetcher: type[Fetcher], query: Any, credentials: dict[str, str] | None) -> ExtractedRows:
    kind: FeedKind = fetcher._feed_kind
    # Parameter bounds before the credential/disabled gate: a malformed paging
    # request is a parameter error even when the source is switched off.
    offset, limit = _bounded_pagination(query)
    source = finnhub_source.get_source(credentials) if credentials else finnhub_source.get_source()
    if not source.enabled:
        raise FinnhubDisabledError("finnhub is disabled or missing its credentials")
    start, end = _window_of(kind, query)
    if kind == "general":
        snapshot = _is_snapshot(query)
        rows = await source.fetch_world_news(start_date=None if snapshot else start, end_date=None if snapshot else end)
        match = "market_feed"
    else:
        rows = await source.fetch_news(query.symbol, start_date=start, end_date=end)
        match = "symbol"
    rows.sort(key=_newest_first)
    for row in rows:
        row["match"] = match
    lo = min(offset, len(rows))
    hi = min(len(rows), lo + limit)
    # ``has_more`` means "a next page exists and its offset is requestable": offset + limit
    # beyond the validator's bound points at a request that would be refused.
    next_offset = offset + limit
    more = hi < len(rows) and next_offset <= MAX_NEWS_LIMIT
    page = {
        "offset": offset,
        "limit": limit,
        "returned": hi - lo,
        "total": len(rows),
        "has_more": more,
    }
    return ExtractedRows(
        rows[lo:hi],
        {
            "page": page,
            "coverage": [
                {
                    "source": "finnhub",
                    "status": "complete",
                    "requests": 1,
                    "rows": len(rows),
                    "window": (
                        date_range_key(start, end) if not (kind == "general" and _is_snapshot(query)) else "snapshot"
                    ),
                }
            ],
            "feed": kind,
        },
    )


def _transform_data(fetcher: type[Fetcher], data: ExtractedRows) -> AnnotatedResult:
    records = [fetcher._row_type.model_validate(row) for row in data]
    return AnnotatedResult(result=records, metadata=data.metadata)


def _newest_first(row: dict[str, Any]) -> float:
    moment = row.get("date")
    if not isinstance(moment, datetime):
        return float("inf")
    return -to_utc(moment).timestamp()


__all__ = [
    "CompanyNewsFetcher",
    "CompanyNewsItem",
    "CompanyNewsQueryParams",
    "ExtractedRows",
    "WorldNewsFetcher",
    "WorldNewsItem",
    "WorldNewsQueryParams",
]
