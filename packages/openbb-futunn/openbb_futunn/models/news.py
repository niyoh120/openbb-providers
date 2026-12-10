"""Futu news (``news.company`` / ``news.general`` with ``--provider futunn``).

Standard-model identity: the package registers two fetchers under the shared
official keys ``CompanyNews`` and ``WorldNews`` — the public entry points no
longer take a ``--feed``; the feed is decided by which command was called.

- ``CompanyNews`` (``news.company``): keyword news search for one HK / CN
  security (``700.HK`` and ``00700.HK`` -> ``00700``, ``000001.SZ`` ->
  ``000001``, leading zeros kept). ``symbol`` is required and its market must
  be ``cn`` or ``hk``; any other market is a parameter error before any
  request. Rows carry ``match="keyword"``: the search hits by keyword,
  ``symbols`` holds only tags the provider attached (the echoed query code is
  dropped).
- ``WorldNews`` (``news.general``): Chinese flash news (``get-flash-list``),
  a current snapshot. The standard query's date validators would populate a
  default two-week window; the subclass keeps absent bounds absent (an
  undated call must return the snapshot whole), and an explicit window
  filters it on the UTC publication day.

Both query params subclass the official standard models, so the CLI's
standard parameter table (``symbol``, ``start_date``, ``end_date``,
``limit``) drives the shared commands and the provider adds no extra
parameter. The company feed's ``symbols_validate`` validator is replaced:
the standard upper-cases anything and an int symbol would crash with
``AttributeError``; here the value must be a HK/CN code string.

Dates are UTC calendar days, closed on both ends. Both feeds are snapshots:
the request takes the endpoint's latest page, the window filters locally,
and ``limit``/``offset`` page over the filtered result. A page that mixes
valid articles with malformed entries keeps the valid rows and reports the
dropped count as a coverage gap (``status=partial``); a non-empty page with
no usable article, an unrecognised response object and an upstream error all
fail the command (single source, no fallback). A genuinely empty structure
is a success with zero rows. ``has_more`` is true only when the next page is
actually requestable (offset + limit inside the validator's bound).

Every row subclasses the official ``CompanyNewsData`` /
``WorldNewsData``; provider-only metadata columns (``publisher``,
``source``, ``match``) ride the standard ``Data`` ``extra="allow"`` config.
The model split is parametric: ``_feed_kind`` keeps the shared
request/transform code in one place while each key gets its own query/row
classes.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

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

from .. import source as futu_source
from ..errors import parameter_error
from ..symbols import market_of, to_futu_news_keyword
from ..window import (
    DEFAULT_NEWS_LIMIT,
    DEFAULT_NEWS_WINDOW_DAYS,
    MAX_NEWS_LIMIT,
    date_range_key,
    resolve_news_window,
    to_utc,
)

FeedKind = Literal["company", "general"]


class CompanyNewsQueryParams(StandardCompanyNewsQueryParams):
    """Company feed query: one HK/CN symbol over a closed UTC-day window."""

    symbol: str = Field(description="HK/CN code for the company feed (700.HK, 00700.HK, 000001.XSHE).")
    # Re-declared to page the snapshot; the annotation keeps the standard's
    # ``| None`` shape because the CLI's merged field inherits the standard's
    # default (None) — the strict-int default here would be overridden and
    # then reject the CLI's None. Bounds are enforced at the fetcher boundary.
    limit: int | None = Field(default=None, strict=True, description="Rows per page (1-%d)." % MAX_NEWS_LIMIT)
    offset: int | None = Field(default=None, strict=True, description="Rows to skip (0-%d)." % MAX_NEWS_LIMIT)

    @field_validator("symbol", mode="before")
    @classmethod
    def symbols_validate(cls, value: Any) -> Any:
        """Replace the standard's upper-casing validator: HK/CN code strings only."""
        if not isinstance(value, str):
            raise ValueError("symbol must be a valid string HK/CN code (the CLI turns a bare number into an int)")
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
        """Replace the standard's auto-populating validator: ``None`` stays ``None``."""
        return value

    @field_validator("end_date", mode="before")
    @classmethod
    def end_date_validate(cls, value: Any) -> Any:
        """Same replacement as ``start_date``: keep an absent bound absent."""
        return value


class CompanyNewsItem(StandardCompanyNewsData):
    """One keyword-search article (official standard fields plus provider columns)."""

    source: str | None = Field(default=None, description="Data source (this provider's column).")
    publisher: str | None = Field(default=None, description="Outlet that published the article.")
    symbols: str | None = Field(default=None, description="Symbols the provider tagged the article with.")
    match: str | None = Field(default=None, description="How the row matched (keyword).")


class WorldNewsItem(StandardWorldNewsData):
    """One flash-news item (official standard fields plus provider columns)."""

    source: str | None = Field(default=None, description="Data source (this provider's column).")
    publisher: str | None = Field(default=None, description="Outlet that published the article.")
    symbols: str | None = Field(default=None, description="Symbols the provider tagged the article with.")
    match: str | None = Field(default=None, description="How the row matched (market_feed).")


class ExtractedRows(list):
    """Rows plus the metadata the transformation stage publishes."""

    def __init__(self, rows: list[Any], metadata: dict[str, Any]) -> None:
        super().__init__(rows)
        self.metadata = dict(metadata)


class CompanyNewsFetcher(Fetcher[CompanyNewsQueryParams, list[CompanyNewsItem]]):
    """Fetch Futu keyword news (shared ``CompanyNews`` model)."""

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
    """Fetch Futu flash news (shared ``WorldNews`` model)."""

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


def _window_of(
    kind: FeedKind, query: StandardCompanyNewsQueryParams | StandardWorldNewsQueryParams
) -> tuple[date, date]:
    """The closed UTC-day window: the company feed defaults to a week, general to one day."""
    days = DEFAULT_NEWS_WINDOW_DAYS if kind == "company" else 1
    return resolve_news_window(query.start_date, query.end_date, days=days)


def _is_snapshot(query: StandardWorldNewsQueryParams) -> bool:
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
        if symbol is None:
            raise parameter_error("symbol", "the company feed requires a symbol")
        if market_of(symbol) is None:
            raise parameter_error("symbol", "futunn company news supports cn, hk symbols only")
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
    del credentials
    kind: FeedKind = fetcher._feed_kind
    offset, limit = _bounded_pagination(query)
    source = futu_source.get_source()
    start, end = _window_of(kind, query)
    if kind == "general":
        snapshot = _is_snapshot(query)
        rows = await source.fetch_world_news(start_date=None if snapshot else start, end_date=None if snapshot else end)
        match = "market_feed"
    else:
        rows = await source.fetch_news(
            to_futu_news_keyword(query.symbol) or "",
            start_date=start,
            end_date=end,
        )
        match = "keyword"
    dropped = int(getattr(rows, "dropped", 0) or 0)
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
    coverage: dict[str, Any] = {
        "source": "futunn",
        "status": "complete",
        "requests": 1,
        "rows": len(rows),
        "window": date_range_key(start, end) if not (kind == "general" and _is_snapshot(query)) else "snapshot",
    }
    if dropped:
        # The page answered (its valid rows are data); the malformed entries are a reported gap.
        coverage["status"] = "partial"
        coverage["gaps"] = [
            {
                "scope": "malformed rows",
                "category": "data",
                "message": f"{dropped} non-article or undated entries were dropped",
            }
        ]
    return ExtractedRows(rows[lo:hi], {"page": page, "coverage": [coverage], "feed": kind})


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
